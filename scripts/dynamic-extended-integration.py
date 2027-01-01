"""Real native v7 policy CAS/contended debit and ambiguous-response fixtures."""
import argparse
import concurrent.futures
import os
import runpy
import secrets
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

# Reuse the existing owned-fixture RESP frame parser, without executing its CLI.
frame = runpy.run_path(str(Path(__file__).with_name("response-loss.py")))["frame"]


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    binary = str(Path(args.binary).resolve(strict=True))

    with tempfile.TemporaryDirectory(prefix="blood-v7-") as tmp, closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        password = secrets.token_hex(16)
        server = subprocess.Popen(
            [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes", "--port", str(port),
             "--save", "", "--appendonly", "no", "--dir", tmp, "--requirepass", password],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cli = [args.cli, "-h", "127.0.0.1", "-p", str(port), "--raw"]
        cli_env = {**os.environ, "REDISCLI_AUTH": password}
        url = f"redis://default:{password}@127.0.0.1:{port}/0"

        def redis(*command):
            return subprocess.check_output(cli + list(command), env=cli_env, text=True,
                                           timeout=5, stderr=subprocess.DEVNULL).strip()

        def info(section):
            return dict(line.split(":", 1) for line in redis("INFO", section).splitlines()
                        if ":" in line and not line.startswith("#"))

        def require_owned():
            require(server.poll() is None and info("server").get("process_id") == str(server.pid),
                    "Refusing operation on an unverified fixture")

        def probe(target, scope, mode, *extra):
            try:
                return subprocess.run([binary, target, scope, mode, *map(str, extra)], capture_output=True,
                                      text=True, timeout=10)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Native dynamic probe timed out: {mode}") from None

        def native(scope, mode, *extra):
            outcome = probe(url, scope, mode, *extra)
            require(outcome.returncode == 0, f"Native dynamic probe failed: {mode}")
            count = int(outcome.stdout)
            require(0 <= count <= 5, "Invalid native report")
            return count

        def policy_key(scope):
            return f"blood-rl:v7:policy:{len(scope)}:{scope}:same"

        def counter_key(scope):
            return f"blood-rl:v7:quota:{len(scope)}:{scope}:4:same:same"

        def policy_value(algorithm, revision, limit):
            suffix = f"1:{limit}:60000:1" if algorithm == "rate" else f"2:{limit}:3600000:0"
            return f"{revision}:{suffix}"

        def expect_policy(algorithm, scope, revision, limit):
            key = policy_key(scope)
            require(redis("GET", key) == policy_value(algorithm, revision, limit)
                    and redis("PTTL", key) == "-1", "Unexpected persistent policy revision")

        def expect_counter(algorithm, scope, count, writer, started):
            key = counter_key(scope)
            values = list(map(int, redis("GET", key).split(":")))
            elapsed_ms = int((time.monotonic() - started) * 1000)
            require(elapsed_ms < 60_000, "Fixture exceeded rate refill guard")
            if algorithm == "rate":
                debt, stamp, cap = values
                require(count * 60_000 - elapsed_ms - 10 <= debt <= count * 60_000
                        and stamp > 0 and cap == writer, "Unexpected rate debt or historical burst")
                ceiling = debt
            else:
                stamp, previous, current, cap = values
                require(stamp > 0 and previous >= 0 and current >= 0 and
                        previous + current == count and cap == writer,
                        "Unexpected sliding buckets or historical capacity")
                ceiling = 7_200_000
            ttl = int(redis("PTTL", key))
            require(0 < ttl <= ceiling, "Unexpected actor retention")
            return redis("GET", key), ttl

        def script_calls():
            stats = info("commandstats")
            return {command: int(dict(field.split("=", 1)
                         for field in stats.get(f"cmdstat_{command}", "calls=0").split(","))["calls"])
                    for command in ("evalsha", "eval", "evalsha_ro", "eval_ro")}

        def contend(scope, mode, workers):
            barrier = threading.Barrier(workers)

            def run(_):
                barrier.wait(timeout=10)
                return native(scope, mode)

            before = script_calls()
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                applied = sum(pool.map(run, range(workers)))
            after = script_calls()
            calls = {cmd: after[cmd] - before[cmd] for cmd in before}
            expected = workers * (5 if mode.endswith("-consume") else 1)
            require(calls["evalsha"] == expected and sum(calls.values()) == expected,
                    "Expected one warmed script per request")
            return applied

        try:
            for _ in range(100):
                try:
                    require_owned()
                    break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError):
                    time.sleep(0.05)
            else:
                raise RuntimeError("Owned fixture failed startup")

            for algorithm in ("rate", "sliding"):
                scope = f"extended-cas-{algorithm}"
                started = time.monotonic()
                require(native(scope, f"{algorithm}-config") == 1, "CAS fixture configure failed")
                require(native(scope, f"{algorithm}-consume") == 5, "CAS fixture seed failed")
                saved, ttl = expect_counter(algorithm, scope, 5, 10, started)
                require(contend(scope, f"{algorithm}-update", 20) == 1,
                        "Concurrent policy updates did not apply exactly once")
                expect_policy(algorithm, scope, 2, 11)
                require(redis("GET", counter_key(scope)) == saved
                        and 0 < int(redis("PTTL", counter_key(scope))) <= ttl,
                        "CAS altered existing debt or TTL")
                require(contend(scope, f"{algorithm}-consume", 20) == 6,
                        "Concurrent admission exceeded updated capacity")
                expect_counter(algorithm, scope, 11, 11, started)
                expect_policy(algorithm, scope, 2, 11)
                print(f"{algorithm}: 20 CAS clients, 1 applied/19 conflicts, 100 contending admissions, 6 accepted against 5 previous charges", flush=True)

                # Real mixed control/data-plane contention: increase capacity
                # while separate native processes admit. All revisions share
                # one actor key; refill cannot supply another whole token
                # during the bounded fixture.
                scope = f"extended-live-{algorithm}"
                started = time.monotonic()
                require(native(scope, f"{algorithm}-config") == 1, "Live CAS creation failed")
                gate = threading.Barrier(13)

                def admit(_):
                    gate.wait(timeout=10)
                    return native(scope, f"{algorithm}-consume")

                def revisions():
                    gate.wait(timeout=10)
                    for revision in range(1, 5):
                        require(native(scope, f"{algorithm}-step", revision, 10 + revision) == 1,
                                "Monotonic live revision update failed")

                with concurrent.futures.ThreadPoolExecutor(max_workers=13) as pool:
                    updater = pool.submit(revisions)
                    admissions = [pool.submit(admit, n) for n in range(12)]
                    applied = sum(future.result() for future in admissions)
                    updater.result()
                # Some admissions may precede the final raise. Fill any
                # remaining capacity independently, without changing the key.
                for _ in range(3):
                    applied += native(scope, f"{algorithm}-consume")
                require(applied == 14, "Live revisions reset debt or lost headroom")
                expect_policy(algorithm, scope, 5, 14)
                expect_counter(algorithm, scope, 14, 14, started)
                print(f"{algorithm}: 4 live CAS revisions + 60 contending and 15 final admissions; total exact 14", flush=True)

            # Drop committed replies from update, debit and reset for both
            # algorithms, on warm/cold script cache and disconnect/timeout.
            # Each case has its own policy and actor; only this fixture is flushed.
            for algorithm in ("rate", "sliding"):
                for operation in ("update", "consume", "reset"):
                    for cold in (False, True):
                        for failure in ("disconnect", "timeout"):
                            cache = "cold" if cold else "warm"
                            scope = f"v7-{algorithm}-{operation}-{cache}-{failure}"
                            key = counter_key(scope)
                            mode = f"{algorithm}-{operation}"
                            require(native(scope, f"{algorithm}-config") == 1, "Fault fixture configure failed")
                            seeded = time.monotonic()
                            if operation != "consume":
                                require(native(scope, f"{algorithm}-consume") == 5, "Fault fixture seed failed")
                                saved, ttl = expect_counter(algorithm, scope, 5, 10, seeded)
                            if cold:
                                require_owned()
                                require(redis("SCRIPT", "FLUSH", "SYNC") == "OK", "Owned cache flush failed")
                            records = []
                            errors = []
                            lock = threading.Lock()
                            dropped = threading.Event()
                            client_done = threading.Event()
                            committed_at = [0.0]
                            target_command = b"EVAL" if cold else b"EVALSHA"

                            class Relay(socketserver.BaseRequestHandler):
                                def handle(self):
                                    try:
                                        with socket.create_connection(("127.0.0.1", port), timeout=2) as upstream:
                                            self.request.settimeout(3)
                                            with self.request.makefile("rb") as caller, upstream.makefile("rb") as backend:
                                                while True:
                                                    raw, request = frame(caller)
                                                    command = request[0].upper()
                                                    with lock:
                                                        records.append(command.decode())
                                                    upstream.sendall(raw)
                                                    reply, value = frame(backend)
                                                    if command == target_command and not dropped.is_set():
                                                        require(isinstance(value, list) and value[0] == b"1",
                                                                "Did not observe a committed success response")
                                                        committed_at[0] = time.monotonic()
                                                        if operation == "reset":
                                                            require(value == [b"1", b"1"], "Expected committed reset")
                                                            require(native(scope, f"{algorithm}-consume") == 5,
                                                                    "Could not admit fresh quota after reset")
                                                            expect_counter(algorithm, scope, 5, 10, committed_at[0])
                                                        elif operation == "consume":
                                                            require(len(value) == 10 and value[6] == b"1",
                                                                    "Expected committed admission")
                                                        else:
                                                            require(len(value) == 6 and value[1] == b"2",
                                                                    "Expected committed revision update")
                                                        dropped.set()
                                                        if failure == "timeout":
                                                            if not client_done.wait(timeout=12):
                                                                raise RuntimeError("Client did not finish after withheld response")
                                                            continue
                                                        return
                                                    self.request.sendall(reply)
                                    except (EOFError, OSError):
                                        pass
                                    except Exception as exc:
                                        with lock:
                                            errors.append(f"{type(exc).__name__}: {exc}")

                            class Proxy(socketserver.ThreadingTCPServer):
                                daemon_threads = False
                                allow_reuse_address = True

                            with Proxy(("127.0.0.1", 0), Relay) as proxy:
                                flow = threading.Thread(target=proxy.serve_forever, daemon=True)
                                flow.start()
                                pp = proxy.server_address[1]
                                read_timeout_ms = 250 if failure == "timeout" else 5000
                                target = (f"redis://default:{password}@127.0.0.1:{pp}/0"
                                          f"?connect_timeout_ms=1000&read_timeout_ms={read_timeout_ms}&write_timeout_ms=1000")
                                try:
                                    outcome = probe(target, scope, mode, "must-unavailable")
                                finally:
                                    client_done.set()
                                    proxy.shutdown()
                                    flow.join(timeout=5)
                            # Bounded non-daemon handlers have joined; count all
                            # attempts, including any delayed retry connections.
                            require(not errors and dropped.is_set() and outcome.returncode == 0
                                    and outcome.stdout.strip() == "Unavailable",
                                    f"Committed response-loss fixture failed: {algorithm} {operation} {cache} {failure}: "
                                    f"exit={outcome.returncode}, dropped={dropped.is_set()}, commands={records}, errors={errors}")
                            require(records.count("EVALSHA") == 1 and records.count("EVAL") == (1 if cold else 0),
                                    "Ambiguous dynamic mutation replayed")
                            if operation == "update":
                                expect_policy(algorithm, scope, 2, 11)
                                require(redis("GET", key) == saved and 0 < int(redis("PTTL", key)) <= ttl,
                                        "Update altered actor counter")
                            else:
                                expect_policy(algorithm, scope, 1, 10)
                                # For the dropped admission, first script charged once;
                                # rate timestamp precedes observed response by a few ms.
                                expect_counter(algorithm, scope, 1 if operation == "consume" else 5,
                                               10, committed_at[0] - 0.01)
                            print(f"{algorithm}/{operation}/{cache}/{failure}: committed mutation, typed Unavailable, no replay and exact final state", flush=True)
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
