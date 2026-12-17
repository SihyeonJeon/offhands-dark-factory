# Stage 3 gate checks

Use fresh disposable HTTP services. The scripts replace their state. From the result repository root, use the challenge's Python environment, leave assertions enabled and keep temporary files outside the repository.

```sh
challenge=/data/darkfactory/run1/starfield-buildathon-2026
. "$challenge/.venv/bin/activate"
export PYTHONPATH="$challenge/challenges/exposure/test"
export PYTHONDONTWRITEBYTECODE=1
g=gate/stage-3
out=$(mktemp -d)
url=http://127.0.0.1:18483
old=http://127.0.0.1:18482
```

## Quarters and history

Run the same reviewed image with 2 CPUs and 3 GiB, one policy at a time. Set POLICY=baseline for the first command and use the default policy on a fresh instance for the second.

```sh
python "$g/quarters.py" "$url" baseline "$out/ref"
python "$g/quarters.py" "$url" default "$out/ref"
```

The commands use standard, shared and staggered profiles, each at 90 days and the profile-specific 180-day maximum. Reference files bind each loss to a SHA-256 digest of its generated workload. The scripts refuse to overwrite them. Use --profile with one profile and --size normal or --size largest to split runs. Use --size smoke for eight days, or --generate-only to inspect the inputs without a service.

Each policy calls world_3.audit, which checks current state and paginated historical exposures, summaries and all deployments on its sampled days. Use --all-days for complete historical audits. Smoke always checks all days. The default run additionally compares every daily summary, then issues three batches of 50 synchronized as_of requests covering the full date span. Each worker owns a separate connection. The batches report latency separately from the simulator's call count. Each response must return in under one second and match the world's rows_at, risk or deployment_at data.

## Transfer and deliberate faults

Use a disposable instance of frozen b0f0b12 for the first URL. Both services need independent writable journals.

```sh
python "$g/takeover.py" "$old" "$url"
python "$g/probe.py" "$url"
python "$g/mutations.py" stage-3 "$out/mutants"
```

Takeover checks eight legacy replies before and after a native export/import, including a refusal at day 70. Accepted day 5 sets the floor despite a freeze ending on day 12. It verifies unchanged scan spelling, plain dependency semantics for a legacy Heron release, continued plans, retained yank and freeze, and day-10 overdue risk.

Run probe.py on the original first, then each generated tree independently with a fresh database. Three mutations omit a root itself, stop after one hop or treat nonroots as roots. Three remove requiring clients, remove the required library or discard the joint upgrade. The control fixture has a reachable cycle, a broken edge, a rootless cycle and a forced three-package fix. Measure the shipped and examiner suites separately from these probes.

Sources used were the Stage 3 spec, world_3.py (profiles, tops, bundle_releases, broken, closing, past and audit), the Stage 3 sample, held.quarter_score and the reviewed product for mutation anchors.
