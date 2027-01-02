#!/usr/bin/env python3
"""Actual native caller-routed Cluster and Sentinel tests in owned fixtures."""
import argparse
import contextlib
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(argv, timeout=10):
    result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout)
    require(result.returncode == 0, f'command failed: {argv!r}: {result.stderr} {result.stdout}')
    return result.stdout.strip()


def ports(count):
    with contextlib.ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        return [sock.getsockname()[1] for sock in sockets]


def until(label, predicate, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if predicate():
                return
        except (RuntimeError, subprocess.TimeoutExpired, ValueError):
            pass
        time.sleep(0.15)
    raise RuntimeError(f'timed out waiting for {label}')


class Fixture:
    def __init__(self, args, root):
        self.args, self.root = args, root
        self.processes = []

    def cli(self, port, *args):
        return run([self.args.cli, '-h', '127.0.0.1', '-p', str(port), '--raw', *map(str, args)], 3)

    def info(self, port, section):
        return dict(line.split(':', 1) for line in self.cli(port, 'INFO', section).splitlines() if ':' in line and not line.startswith('#'))

    def probe(self, mode, port, scope='-', a='-', b='-'):
        value = json.loads(run([self.args.binary, mode, f'redis://127.0.0.1:{port}/0', scope, str(a), str(b)], 10))
        require(isinstance(value.get('ok'), bool), f'invalid probe report: {value!r}')
        return value

    def check(self, mode, port, scope='-', a='-', b='-', expected=True):
        value = self.probe(mode, port, scope, a, b)
        require(value['ok'] is expected, f'{mode}: expected {expected}, got {value}')
        return value

    def node(self, name, port, *flags, config=None):
        path = self.root / name
        path.mkdir()
        argv = [self.args.backend]
        if config is not None:
            conf = path / 'sentinel.conf'
            conf.write_text(config.replace('@DIR@', str(path)), encoding='utf-8')
            argv += [str(conf), '--sentinel']
        else:
            argv += ['--bind', '127.0.0.1', '--protected-mode', 'yes', '--port', str(port), '--save', '', '--appendonly', 'no', '--dir', str(path), *map(str, flags)]
        with (path / 'server.log').open('w') as log:
            p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        self.processes.append(p)

        def startup_log():
            # A fatal configuration error must not disappear in the readiness
            # retry loop. Include only a bounded tail of this owned node's log.
            with (path / 'server.log').open('rb') as log:
                log.seek(max(0, log.seek(0, 2) - 4096))
                return log.read(4096).decode('utf-8', errors='replace')

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if p.poll() is not None:
                raise RuntimeError(f'{name} exited during startup (code {p.returncode}): {startup_log()}')
            try:
                pid = self.info(port, 'server').get('process_id')
            except (RuntimeError, subprocess.TimeoutExpired, ValueError):
                time.sleep(0.15)
                continue
            if pid is not None:
                require(pid == str(p.pid), f'{name} port belongs to unexpected process {pid}')
                return p
            time.sleep(0.15)
        raise RuntimeError(f'timed out waiting for owned {name}: {startup_log()}')

    def stop(self, process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def close(self):
        for process in reversed(self.processes):
            self.stop(process)


def fixed_key(scope, limit=2):
    return f'blood-rl:v1:{len(scope)}:{scope}:{limit}:3600000:same'


def loopback_cluster_flags(f):
    # Discover the optional configuration on an owned standalone process, not
    # via version guessing or retrying a failed cluster startup. Redis 8.12+
    # protects its bus by default. Only this disposable loopback fixture waives
    # bus TLS authentication; never change production/client configuration.
    port, = ports(1)
    p = f.node('cluster-capability', port)
    try:
        result = f.cli(port, 'CONFIG', 'GET', 'cluster-bus-port-protected-mode').splitlines()
        if result == ['cluster-bus-port-protected-mode', 'yes']:
            print('Owned loopback Cluster fixture: explicitly waiving optional bus protection', flush=True)
            return ('--cluster-bus-port-protected-mode', 'no')
        require(result in ([], ['cluster-bus-port-protected-mode', 'no']), 'Unexpected cluster bus protection setting')
        return ()
    finally:
        f.stop(p)


def cluster(f):
    loopback_flags = loopback_cluster_flags(f)
    p = ports(6)
    nodes, buses = p[:3], p[3:]
    for i, (node, bus) in enumerate(zip(nodes, buses)):
        f.node(f'cluster-{i}', node, '--cluster-enabled', 'yes', '--cluster-port', bus, '--cluster-announce-ip', '127.0.0.1', '--cluster-announce-port', node, '--cluster-announce-bus-port', bus, '--cluster-config-file', 'nodes.conf', '--cluster-node-timeout', '2000', *loopback_flags)
    run([f.args.cli, '--cluster', 'create', *[f'127.0.0.1:{p}' for p in nodes], '--cluster-replicas', '0', '--cluster-yes'], 60)
    until('cluster state', lambda: all('cluster_state:ok' in f.cli(p, 'CLUSTER', 'INFO') for p in nodes))
    scope, other = '{tenant}:api', '{other}:api'
    slot = f.check('cluster-slot', nodes[0], scope)['slot']
    expected_slot = int(f.cli(nodes[0], 'CLUSTER', 'KEYSLOT', fixed_key(scope)))
    require(slot == expected_slot, f'cluster slot discrepancy {slot} != {expected_slot}')
    other_slot = int(f.cli(nodes[0], 'CLUSTER', 'KEYSLOT', fixed_key(other)))
    require(expected_slot != other_slot, 'cross-slot inputs collide')
    routes = json.loads(run([f.args.cli, '-h', '127.0.0.1', '-p', str(nodes[0]), '--json', 'CLUSTER', 'SLOTS']))
    def owner_for(n):
        return next(int(row[2][1]) for row in routes if row[0] <= n <= row[1])
    owner = owner_for(slot)
    other_owner = owner_for(other_slot)
    wrong = next(p for p in nodes if p != owner)
    keys = [fixed_key(scope), f'blood-rl:v2:rate:{len(scope)}:{scope}:1:3600000:3:same', f'blood-rl:v3:sliding:{len(scope)}:{scope}:3:3600000:same']
    def values():
        return [f.cli(owner, 'GET', k) for k in keys]
    require(values() == ['', '', ''], 'new cluster already contains fixture data')
    f.check('cluster-peek', owner, scope)
    require(values() == ['', '', ''], 'peek created data')
    f.check('cluster-cross', wrong, scope, other)
    require(values() == ['', '', ''] and f.cli(other_owner, 'EXISTS', fixed_key(other)) == '0', 'cross-slot preflight wrote data')
    f.check('cluster-wrong', wrong, scope)
    require(values() == ['', '', ''], 'wrong-node call wrote data')
    f.check('cluster-admit', owner, scope)
    first = values()
    require(first[0] == '1' and all(first), f'first admission incorrect {first!r}')
    f.check('cluster-admit', owner, scope)
    second = values()
    require(second[0] == '2' and all(second), f'second admission incorrect {second!r}')
    rate_debt, rate_stamp = map(int, second[1].split(':'))
    sliding_stamp, prev, current = map(int, second[2].split(':'))
    first_debt, first_stamp = map(int, first[1].split(':'))
    require(first_debt == 3_600_000 and rate_stamp >= first_stamp and rate_debt == max(0, first_debt - (rate_stamp-first_stamp)) + 3_600_000 and sliding_stamp > 0 and prev + current == 2,
            f'mixed counter state malformed {second!r}')
    f.check('cluster-peek', owner, scope, expected=False)
    f.check('cluster-admit', owner, scope, expected=False)
    require(values() == second, 'denied batch or peek mutated data')
    f.check('cluster-wrong', wrong, scope)
    require(values() == second, 'wrong-node call changed established data')
    f.check('cluster-dynamic', owner, scope)
    dynamic = f'blood-rl:v4:fixed:{len(scope)}:{scope}:6:policy:same'
    policy = f'blood-rl:v4:policy:{len(scope)}:{scope}:policy'
    require(f.cli(owner, 'GET', dynamic) == '1', 'dynamic count mismatch')
    require(f.cli(owner, 'GET', policy) == '1:2:3600000', 'dynamic policy mismatch')
    print('Cluster: native slots, same-slot admission/peek, cross-slot preflight, wrong-node no writes, dynamic admission passed')


def sentinel(f):
    primary, replica, sentinel_port = ports(3)
    old = f.node('primary', primary, '--repl-diskless-sync-delay', '0')
    f.node('replica', replica, '--replicaof', '127.0.0.1', primary)
    f.node('sentinel', sentinel_port, config=f'''port {sentinel_port}
bind 127.0.0.1
protected-mode yes
dir @DIR@
sentinel monitor fixture 127.0.0.1 {primary} 1
sentinel down-after-milliseconds fixture 500
sentinel failover-timeout fixture 3000
sentinel parallel-syncs fixture 1
''')
    until('replica linked', lambda: f.info(replica, 'replication').get('master_link_status') == 'up')
    until('Sentinel sees replica', lambda: str(replica) in f.cli(sentinel_port, 'SENTINEL', 'REPLICAS', 'fixture'))
    discovered = f.check('sentinel-discover', sentinel_port, 'fixture', primary, replica)
    require(discovered['port'] == primary, f'wrong original primary: {discovered}')
    f.check('sentinel-denied', sentinel_port, 'fixture', sentinel_port, replica)
    f.check('sentinel-denied', sentinel_port, 'missing', primary, replica)
    f.check('role', primary)
    f.check('role-denied', replica)
    f.check('role-denied', sentinel_port)
    scope = '{sentinel}:fixture'
    key = fixed_key(scope, 10)
    for _ in range(7):
        f.check('sentinel-admit', primary, scope)
    require(f.cli(primary, 'GET', key) == '7', 'old primary failed to hold seven debits')
    until('replica already observed seven debits before shutdown', lambda: f.cli(replica, 'GET', key) == '7')
    f.stop(old)
    until('Sentinel names promoted replica', lambda: f.cli(sentinel_port, 'SENTINEL', 'GET-MASTER-ADDR-BY-NAME', 'fixture').splitlines() == ['127.0.0.1', str(replica)], 30)
    until('promoted role', lambda: f.info(replica, 'replication').get('role') == 'master')
    discovered = f.check('sentinel-discover', sentinel_port, 'fixture', primary, replica)
    require(discovered['port'] == replica, f'wrong promoted primary: {discovered}')
    f.check('role', replica)
    require(f.cli(replica, 'GET', key) == '7', 'preobserved state not retained on fixture promotion')
    # Explicitly clear only the script cache on our newly promoted owned node;
    # the next independent request must use the existing safe NOSCRIPT path.
    require(f.cli(replica, 'SCRIPT', 'FLUSH', 'SYNC') == 'OK', 'owned cache flush failed')
    f.check('sentinel-admit', replica, scope)
    require(f.cli(replica, 'GET', key) == '8', 'promotion admission did not debit exactly once')
    print('Sentinel: native discovery, allowlist rejection, ROLE check, owned failover with preobserved state and cold-cache admission passed (not a durability guarantee)')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backend', required=True)
    parser.add_argument('--cli', required=True)
    parser.add_argument('--binary', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='blood-rl-topology-') as tmp:
        fixture = Fixture(args, Path(tmp))
        try:
            cluster(fixture)
            sentinel(fixture)
        finally:
            fixture.close()


if __name__ == '__main__':
    main()
