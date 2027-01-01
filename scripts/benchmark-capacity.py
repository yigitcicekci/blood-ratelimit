#!/usr/bin/env python3
"""Owned Linux Redis/Valkey capacity & cold-cache benchmark, no extra deps."""
import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import platform
import resource
import signal
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

WINDOW_MS = 86_400_000
LIMIT = 1_000_000_000
MAX_SAMPLES = 32_768
SCRIPT_COMMANDS = ("eval", "evalsha", "eval_ro", "evalsha_ro")
BATCH_KEYS = 512


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class LocalRedis:
    """Small RESP2 fixture client; only talks to the verified owned loopback process."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.reader = self.sock.makefile("rb")

    def close(self):
        self.reader.close()
        self.sock.close()

    @staticmethod
    def encode(command):
        fields = [str(item).encode("ascii") for item in command]
        return f"*{len(fields)}\r\n".encode() + b"".join(
            f"${len(item)}\r\n".encode() + item + b"\r\n" for item in fields
        )

    def read(self):
        line = self.reader.readline(4096)
        require(line.endswith(b"\r\n"), "Invalid or closed RESP response")
        kind, value = line[:1], line[1:-2]
        if kind == b"+":
            return value
        if kind == b"-":
            raise RuntimeError(f"Owned datastore rejected fixture command: {value[:200]!r}")
        if kind == b":":
            return int(value)
        if kind == b"$":
            size = int(value)
            if size == -1:
                return None
            require(0 <= size <= 2 * 1024 * 1024, "Unexpected fixture bulk length")
            raw = self.reader.read(size)
            require(len(raw) == size and self.reader.read(2) == b"\r\n", "Truncated fixture bulk")
            return raw
        if kind == b"*":
            size = int(value)
            require(0 <= size <= 16, "Unexpected fixture array length")
            return [self.read() for _ in range(size)]
        raise RuntimeError("Unexpected fixture RESP type")

    def batch(self, commands):
        self.sock.sendall(b"".join(self.encode(command) for command in commands))
        return [self.read() for _ in commands]

    def command(self, *command):
        return self.batch([command])[0]

    def info(self, section):
        response = self.command("INFO", section).decode("ascii")
        return dict(line.split(":", 1) for line in response.splitlines()
                    if ":" in line and not line.startswith("#"))


def chunks(items, size=BATCH_KEYS):
    batch = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def key(prefix, identity, budget):
    scope = f"{prefix}-{budget}"
    return f"blood-rl:v1:{len(scope)}:{scope}:{LIMIT}:{WINDOW_MS}:id-{identity}"


def keys(prefix, identities, budgets):
    for identity in range(identities):
        for budget in range(budgets):
            yield key(prefix, identity, budget)


def scripts(redis):
    stats = redis.info("commandstats")
    return {name: int(dict(part.split("=", 1) for part in
                          stats.get(f"cmdstat_{name}", "calls=0").split(","))["calls"])
            for name in SCRIPT_COMMANDS}


def delta(before, after):
    return {name: after[name] - before[name] for name in before}


def memory(redis):
    info = redis.info("memory")
    return {name: int(info[name]) for name in ("used_memory", "used_memory_rss", "used_memory_peak")}


def cpu(redis):
    info = redis.info("cpu")
    return {field: float(info[field]) for field in ("used_cpu_user", "used_cpu_sys")}


def latency(samples):
    require(samples and all(isinstance(n, int) and n >= 0 for n in samples), "Invalid latency samples")
    ordered = sorted(samples)
    return {name: round(ordered[math.ceil(p * len(ordered)) - 1] / 1e6, 6)
            for name, p in (("p50_ms", .5), ("p95_ms", .95), ("p99_ms", .99))}


def probe_command(args, url, prefix, mode, identities, offset, seconds, max_attempts, sample_every, pid):
    binary = [args.binary] if args.engine == "blood" else ["node", args.binary]
    return binary + [url, prefix, mode, str(identities), str(args.budgets), str(offset),
                     str(seconds), str(max_attempts), str(sample_every), str(pid)]


def parse_report(stdout, max_attempts, sample_every, seconds, mode):
    report = json.loads(stdout)
    n, allow, elapsed = (report[k] for k in ("attempts", "allowed", "elapsed_ns"))
    require(all(type(x) is int for x in (n, allow, elapsed)), "Noninteger worker totals")
    require(0 < n <= max_attempts and elapsed > 0, "Worker made no requests or exceeded its cap")
    expected_allow = n if mode == "accepted" else 0 if mode == "denied" else (n + 1) // 2
    require(allow == expected_allow, "Native decisions did not match deterministic workload")
    require(n == max_attempts or elapsed >= seconds * 1_000_000_000, "Worker ended before its time/call bound")
    samples = report["samples_ns"]
    require(len(samples) == (n - 1) // sample_every + 1 <= MAX_SAMPLES, "Incorrect sample count")
    require(all(type(x) is int and x >= 0 for x in samples), "Invalid samples")
    return report


def cold_trials(args, redis, url, pid):
    samples = []
    expected = {"eval": 1, "evalsha": int(args.engine == "blood"), "eval_ro": 0, "evalsha_ro": 0}
    cold_keys = list(keys("cold", 1, args.budgets))
    for _ in range(args.cold_trials):
        require(redis.command("DBSIZE") == 0, "Cold trial was not empty")
        require(redis.command("SCRIPT", "FLUSH", "SYNC") == b"OK", "Owned cold cache flush failed")
        before = scripts(redis)
        result = subprocess.run(probe_command(args, url, "cold", "accepted", 1, 0, 1, 1, 1, pid),
                                capture_output=True, text=True, timeout=15)
        require(result.returncode == 0, f"Cold probe failed: code={result.returncode}, {result.stderr[:500]}")
        report = parse_report(result.stdout, 1, 1, 1, "accepted")
        samples.extend(report["samples_ns"])
        require(delta(before, scripts(redis)) == expected, "Unexpected cold script command count for fixture engine")
        checks = redis.batch([command for k in cold_keys for command in (("GET", k), ("PTTL", k))])
        require(all(checks[i] == b"1" and 0 < checks[i + 1] <= WINDOW_MS
                    for i in range(0, len(checks), 2)), "Cold quota state/TTL mismatch")
        require(redis.command("DBSIZE") == len(cold_keys), "Cold key count mismatch")
        require(redis.command("DEL", *cold_keys) == len(cold_keys), "Failed to remove owned cold keys")
    # The final cold call warms the exact same Lua script; no cold keys remain.
    return {"trials": len(samples), "script_commands_per_trial": expected,
            **latency(samples), "samples_ns": samples}


def seed(args, redis):
    seconds, micros = redis.command("TIME")
    deadline = int(seconds) * 1000 + int(micros) // 1000 + WINDOW_MS
    for batch in chunks(keys("bench", args.identities, args.budgets)):
        results = redis.batch([("SET", k, "1", "PXAT", deadline) for k in batch])
        require(all(x == b"OK" for x in results), "Fixture seed failed")
    require(redis.command("DBSIZE") == args.identities * args.budgets, "Seed key count mismatch")
    return deadline


def verify_counters(args, redis, reports, offsets, deadline):
    # Independent oracle: each accepted operation advances every budget exactly
    # once. No acceptance depends on thread order because the absolute total cap
    # is below LIMIT and denied operations cannot consume the final budget.
    expected = [1] * args.identities
    touched = bytearray(args.identities)
    for report, offset in zip(reports, offsets):
        visits = (report["attempts"] + 1) // 2 if args.workload == "mixed" else report["attempts"]
        for step in range(min(visits, args.identities)):
            touched[(offset + step) % args.identities] = 1
        accepted = report["attempts"] if args.workload == "accepted" else (
            0 if args.workload == "denied" else (report["attempts"] + 1) // 2)
        full_cycles, remainder = divmod(accepted, args.identities)
        if full_cycles:
            expected = [x + full_cycles for x in expected]
        for step in range(remainder):
            expected[(offset + step) % args.identities] += 1
    require(sum(expected) == args.identities + sum(r["allowed"] for r in reports), "Oracle arithmetic error")
    pairs = ((key("bench", i, b), str(value).encode())
             for i, value in enumerate(expected) for b in range(args.budgets))
    for batch in chunks(pairs):
        responses = redis.batch([cmd for k, _ in batch for cmd in (("GET", k), ("PEXPIRETIME", k))])
        for i, (_, value) in enumerate(batch):
            require(responses[2 * i] == value, "Quota counter mismatch (denied debit or lost accepted charge)")
            require(responses[2 * i + 1] == deadline, "Quota TTL changed from fixture seed deadline")
    count = args.identities * args.budgets
    require(redis.command("DBSIZE") == count, "Limited-key budget changed cardinality")
    visited_count = sum(touched)
    require(not args.require_all_identities or visited_count == args.identities,
            "Requested full identity coverage was not reached in the actual run")
    return count, visited_count, sum(x > 1 for x in expected)


def sampled_rss(pids, stop, result):
    # Linux RSS samples are a simultaneously observed sum, not allocations or
    # a provable peak; process lifetimes shorter than the sample interval may
    # be missed. Do not add this to datastore used_memory as if both were equal.
    while not stop.is_set():
        total = observed = 0
        for pid in pids:
            try:
                with open(f"/proc/{pid}/status", encoding="ascii") as status:
                    for line in status:
                        if line.startswith("VmRSS:"):
                            total += int(line.split()[1]) * 1024
                            observed += 1
                            break
            except (FileNotFoundError, ProcessLookupError):
                pass
            except OSError:
                result["unavailable"] = True
                return
        if observed:
            result["samples"] += 1
            result["peak_sampled_sum_bytes"] = max(result["peak_sampled_sum_bytes"], total)
        stop.wait(.05)


def terminate(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run_workers(args, redis, url, pid):
    # Include worker startup and JSON collection in throughput wall time;
    # individual latency samples capture only the native limiter API call.
    offsets = [i * args.identities // args.workers for i in range(args.workers)]
    max_attempts = args.max_attempts_per_worker
    sample_every = max(1, math.ceil(max_attempts / MAX_SAMPLES))
    before_cpu = cpu(redis)
    before_commands = scripts(redis)
    before_stats = redis.info("stats")
    children_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    processes = []
    stop = threading.Event()
    rss = {"samples": 0, "peak_sampled_sum_bytes": 0}
    monitor = None
    wall_start = time.monotonic()
    try:
        for offset in offsets:
            processes.append(subprocess.Popen(
                probe_command(args, url, "bench", args.workload, args.identities, offset,
                              args.seconds, max_attempts, sample_every, pid),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        monitor = threading.Thread(target=sampled_rss, args=([p.pid for p in processes], stop, rss))
        monitor.start()

        def finish(process):
            stdout, stderr = process.communicate(timeout=args.seconds + 30)
            require(process.returncode == 0, f"Worker probe failed: code={process.returncode}, {stderr[:500]}")
            return parse_report(stdout, max_attempts, sample_every, args.seconds, args.workload)

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(finish, p) for p in processes]
            try:
                for future in concurrent.futures.as_completed(futures):
                    future.result()
                reports = [future.result() for future in futures]
            except BaseException:
                for p in processes:
                    if p.poll() is None:
                        p.kill()
                raise
        wall = time.monotonic() - wall_start
        children_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    finally:
        stop.set()
        if monitor:
            monitor.join()
        for p in processes:
            terminate(p)
    if not rss["samples"] or rss.get("unavailable"):
        rss["peak_sampled_sum_bytes"] = None
    command_delta = delta(before_commands, scripts(redis))
    cpu_delta = delta(before_cpu, cpu(redis))
    stats = redis.info("stats")
    attempts = sum(r["attempts"] for r in reports)
    accepted = sum(r["allowed"] for r in reports)
    # ioredis sends its script via EVAL on the first use per connection,
    # even when globally cached. Count that observed driver behavior.
    first_eval = 0 if args.engine == "blood" else args.workers
    require(command_delta == {"eval": first_eval, "evalsha": attempts - first_eval, "eval_ro": 0, "evalsha_ro": 0},
            "Wrong or extra script calls for fixture engine")
    require(int(stats["evicted_keys"]) == int(before_stats["evicted_keys"]) == 0,
            "Quota eviction occurred")
    samples = [n for report in reports for n in report["samples_ns"]]
    elapsed = [r["elapsed_ns"] / 1e9 for r in reports]
    reached_cap = sum(r["attempts"] == max_attempts for r in reports)
    result = {
        "requested_seconds_per_worker": args.seconds, "actual_worker_elapsed_s": elapsed,
        "workers_reaching_attempt_cap": reached_cap, "all_workers_completed_duration": min(elapsed) >= args.seconds,
        "wall_s": round(wall, 6), "attempts": attempts, "admitted": accepted, "denied": attempts - accepted,
        "acceptance_fraction": accepted / attempts, "requests_per_wall_s": round(attempts / wall, 3),
        "latency": {**latency(samples), "sample_count": len(samples), "sample_every": sample_every},
        "script_commands": command_delta, "evictions": 0,
        "datastore_cpu_s": cpu_delta,
        "worker_process_cpu_s": {"user": children_after.ru_utime - children_before.ru_utime,
                                  "sys": children_after.ru_stime - children_before.ru_stime},
        "worker_process_rss": rss,
        "datastore_key_count": redis.command("DBSIZE"),
        "datastore_memory_bytes": memory(redis),
    }
    return reports, offsets, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, help="absolute path to trusted Redis/Valkey executable")
    parser.add_argument("--binary", required=True, help="Blood benchmark probe executable or Node reference .cjs")
    parser.add_argument("--engine", choices=("blood", "node-reference"), default="blood")
    parser.add_argument("--identities", type=int, choices=(1, 100, 10_000, 100_000), required=True)
    parser.add_argument("--budgets", type=int, choices=(1, 4, 16), required=True)
    parser.add_argument("--workload", choices=("accepted", "denied", "mixed"), required=True)
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-attempts-per-worker", type=int, help="stop early rather than exceed this bound")
    parser.add_argument("--cold-trials", type=int, default=5)
    parser.add_argument("--require-all-identities", action="store_true",
                        help="fail unless workers actually touched every preseeded identity")
    parser.add_argument("--max-memory-mib", type=int, default=256, help="owned noeviction memory cap (MiB)")
    args = parser.parse_args()
    if args.engine == "node-reference" and (args.budgets != 1 or args.workload != "accepted"):
        parser.error("Node reference supports only the one-budget accepted workload")
    if platform.system() != "Linux":
        parser.error("fixture measurements require Linux /proc and resource accounting")
    if not (1 <= args.seconds <= 3600 and 1 <= args.workers <= 16 and 1 <= args.cold_trials <= 100
            and 32 <= args.max_memory_mib <= 1024):
        parser.error("bounds: seconds 1..3600, workers 1..16, cold trials 1..100, memory 32..1024 MiB")
    if args.max_attempts_per_worker is None:
        args.max_attempts_per_worker = math.ceil(args.seconds * 250_000 / args.workers)
    if not (1 <= args.max_attempts_per_worker and args.max_attempts_per_worker * args.workers < LIMIT):
        parser.error("total admitted attempt cap must stay below fixed quota limit after preseed")
    args.binary = str(Path(args.binary).resolve(strict=True))
    args.backend = str(Path(args.backend).resolve(strict=True))
    # Never attach to a provided endpoint. Start a disposable server, verify its
    # actual process_id before sending any mutation, and own its cleanup.
    with tempfile.TemporaryDirectory(prefix="blood-capacity-") as temp, closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        log_path = Path(temp) / "server.log"
        with log_path.open("wb") as log:
            server = subprocess.Popen(
                [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
                 "--port", str(port), "--save", "", "--appendonly", "no",
                 "--maxmemory-policy", "noeviction", "--maxmemory", str(args.max_memory_mib * 1024 * 1024),
                 "--dir", temp], stdout=log, stderr=log)
        try:
            for _ in range(100):
                require(server.poll() is None, f"Owned datastore exited: {log_path.read_text()[-2000:]}")
                try:
                    redis = LocalRedis(port)
                except OSError:
                    time.sleep(.05)
                    continue
                try:
                    server_info = redis.info("server")
                    require(server_info.get("process_id") == str(server.pid), "Unexpected server at reserved port")
                except BaseException:
                    redis.close()
                    raise
                break
            else:
                raise RuntimeError("Owned datastore readiness timed out")
            with closing(redis):
                url = f"redis://127.0.0.1:{port}/0"
                baseline_memory = memory(redis)
                cold = cold_trials(args, redis, url, server.pid)
                deadline = seed(args, redis)
                seeded_memory = memory(redis)
                reports, offsets, result = run_workers(args, redis, url, server.pid)
                verified, touched, charged = verify_counters(args, redis, reports, offsets, deadline)
                require(int(redis.info("stats")["evicted_keys"]) == 0, "Evicted quota keys during verification")
                print(json.dumps({
                    "schema": 1, "engine": args.engine, "environment": {"machine": platform.machine(), "kernel": platform.release(),
                        "logical_cpus": os.cpu_count(), "python": platform.python_version(),
                        "backend_version": server_info.get("valkey_version", server_info.get("redis_version")),
                        "probe_sha256": hashlib.sha256(Path(args.binary).read_bytes()).hexdigest(),
                        "node_version": (subprocess.check_output(["node", "--version"], text=True, timeout=5).strip()
                                         if args.engine == "node-reference" else None),
                        "reference_packages": ({"rate-limiter-flexible": "11.10.0", "ioredis": "6.2.0"}
                                               if args.engine == "node-reference" else None)},
                    "workload": args.workload, "identities": args.identities, "budgets": args.budgets,
                    "workers": args.workers, "max_attempts_per_worker": args.max_attempts_per_worker,
                    "max_memory_mib": args.max_memory_mib, "cold_fresh_key": cold,
                    "warm_existing_keys": result, "baseline_memory_bytes": baseline_memory,
                    "seeded_memory_bytes": seeded_memory, "verified_counters_and_expiry_deadlines": verified,
                    "identities_touched_by_workers": touched, "identities_with_admission": charged,
                }, sort_keys=True))
        finally:
            terminate(server)


def interrupted(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
