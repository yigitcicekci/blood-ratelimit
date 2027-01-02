#!/usr/bin/env python3
"""Owned loopback datastore; independently contend native guard operations."""
import argparse
import concurrent.futures
import json
import runpy
import os
import secrets
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


# Reuse the existing bounded RESP relay parser for this owned fixture only.
RESP_FRAME = runpy.run_path(str(Path(__file__).with_name("response-loss.py")))["frame"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blood-guarded-") as tmp, socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        password = secrets.token_hex(16)
        child = subprocess.Popen(
            [args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
             "--port", str(port), "--save", "", "--appendonly", "no", "--dir", tmp,
             "--maxmemory-policy", "noeviction", "--requirepass", password],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        url = f"redis://default:{password}@127.0.0.1:{port}/0"
        cli_env = {**os.environ, "REDISCLI_AUTH": password}

        def redis(*command):
            return subprocess.check_output(
                [args.cli, "-h", "127.0.0.1", "-p", str(port), "--raw", *command],
                env=cli_env, text=True, timeout=5).strip()

        def info(section):
            return dict(line.split(":", 1) for line in redis("INFO", section).splitlines()
                        if ":" in line and not line.startswith("#"))

        def owned():
            check(child.poll() is None and info("server").get("process_id") == str(child.pid),
                  "Owned loopback datastore PID mismatch")

        def probe(scope, op, value):
            try:
                result = subprocess.run([args.binary, url, scope, op, str(value)],
                                        capture_output=True, text=True, timeout=15)
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Native guarded {op} timed out") from None
            check(result.returncode == 0, f"Native guarded {op} failed, exit={result.returncode}")
            return json.loads(result.stdout)

        def redis_time():
            seconds, microseconds = map(int, redis("TIME").splitlines())
            return seconds * 1000 + microseconds // 1000

        def script_calls():
            stats = info("commandstats")
            out = {}
            for label in ("evalsha", "eval", "evalsha_ro", "eval_ro"):
                data = dict(x.split("=", 1) for x in stats.get(f"cmdstat_{label}", "calls=0").split(","))
                out[label] = int(data["calls"]) + int(data.get("rejected_calls", 0))
            return out

        try:
            ready = False
            for _ in range(100):
                try:
                    owned()
                    ready = True
                    break
                except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    time.sleep(0.05)
            check(ready, "Disposable fixture did not start")
            scope = "mixed-admin"
            key = f"blood-rl:v6:guarded:{len(scope)}:{scope}:1000:60000:same"
            check(probe(scope, "consume", 10)["remaining"] == 990, "Initial debit")
            last, count, original_window, block = map(int, redis("GET", key).split(":"))
            check(count == 10 and original_window == last + 60000 and block == 0, "Initial state")
            # 32 simultaneous clients: 16 penalties and 16 differing block lengths.
            # Leave enough quota unsaturated so lost penalty writes cannot hide.
            barrier = threading.Barrier(32)
            started = redis_time()

            def operation(index):
                barrier.wait(timeout=10)
                if index % 2 == 0:
                    return ("penalize", probe(scope, "penalize", 3))
                duration = 20_000 + index * 100
                return ("block", probe(scope, "block", duration))

            before = script_calls()
            with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
                reports = list(pool.map(operation, range(32)))
            after = script_calls()
            finish = redis_time()
            check(len(reports) == 32 and all(not report["allowed"] for _, report in reports), "Admin results")
            check(after["evalsha"] - before["evalsha"] == 32 and
                  all(after[c] == before[c] for c in ("eval", "eval_ro", "evalsha_ro")), "One warmed script per admin operation")
            last, count, window_end, block_end = map(int, redis("GET", key).split(":"))
            check(count == 58 and window_end == original_window, "Lost admin charge or extended original quota window")
            check(started + 23_100 <= block_end <= finish + 23_100, "Block was shortened or out of bounds")
            check(0 < int(redis("PTTL", key)) <= 60_000, "Bounded guard TTL")
            raw = redis("GET", key)
            # All requests remain blocked; none consumes or extends the key.
            for weight in (1, 1000):
                decision = probe(scope, "consume", weight)
                inspection = probe(scope, "peek", weight)
                check(not decision["allowed"] and not inspection["allowed"] and
                      decision["remaining"] == inspection["remaining"] == 942 and
                      decision["retry_ms"] >= decision["blocked_ms"] > 0 and
                      inspection["retry_ms"] >= inspection["blocked_ms"] > 0, "Blocked result")
            check(redis("GET", key) == raw, "Denied or inspected guard mutated bytes")
            # Real response loss after a committed penalty, on both warm and
            # cold script cache. The proxy only relays owned loopback traffic.
            for cold in (False, True):
                loss_scope = "guard-loss-cold" if cold else "guard-loss-warm"
                loss_key = f"blood-rl:v6:guarded:{len(loss_scope)}:{loss_scope}:1000:60000:same"
                owned()
                if cold:
                    check(redis("SCRIPT", "FLUSH", "SYNC") == "OK", "Owned fixture script flush")
                drop = b"EVAL" if cold else b"EVALSHA"
                dropped = threading.Event()
                records = []
                errors = []

                class Relay(socketserver.BaseRequestHandler):
                    def handle(self):
                        try:
                            with socket.create_connection(("127.0.0.1", port), timeout=2) as upstream:
                                self.request.settimeout(2)
                                with self.request.makefile("rb") as caller, upstream.makefile("rb") as backend:
                                    while True:
                                        request, values = RESP_FRAME(caller)
                                        command = values[0].upper()
                                        records.append(command)
                                        upstream.sendall(request)
                                        reply, result = RESP_FRAME(backend)
                                        if command == drop and not dropped.is_set():
                                            if result != [b"0", b"993", b"60000", b"0", b"0"]:
                                                errors.append("Unexpected actual penalty result")
                                                return
                                            dropped.set()
                                            return  # Drop the already committed successful mutation reply.
                                        self.request.sendall(reply)
                        except (EOFError, OSError):
                            pass

                class Proxy(socketserver.ThreadingTCPServer):
                    daemon_threads = True

                with Proxy(("127.0.0.1", 0), Relay) as proxy:
                    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
                    thread.start()
                    try:
                        pp = proxy.server_address[1]
                        proxy_url = (f"redis://default:{password}@127.0.0.1:{pp}/0?"
                                     "connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000")
                        try:
                            result = subprocess.run([args.binary, proxy_url, loss_scope, "must-unavailable", "7"],
                                                    capture_output=True, text=True, timeout=8)
                        except subprocess.TimeoutExpired:
                            raise RuntimeError("Ambiguous penalty probe timed out") from None
                        check(result.returncode == 0, "Lost penalty response was not Unavailable")
                    finally:
                        proxy.shutdown()
                        thread.join(timeout=5)
                check(dropped.is_set() and not errors, "Proxy did not drop a committed penalty")
                check(records.count(b"EVALSHA") == 1 and records.count(b"EVAL") == (1 if cold else 0),
                      "Ambiguous penalty was replayed")
                _, committed_count, _, _ = map(int, redis("GET", loss_key).split(":"))
                check(committed_count == 7, "Ambiguous penalty was not committed exactly once in fixture")
            # A real OOM is terminal and must not replay a guarded operator write.
            owned()
            check(redis("CONFIG", "SET", "maxmemory", "1") == "OK", "OOM fixture configuration")
            try:
                attempts = script_calls()
                errors = info("errorstats").get("errorstat_OOM", "count=0")
                oom_before = int(errors.split("=")[1])
                probe("new-oom", "must-unavailable", 2)
                attempts_after = script_calls()
                oom_after = int(info("errorstats")["errorstat_OOM"].split("=")[1])
                check(oom_after == oom_before + 1 and attempts_after["evalsha"] == attempts["evalsha"] + 1
                      and all(attempts_after[c] == attempts[c] for c in ("eval", "eval_ro", "evalsha_ro")),
                      "OOM was not terminal or was replayed")
                check(redis("EXISTS", "blood-rl:v6:guarded:7:new-oom:1000:60000:same") == "0"
                      and redis("GET", key) == raw, "OOM mutated quota")
            finally:
                owned()
                check(redis("CONFIG", "SET", "maxmemory", "0") == "OK", "OOM fixture recovery")
            check(probe("new-oom", "penalize", 2)["remaining"] == 998, "Independent post-OOM operation")
            check(info("stats")["evicted_keys"] == "0", "Fixture evicted quota state")
            print("Guarded: 32 concurrent native admin calls, preserved quota/window/block, nonmutating denials/peek, warm/cold response loss and typed no-replay OOM passed")
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    main()
