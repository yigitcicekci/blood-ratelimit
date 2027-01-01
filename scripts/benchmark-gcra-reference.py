#!/usr/bin/env python3
"""Matched single-budget accepted GCRA benchmark using the existing owned fixture."""
import argparse
import hashlib
import importlib.util
import json
import math
import platform
import signal
import socket
import subprocess
import tempfile
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

# Reuse the reviewed capacity fixture's RESP client, worker launcher,
# latency/CPU/RSS sampling and command-count assertions without modifying it.
spec = importlib.util.spec_from_file_location("capacity_fixture", Path(__file__).with_name("benchmark-capacity.py"))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

IDENTITIES = 100
RATE = 1
PERIOD_MS = 1000
BURST = 50_000
SEED_WEIGHT = 1000
REFERENCE_EPOCH_S = 1_483_228_800
RUST_REFERENCES = ("rust-library", "rust-persistent")


def redis_time_ms(redis):
    seconds, micros = redis.command("TIME")
    return Decimal(int(seconds) * 1000) + Decimal(int(micros)) / 1000


def key(reference, identity):
    if reference == "blood":
        return f"blood-rl:v2:rate:5:bench:{RATE}:{PERIOD_MS}:{BURST}:id-{identity}"
    return f"rate:bench:id-{identity}"


def states(redis, reference):
    keys = [key(reference, identity) for identity in range(IDENTITIES)]
    values = redis.batch([cmd for name in keys for cmd in (("GET", name), ("PEXPIRETIME", name))])
    result = []
    for i in range(IDENTITIES):
        body, expires = values[i * 2: i * 2 + 2]
        fixture.require(body is not None and type(expires) is int and expires > 0, "Missing GCRA state/expiry")
        if reference == "blood":
            debt, stamp = map(int, body.split(b":"))
            fixture.require(0 < debt <= BURST * PERIOD_MS and stamp > 0, "Invalid Blood virtual debt")
            tat = Decimal(stamp + debt)  # RATE=1, exact integer milliseconds
            fixture.require(abs(Decimal(expires) - tat) <= 2, "Blood virtual-debt expiry mismatch")
            result.append((tat, debt, stamp))
        else:
            tat = (Decimal(body.decode("ascii")) + REFERENCE_EPOCH_S) * 1000
            fixture.require(tat.is_finite() and tat > 0, "Invalid reference theoretical arrival time")
            # Go and Rust references use SET EX ceil(reset_after), so expiry
            # can be up to one second after virtual debt drains.
            fixture.require(-2 <= Decimal(expires) - tat <= 1002, "Reference theoretical-arrival expiry mismatch")
            result.append((tat, None, None))
    fixture.require(redis.command("DBSIZE") == IDENTITIES, "Unexpected GCRA key count")
    return result


def connections_and_loads(redis):
    info = redis.info("commandstats")
    script_loads = int(dict(part.split("=", 1) for part in
        info.get("cmdstat_script|load", "calls=0").split(","))["calls"])
    return {"connections": int(redis.info("stats")["total_connections_received"]),
            "script_loads": script_loads}


def seeded(args, redis, url, pid):
    before = fixture.scripts(redis)
    lifecycle_before = connections_and_loads(redis)
    t0 = redis_time_ms(redis)
    proc = subprocess.run(fixture.probe_command(args, url, "bench", "seed", IDENTITIES, 0, 30, IDENTITIES, 1, pid),
                          capture_output=True, text=True, timeout=60)
    fixture.require(proc.returncode == 0, f"GCRA seed worker failed: {proc.stderr[:500]}")
    report = fixture.parse_report(proc.stdout, IDENTITIES, 1, 30, "accepted")
    fixture.require(report["attempts"] == IDENTITIES, "Seed did not cover all identities")
    t1 = redis_time_ms(redis)
    delta = fixture.delta(before, fixture.scripts(redis))
    lifecycle = fixture.delta(lifecycle_before, connections_and_loads(redis))
    if args.reference in RUST_REFERENCES:
        # redis-rs Script first invokes EVALSHA, then SCRIPT LOAD on NOSCRIPT,
        # and repeats EVALSHA. The one cold miss is counted by commandstats.
        expected = {"eval": 0, "evalsha": IDENTITIES + 1, "eval_ro": 0, "evalsha_ro": 0}
        expected_loads = 1
    else:
        expected = {"eval": 1, "evalsha": IDENTITIES, "eval_ro": 0, "evalsha_ro": 0}
        expected_loads = 0
    fixture.require(delta == expected and lifecycle["script_loads"] == expected_loads,
                    "Seed did not warm exactly one script with expected calls")
    expected_connections = IDENTITIES + 1 if args.reference == "rust-library" else 1
    fixture.require(lifecycle["connections"] == expected_connections, "Unexpected seed connection lifecycle")
    initial = states(redis, args.reference)
    for tat, debt, stamp in initial:
        seeded_at = tat - SEED_WEIGHT * PERIOD_MS
        fixture.require(t0 - 2 <= seeded_at <= t1 + 2, "Initial GCRA debt disagrees with seed time bound")
        if args.reference == "blood":
            fixture.require(debt == SEED_WEIGHT * PERIOD_MS and stamp == seeded_at, "Blood seed debt mismatch")
    return initial, delta, lifecycle


def verify_final(args, redis, initial, reports, offsets):
    # The total accepted attempt cap ensures no identity can exceed BURST.
    # Prove the seeded debt never drained during the measured interval: the
    # latest observed Redis time is earlier than the earliest initial TAT.
    fixture.require(redis_time_ms(redis) < min(s[0] for s in initial),
                    "Seed debt may have drained; accepted-path linear oracle is invalid")
    counts = [0] * IDENTITIES
    for report, offset in zip(reports, offsets):
        fixture.require(report["allowed"] == report["attempts"], "Unexpected denied GCRA result")
        cycles, remainder = divmod(report["attempts"], IDENTITIES)
        for i in range(IDENTITIES):
            counts[i] += cycles
        for i in range(remainder):
            counts[(offset + i) % IDENTITIES] += 1
    fixture.require(all(counts) and sum(counts) == sum(r["allowed"] for r in reports),
                    "Workers did not actually cover every seeded identity")
    final = states(redis, args.reference)
    max_error_ms = Decimal(0)
    tolerance = Decimal(0 if args.reference == "blood" else 1)
    for previous, after, count in zip(initial, final, counts):
        expected_tat = previous[0] + count * PERIOD_MS
        error_ms = abs(after[0] - expected_tat)
        max_error_ms = max(max_error_ms, error_ms)
        fixture.require(error_ms <= tolerance, "Actual GCRA state differs from independent admission model")
        if args.reference == "blood":
            fixture.require(after[2] >= previous[2], "Blood persisted timestamp regressed")
            expected_debt = previous[1] + count * PERIOD_MS - (after[2] - previous[2])
            fixture.require(after[1] == expected_debt, "Actual Blood integer debt differs from model")
    fixture.require(redis_time_ms(redis) < min(s[0] for s in initial),
                    "Seed debt elapsed before verification completed")
    return {"verified_state_keys": IDENTITIES, "identities_with_admission": IDENTITIES,
            "min_admissions_per_identity": min(counts), "max_admissions_per_identity": max(counts),
            "max_tat_error_ms": str(max_error_ms), "tat_tolerance_ms": str(tolerance)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", choices=("blood", "go", *RUST_REFERENCES), required=True)
    parser.add_argument("--backend", required=True, help="trusted Redis or Valkey executable")
    parser.add_argument("--binary", required=True, help="compiled Blood/Go/Rust GCRA probe")
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if platform.system() != "Linux" or not (1 <= args.seconds <= 30 and 1 <= args.workers <= 16):
        parser.error("Linux fixture: seconds 1..30, workers 1..16")
    args.backend = str(Path(args.backend).resolve(strict=True))
    args.binary = str(Path(args.binary).resolve(strict=True))
    args.identities = IDENTITIES
    args.budgets = 1
    args.workload = "accepted"
    # All probes are direct executables. The shared fixture uses engine=blood
    # for direct executable invocation and all-EVALSHA globally warm scripts;
    # output identifies the actual comparator separately.
    args.engine = "blood"
    per_worker_identity_cap = (BURST - SEED_WEIGHT) // args.workers
    args.max_attempts_per_worker = min(per_worker_identity_cap * IDENTITIES,
                                       math.ceil(args.seconds * 250_000 / args.workers))
    fixture.require(args.workers * math.ceil(args.max_attempts_per_worker / IDENTITIES) + SEED_WEIGHT <= BURST,
                    "Attempt cap would risk admission denial")
    with tempfile.TemporaryDirectory(prefix="blood-gcra-reference-") as temp, closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        log_path = Path(temp) / "server.log"
        with log_path.open("wb") as log:
            server = subprocess.Popen([args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
                                       "--port", str(port), "--save", "", "--appendonly", "no",
                                       "--maxmemory-policy", "noeviction", "--maxmemory", str(64 * 1024 * 1024),
                                       "--dir", temp], stdout=log, stderr=log)
        try:
            for _ in range(100):
                fixture.require(server.poll() is None, "Owned GCRA datastore exited")
                try:
                    redis = fixture.LocalRedis(port)
                except OSError:
                    time.sleep(.05)
                    continue
                try:
                    info = redis.info("server")
                    fixture.require(info.get("process_id") == str(server.pid), "Unexpected owned fixture PID")
                except BaseException:
                    redis.close()
                    raise
                break
            else:
                raise RuntimeError("Owned GCRA datastore readiness timed out")
            with closing(redis):
                url = f"redis://127.0.0.1:{port}/0"
                baseline = fixture.memory(redis)
                initial, seed_commands, seed_lifecycle = seeded(args, redis, url, server.pid)
                seeded_memory = fixture.memory(redis)
                lifecycle_before = connections_and_loads(redis)
                reports, offsets, warm = fixture.run_workers(args, redis, url, server.pid)
                lifecycle = fixture.delta(lifecycle_before, connections_and_loads(redis))
                expected_connections = args.workers + warm["attempts"] if args.reference == "rust-library" else args.workers
                fixture.require(lifecycle == {"connections": expected_connections, "script_loads": 0},
                                "Unexpected measured connection or script-load lifecycle")
                warm["connection_and_script_load_counts"] = lifecycle
                fixture.require(warm["all_workers_completed_duration"] and warm["workers_reaching_attempt_cap"] == 0,
                                "GCRA comparison did not complete requested duration without cap")
                audit = verify_final(args, redis, initial, reports, offsets)
                fixture.require(int(redis.info("stats")["evicted_keys"]) == 0, "Fixture quota eviction")
                print(json.dumps({
                    "reference": args.reference, "policy": {"tokens": RATE, "period_ms": PERIOD_MS,
                    "burst": BURST, "seed_weight": SEED_WEIGHT, "request_weight": 1}, "identities": IDENTITIES,
                    "budgets": 1, "workload": "accepted", "workers": args.workers,
                    "max_attempts_per_worker": args.max_attempts_per_worker,
                    "environment": {"backend_version": info.get("valkey_version", info.get("redis_version")),
                                    "machine": platform.machine(), "kernel": platform.release(),
                                    "probe_sha256": hashlib.sha256(Path(args.binary).read_bytes()).hexdigest()},
                    "seed_script_commands": seed_commands, "seed_connection_and_script_load_counts": seed_lifecycle,
                    "baseline_memory_bytes": baseline,
                    "seeded_memory_bytes": seeded_memory, "warm_existing_keys": warm, "state_audit": audit,
                }, sort_keys=True))
        finally:
            fixture.terminate(server)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, fixture.interrupted)
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
