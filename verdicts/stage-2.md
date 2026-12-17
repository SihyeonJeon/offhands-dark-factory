**ACCEPTED Stage 2 at b0f0b1244c8fbebc4e87302df0e938044c7c5387.** No blocking findings. This revision closes the R138 presentation risk described below. Earlier measurements on 3a61e3e apply to the unchanged backend.

# Exposure Stage 2 gate

Product 3a61e3e02a7071a81bb68ee9c29bd056df453f00, ledger 7fcf415. All check directories and untracked logs below are relative to /data/darkfactory/run1/band-work/checks. Gate scripts at 5bc5a3b are in gate2-code/gate/stage-2 ($G). Used the challenge .venv with challenges/exposure/test on PYTHONPATH.

## Delivery and compatibility

* Ran `python -m harness run --track exposure --repo /data/darkfactory/run1/band-work/exposure-run1 --stage 2 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s2-01` from the challenge checkout. Exit 0, claimed stage 2, Stage 1 8/8 and Stage 2 12/12. The report names 5bc5a3b. `git diff --exit-code 3a61e3e 5bc5a3b -- stage-1 stage-2` had no differences. Both 09a4835 and the candidate have Stage 1 Git tree 6c3bc5caafd770d60ce1e1644e8bf889c7f38ad2.
* R8–13, R24. Clean detached clone gate2-clean at 3a61e3e, empty git status. In stage-2 ran `docker build -t exposure-2 .` and `docker run --name exposure-2 -p 8080:8080 -e PORT=8080 exposure-2` per RUN.md. Image 64efa3255cf2. GET /health returned 200 within 12 s of container startup. Stopped the test instance after the probe. Capped runs used `docker run -d --cpus=2 --memory=3g -p 127.0.0.1:18482:8080 -e PORT=8080` with the same image. URL below is http://127.0.0.1:18482.
* Reviewed stage-1 to stage-2 changes. R101–116 use ecosystem/name keys and numeric comparison tuples while keeping wire spellings. R117–127 group by package and version with plain owners counted separately. Freeze intervals include both boundaries. Only eligible deployments participate. Yanks filter targets while scans still consult the release map. Replay keys distinguish teams. R128–129 retain original serialized responses when rebuilding state. R139–140 baseline ranks by negative weight and deployment/advisory IDs, searches ordered unyanked closers, permits shared slots after the budget fills and continues to the end. No check-specific logic seen. R78 provenance is assessed from design notes and repository history.

## R130–138 and D5

Ran `python "$G/dashboard.py" "$URL" gate2-screens` on the capped image. Both 390×844 and 1440×900 passed. Visually reviewed the 24 masked captures (gate2-screens/sheet390.png, sheet1440.png). Login opens with no fleet fields. Empty, invalid, feed, scanner and team credentials failed visibly. Revoked access hid prior data. Loading appeared during a delayed summary request. The desktop table becomes labeled two-column records on mobile. Four summary cards plus day matched the API. The first 50 of 56 rows were ordered correctly. All four filters showed 14 rows each, clear restored 50, refresh preserved Heron and updated day 8 to 9 and the exploited count from 14 to 28. Empty fleet displayed zero metrics and a no-exposures message. No off-origin resource or page error detected.

R138 presentation risk. `python gate2-ui-edge.py` delayed the summary and supplied a nine-digit risk fixture in Chromium. At 375×667 the loading notice started at y=715, below the fold. Risk wrapped at 320 and 850 px. Text remained available. Tested the builder's scratch CSS via `python gate2-ui-edge.py gate2-ui-alt/stage-2/dashboard.html`. It moved the notice to y=600.5–643 and kept risk on one line. This experiment did not change 3a61e3e.

## R67, R139–141

Ran `python "$G/quarters.py" "$URL" baseline gate2-ref.json` with POLICY=baseline, then `python "$G/quarters.py" "$URL" default gate2-ref.json` with POLICY omitted. Both instances had 2,000,000,000 nanoCPUs and 3,221,225,472 bytes. First default driver terminated with exit 143 before producing a result. The container stayed healthy with zero restarts and OOMKilled false. The same command against fresh simulator resets completed. See gate2-baseline.out and gate2-default-rerun.out. All six world_2 audits passed. Scores use held.quarter_score and do not predict every unseen seed.

| Seed | Days | Baseline loss | Default loss | Score | Slowest baseline / default |
|---|---:|---:|---:|---:|---:|
|713|90|41,789,228|21,020,193|49.7|34 / 54 ms|
|2041|90|66,879,249|24,076,314|64.0|35 / 30 ms|
|9077, largest|180|201,082,049|77,461,727|61.5|52 / 49 ms|

## Limits and takeover

* `python gate2-load.py` over HTTP loaded 20 teams, 300 deployments, 100 Wren packages, 3,000 releases, 600 advisories, 30 packages per scan, 180,000 open exposures, risk 81,000,000. Synchronized batches of 50 requests peaked at 121 ms summary, 480 ms exposures limit 500, 145 ms empty Crane filter, 165 ms export and 643 ms day 179 plans. One plan returned 9,000 upgrades across shared slots, 49 returned already_planned. Reset 58 ms and restore after reset 1,173 ms. Verified 180,000 exposures after restore.
* `python "$G/takeover.py" http://127.0.0.1:18481 "$URL"` used the frozen Stage 1 image fad6cf73431c and capped default candidate. Eight pre-export statuses and bodies, including refusal and plan, replayed byte-for-byte both before and after a new Heron release. New reads showed plain and summary continued to day 5.

## Examiner and mutation evidence

Ran `python -u gate2-suite/tests/stage-2/suite2.py --url http://127.0.0.1:18482 --stage1-url http://127.0.0.1:18481 --stage1-tests --restart-cmd 'docker kill -s KILL gate2-default && docker start gate2-default'` against 3a61e3e. Exit 0, 83 passed, no failures, errors or skips, 7,968 requests, slowest ordinary 189 ms. Includes inherited Stage 1 assertions, both SIGKILL restarts, new ecosystem contracts, yanks, freezes, legacy transfer and browser tests. See gate2-exam.log for ledger mappings. Scratch snapshot SHA-256 hashes:

* suite2.py 68ec2d35aa6ae71e5681676d754cfe55358acb993b129d0a638cd3bf0c4590a7
* model2.py ca4f5feec4189fabd3bb5543bdc0c172bf56ad2a8467b8c2c82d89b314190287

Ran `python "$G/mutations.py" gate2-clean/stage-2 gate2-mutants`. Each scratch process ran on port 18489 with an independent memory database. Controls used probe.py and examiner suite2.py with --skip-slow and -k selectors version, slot, R112, R114, R116, R119. Unmodified product passed the probe and 9/9 targeted checks. Each detected all five mutants. Shipped checks caught 3/5. The first combined pytest invocation collided on the two test_sample module names. Re-ran with `python -m pytest -p harness.plugin -q --import-mode=importlib challenges/exposure/test/stage_1 challenges/exposure/test/stage_2 --base-url http://127.0.0.1:18489 --implementation-stage 2`. Control passed all 20. No product or suite edits.

| Deliberate fault | Shipped | Examiner |
|---|---|---|
| Wren numeric before alphabetic | missed | caught |
| Heron b and rc reversed | missed | caught |
| Crane tilde after end | caught | caught |
| Plain upgrades share slots | caught | caught |
| Nonplain upgrades charged individually | caught | caught |

## Final dashboard revision and evidence limits

`git diff --name-only 3a61e3e b0f0b12 -- stage-1 stage-2` returned only stage-2/dashboard.html. The frozen tree remains identical. From a clean clone of b0f0b12 the same isolated harness command using --repo /data/darkfactory/run1/band-work/checks/gate2-ui-clean and --out /data/darkfactory/run1/band-work/checks/gate-s2-02 exited 0 with 8+12 passed and claimed stage 2. Built image 307e8d649123 with `docker build -q -t gate-ui-2 gate2-ui-clean/stage-2`. On the capped image reran dashboard.py, gate2-ui-edge.py and suite2.py --url "$URL" -k dashboard. Both viewports passed, 3/3 examiner tests passed in 132 calls. Rechecked 24 captures under gate2-final-screens. The loading indicator stays visible at 375×667 (600.5–643 px), and nine-digit risk stayed on one line at all three additional widths. Quarters, load, takeover and non-browser examiner tests were not repeated on the dashboard-only change.

At the ten-minute evidence cutoff the examiner had not committed tests/stage-2. I notified the lead and used a pinned scratch copy. Its suite2.py Git blob was fd44766e68591f10e7fc16179bf997430364b342 and model2.py was 1da32bf16bceb146c28cceff45035d328218225f. Both matched the working files after the run. This identifies the executed content independently of a later examiner commit. No later unverified changes to the tests or product are covered.
