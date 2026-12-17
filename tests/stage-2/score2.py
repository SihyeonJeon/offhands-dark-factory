#!/usr/bin/env python3
"""Stage-2 quarter loss on world_2.make_quarter (R141): the same seeded quarters against several builds.

    <venv>/bin/python score2.py --baseline http://127.0.0.1:18097 --url http://127.0.0.1:8080 --seed 1 --seed 2

--baseline is any service whose plans are the S2 starting policy: the examiner's refserver2.py
(independent implementation of R139/R140) or the product started with -e POLICY=baseline.
Each build plays world_2.World(world_2.make_quarter(seed), world_1.Http(url), 2).play(); the
simulator audits the service every day. Prints each loss and held.quarter_score(loss, baseline).
Needs the starfield-buildathon-2026 venv (the simulator's HTTP client).
"""
import argparse
import os
import sys
import time

DEFAULT_SIM = "/data/darkfactory/run1/starfield-buildathon-2026/challenges/exposure/test"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--seed", action="append", type=int, default=[])
    ap.add_argument("--sim", default=DEFAULT_SIM)
    o = ap.parse_args()
    sys.path.insert(0, o.sim)
    import world_1
    import world_2
    import held
    bad = False
    for seed in o.seed or [1, 2, 3]:
        losses = {}
        for label, url in [("baseline", o.baseline)] + [(u, u) for u in o.url]:
            t0 = time.monotonic()
            try:
                res = world_2.World(world_2.make_quarter(seed), world_1.Http(url), 2).play()
                losses[label] = res.loss
                print(f"seed {seed}: {label:28s} loss {res.loss:>12d}  days {res.days}  ({time.monotonic() - t0:.0f}s)", flush=True)
            except Exception as e:  # noqa  (an audit failure or a request over the limit)
                bad = True
                print(f"seed {seed}: {label:28s} FAILED: {type(e).__name__}: {str(e)[:500]}", flush=True)
        if "baseline" in losses:
            for u in o.url:
                if u in losses:
                    sc = held.quarter_score(losses[u], losses["baseline"])
                    print(f"seed {seed}: {u} quarter_score {sc} (loss {losses[u]} vs baseline {losses['baseline']})")
                    bad |= sc <= 0
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
