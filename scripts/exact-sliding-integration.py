"""Actual native exact-log decision model, concurrent callers, and reply loss."""
import argparse
import concurrent.futures
import json
import os
import random
import runpy
import secrets
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path

# Reuse the existing RESP fixture parser, not production code.
frame = runpy.run_path(str(Path(__file__).with_name("response-loss.py")))["frame"]


def check(condition, error):
    if not condition:
        raise RuntimeError(error)


def decode(raw):
    if raw == "":
        return []
    check(raw.endswith(";"), "Invalid stored log encoding")
    events = [tuple(map(int, row.split(":"))) for row in raw[:-1].split(";")]
    check(all(a[0] < b[0] for a, b in zip(events, events[1:])), "Timestamps not strictly increasing")
    check(all(weight > 0 for _, weight in events), "Nonpositive stored event")
    return events


def key(scope, limit, window):
    return f"blood-rl:v5:exact-sliding:{len(scope.encode())}:{scope}:{limit}:{window}:same"


def expected(events, now, limit, window, weight, commit):
    alive = [(stamp, units) for stamp, units in events if stamp > now - window]
    remaining = limit - sum(units for _, units in alive)
    reset = alive[-1][0] + window - now if alive else 0
    if weight > remaining:
        needed = weight - remaining
        for stamp, units in alive:
            needed -= units
            if needed <= 0:
                return (False, remaining, reset, stamp + window - now), alive
        raise RuntimeError("Independent model cannot locate retry")
    if commit:
        if alive and alive[-1][0] == now:
            alive[-1] = (now, alive[-1][1] + weight)
        else:
            alive.append((now, weight))
        remaining -= weight
        reset = window
    return (True, remaining, reset, 0), alive


class Fixture:
    def __init__(self, args, directory):
        self.args = args
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.port = reservation.getsockname()[1]
        self.password = secrets.token_hex(16)
        self.env = {**os.environ, "REDISCLI_AUTH": self.password}
        self.server = subprocess.Popen(
            [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
             "--port", str(self.port), "--save", "", "--appendonly", "no",
             "--dir", directory, "--maxmemory-policy", "noeviction", "--requirepass", self.password],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.cli = [args.cli, "-h", "127.0.0.1", "-p", str(self.port), "--raw"]
        self.url = f"redis://default:{self.password}@127.0.0.1:{self.port}/0"

    def redis(self, *args):
        return subprocess.check_output(self.cli + list(args), text=True, timeout=5,
                                       env=self.env, stderr=subprocess.DEVNULL).strip()

    def owned(self):
        check(self.server.poll() is None and
              f"process_id:{self.server.pid}" in self.redis("INFO", "server").splitlines(),
              "Refusing to test an unrelated datastore")

    def ready(self):
        for _ in range(100):
            try:
                self.owned()
                return
            except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                time.sleep(0.05)
        raise RuntimeError("Owned exact-log fixture failed to start")

    def close(self):
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)

    def native(self, scope, mode, weight, limit, window, url=None, status="ok"):
        try:
            result = subprocess.run([self.args.binary, url or self.url, scope, mode,
                                     str(weight), str(limit), str(window)],
                                    capture_output=True, text=True, timeout=12)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Native {mode} probe timed out") from None
        check(result.returncode == (0 if status == "ok" else 3),
              f"Native {mode} probe unexpectedly exited {result.returncode}")
        report = json.loads(result.stdout)
        check(report["status"] == status and type(report["allowed"]) is bool
              and all(type(report[field]) is int and report[field] >= 0
                      for field in ("remaining", "reset_ms", "retry_after_ms", "count")),
              f"Unexpected native {mode} result: {report}")
        return report

    def now(self):
        seconds, micros = map(int, self.redis("TIME").splitlines())
        return seconds * 1000 + micros // 1000

    def command_attempts(self, command):
        matching = next((line.split(":", 1)[1] for line in self.redis("INFO", "commandstats").splitlines()
                         if line.startswith(f"cmdstat_{command}:")), "calls=0")
        counts = dict(field.split("=", 1) for field in matching.split(","))
        return int(counts["calls"]) + int(counts.get("rejected_calls", 0))

    def flush_scripts(self):
        self.owned()
        check(self.redis("SCRIPT", "FLUSH", "SYNC") == "OK", "Fixture script cache flush failed")


def model(f):
    scope, limit, window = "native-model", 9, 5_000
    target = key(scope, limit, window)
    accepted = []
    rnd = random.Random(1207)
    operations = [("consume", 9), ("peek", 1), ("consume", 3)]
    operations += [(rnd.choice(["consume", "consume", "peek"]), rnd.randint(1, 9)) for _ in range(48)]
    grants, denials, peeks = 0, 0, 0
    for index, (mode, weight) in enumerate(operations):
        if index == 3 or index == 28:
            time.sleep((window + 50) / 1000)
        elif index % 7 == 0:
            time.sleep(0.075)
        before = f.redis("GET", target)
        ttl_before = int(f.redis("PTTL", target))
        start = f.now()
        row = f.native(scope, mode, weight, limit, window)
        end = f.now()
        observed = (row["allowed"], row["remaining"], row["reset_ms"], row["retry_after_ms"])
        after = f.redis("GET", target)
        if mode == "consume" and row["allowed"]:
            check(bool(after), "Admitted key unexpectedly missing")
            persisted = decode(after)
            now = persisted[-1][0]
            check(start <= now <= end, "Persisted timestamp outside actual call")
            result, state = expected(accepted, now, limit, window, weight, True)
            check(observed == result and persisted == state, "Weighted native admission diverged from exact model")
            accepted = state
            check(0 <= int(f.redis("PTTL", target)) <= window, "Invalid post-admission TTL")
            grants += 1
        else:
            # Redis TIME before/after bounds the actual millisecond sampled by
            # the script. No mocked clock or inferred wall-time success.
            check(0 <= end - start <= 12000, "Unexpected native call interval")
            check(any(expected(accepted, now, limit, window, weight, False)[0] == observed
                      for now in range(start, end + 1)), "Native inspection/denial differs from model")
            # Key may naturally expire while the external CLI observations run.
            check(after == before or after == "", "Nonmutating operation changed stored state")
            ttl_after = int(f.redis("PTTL", target))
            check(ttl_after == -2 or 0 <= ttl_after <= ttl_before, "Nonmutating operation extended expiry")
            denials += not row["allowed"]
            peeks += mode == "peek"
        check(len(after.encode()) <= limit * 22, "Stored log exceeded bound")
    check(grants > 1 and denials > 0 and peeks > 0, "Real model did not exercise both outcomes")
    print(f"Exact log: {len(operations)} real weighted native model calls; grants={grants} denials={denials} peeks={peeks}")


def groups_and_contention(f):
    scope, limit, window = "native-coalescing", 512, 60_000
    row = f.native(scope, "fill", 1, limit, window)
    events = decode(f.redis("GET", key(scope, limit, window)))
    check(row["count"] == 256 and sum(weight for _, weight in events) == 256,
          "Native coalescing total mismatch")
    check(len(events) < 256 and max(weight for _, weight in events) > 1,
          "Fixture did not observe real equal-ms admissions")
    print(f"Equal-ms coalescing: 256 independent native charges, {len(events)} strictly ordered timestamp entries")
    scope, limit, window, weight = "native-contention", 50, 60_000, 7
    gate = threading.Barrier(16)
    def request(_):
        gate.wait(timeout=10)
        return f.native(scope, "consume", weight, limit, window)["allowed"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        admitted = sum(pool.map(request, range(16)))
    events = decode(f.redis("GET", key(scope, limit, window)))
    check(admitted == 7 and sum(units for _, units in events) == 49,
          "Concurrent native weights exceeded exact quota")
    print("Exact log contention: 16 independent native processes, exactly 7 weight-7 admissions; stored total=49")


def cache(f):
    f.flush_scripts()
    before = {c: f.command_attempts(c) for c in ("evalsha", "eval", "evalsha_ro", "eval_ro")}
    check(f.native("cold-read", "peek", 1, 8, 60_000)["allowed"], "Cold exact peek failed")
    check(f.native("cold-read", "peek", 1, 8, 60_000)["allowed"], "Warm exact peek failed")
    after = {c: f.command_attempts(c) for c in before}
    check({c: after[c] - before[c] for c in before} ==
          {"evalsha": 0, "eval": 0, "evalsha_ro": 2, "eval_ro": 1},
          "Read-only cold/warm path was not EVALSHA_RO/NOSCRIPT/EVAL_RO")
    check(f.redis("EXISTS", key("cold-read", 8, 60_000)) == "0", "Cold exact peek wrote a key")
    print("Exact log cache: cold/warm native peek uses only Redis read-only script commands")


def response_loss(f):
    for path in ("warm", "cold", "reset"):
        for mode in ("disconnect", "timeout"):
            scope, limit, window = f"lost-{path}-{mode}", 10, 60_000
            target = key(scope, limit, window)
            drop = b"DEL" if path == "reset" else b"EVAL" if path == "cold" else b"EVALSHA"
            if path == "cold":
                f.flush_scripts()
            elif path == "reset":
                check(f.native(scope, "consume", 3, limit, window)["allowed"], "Reset seed failed")
            else:
                check(f.native("warm-" + mode, "consume", 1, limit, window)["allowed"], "Cache warmup failed")
            records = []
            errors = []
            dropped = threading.Event()
            lock = threading.Lock()

            class Relay(socketserver.BaseRequestHandler):
                def handle(self):
                    try:
                        with socket.create_connection(("127.0.0.1", f.port), timeout=2) as upstream:
                            self.request.settimeout(2)
                            with self.request.makefile("rb") as caller, upstream.makefile("rb") as backend:
                                while True:
                                    raw, argv = frame(caller)
                                    command = argv[0].upper()
                                    with lock:
                                        records.append(command)
                                    upstream.sendall(raw)
                                    reply, value = frame(backend)
                                    if command == drop and not dropped.is_set():
                                        if path == "reset":
                                            check(argv[1].decode() == target and reply == b":1\r\n",
                                                  "Unexpected exact reset reply")
                                            check(f.native(scope, "consume", 2, limit, window)["allowed"],
                                                  "Independent post-reset charge not committed")
                                        else:
                                            check(value == [b"1", b"7", b"60000", b"0"],
                                                  "Attempt did not commit the actual expected charge")
                                        dropped.set()
                                        if mode == "timeout":
                                            time.sleep(0.8)
                                            continue
                                        return
                                    self.request.sendall(reply)
                    except (EOFError, OSError):
                        return
                    except Exception as error:
                        errors.append(type(error).__name__)

            with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Relay) as proxy:
                proxy.daemon_threads = True
                thread = threading.Thread(target=proxy.serve_forever, daemon=True)
                thread.start()
                try:
                    port = proxy.server_address[1]
                    url = (f"redis://default:{f.password}@127.0.0.1:{port}/0"
                           "?connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000")
                    row = f.native(scope, "reset" if path == "reset" else "consume", 3,
                                   limit, window, url=url, status="unavailable")
                    time.sleep(0.9)
                    check(dropped.is_set() and not row["allowed"] and not errors,
                          f"Proxy failed to drop a real committed reply: {path}/{mode}")
                    expected_commands = [b"DEL"] if path == "reset" else (
                        [b"EVALSHA", b"EVAL"] if path == "cold" else [b"EVALSHA"])
                    actual_commands = [c for c in records if c in (b"EVALSHA", b"EVAL", b"DEL")]
                    check(actual_commands == expected_commands, f"Ambiguous operation replay: {path}/{mode}")
                    events = decode(f.redis("GET", target))
                    check(sum(units for _, units in events) == (2 if path == "reset" else 3),
                          "Ambiguous response changed persisted quota twice or removed new charge")
                    print(f"Exact log {path}/{mode}: typed Unavailable; committed operation observed once; no replay")
                finally:
                    proxy.shutdown()
                    thread.join(timeout=3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blood-exact-log-") as directory:
        fixture = Fixture(args, directory)
        try:
            fixture.ready()
            model(fixture)
            groups_and_contention(fixture)
            cache(fixture)
            response_loss(fixture)
        finally:
            fixture.close()


if __name__ == "__main__":
    main()
