"""Run concurrent native Blood workers against a disposable Redis-compatible server."""
import argparse
import concurrent.futures
import json
import math
import os
import statistics
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--redis-cli", required=True)
    parser.add_argument("--url", default="redis://127.0.0.1:16379/0")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "redis" or url.hostname not in {"127.0.0.1", "localhost"} or url.username or url.password or url.path not in {"", "/0"}:
        parser.error("Use a disposable local plaintext Redis-compatible instance, database 0")
    binary = os.path.abspath(args.binary)
    cli = [args.redis_cli, "-h", url.hostname, "-p", str(url.port or 6379)]

    def eval_calls():
        info = subprocess.check_output(cli + ["INFO", "commandstats"], text=True)
        for line in info.splitlines():
            if line.startswith("cmdstat_eval:"):
                return int(line.split("calls=", 1)[1].split(",", 1)[0])
        return 0
    for mode in ("fixed", "weighted", "rate", "weighted-rate", "combined", "combined-reverse"):
        combined = mode.startswith("combined")
        weight = 3 if "weighted" in mode or combined else 1
        expected = (7 if combined else 10) // weight
        for workers in (20, 100):
            gate = threading.Barrier(workers)
            scope = uuid.uuid4().hex

            def run(_):
                gate.wait(timeout=15)
                start = time.perf_counter()
                proc = subprocess.run([binary, args.url, scope, mode], capture_output=True, text=True, timeout=15, check=True)
                report = json.loads(proc.stdout)
                admitted = report["allowed"]
                latencies = report["latencies_ns"]
                if admitted < 0 or admitted > 5 or len(latencies) != 5 or any(not isinstance(n, int) or n < 0 for n in latencies):
                    raise RuntimeError("Invalid native worker result")
                return admitted, (time.perf_counter() - start) * 1000, latencies

            calls_before = eval_calls()
            trial_start = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                result = list(pool.map(run, range(workers)))
            trial_s = time.perf_counter() - trial_start
            accepted = sum(r[0] for r in result)
            if combined:
                key = f"blood-rl:v2:rate:{len(scope)}:{scope}:1:60000:7:same"
                fixed_key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
                fixed_count = subprocess.check_output(cli + ["GET", fixed_key], text=True).strip()
                if fixed_count != str(expected * weight):
                    raise RuntimeError(f"Atomic debit mismatch: fixed={fixed_count}, expected={expected * weight}")
            elif "rate" in mode:
                key = f"blood-rl:v2:rate:{len(scope)}:{scope}:1:60000:10:same"
            else:
                key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
            counter = subprocess.check_output(cli + ["GET", key], text=True).strip()
            calls = eval_calls() - calls_before
            if calls != workers * 5:
                raise RuntimeError(f"Expected one EVAL per request, got {calls}")
            memory = int(subprocess.check_output(cli + ["MEMORY", "USAGE", key], text=True).strip())
            if accepted != expected or trial_s >= 60:
                raise RuntimeError(f"Quota invariant violated: mode={mode}, accepted={accepted}, counter={counter}")
            if combined:
                memory += int(subprocess.check_output(cli + ["MEMORY", "USAGE", fixed_key], text=True).strip())
            if "rate" in mode or combined:
                debt, stamp = (int(value) for value in counter.split(":"))
                # Refill between admissions can lower debt by at most the trial's elapsed
                # milliseconds (rate=1 debt unit per ms), plus an allowance for timer sampling.
                if not (expected * weight * 60_000 - int(trial_s * 1000) - 10 <= debt <= expected * weight * 60_000 and stamp > 0):
                    raise RuntimeError(f"Unexpected stored virtual debt: {counter}")
            elif counter != str(expected * weight):
                raise RuntimeError(f"Unexpected stored counter: {counter}")
            if combined:
                counter = f"fixed={fixed_count}, rate={counter}"
            elapsed = sorted(r[1] for r in result)
            request_ms = sorted(n / 1_000_000 for r in result for n in r[2])
            def percentile(p):
                return request_ms[math.ceil(p * len(request_ms)) - 1]
            print(f"mode={mode}, processes={workers}, requests={workers*5}, admitted={accepted}, denied={workers*5-accepted}, Redis state={counter}, EVAL calls={calls}, key bytes={memory}, request-p50={percentile(.50):.3f} ms, request-p95={percentile(.95):.3f} ms, request-p99={percentile(.99):.3f} ms, process-p50={statistics.median(elapsed):.2f} ms, process-p95={elapsed[int(.95*(len(elapsed)-1))]:.2f} ms")


if __name__ == "__main__":
    main()
