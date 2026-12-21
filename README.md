# Offhands Dark Factory

Demo video https://youtu.be/Qb1HgolNHIo

Offhands entered the Exposure track of the Starfield × BAND Dark Factory Hackathon. The four seats built a service that tracks software deployments, computes exposure to advisories and plans daily upgrades. The lead closed Stage 4 at `3f5d6fa`. That folder passed 32 of 32 shipped checks in isolated mode.

[FACTORY.md](FACTORY.md) records the dispatch, reviews, rejected revisions, costs and sample results.

## Check a fresh clone

Start at the root of this clone with Python 3.12, Git and a running Docker daemon. Use a new sibling directory for the organizer harness and its output.

```sh
result="$PWD"
cd ..
git clone https://github.com/band-ai/starfield-buildathon-2026.git starfield-check
cd starfield-check
git checkout --detach eaa253c
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r harness/requirements.txt
python -m harness check "$result" --track exposure
python -m harness run --track exposure --repo "$result" --all --mode isolated --out ../exposure-checks
```

Read the claim for each folder. The harness also probes the next suite on earlier folders. See [Stage 4 run instructions](stage-4/RUN.md) for the service and dashboard.

## Repository map

| Path | Contents |
|---|---|
| `stage-1/` through `stage-4/` | Separate services with source, Dockerfile and RUN.md |
| `mandates/` | Instructions for each seat |
| `ledger/` | Requirements and lead decisions |
| `tests/` | Examiner suites |
| `gate/`, `verdicts/` | Review programs and decisions |
| `room.json`, `usage.json` | BAND export and model usage |
| [Desktop](docs/dashboard-desktop.png) and [mobile](docs/dashboard-mobile.png) | Stage 4 dashboard after the public standard quarter with seed 7 |
