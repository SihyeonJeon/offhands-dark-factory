# Stage 4 review tools

These commands reset disposable services. Run from the result repository with assertions enabled. They use the challenge simulator, the Stage 2 HTTP fixture and the Stage 3 gate approach to paired measurements. They never modify a product directory.

```sh
challenge=/data/darkfactory/run1/starfield-buildathon-2026
. "$challenge/.venv/bin/activate"
export PYTHONPATH="$challenge/challenges/exposure/test"
export PYTHONDONTWRITEBYTECODE=1
g=gate/stage-4
out=$(mktemp -d)
url=http://127.0.0.1:18484
old=http://127.0.0.1:18483
older=http://127.0.0.1:18482
```

## Order of work

Run host smoke tests, mutations and any local scoring before the reserved timing interval or after release. Coordinate with the other participants before starting. Confirm local simulations and competing container work have ended. Use one disposable container at a time during performance checks, with 2 CPUs and 3 GiB. Keep the HTTP driver as the only simulator. Repeat any timing interval affected by overlapping work. Run migration, restart, examiner and browser checks separately.

## Paired HTTP runs

```sh
python "$g/quarters.py" "$url" baseline "$out/ref" --generate-only
# Start the reviewed image with POLICY=baseline
python -u "$g/quarters.py" "$url" baseline "$out/ref"
# Stop it and start the same image with POLICY unset at the same URL
python -u "$g/quarters.py" "$url" default "$out/ref"
```

Generation prints profile, seed, duration, digest prefix and days with unavailable teams. Each profile has one 90-day and one 180-day input using world_4.largest(profile). Use --size smoke on both commands with a fresh reference directory for an 18-day test, or --profile interrupted --size largest for one case. Reference files are exclusive and the second run verifies each input digest. Each run checks the simulator audit, including the saved known prefixes. Plan measurements are reported as seconds and day. The final plan on a largest quarter is day 179. Use --all-days for exhaustive historical audit days.

The default run also checks every historical summary and five batches of 50 simultaneous reads. Three compare as_of against final history and two compare exposures and summary against the saved prefix, including exploitation flags as known then. The script checks the first 500 rows and has_more. The simulator checks pagination. The driver measures ordinary request time separately from generated workload and expected-result computation.

## Moment and transfer checks

```sh
python "$g/probe.py" "$url"
python "$g/takeover.py" "$old" "$url" --stage2 "$older"
```

The probe contrasts as_of day 5 known on days 13 and 14 after a backdated flag and late scans. It checks a same-day split, reopening under overlapping acceptances, deadline changes, retry without a confirming scan, withdrawal and native export/import. The second command needs the frozen Stage 3 service and optionally Stage 2. It checks native and inherited history floors (0 and 2) against the new scan and knowledge minimum (5), old response bytes, the inclusive boundary and persistence. Append --restart-cmd 'docker kill -s KILL gate4-default && docker start gate4-default' only for a disposable target named gate4-default.

## Mutation controls

```sh
python "$g/mutations.py" stage-4 "$out/mutants"
```

For the original and each fresh copy separately, run PORT=18484 DB=:memory: python -B server.py from that folder. Run probe.py, shipped checks and independent tests against the local URL, recording failures by fault. Check that the control passes first. Faults target the 14-day boundary, scan and flag knowledge, frozen deadlines, overlapping acceptances, overdue suppression and withdrawals. The generator stops if a source anchor has changed.

### Timing diagnostics and crash recovery

Use a disposable container of the clean image. For diagnostic runs only, mount
gate4-watch.py read-only as /watch.py and run python -B /watch.py. This wraps
Service.save with monotonic timestamps and returns the elapsed nanoseconds
in a diagnostic response header. The application files remain unchanged.
Run each profile and size in a fresh driver process. Use POLICY=baseline
for the baseline container and leave POLICY unset for the default container.

```sh
python -u gate4-instrument.py . "$URL" baseline "$REF" --profile standard --size normal
```

Repeat with largest and the other profiles, then run default against the same
references. The observation timeout is 10 seconds to capture the complete
slow response. Inspect every latency record with over=true, even if the audit
completes. The gate flags ordinary raw wall time over one second and wall time
less overlapping client GC over 800 ms. Reset and import have ten seconds.
GC-adjusted time can understate server work that ran concurrently with GC.
The isolated harness and restart tests use the original image entrypoint.

To verify D13, use a fresh disposable clean container named gate4-default.
The following resets it, writes concurrent advisories, kills it under load,
starts it again, inspects the journal and visible state before retrying, then
compares each acknowledged status and body byte for byte.

```sh
python gate4-kill.py . "$URL"
```
