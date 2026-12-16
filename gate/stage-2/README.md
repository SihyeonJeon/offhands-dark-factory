# Stage 2 gate checks

These scripts reset disposable test services. Run from the result repository root with the challenge Python environment and Playwright browsers available. Keep logs and screenshots outside the product. Each run needs a fresh output directory. Leave Python assertions enabled.

```sh
challenge=/data/darkfactory/run1/starfield-buildathon-2026
. "$challenge/.venv/bin/activate"
export PYTHONPATH="$challenge/challenges/exposure/test"
export PYTHONDONTWRITEBYTECODE=1
g=gate/stage-2
out=$(mktemp -d)
url=http://127.0.0.1:18482
old=http://127.0.0.1:18481
```

## Paired loss and audit

Build the reviewed checkout once. Run the same image sequentially with 2 CPUs and 3 GiB, publishing the service at the URL above. First set POLICY=baseline and run the first command. Stop it and start a fresh instance with POLICY omitted before the second command.

```sh
python "$g/quarters.py" "$url" baseline "$out/reference.json"
python "$g/quarters.py" "$url" default "$out/reference.json"
```

Each command plays seeds 713 and 2041 at default size and 9077 with world_2.largest(). All three must complete audit. Output includes held.quarter_score, loss, calls and maximum observed latency. For a seven-day wiring check append --smoke to both commands with a fresh reference path. Keep the same simulator revision for both runs.

## Takeover and dashboard

Use a fresh Stage 1 image built from 09a4835 at the old URL and a Stage 2 instance at the new URL. Use a writable disposable container layer for the journal while keeping the original checkout untouched. Run the takeover before the dashboard. Each script changes service state.

```sh
python "$g/takeover.py" "$old" "$url"
python "$g/dashboard.py" "$url" "$out/screens"
```

Takeover compares exact response bytes and statuses on a repeated legacy request, then again after new activity. The browser checks the current same-origin client implementation including its loading status, all five summary fields, access failures, refresh, filter changes and the leading 50 of 56 rows against HTTP. It captures masked screenshots at 390×844 and 1440×900. Inspect them for readability. Loading copy, element implementation and exact serialization are implementation checks. Evaluate any differences against the spec before rejecting.

## Fault injection

```sh
python "$g/mutations.py" stage-2 "$out/mutants"
python "$g/probe.py" "$url"
```

The generator checks source anchors before writing each modified scratch copy. Verify the probe passes on the original and fails on each independently started mutant with a fresh journal. Run the shipped and examiner suites on each separately and count their failures independently of the control. Faults reverse Wren numeric precedence, Heron b/rc order, Crane tilde order, charge a shared slot per deployment, or let plain upgrades share. Review changed anchors when a revision differs.

Sources used were the two Exposure specifications, world_1.py, world_2.py, held.py, Stage 2 test_sample.py and the reviewed source for fault locations. The simulator supplies quarter construction, HTTP timing, audit and scoring. The dashboard check uses the sample's Playwright test IDs.
