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
    parser.add_argument("--redis-pid", type=int, required=True, help="owned disposable server PID; SCRIPT FLUSH will run")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "redis" or url.hostname not in {"127.0.0.1", "localhost"} or url.username or url.password or url.path not in {"", "/0"}:
        parser.error("Use a disposable local plaintext Redis-compatible instance, database 0")
    binary = os.path.abspath(args.binary)
    cli = [args.redis_cli, "-h", url.hostname, "-p", str(url.port or 6379)]

    def redis(*command):
        return subprocess.check_output(cli + list(command), text=True).strip()

    info = redis("INFO", "server")
    if f"process_id:{args.redis_pid}" not in info.splitlines():
        raise RuntimeError("Refusing to flush script cache: fixture PID mismatch")

    def script_calls(field="calls"):
        info = redis("INFO", "commandstats")
        counters = {}
        for cmd in ("eval", "evalsha", "eval_ro", "evalsha_ro"):
            stats = next((line for line in info.splitlines() if line.startswith(f"cmdstat_{cmd}:")), "")
            counters[cmd] = int(dict(part.split("=", 1) for part in stats.split(":", 1)[1].split(","))[field]) if stats else 0
        return counters

    def delta(before, after):
        return {cmd: after[cmd] - before[cmd] for cmd in before}

    def fast_probe(scope, mode):
        proc = subprocess.run([binary, args.url, scope, mode], capture_output=True, text=True, timeout=15, check=True)
        return json.loads(proc.stdout)["allowed"]

    # A fresh cache produces an explicit NOSCRIPT and a single safe fallback;
    # a warm cache uses only EVALSHA. Native probe performs five calls.
    for mode, sha_cmd, fallback in (("fixed", "evalsha", "eval"), ("peek", "evalsha_ro", "eval_ro")):
        scope = uuid.uuid4().hex
        key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
        if redis("SCRIPT", "FLUSH", "SYNC") != "OK":
            raise RuntimeError("Disposable script cache flush failed")
        before = script_calls()
        failed_before = script_calls("failed_calls")
        if fast_probe(scope, mode) != 5:
            raise RuntimeError(f"Unexpected native probe outcome: {mode}")
        cold = delta(before, script_calls())
        cold_failed = delta(failed_before, script_calls("failed_calls"))
        if cold[sha_cmd] != 5 or cold[fallback] != 1 or sum(cold.values()) != 6 or cold_failed[sha_cmd] != 1 or sum(cold_failed.values()) != 1:
            raise RuntimeError(f"Unexpected cache miss path {mode}: {cold}")
        if mode == "fixed":
            if redis("GET", key) != "5": raise RuntimeError("Cold fallback did not charge exactly once per call")
        else:
            if redis("EXISTS", key) != "0": raise RuntimeError("Read-only inspection created state")
        before = script_calls()
        failed_before = script_calls("failed_calls")
        if fast_probe(scope, mode) != 5:
            raise RuntimeError(f"Unexpected native probe outcome: {mode}")
        warm = delta(before, script_calls())
        warm_failed = delta(failed_before, script_calls("failed_calls"))
        if warm[sha_cmd] != 5 or sum(warm.values()) != 5 or sum(warm_failed.values()) != 0:
            raise RuntimeError(f"Unexpected cache hit path {mode}: {warm}")
        if mode == "fixed":
            if redis("GET", key) != "10": raise RuntimeError("Warm execution did not charge exactly once per call")
        else:
            if redis("EXISTS", key) != "0": raise RuntimeError("Read-only inspection created state")
        print(f"Script cache {mode}: cold={cold}, failed={cold_failed}; warm={warm}, failed={warm_failed}; actual stored state verified")

    # Each independently created client tries the same revision-CAS update.
    # A successful update must not modify existing charged state or its TTL.
    scope = uuid.uuid4().hex
    if fast_probe(scope, "dynamic-config") != 1 or fast_probe(scope, "dynamic") != 5:
        raise RuntimeError("Dynamic CAS fixture setup failed")
    policy_key = f"blood-rl:v4:policy:{len(scope)}:{scope}:same"
    counter_key = f"blood-rl:v4:fixed:{len(scope)}:{scope}:4:same:same"
    original_count = redis("GET", counter_key)
    original_ttl = int(redis("PTTL", counter_key))
    if original_count != "5" or original_ttl <= 0:
        raise RuntimeError("Dynamic CAS fixture did not seed state")
    gate = threading.Barrier(20)
    def update(_):
        gate.wait(timeout=15)
        return fast_probe(scope, "dynamic-update")
    before = script_calls()
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        applied = sum(pool.map(update, range(20)))
    calls = delta(before, script_calls())
    ttl = int(redis("PTTL", counter_key))
    if applied != 1 or redis("GET", policy_key) != "2:11:60000" or redis("GET", counter_key) != original_count or not 0 < ttl <= original_ttl:
        raise RuntimeError("Dynamic policy CAS changed a counter or allowed conflicting updates")
    if calls["evalsha"] != 20 or sum(calls.values()) != 20:
        raise RuntimeError(f"Dynamic CAS did not use one script per request: {calls}")
    print(f"Dynamic CAS: 20 processes, applied={applied}, conflicts=19, policy revision2, preserved debit={original_count}")

    for mode in ("fixed", "weighted", "rate", "weighted-rate", "combined", "combined-reverse", "sliding", "weighted-sliding", "peek", "dynamic", "dynamic-peek"):
        combined = mode.startswith("combined")
        sliding = "sliding" in mode
        dynamic = mode.startswith("dynamic")
        peek = mode.endswith("peek")
        weight = 3 if "weighted" in mode or combined else 1
        expected = (7 if combined else 10) // weight
        for workers in (20, 100):
            gate = threading.Barrier(workers)
            scope = uuid.uuid4().hex
            if dynamic:
                if fast_probe(scope, "dynamic-config") != 1:
                    raise RuntimeError("Dynamic policy setup failed")
                policy_key = f"blood-rl:v4:policy:{len(scope)}:{scope}:same"
                if redis("GET", policy_key) != "1:10:60000" or redis("PTTL", policy_key) != "-1":
                    raise RuntimeError("Dynamic policy setup is not persistent")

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

            calls_before = script_calls()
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
            elif sliding:
                key = f"blood-rl:v3:sliding:{len(scope)}:{scope}:10:3600000:same"
            elif dynamic:
                key = f"blood-rl:v4:fixed:{len(scope)}:{scope}:4:same:same"
                if redis("GET", policy_key) != "1:10:60000" or redis("PTTL", policy_key) != "-1":
                    raise RuntimeError("Data-plane call altered dynamic policy")

            else:
                key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
            counter = subprocess.check_output(cli + ["GET", key], text=True).strip()
            calls = delta(calls_before, script_calls())
            sha_cmd = "evalsha_ro" if peek else "evalsha"
            if calls[sha_cmd] != workers * 5 or sum(calls.values()) != workers * 5:
                raise RuntimeError(f"Expected one warm {sha_cmd} per call, got {calls}")
            memory = 0 if peek else int(redis("MEMORY", "USAGE", key))
            if (accepted != (workers * 5 if peek else expected)) or trial_s >= 60:
                raise RuntimeError(f"Quota invariant violated: mode={mode}, accepted={accepted}, counter={counter}")
            if combined:
                memory += int(subprocess.check_output(cli + ["MEMORY", "USAGE", fixed_key], text=True).strip())
            if "rate" in mode or combined:
                debt, stamp = (int(value) for value in counter.split(":"))
                # Refill between admissions can lower debt by at most the trial's elapsed
                # milliseconds (rate=1 debt unit per ms), plus an allowance for timer sampling.
                if not (expected * weight * 60_000 - int(trial_s * 1000) - 10 <= debt <= expected * weight * 60_000 and stamp > 0):
                    raise RuntimeError(f"Unexpected stored virtual debt: {counter}")
            elif sliding:
                stamp, previous, current = map(int, counter.split(":"))
                if stamp <= 0 or previous + current != expected * weight:
                    raise RuntimeError(f"Unexpected stored sliding counter: {counter}")
            elif peek:
                if redis("EXISTS", key) != "0":
                    raise RuntimeError("Read-only inspection created quota state")
                counter = "absent"
            elif counter != str(expected * weight):
                raise RuntimeError(f"Unexpected stored counter: {counter}")
            if combined:
                counter = f"fixed={fixed_count}, rate={counter}"
            elapsed = sorted(r[1] for r in result)
            request_ms = sorted(n / 1_000_000 for r in result for n in r[2])
            def percentile(p):
                return request_ms[math.ceil(p * len(request_ms)) - 1]
            print(f"mode={mode}, processes={workers}, requests={workers*5}, eligible/admitted={accepted}, denied={workers*5-accepted}, Redis state={counter}, script calls={calls}, key bytes={memory}, request-p50={percentile(.50):.3f} ms, request-p95={percentile(.95):.3f} ms, request-p99={percentile(.99):.3f} ms, process-p50={statistics.median(elapsed):.2f} ms, process-p95={elapsed[int(.95*(len(elapsed)-1))]:.2f} ms")


if __name__ == "__main__":
    main()
