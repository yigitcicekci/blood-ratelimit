"""Bounded mixed-budget soak on a fresh, owned loopback datastore."""
import argparse
import concurrent.futures
import json
import math
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--seconds", type=int, choices=(30, 60, 120), default=30)
    args = parser.parse_args()
    binary = str(Path(args.binary).resolve())
    workers = 4
    with tempfile.TemporaryDirectory(prefix="blood-soak-") as temp, closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        server = subprocess.Popen(
            [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes", "--port", str(port),
             "--save", "", "--appendonly", "no", "--maxmemory-policy", "noeviction", "--dir", temp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cli = [args.cli, "-h", "127.0.0.1", "-p", str(port)]

        def redis(*command):
            return subprocess.check_output(cli + list(command), text=True, timeout=5).strip()

        def info(section):
            return dict(line.split(":", 1) for line in redis("INFO", section).splitlines() if ":" in line and not line.startswith("#"))

        def script_calls():
            commandstats = info("commandstats")
            return {
                name: int(dict(part.split("=", 1) for part in commandstats.get(f"cmdstat_{name}", "calls=0").split(","))["calls"])
                for name in ("eval", "evalsha", "eval_ro", "evalsha_ro")
            }

        try:
            for _ in range(100):
                try:
                    if server.poll() is None and info("server").get("process_id") == str(server.pid):
                        break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pass
                time.sleep(0.05)
            else:
                raise RuntimeError("Owned datastore readiness failed")
            url = f"redis://127.0.0.1:{port}/0"
            subprocess.run([binary, url, "soak-warm", "fixed"], capture_output=True, check=True, timeout=10)
            before = script_calls()
            memory_before = int(info("memory")["used_memory"])
            scope = "mixed-soak"
            barrier = threading.Barrier(workers)

            def run(_):
                barrier.wait(timeout=15)
                proc = subprocess.run([binary, url, scope, f"soak{args.seconds}"], capture_output=True, text=True,
                                      check=True, timeout=args.seconds + 30)
                report = json.loads(proc.stdout)
                if report["elapsed_ns"] < args.seconds * 1_000_000_000 or report["attempts"] < 1000 or not report["samples_ns"]:
                    raise RuntimeError("Native worker did not execute intended workload duration")
                if report["allowed"] > report["attempts"] or any(n < 0 for n in report["samples_ns"]):
                    raise RuntimeError("Invalid native report")
                return report

            t0 = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                reports = list(pool.map(run, range(workers)))
            wall = time.perf_counter() - t0
            calls = sum(r["attempts"] for r in reports)
            admitted = sum(r["allowed"] for r in reports)
            after = script_calls()
            delta = {name: after[name] - before[name] for name in before}
            if admitted != 1000 or delta["evalsha"] != calls or sum(delta.values()) != calls:
                raise RuntimeError(f"Invalid soak result: admitted={admitted}, commands={delta}, attempts={calls}")
            fixed = f"blood-rl:v1:{len(scope)}:{scope}:1000:300000:same"
            rate = f"blood-rl:v2:rate:{len(scope)}:{scope}:1:1000:2000:same"
            sliding = f"blood-rl:v3:sliding:{len(scope)}:{scope}:2000:3600000:same"
            if redis("GET", fixed) != "1000" or not 0 < int(redis("PTTL", fixed)) <= 300_000:
                raise RuntimeError("Fixed quota state or expiration failed")
            debt, stamp = map(int, redis("GET", rate).split(":"))
            if not (1_000_000 - int(wall * 1000) - 100 <= debt <= 1_000_000 and stamp > 0):
                raise RuntimeError("Rate debt differed from admitted mixed quota")
            stamp, previous, current = map(int, redis("GET", sliding).split(":"))
            if stamp <= 0 or previous + current != 1000:
                raise RuntimeError("Sliding mixed quota state differed from admissions")
            if int(info("stats")["evicted_keys"]) != 0:
                raise RuntimeError("Soak evicted quota state")
            samples = sorted(n / 1e6 for report in reports for n in report["samples_ns"])
            percentile = lambda p: samples[math.ceil(p * len(samples)) - 1]
            key_bytes = sum(int(redis("MEMORY", "USAGE", key)) for key in (fixed, rate, sliding))
            memory_after = int(info("memory")["used_memory"])
            print(json.dumps({"duration_each_s": args.seconds, "workers": workers, "wall_s": round(wall, 3),
                              "attempts": calls, "admitted": admitted, "denied": calls - admitted,
                              "evalsha_calls": delta["evalsha"], "samples": len(samples),
                              "requests_per_wall_s": round(calls / wall, 1),
                              "sampled_p50_ms": round(percentile(0.5), 3),
                              "sampled_p95_ms": round(percentile(0.95), 3),
                              "sampled_p99_ms": round(percentile(0.99), 3),
                              "quota_key_bytes": key_bytes, "used_memory_before": memory_before,
                              "used_memory_after": memory_after, "evictions": 0}))
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
