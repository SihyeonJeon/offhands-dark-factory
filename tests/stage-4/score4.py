#!/usr/bin/env python3
"""Stage-4 quarter loss on world_4 quarters of every profile (R330/R331): the same seeded quarters
against a baseline build and one or more candidate builds, compared on equal terms.

    <venv>/bin/python score4.py --baseline http://127.0.0.1:18734 --url http://127.0.0.1:18733 --seed 1 --seed 2
    <venv>/bin/python score4.py ... --profile shared --audit-days all

--baseline is a service whose plans are the S4 starting policy, R330 (the product with -e POLICY=baseline).
Each build plays world_4.World(world_4.make_quarter(seed, profile=p), world_1.Http(url), 4).play(),
then world_4.audit(world) (the stage-3 audit, then reads known before later requests; default days, or every day
with --audit-days all). Each run resets the service. Prints each loss, request maximum and
held.quarter_score(loss, baseline); exits 1 when any audit fails or any score is not positive.
Needs the starfield-buildathon-2026 venv (the simulator's HTTP client).
"""
import argparse
import sys
import time

DEFAULT_SIM = "/data/darkfactory/run1/starfield-buildathon-2026/challenges/exposure/test"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--seed", action="append", type=int, default=[])
    ap.add_argument("--profile", action="append", default=[])
    ap.add_argument("--audit-days", default=None, help="'all' to read the past on every played day")
    ap.add_argument("--sim", default=DEFAULT_SIM)
    o = ap.parse_args()
    sys.path.insert(0, o.sim)
    import world_1
    import world_4
    import held
    bad = False
    for profile in o.profile or list(world_4.PROFILES):
        for seed in o.seed or [1, 2]:
            losses = {}
            for label, url in [("baseline", o.baseline)] + [(u, u) for u in o.url]:
                t0 = time.monotonic()
                try:
                    world = world_4.World(world_4.make_quarter(seed, profile=profile), world_1.Http(url), 4)
                    res = world.play()
                    world_4.audit(world, o.audit_days)
                    losses[label] = res.loss
                    print(f"{profile:9s} seed {seed}: {label:28s} loss {res.loss:>12d}  days {res.days}  audit ok "
                          f"({time.monotonic() - t0:.0f}s)", flush=True)
                except Exception as e:  # noqa  (an audit failure or a request over the limit)
                    bad = True
                    print(f"{profile:9s} seed {seed}: {label:28s} FAILED: {type(e).__name__}: {str(e)[:600]}", flush=True)
            if "baseline" in losses:
                for u in o.url:
                    if u in losses:
                        sc = held.quarter_score(losses[u], losses["baseline"])
                        print(f"{profile:9s} seed {seed}: {u} quarter_score {sc} "
                              f"(loss {losses[u]} vs baseline {losses['baseline']})", flush=True)
                        bad |= sc <= 0
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
