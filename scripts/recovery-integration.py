#!/usr/bin/env python3
"""Owned native-client restart, AOF rollback, read-only replica and timeout checks."""
import argparse
import os
from pathlib import Path
import runpy
import secrets
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time


FRAME = runpy.run_path(str(Path(__file__).with_name("response-loss.py")))["frame"]


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def reserve_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class OwnedDatastore:
    def __init__(self, args, path, port, password, primary=None):
        self.args, self.path, self.port, self.password = args, path, port, password
        self.primary = primary
        self.process = None
        self.env = {**os.environ, "REDISCLI_AUTH": password}

    def start(self):
        require(self.process is None, "Fixture process already started")
        self.path.mkdir(exist_ok=True)
        flags = ["--appendonly", "yes", "--appendfsync", "always", "--auto-aof-rewrite-percentage", "0"]
        if self.primary is not None:
            flags = ["--appendonly", "no", "--replicaof", "127.0.0.1", str(self.primary),
                     "--masterauth", self.password, "--replica-read-only", "yes"]
        self.process = subprocess.Popen(
            [self.args.backend, "--bind", "127.0.0.1", "--protected-mode", "yes",
             "--port", str(self.port), "--requirepass", self.password, "--save", "",
             "--dir", str(self.path), "--maxmemory-policy", "noeviction", *flags],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(150):
            try:
                self.owned()
                return
            except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                time.sleep(0.05)
        raise RuntimeError("Owned fixture failed to start")

    def cli(self, *command):
        return subprocess.check_output(
            [self.args.cli, "-h", "127.0.0.1", "-p", str(self.port), "--raw", *command],
            text=True, stderr=subprocess.DEVNULL, timeout=5, env=self.env).strip()

    def info(self, section):
        return dict(line.split(":", 1) for line in self.cli("INFO", section).splitlines()
                    if ":" in line and not line.startswith("#"))

    def owned(self):
        require(self.process is not None and self.process.poll() is None and
                self.info("server").get("process_id") == str(self.process.pid),
                "Owned fixture PID mismatch")

    def stop(self, crash=False):
        process = self.process
        if process is not None and process.poll() is None:
            if crash:
                process.kill()
            else:
                process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        self.process = None

    def url(self, hostname="127.0.0.1", read_ms=2000):
        return (f"redis://default:{self.password}@{hostname}:{self.port}/0?"
                f"connect_timeout_ms=1000&read_timeout_ms={read_ms}&write_timeout_ms=1000")

    def script_counts(self):
        raw = self.info("commandstats")
        out = {}
        for name in ("evalsha", "eval", "evalsha_ro", "eval_ro"):
            stats = dict(item.split("=", 1)
                         for item in raw.get(f"cmdstat_{name}", "calls=0").split(","))
            out[name] = int(stats["calls"]) + int(stats.get("rejected_calls", 0))
        return out


class ReplicationRelay(socketserver.ThreadingTCPServer):
    """Own only a loopback replication path; forward bytes or cut all streams."""
    # All active sockets are cut by isolate(); handlers have bounded connect,
    # select and I/O waits and are joined on context exit.
    daemon_threads = False

    def __init__(self, upstream_port):
        self.upstream_port = upstream_port
        self.isolated = threading.Event()
        self.lock = threading.Lock()
        self.sockets = set()

        class Stream(socketserver.BaseRequestHandler):
            def handle(handler):
                try:
                    if self.isolated.is_set():
                        return
                    with socket.create_connection(("127.0.0.1", self.upstream_port), timeout=2) as upstream:
                        caller = handler.request
                        caller.settimeout(2)
                        with self.lock:
                            if self.isolated.is_set():
                                return
                            self.sockets.update((caller, upstream))
                        try:
                            while not self.isolated.is_set():
                                ready, _, _ = select.select([caller, upstream], [], [], 0.05)
                                for source in ready:
                                    chunk = source.recv(65536)
                                    if not chunk:
                                        return
                                    target = upstream if source is caller else caller
                                    target.sendall(chunk)
                        finally:
                            with self.lock:
                                self.sockets.difference_update((caller, upstream))
                except OSError:
                    return

        super().__init__(("127.0.0.1", 0), Stream)

    def isolate(self):
        # Reject future reconnects first, then actively sever all current
        # replication streams. No firewall, root access or external endpoints.
        self.isolated.set()
        with self.lock:
            for sock in self.sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


def fixed_key(scope):
    return f"blood-rl:v1:{len(scope)}:{scope}:10:3600000:actor"


def dynamic_key(scope):
    return f"blood-rl:v4:fixed:{len(scope)}:{scope}:6:policy:actor"


def policy_key(scope):
    return f"blood-rl:v4:policy:{len(scope)}:{scope}:policy"


RATE_KEY = "blood-rl:v2:rate:8:recovery:1:3600000:10:actor"
SLIDING_KEY = "blood-rl:v3:sliding:8:recovery:10:3600000:actor"


def read_line(process, expected):
    # A partial stdout write must not hold the fixture open indefinitely.
    deadline = time.monotonic() + 20
    line = bytearray()
    while b"\n" not in line:
        remaining = deadline - time.monotonic()
        require(remaining > 0 and select.select([process.stdout], [], [], remaining)[0],
                f"Native client did not emit {expected}")
        chunk = os.read(process.stdout.fileno(), 256)
        require(bool(chunk) and len(line) + len(chunk) <= 256,
                f"Native client emitted invalid marker for {expected}")
        line.extend(chunk)
    require(line == expected.encode("ascii") + b"\n", f"Native client did not reach {expected}")


def gate(process):
    process.stdin.write("x")
    process.stdin.flush()


def native(args, url, mode, expected, pid, timeout=15):
    try:
        r = subprocess.run([args.binary, url, mode, str(pid)], text=True, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Native {mode} timed out") from None
    require(r.returncode == 0 and r.stdout.strip() == expected,
            f"Native {mode} failed (exit={r.returncode})")


def check_expiries(server, expected):
    for key, deadline in expected.items():
        require(int(server.cli("PEXPIRETIME", key)) == deadline,
                "Quota deadline changed rather than preserving the exact absolute expiry")
        ttl = int(server.cli("PTTL", key))
        if deadline == -1:
            require(ttl == -1, "Persistent dynamic policy acquired expiry")
        else:
            require(deadline > 0 and ttl > 0, "Live fixture counter expired unexpectedly")


def check_preserved(server, values, previous_expiries):
    for key, value in values.items():
        require(server.cli("GET", key) == value, "Restart/copy changed known quota bytes")
    check_expiries(server, previous_expiries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--cli", required=True)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blood-recovery-") as tmp:
        root = Path(tmp)
        password = secrets.token_hex(16)
        primary = OwnedDatastore(args, root / "primary", reserve_port(), password)
        replica = None
        process = None
        try:
            primary.start()
            # The native probe itself rejects the wrong supplied fixture PID
            # even when loopback authentication succeeds; no quota command.
            counts = primary.script_counts()
            try:
                wrong = subprocess.run([args.binary, primary.url(), "rollback", str(primary.process.pid + 1)],
                                       text=True, capture_output=True, timeout=5)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Wrong-PID guard probe timed out") from None
            require(wrong.returncode == 2 and primary.script_counts() == counts and primary.cli("DBSIZE") == "0",
                    "Native fixture ownership guard admitted wrong PID")
            before_keys = [fixed_key("recovery"), RATE_KEY, SLIDING_KEY,
                           policy_key("recovery"), dynamic_key("recovery")]
            process = subprocess.Popen([args.binary, primary.url(), "restart", str(primary.process.pid)], text=True,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
            read_line(process, "seeded")
            original_values = {key: primary.cli("GET", key) for key in before_keys}
            original_expiries = {key: int(primary.cli("PEXPIRETIME", key)) for key in before_keys}
            require(original_values[fixed_key("recovery")] == "3" and
                    original_values[dynamic_key("recovery")] == "3" and
                    original_values[policy_key("recovery")] == "2:8:3600000" and
                    original_expiries[policy_key("recovery")] == -1,
                    "Native seed did not persist expected fixed/dynamic state")
            rate_debt, rate_stamp = map(int, original_values[RATE_KEY].split(":"))
            slide_stamp, previous, current = map(int, original_values[SLIDING_KEY].split(":"))
            require(rate_debt == 7_200_000 and rate_stamp > 0 and slide_stamp > 0 and
                    previous + current == 2, "Native seed rate/sliding state mismatch")
            require(all(deadline > 0 for key, deadline in original_expiries.items()
                        if key != policy_key("recovery")), "Counter seed lacked an absolute expiry")
            check_expiries(primary, original_expiries)
            persistence = primary.info("persistence")
            require(persistence.get("aof_enabled") == "1" and persistence.get("aof_last_write_status") == "ok" and
                    int(persistence.get("aof_current_size", "0")) > 0 and
                    primary.cli("CONFIG", "GET", "appendfsync").splitlines() == ["appendfsync", "always"],
                    "AOF appendfsync always not active in fixture")
            require(int(primary.info("memory")["number_of_cached_scripts"]) >= 2, "Expected warm scripts")
            # Real local process death after acknowledged AOF writes, not a
            # simulated clock or fabricated old state. Store an authentic
            # stopped-process copy for the later rollback limitation scenario.
            primary.owned()
            previous_pid = primary.process.pid
            primary.stop(crash=True)
            snapshot = root / "snapshot"
            shutil.copytree(primary.path, snapshot)
            require(any(p.is_file() and p.stat().st_size > 0 for p in snapshot.rglob("*aof*")),
                    "Stopped fixture did not contain AOF data")
            primary.start()
            require(primary.process.pid != previous_pid, "Restart did not create a new process")
            check_preserved(primary, original_values, original_expiries)
            require(primary.info("memory")["number_of_cached_scripts"] == "0", "Restart did not clear script cache")
            counts = primary.script_counts()
            gate(process)
            read_line(process, "stale-unavailable")
            require(primary.script_counts() == counts, "Closed stale client reached the restarted server")
            check_preserved(primary, original_values, original_expiries)
            gate(process)
            read_line(process, "fresh-independent")
            require(process.wait(timeout=10) == 0, "Native restarted client failed")
            process = None
            after = primary.script_counts()
            require(after["evalsha"] - counts["evalsha"] == 6 and
                    after["eval"] - counts["eval"] == 2 and
                    after["evalsha_ro"] - counts["evalsha_ro"] == 2 and
                    after["eval_ro"] == counts["eval_ro"],
                    "Cold cache did not perform exactly the permitted per-script NOSCRIPT recovery")
            require(primary.cli("GET", fixed_key("recovery")) == "5" and
                    primary.cli("GET", dynamic_key("recovery")) == "4" and
                    primary.cli("GET", policy_key("recovery")) == "3:9:3600000" and
                    primary.cli("PTTL", policy_key("recovery")) == "-1",
                    "Fresh independent request reopened or reset existing quota")
            require(primary.cli("GET", RATE_KEY) == original_values[RATE_KEY] and
                    primary.cli("GET", SLIDING_KEY) == original_values[SLIDING_KEY],
                    "Fresh rate/sliding inspection mutated persisted bytes")
            check_expiries(primary, original_expiries)
            require(primary.cli("GET", fixed_key("late-only")) == "1" and
                    primary.cli("GET", dynamic_key("late-only")) == "1",
                    "Late data not committed before known rollback")
            print("AOF restart: v1–v4 bytes/TTL/revision retained; stale native object failed closed; fresh connection executed cold-cache recovery", flush=True)

            # Restore the older *actual* AOF copy only inside this disposable
            # fixture, proving rollback cannot be inferred from valid old bytes.
            primary.owned()
            primary.stop()
            shutil.rmtree(primary.path)
            shutil.copytree(snapshot, primary.path)
            primary.start()
            check_preserved(primary, original_values, original_expiries)
            require(primary.cli("EXISTS", fixed_key("late-only"), policy_key("late-only"),
                                dynamic_key("late-only")) == "0", "Old AOF copy did not omit post-backup keys")
            native(args, primary.url("localhost"), "rollback", "known-rollback-limits", primary.process.pid)
            require(primary.cli("GET", fixed_key("late-only")) == "2" and
                    primary.cli("EXISTS", policy_key("late-only"), dynamic_key("late-only")) == "0",
                    "Missing static quota or missing dynamic policy behaved unexpectedly")
            check_preserved(primary, original_values, original_expiries)
            late_key = fixed_key("late-only")
            late_expiry = {late_key: int(primary.cli("PEXPIRETIME", late_key))}
            require(late_expiry[late_key] > 0, "Fresh post-rollback counter lacks absolute expiry")
            check_expiries(primary, late_expiry)
            print("Known-old AOF restore: count/revision rollback undetectable; missing static budget restarted; missing dynamic policy failed closed", flush=True)

            # A real owned replica receives existing state over a simple
            # loopback TCP byte relay. Client connections go to nodes directly;
            # the relay controls only this test's replication traffic.
            primary.owned()
            with ReplicationRelay(primary.port) as replication:
                thread = threading.Thread(target=replication.serve_forever, daemon=True)
                thread.start()
                try:
                    replica = OwnedDatastore(args, root / "replica", reserve_port(), password,
                                             replication.server_address[1])
                    replica.start()
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline:
                        if replica.info("replication").get("master_link_status") == "up" and replica.cli("GET", fixed_key("late-only")) == "2":
                            break
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("Read-only replica did not receive fixture state")
                    check_expiries(replica, late_expiry)
                    before_primary = primary.script_counts()
                    before_replica = replica.script_counts()
                    native(args, replica.url(), "replica", "replica-write-unavailable", replica.process.pid)
                    after_replica = replica.script_counts()
                    require(primary.script_counts() == before_primary and
                            primary.cli("GET", fixed_key("late-only")) == "2" and
                            replica.cli("GET", fixed_key("late-only")) == "2" and
                            after_replica["evalsha"] - before_replica["evalsha"] == 1 and
                            0 <= after_replica["eval"] - before_replica["eval"] <= 1,
                            "Replica write routed/replayed or modified quota")
                    check_expiries(primary, late_expiry)
                    check_expiries(replica, late_expiry)
                    print("Read-only replica: ROLE rejected, native mutation Unavailable, no routing or quota write", flush=True)

                    # Disconnect the real replication stream and refuse
                    # reconnects. Verify both sides saw the isolation before
                    # committing a further debit on the old primary.
                    primary.owned()
                    replica.owned()
                    replication.isolate()
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        if (primary.info("replication").get("connected_slaves") == "0" and
                                replica.info("replication").get("master_link_status") == "down"):
                            break
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("Owned replication isolation was not observed")
                    native(args, primary.url(), "partition-old", "partition-old-committed", primary.process.pid)
                    require(primary.cli("GET", fixed_key("late-only")) == "5" and
                            replica.cli("GET", fixed_key("late-only")) == "2",
                            "Native old-primary debit was not isolated from the replica")
                    check_expiries(primary, late_expiry)
                    check_expiries(replica, late_expiry)

                    # Demonstration only: the isolated old primary stops.
                    # Manually promote the owned stale replica, then let the
                    # old primary return from its own AOF. This is not an
                    # automatic Sentinel promotion or a fencing mechanism.
                    primary.owned()
                    old_partition_pid = primary.process.pid
                    primary.stop(crash=True)
                    replica.owned()
                    require(replica.cli("REPLICAOF", "NO", "ONE") == "OK",
                            "Manual promotion of owned replica failed")
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        if replica.info("replication").get("role") == "master":
                            break
                        time.sleep(0.1)
                    else:
                        raise RuntimeError("Owned replica did not report promotion")
                    primary.start()
                    require(primary.process.pid != old_partition_pid and
                            primary.cli("GET", fixed_key("late-only")) == "5",
                            "Old primary did not return with its separately persisted debit")
                    # Two separately reconnected native clients observe ROLE
                    # master, but different quotas. No mutation on the promoted
                    # stale authority and no protected action is authorized.
                    native(args, primary.url("localhost"), "role-snapshot",
                           "role-master-remaining:5", primary.process.pid)
                    native(args, replica.url("localhost"), "role-snapshot",
                           "role-master-remaining:8", replica.process.pid)
                    require(primary.cli("GET", fixed_key("late-only")) == "5" and
                            replica.cli("GET", fixed_key("late-only")) == "2",
                            "Role-only observations mutated quota or stale state was hidden")
                    check_expiries(primary, late_expiry)
                    check_expiries(replica, late_expiry)
                    print("Controlled replication cut + manual promotion + old-primary restart: old primary count=5, promoted count=2; both native ROLE observations master; no fencing or admission on stale promoted node", flush=True)
                    replica.stop()
                finally:
                    replication.isolate()
                    replication.shutdown()
                    thread.join(timeout=5)
                    require(not thread.is_alive(), "Replication relay did not shut down")

            # Delay a *real* committed response, not a fake backend reply.
            # The native read timeout must close the client; its next attempt
            # on that same object cannot dispatch again.
            primary.owned()
            records = []
            dropped = threading.Event()
            client_done = threading.Event()
            lock = threading.Lock()
            bad = []
            committed_expiry = {}
            timeout_key = fixed_key("timeout")

            class Relay(socketserver.BaseRequestHandler):
                def handle(self):
                    try:
                        with socket.create_connection(("127.0.0.1", primary.port), timeout=3) as upstream:
                            self.request.settimeout(3)
                            with self.request.makefile("rb") as caller, upstream.makefile("rb") as backend:
                                while True:
                                    request, values = FRAME(caller)
                                    command = values[0].upper()
                                    with lock:
                                        records.append(command)
                                    upstream.sendall(request)
                                    reply, result = FRAME(backend)
                                    if command == b"EVALSHA" and not dropped.is_set():
                                        # Check the exact real combined-script reply and the
                                        # acknowledged persisted debit before withholding it.
                                        require(result == [b"1", b"0", b"1", b"8", b"3600000", b"0"],
                                                "Unexpected native admission result")
                                        require(primary.cli("GET", timeout_key) == "2",
                                                "Missing committed timeout debit")
                                        committed_expiry[timeout_key] = int(primary.cli("PEXPIRETIME", timeout_key))
                                        require(committed_expiry[timeout_key] > 0, "Committed timeout debit lacked expiry")
                                        check_expiries(primary, committed_expiry)
                                        dropped.set()
                                        # Keep the connection open until the actual native
                                        # caller returns by its own read deadline or watchdog.
                                        if not client_done.wait(timeout=10):
                                            raise RuntimeError("Client did not finish after withheld response")
                                        continue
                                    self.request.sendall(reply)
                    except (EOFError, OSError):
                        pass
                    except Exception as error:
                        with lock:
                            bad.append(type(error).__name__)

            class Proxy(socketserver.ThreadingTCPServer):
                # Context exit joins bounded handlers before checking requests.
                daemon_threads = False

            with Proxy(("127.0.0.1", 0), Relay) as proxy:
                thread = threading.Thread(target=proxy.serve_forever, daemon=True)
                thread.start()
                try:
                    proxy_port = proxy.server_address[1]
                    url = (f"redis://default:{password}@127.0.0.1:{proxy_port}/0?"
                           "connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000")
                    start = time.monotonic()
                    native(args, url, "timeout", "timeout-closed", primary.process.pid, timeout=8)
                    elapsed = time.monotonic() - start
                    require(0.20 <= elapsed <= 5, "Native read-timeout observation outside bounded fixture")
                finally:
                    client_done.set()
                    proxy.shutdown()
                    thread.join(timeout=5)
            require(dropped.is_set() and not bad and records.count(b"EVALSHA") == 1 and
                    records.count(b"EVAL") == 0 and primary.cli("GET", timeout_key) == "2",
                    f"Committed timed-out charge was lost or replayed: relay errors={bad}")
            check_expiries(primary, committed_expiry)
            native(args, primary.url("localhost"), "next", "fresh-after-timeout", primary.process.pid)
            require(primary.cli("GET", timeout_key) == "5", "Fresh independent request did not share prior quota")
            check_expiries(primary, committed_expiry)
            require(primary.info("stats")["evicted_keys"] == "0", "Fixture unexpectedly evicted state")
            print(f"Native actual-response read timeout at configured 250ms ({elapsed:.3f}s process wall); closed-client no replay, trusted localhost reconnect preserves charge", flush=True)
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if replica is not None:
                replica.stop()
            primary.stop()


def interrupted(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
