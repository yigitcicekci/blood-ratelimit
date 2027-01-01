# Capacity workflow

The separate [native capacity verification workflow](../.github/workflows/benchmark.yml) and [one-hour endurance workflow](../.github/workflows/endurance.yml) are owned-loopback workload and resource tests, not part of every native PR job and not a production performance claim. It uses only standard Ubuntu 24.04 x86_64 GitHub-hosted runners, Blood 0.0.30, Clang 18 (generic native target), Redis 7.4.12 and Valkey 8.1.13; source archives and compiler are checked against pinned SHA-256. No paid larger runner, managed service, credential, or existing datastore is needed.

The short profile runs on benchmark-specific pull requests or by manual dispatch. The one-hour profile has a separate workflow: it triggers only on a pull request changing `docs/RELEASE.md` (to test the exact final release-contract candidate) or by manual dispatch. Adding its workflow file alone does not automatically schedule an hour-long run. The endurance workflow calls the same-commit benchmark workflow using GitHub's [reusable workflow mechanism](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows), ensuring setup and fixtures do not diverge. Each datastore/profile job has its own standard GitHub-hosted runner (not guaranteed dedicated physical hardware); scenarios run sequentially within the short job, never against each other's datastore. The checkout's precise PR head or manually dispatched SHA is verified before running.

## Short profile

All timed rows are 2 seconds per worker, four native workers, three cold-script trials, and a fresh bounded noeviction datastore per row:

| Resident logical identities | Budgets per identity | Workload | Redis/Valkey memory limit |
| --- | --- | --- | --- |
| 1 | 1 | accepted | 64 MiB |
| 100 | 4 | denied | 64 MiB |
| 10,000 | 16 | mixed | 256 MiB |
| 100,000 | 1 | mixed | 256 MiB |
| 100,000 | 16 | mixed | 512 MiB |

The final row creates 1.6 million real quota keys and verifies every counter and absolute expiry. The short large-cardinality rows are capacity and exact-state checks, not a claim that every resident identity received a timed request. Reports distinguish all resident identities from those actually touched/charged. The two small rows require every identity to have been visited. An unexpected OOM or eviction fails the job rather than silently reducing the population. The fixture's configured memory limit is a datastore limit, not a runner RSS/cgroup limit.

## Matched accepted-only reference smoke

Each short datastore job also runs one sequential matched pair on that same runner with freshly owned datastores: Blood and the pinned Node reference, 100 identities × 1 fixed-window budget, four workers, 3 seconds per worker, three cold-script trials and a 256 MiB datastore limit. Both must visit every identity, verify all 100 counters and absolute expiry deadlines, run the full requested duration, admit every measured request, and report zero evictions. The warm script counts are checked independently: Blood's warm path uses EVALSHA only; the reference sends one EVAL per worker connection, then EVALSHA. The installed runner Node version (>=20) and actual npm package tree are logged. `npm ci --ignore-scripts --no-audit --no-fund` uses only the separate checked-in reference lockfile, not a Blood dependency. This is a smoke verification of matching accepted-path semantics and the fixture, not a speed ranking or a matched fault/denial-policy comparison. The one-hour profile does **not** run Node.

## One-hour profile

Each datastore gets a separate job, with only one long workload on that runner: 10,000 identities × 16 budgets (160,000 real resident keys), mixed accepted/denied traffic, 4 native workers, 3 cold-script trials and a full 3,600 seconds per worker. The verifier additionally requires that **all workers actually completed at least 3,600 seconds**, not merely requested the duration or hit a maximum-attempt cap, with zero workers reaching the explicit 50-million-attempt cap per worker (a sampling bound, not evidence of throughput), both accepted and denied outcomes, exact counter/expiry verification across every resident budget, and all 10,000 identities touched. CI timeout is 90 minutes including native setup/build, timed workload and oracle checks. A cancelled, early-stopped, partial or failed run is not long-duration evidence.

Read the [benchmark's workload and oracle contract](../benchmarks/README.md) for admission semantics, measurements, noeviction, owned fixture lifecycle and limits. The short and long profiles are not network/TLS/cluster benchmarks and have no latency/throughput success threshold. A single host run is not a cross-runtime ranking. The short matched Node smoke uses the separately locked reference only for the accepted fixed-window path, not as a normal admission dependency or a production performance comparison.

Each job logs the exact source SHA, actual architecture/compiler/datastore versions and host resources. Complete JSON results printed in GitHub CI logs and the job summary include measured request/decision counts, sampled native latency, allocated memory/RSS/CPU, duration, command statistics, and exact-state checks; retain the exact successful run links and reports with release evidence. No new stable or production support assertion follows solely from these results.
