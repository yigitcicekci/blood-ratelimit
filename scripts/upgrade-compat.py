"""Verify v0.7 client -> candidate -> v0.7 rollback against owned, real state.

Use two *independently built* load probes. The old probe must come from the
pinned, reviewed v0.7 revision (the CI job verifies its source SHA).
"""
import argparse
import concurrent.futures
import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--old-binary", required=True)
    parser.add_argument("--candidate-binary", required=True)
    args = parser.parse_args()
    old = Path(args.old_binary).resolve(strict=True)
    candidate = Path(args.candidate_binary).resolve(strict=True)
    if old.samefile(candidate):
        parser.error("Provide separate old and candidate probe builds")

    with tempfile.TemporaryDirectory(prefix="blood-upgrade-") as tmp, closing(socket.socket()) as port_reservation:
        port_reservation.bind(("127.0.0.1", 0))
        port = port_reservation.getsockname()[1]
        port_reservation.close()
        # Fresh fixture-only credential prevents accidental use of an unrelated
        # loopback server on a reused port. Never log the URL/password.
        password = secrets.token_hex(16)
        server = subprocess.Popen(
            [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
             "--port", str(port), "--save", "", "--appendonly", "no", "--dir", tmp,
             "--maxmemory-policy", "noeviction", "--requirepass", password],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cli = [args.cli, "-h", "127.0.0.1", "-p", str(port), "--raw"]
        url = f"redis://default:{password}@127.0.0.1:{port}/0"
        cli_env = {**os.environ, "REDISCLI_AUTH": password}

        def redis(*command):
            return subprocess.check_output(cli + list(command), text=True, timeout=5,
                                           env=cli_env).strip()

        def info(section):
            return dict(line.split(":", 1) for line in redis("INFO", section).splitlines()
                        if ":" in line and not line.startswith("#"))

        def require_owned():
            require(server.poll() is None and
                    info("server").get("process_id") == str(server.pid),
                    "Refusing fixture-wide mutation: owned datastore PID mismatch")

        def oom_count():
            raw = info("errorstats").get("errorstat_OOM", "count=0")
            return int(dict(field.split("=", 1) for field in raw.split(","))["count"])

        def script_attempts():
            stats = info("commandstats")
            count = {}
            for command in ("evalsha", "eval", "evalsha_ro", "eval_ro"):
                values = dict(field.split("=", 1)
                              for field in stats.get(f"cmdstat_{command}", "calls=0").split(","))
                count[command] = int(values["calls"]) + int(values.get("rejected_calls", 0))
            return count

        def probe(binary, scope, mode):
            # Do not surface the fixture credential in CalledProcessError or
            # TimeoutExpired's argv if a native probe fails.
            try:
                result = subprocess.run([str(binary), url, scope, mode], text=True,
                                        capture_output=True, timeout=15)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Native probe timed out: {mode}") from None
            require(result.returncode == 0, f"Native probe failed: {mode}, exit={result.returncode}")
            report = json.loads(result.stdout)
            count = report["allowed"]
            require(type(count) is int and 0 <= count <= 5, f"Invalid probe result: {mode}")
            return count

        def key_fixed(scope):
            return f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"

        def key_rate(scope, burst=10):
            return f"blood-rl:v2:rate:{len(scope)}:{scope}:1:60000:{burst}:same"

        def key_sliding(scope):
            return f"blood-rl:v3:sliding:{len(scope)}:{scope}:10:3600000:same"

        def key_policy(scope):
            return f"blood-rl:v4:policy:{len(scope)}:{scope}:same"

        def key_counter(scope):
            return f"blood-rl:v4:fixed:{len(scope)}:{scope}:4:same:same"

        def expect_ttl(key, ceiling):
            ttl = int(redis("PTTL", key))
            require(0 < ttl <= ceiling, f"Unexpected TTL for fixture key {key}")
            return ttl

        def fixed_state(scope, count, ceiling=60000):
            key = key_fixed(scope)
            require(redis("GET", key) == str(count), "Wrong fixed-window persisted count")
            return expect_ttl(key, ceiling)

        def rate_state(scope, count, started, burst=10):
            key = key_rate(scope, burst)
            debt, stamp = map(int, redis("GET", key).split(":"))
            elapsed_ms = int((time.monotonic() - started) * 1000)
            require(elapsed_ms < 60_000, "Rate scenario exceeded one full-token refill interval")
            require(count * 60_000 - elapsed_ms - 10 <= debt <= count * 60_000 and stamp > 0,
                    "Wrong persisted rate debt or timestamp")
            expect_ttl(key, burst * 60_000)
            return redis("GET", key)

        def sliding_state(scope, count):
            key = key_sliding(scope)
            stamp, previous, current = map(int, redis("GET", key).split(":"))
            require(stamp > 0 and previous >= 0 and current >= 0 and previous + current == count,
                    "Wrong persisted sliding-window buckets")
            expect_ttl(key, 7_200_000)
            return redis("GET", key)

        try:
            ready = False
            for _ in range(100):
                try:
                    if server.poll() is None and info("server").get("process_id") == str(server.pid):
                        ready = True
                        break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pass
                time.sleep(0.05)
            require(ready, "Owned fixture did not start")
            # Five old writes, five candidate writes, then the old binary again.
            # A fresh namespace on upgrade would allow the last five writes.
            scope = "fixed-upgrade"
            require(probe(old, scope, "fixed") == 5, "v0.7 fixed seed failed")
            ttl = fixed_state(scope, 5)
            require(probe(candidate, scope, "peek") == 5, "Candidate read-only fixed inspection failed")
            require(fixed_state(scope, 5, ttl) <= ttl, "Inspection changed fixed state")
            require(probe(candidate, scope, "fixed") == 5, "Candidate missed the old fixed key")
            ttl = fixed_state(scope, 10, ttl)
            require(probe(old, scope, "fixed") == 0, "Rollback opened a fresh fixed budget")
            fixed_state(scope, 10, ttl)

            # Prove the same contract for weighted fixed, continuous debt, sliding
            # buckets and both combined argument orders. No timestamps are mocked.
            scope = "weighted-upgrade"
            require(probe(old, scope, "weighted") == 3, "Old weighted seed failed")
            ttl = fixed_state(scope, 9)
            require(probe(candidate, scope, "fixed") == 1, "Candidate did not share legacy debit")
            ttl = fixed_state(scope, 10, ttl)
            require(probe(old, scope, "weighted") == 0, "Rollback ignored candidate fixed debit")
            fixed_state(scope, 10, ttl)

            scope = "rate-upgrade"
            started = time.monotonic()
            require(probe(old, scope, "rate") == 5, "Old continuous seed failed")
            rate_state(scope, 5, started)
            require(probe(candidate, scope, "rate") == 5, "Candidate continuous continuation failed")
            state = rate_state(scope, 10, started)
            require(probe(old, scope, "rate") == 0, "Rollback reopened continuous quota")
            require(redis("GET", key_rate(scope)) == state, "Denied rollback modified rate debt")
            expect_ttl(key_rate(scope), 600_000)

            scope = "sliding-upgrade"
            started = time.monotonic()
            require(probe(old, scope, "sliding") == 5, "Old sliding seed failed")
            sliding_state(scope, 5)
            require(probe(candidate, scope, "sliding") == 5, "Candidate sliding continuation failed")
            state = sliding_state(scope, 10)
            # Even crossing a bucket boundary, one hour / ten tokens gives
            # six minutes before an additional token becomes available.
            require(time.monotonic() - started < 60, "Sliding test took too long")
            require(probe(old, scope, "sliding") == 0, "Rollback reopened sliding quota")
            require(redis("GET", key_sliding(scope)) == state, "Denied rollback changed buckets")
            expect_ttl(key_sliding(scope), 7_200_000)

            scope = "combined-upgrade"
            started = time.monotonic()
            require(probe(old, scope, "combined") == 2, "Old mixed seed failed")
            ttl = fixed_state(scope, 6)
            debt = rate_state(scope, 6, started, burst=7)
            require(probe(candidate, scope, "combined-reverse") == 0, "Candidate missed old mixed debit")
            require(probe(old, scope, "combined") == 0, "Rollback reopened mixed quota")
            fixed_state(scope, 6, ttl)
            require(redis("GET", key_rate(scope, 7)) == debt, "Combined denial changed another budget")
            expect_ttl(key_rate(scope, 7), 420_000)

            # First old clients persist a policy and five charges, the candidate
            # administrator CAS raises the limit, then both generations spend
            # against the same counter. Verify persistence and exact revision.
            scope = "dynamic-upgrade"
            policy, counter = key_policy(scope), key_counter(scope)
            require(probe(old, scope, "dynamic-config") == 1, "Old dynamic creation failed")
            require(probe(old, scope, "dynamic") == 5, "Old dynamic seed failed")
            require(redis("GET", policy) == "1:10:60000" and redis("PTTL", policy) == "-1",
                    "Old dynamic policy not durable")
            ttl = expect_ttl(counter, 60_000)
            require(probe(candidate, scope, "dynamic-update") == 1, "Candidate CAS failed")
            require(redis("GET", policy) == "2:11:60000" and redis("GET", counter) == "5",
                    "Candidate CAS reset old state")
            require(probe(old, scope, "dynamic-update") == 0, "Old revision unexpectedly succeeded")
            require(probe(candidate, scope, "dynamic-peek") == 5, "Candidate dynamic peek failed")
            require(redis("GET", counter) == "5", "Dynamic peek mutated old counter")
            expect_ttl(counter, ttl)
            require(probe(candidate, scope, "dynamic") == 5, "Candidate dynamic continuation failed")
            require(probe(old, scope, "dynamic") == 1, "Rollback did not honor updated revision")
            require(redis("GET", policy) == "2:11:60000" and redis("PTTL", policy) == "-1"
                    and redis("GET", counter) == "11", "Dynamic state incompatible after rollback")
            expect_ttl(counter, ttl)

            # Administrative resets intentionally remove exactly the selected
            # key, including state persisted by the other client version.
            scope = "reset-upgrade"
            require(probe(old, scope, "fixed") == 5, "Static reset seed failed")
            require(probe(candidate, scope, "reset") == 1 and redis("EXISTS", key_fixed(scope)) == "0",
                    "Candidate reset did not delete the exact old key")
            require(probe(old, scope, "fixed") == 5, "Rollback could not recreate explicitly reset budget")
            require(probe(old, scope, "reset") == 1 and redis("EXISTS", key_fixed(scope)) == "0",
                    "Old reset could not delete state")
            require(probe(candidate, scope, "fixed") == 5, "Candidate could not admit after old reset")
            fixed_state(scope, 5)

            scope = "dynamic-reset-upgrade"
            policy, counter = key_policy(scope), key_counter(scope)
            require(probe(old, scope, "dynamic-config") == 1 and probe(old, scope, "dynamic") == 5,
                    "Dynamic reset seed failed")
            require(probe(candidate, scope, "dynamic-reset") == 1 and redis("EXISTS", counter) == "0",
                    "Candidate dynamic reset did not delete old exact counter")
            require(probe(old, scope, "dynamic") == 5, "Rollback could not continue reset policy")
            require(probe(candidate, scope, "dynamic") == 5, "Candidate could not share rolled-back quota")
            require(probe(old, scope, "dynamic-reset") == 1 and redis("EXISTS", counter) == "0",
                    "Old dynamic reset missed candidate state")
            require(redis("GET", policy) == "1:10:60000" and redis("PTTL", policy) == "-1",
                    "Dynamic reset modified policy")
            require(probe(candidate, scope, "dynamic") == 5 and redis("GET", counter) == "5",
                    "Candidate did not continue old reset policy")
            expect_ttl(counter, 60_000)

            # Both binaries admit concurrently to the same already-charged budget.
            scope = "rolling-mixed"
            require(probe(old, scope, "fixed") == 5, "Rolling seed failed")
            ttl = fixed_state(scope, 5)
            workers = 8
            start_gate = threading.Barrier(workers)

            def rolling(index):
                start_gate.wait(timeout=10)
                return probe(old if index % 2 == 0 else candidate, scope, "fixed")

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                require(sum(pool.map(rolling, range(workers))) == 5, "Mixed generations exceeded quota")
            fixed_state(scope, 10, ttl)
            print("Upgrade/rollback: six quota modes, two exact reset modes and 40 contending old/new calls passed; persisted bytes and TTL checked")

            # Force actual noeviction OOM on the owned disposable server:
            # seed legitimate old state, warm candidate script, lower maxmemory
            # beneath currently used memory, then attempt one new admission.
            scope = "oom-preserved"
            require(probe(old, scope, "fixed") == 5, "OOM fixture old seed failed")
            ttl = fixed_state(scope, 5)
            require(probe(candidate, "oom-warm", "fixed") == 5, "OOM fixture candidate warmup failed")
            require_owned()
            require(redis("CONFIG", "SET", "maxmemory", "1") == "OK", "OOM configuration failed")
            try:
                before = script_attempts()
                oom_before = oom_count()
                try:
                    failed = subprocess.run([str(candidate), url, "oom-new", "fixed"],
                                            text=True, capture_output=True, timeout=15)
                except subprocess.TimeoutExpired:
                    raise RuntimeError("OOM probe timed out") from None
                after = script_attempts()
                require(failed.returncode > 0, "OOM returned a successful admission")
                require(oom_count() == oom_before + 1, "Native failure was not a real Redis OOM")
                require(after["evalsha"] - before["evalsha"] == 1 and
                        all(after[c] == before[c] for c in ("eval", "eval_ro", "evalsha_ro")),
                        "OOM did not attempt exactly one warmed script without replay")
                require(redis("EXISTS", key_fixed("oom-new")) == "0", "OOM created a quota key")
                fixed_state(scope, 5, ttl)
                require(info("stats")["evicted_keys"] == "0", "Noeviction fixture lost keys")
            finally:
                require_owned()
                require(redis("CONFIG", "SET", "maxmemory", "0") == "OK", "OOM recovery failed")
            require(probe(candidate, "oom-new", "fixed") == 5, "Fresh request failed after memory recovery")
            fixed_state("oom-new", 5)
            print("Noeviction OOM: one failed warmed script, no replay or eviction; next independent request succeeds")
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)


if __name__ == "__main__":
    main()
