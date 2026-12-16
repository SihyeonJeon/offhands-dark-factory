#!/usr/bin/env python3
"""Quarter-loss runner for Exposure stage 1 (S§11 loss, S§14 starting policy; ledger R67, R77).

Generates one quarter of inputs from a seed (examiner's own generator, not world_1.py),
plays exactly the same inputs against each build given with --url, and also plays them
through the in-process starting policy of S§14 (model.Model.starting_policy). Prints the
loss of each, and checks every plan against S§1 rules 3 and 4.

    python3 score.py --url http://127.0.0.1:8080 [--url http://127.0.0.1:8081] --seed 1 --seed 2

Per day: feed events, self-deploys and changes, then POST /plans {day, slots}, then the
teams carry out the plan and the scanner reports it the same day (S§10), then the day's
loss term = sum of weights of open exposures on that day (S§11). Weights are computed by
the reference model fed the same requests; the service's /summary risk is cross-checked.
"""
import argparse
import random
import sys

from client import Client
from model import Model

FEED, SCAN, OPS = "q-feed", "q-scanner", "q-ops"


def gen_quarter(seed, days=91, n_teams=6, n_deps=60, n_pkgs=20, slots=6):
    rnd = random.Random(seed)
    teams = [{"team_id": f"team{i}", "token": f"q-team-{i}"} for i in range(n_teams)]
    deps = [{"deployment_id": f"dep{i:03d}", "team_id": f"team{i % n_teams}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(1, 3)))} for i in range(n_deps)]
    reset = {"teams": teams, "deployments": deps, "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS}
    pkgs = [f"pkg{i:02d}" for i in range(n_pkgs)]
    minors = {p: rnd.randint(3, 6) for p in pkgs}
    events = {d: [] for d in range(days)}
    for p in pkgs:
        for m in range(minors[p]):
            events[0].append(("release", p, f"1.{m}.0"))
    for dep in deps:
        for p in rnd.sample(pkgs, rnd.randint(3, 8)):
            events[0].append(("deploy", dep["deployment_id"], p, f"1.{rnd.randint(0, minors[p] - 1)}.0"))
    nadv = 0
    for d in range(days):
        for _ in range(rnd.choice([0, 1, 1, 2, 3])):
            p = rnd.choice(pkgs)
            top = minors[p]
            lo = rnd.randint(0, top - 1)
            intro = None if rnd.random() < 0.3 else f"1.{lo}.0"
            fixed_minor = top            # fix comes in a release not yet published
            minors[p] = top + 1
            delay = rnd.choice([0, 0, 1, 3, 7, 14])
            if d + delay < days:
                events[d + delay].append(("release", p, f"1.{fixed_minor}.0"))
            if rnd.random() < 0.3 and d + delay + 2 < days:   # a patch inside the fixed line later
                events[d + delay + 2].append(("release", p, f"1.{fixed_minor}.1"))
            nadv += 1
            sev = rnd.choice([rnd.randint(0, 39), rnd.randint(40, 69), rnd.randint(70, 89), rnd.randint(90, 100)])
            lik = rnd.randint(0, 1000)
            events[d].append(("advisory", f"ADV{nadv:04d}", p,
                              [{"introduced": intro, "fixed": f"1.{fixed_minor}.0"}], sev, lik))
            if rnd.random() < lik / 2000:
                ed = d + rnd.randint(0, 20)
                if ed < days:
                    events[ed].append(("exploited", f"ADV{nadv:04d}"))
        for dep in deps:
            if rnd.random() < 0.02:
                events[d].append(("selfdeploy", dep["deployment_id"], rnd.random()))
        if rnd.random() < 0.05:
            dep = rnd.choice(deps)["deployment_id"]
            events[d].append(("change", dep, rnd.randint(1, 5)))
    for d in events:   # releases first within a day, so fixes published that day are usable
        events[d].sort(key=lambda e: {"release": 0, "advisory": 1, "exploited": 2, "deploy": 3,
                                      "selfdeploy": 4, "change": 5}[e[0]])
    return reset, events, days, slots


class Svc:
    """Sends each request to the service and mirrors it into the reference model."""

    def __init__(self, url, reset):
        self.c = Client(url) if url else None
        self.m = Model(reset)
        if self.c:
            r = self.c.post("/_test/reset", reset)
            assert r.status == 204, r
        self.problems = []

    def send(self, path, body, tok, ok=(200, 201)):
        if not self.c:
            return None
        r = self.c.post(path, body, tok)
        if r.status not in ok:
            self.problems.append(f"{path} {body} -> {r.status} {r.text[:200]}")
        return r


def play(url, reset, events, days, slots, label):
    s = Svc(url, reset)
    m = s.m
    pending_deploy = {}
    loss = 0
    violations = []
    for d in range(days):
        scans = {}
        for e in events[d]:
            k = e[0]
            if k == "release":
                if e[2] not in m.releases.get(e[1], set()):
                    s.send("/releases", {"package": e[1], "version": e[2], "day": d}, FEED)
                    m.release(e[1], e[2], d)
            elif k == "advisory":
                s.send("/advisories", {"advisory_id": e[1], "package": e[2], "ranges": e[3], "severity": e[4],
                                       "likelihood": e[5], "day": d}, FEED)
                m.publish(e[1], e[2], e[3], e[4], e[5], d)
            elif k == "exploited":
                if m.advisories[e[1]]["exploited_day"] is None:
                    s.send(f"/advisories/{e[1]}/exploited", {"day": d}, FEED)
                    m.exploit(e[1], d)
            elif k == "deploy":
                scans.setdefault(e[1], dict(m.deps[e[1]]["packages"]))[e[2]] = e[3]
            elif k == "selfdeploy":
                pk = scans.setdefault(e[1], dict(m.deps[e[1]]["packages"]))
                if pk:
                    p = sorted(pk)[int(e[2] * len(pk))]
                    newest = m.newer_released(p, pk[p])
                    if newest:
                        pk[p] = newest[-1]
            elif k == "change":
                s.send(f"/deployments/{e[1]}/changes", {"day": d, "criticality": e[2]}, OPS)
                m.change(e[1], d, criticality=e[2])
        for dep, pk in sorted(scans.items()):
            lst = [{"package": p, "version": pk[p]} for p in sorted(pk)]
            s.send(f"/deployments/{dep}/scans", {"day": d, "packages": lst}, SCAN)
            m.scan(dep, lst, d)
        # plan
        if s.c:
            r = s.send("/plans", {"day": d, "slots": slots}, OPS)
            ups = (r.json or {}).get("plan", {}).get("upgrades", []) if r is not None and r.status == 201 else []
            errs = m.check_plan(d, slots, ups)
            if errs:
                violations.append((d, errs))
                ups = []   # an illegal plan is not carried out
        else:
            ups = m.starting_policy(d, slots)
        for dep, lst in m.apply_upgrades(ups, d).items():
            s.send(f"/deployments/{dep}/scans", {"day": d, "packages": lst}, SCAN)
        term = m.risk(d)
        loss += term
        if s.c and d % 10 == 9:
            sm = s.c.get("/summary", OPS).json
            if sm.get("risk") != term or sm.get("day") != d:
                s.problems.append(f"day {d}: service summary {sm} vs model day {d} risk {term}")
    return {"label": label, "loss": loss, "violations": violations, "problems": s.problems}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--seed", action="append", type=int, default=[])
    ap.add_argument("--days", type=int, default=91)
    ap.add_argument("--slots", type=int, default=6)
    o = ap.parse_args()
    seeds = o.seed or [1, 2, 3]
    bad = False
    for seed in seeds:
        reset, events, days, slots = gen_quarter(seed, days=o.days, slots=o.slots)
        base = play(None, reset, events, days, slots, "starting policy (in-process)")
        print(f"seed {seed}: starting policy loss {base['loss']}")
        for u in o.url:
            res = play(u, reset, events, days, slots, u)
            ratio = res["loss"] / base["loss"] if base["loss"] else float("nan")
            print(f"seed {seed}: {u} loss {res['loss']}  ratio to starting policy {ratio:.4f}"
                  f"  plan violations {len(res['violations'])}  other problems {len(res['problems'])}")
            for d, errs in res["violations"][:5]:
                print(f"    day {d}: {errs[:3]}")
            for p in res["problems"][:5]:
                print(f"    {p}")
            bad |= bool(res["violations"] or res["problems"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
