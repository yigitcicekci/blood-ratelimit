"""Real partial grants, previous-version compatibility and no ambiguous replay."""
import argparse
import concurrent.futures
import json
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

frame = runpy.run_path(str(Path(__file__).with_name("response-loss.py")))["frame"]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True, help="candidate partial probe")
    parser.add_argument("--old-binary", required=True, help="independently built previous load probe")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blood-partial-") as tmp, closing(socket.socket()) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        reservation.close()
        password = secrets.token_hex(16)
        server = subprocess.Popen([args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
                                   "--port", str(port), "--save", "", "--appendonly", "no", "--dir", tmp,
                                   "--requirepass", password], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cli = [args.cli, "-h", "127.0.0.1", "-p", str(port), "--raw"]
        cli_env = {**os.environ, "REDISCLI_AUTH": password}
        url = f"redis://default:{password}@127.0.0.1:{port}/0"

        def cli_call(*command):
            return subprocess.check_output(cli + list(command), text=True, env=cli_env, timeout=5).strip()

        def owned():
            return server.poll() is None and f"process_id:{server.pid}" in cli_call("INFO", "server").splitlines()

        def key(scope):
            return f"blood-rl:v2:rate:{len(scope)}:{scope}:1:60000:10:same"

        def invoke(binary, address, scope, mode, timeout=10, *, expect_unavailable=False):
            command = [binary, address, scope, str(mode)]
            if expect_unavailable:
                command.append("must-unavailable")
            try:
                return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Native partial fixture probe timed out") from None

        def report(binary, scope, mode):
            proc = invoke(binary, url, scope, mode)
            require(proc.returncode == 0, f"Native fixture probe failed: exit {proc.returncode}")
            return json.loads(proc.stdout)

        def debt(scope, granted, started):
            charged, stamp = map(int, cli_call("GET", key(scope)).split(":"))
            elapsed = int((time.monotonic() - started) * 1000)
            require(elapsed < 60000 and granted * 60000 - elapsed - 10 <= charged <= granted * 60000 and stamp > 0,
                    "Stored debt is inconsistent with native grants")
            require(0 < int(cli_call("PTTL", key(scope))) <= 600000, "Invalid debt TTL")

        try:
            for _ in range(100):
                try:
                    if owned():
                        break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pass
                time.sleep(.05)
            else:
                raise RuntimeError("Owned partial datastore did not start")

            started = time.monotonic()
            require(report(args.old_binary, "old-new", "rate")["allowed"] == 5, "Old v2 debit failed")
            partial = report(args.binary, "old-new", 7)
            require(partial["granted"] == 5 and partial["remaining"] == 0, "Partial did not use old v2 quota")
            stored = cli_call("GET", key("old-new"))
            require(report(args.old_binary, "old-new", "rate")["allowed"] == 0 and cli_call("GET", key("old-new")) == stored,
                    "Old client ignored partial debit")
            debt("old-new", 10, started)

            # Concurrent independently connected probes requesting 3 each. The
            # final positive partial grant must be one token; denied calls cannot mutate.
            started = time.monotonic()
            workers = 12
            barrier = threading.Barrier(workers)

            def contender(_):
                barrier.wait(timeout=15)
                return report(args.binary, "concurrent", 3)["granted"]

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                grants = sorted(pool.map(contender, range(workers)))
            require(grants == [0] * 8 + [1, 3, 3, 3], f"Unexpected concurrent grants: {grants}")
            debt("concurrent", 10, started)
            print("Partial: old/new/old v2 state, 12 native contending clients, exact 10-token debit passed")

            # Forward actual requests to our owned backend; drop only a verified
            # positive grant response, after observing the persisted real debt.
            for cache in ("warm", "cold"):
                for failure in ("disconnect", "timeout"):
                    scope = f"loss-{cache}-{failure}"
                    if cache == "warm":
                        require(report(args.binary, f"warm-{failure}", 1)["granted"] == 1, "Warmup failed")
                    else:
                        require(owned() and cli_call("SCRIPT", "FLUSH", "SYNC") == "OK", "Owned cache flush failed")
                    drop_command = b"EVALSHA" if cache == "warm" else b"EVAL"
                    commands = []
                    errors = []
                    dropped = threading.Event()
                    client_done = threading.Event()
                    lock = threading.Lock()

                    class Relay(socketserver.BaseRequestHandler):
                        def handle(self):
                            try:
                                with socket.create_connection(("127.0.0.1", port), timeout=2) as upstream:
                                    self.request.settimeout(2)
                                    with self.request.makefile("rb") as caller, upstream.makefile("rb") as backend:
                                        while True:
                                            raw, values = frame(caller)
                                            command = values[0].upper()
                                            with lock:
                                                commands.append(command)
                                            upstream.sendall(raw)
                                            reply, fields = frame(backend)
                                            if command == drop_command and not dropped.is_set():
                                                if not isinstance(fields, list) or fields != [b"4", b"6", b"240000", b"0"]:
                                                    raise AssertionError("Unexpected real partial response")
                                                if not cli_call("GET", key(scope)).startswith("240000:"):
                                                    raise AssertionError("Missing committed partial debt")
                                                dropped.set()
                                                if failure == "timeout":
                                                    # Keep the socket open and withhold the committed
                                                    # reply until the native client finishes or its
                                                    # watchdog expires; no fixed timing sleep.
                                                    if not client_done.wait(timeout=12):
                                                        raise RuntimeError("Client did not finish after withheld reply")
                                                    continue
                                                return
                                            self.request.sendall(reply)
                            except (EOFError, OSError):
                                pass
                            except Exception as error:
                                with lock:
                                    errors.append(type(error).__name__)

                    class Proxy(socketserver.ThreadingTCPServer):
                        # Join all bounded relay handlers at context exit before
                        # examining observed commands (including any retries).
                        daemon_threads = False
                        allow_reuse_address = True

                    started = time.monotonic()
                    with Proxy(("127.0.0.1", 0), Relay) as proxy:
                        flow = threading.Thread(target=proxy.serve_forever, daemon=True)
                        flow.start()
                        proxy_url = (f"redis://default:{password}@127.0.0.1:{proxy.server_address[1]}/0"
                                     "?connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000")
                        try:
                            proc = invoke(args.binary, proxy_url, scope, 4, expect_unavailable=True)
                        finally:
                            client_done.set()
                            proxy.shutdown()
                            flow.join(timeout=5)
                    require(dropped.is_set() and not errors and proc.returncode == 0 and proc.stdout.strip() == "Unavailable",
                            f"Expected typed Unavailable after committed grant: {cache}/{failure}, relay_errors={errors}")
                    require(commands.count(b"EVALSHA") == 1 and commands.count(b"EVAL") == (1 if cache == "cold" else 0),
                            "Ambiguous grant replayed")
                    debt(scope, 4, started)
                    print(f"Partial {cache}/{failure}: real committed four-token grant, no replay")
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
