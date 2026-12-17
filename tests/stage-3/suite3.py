#!/usr/bin/env python3
"""Examiner's independent black-box suite for Exposure stage 3.

Written from spec/stage-3.md (S3), the stage-1/2 specs and ledger/stage-3.md @ 7a4ebb3 only, before
reading any stage-3 product code or the supplied stage-3 checks. Each test names the ledger numbers
it checks (R201..R224, D6..D8). The stage-1 and stage-2 suites run unchanged against the stage-3
service with --stage1-tests / --stage2-tests; the fields stage 3 adds (`via` on exposures,
`requires` on release records) are stripped before those older comparisons, and are tested here.

    python3 suite3.py --url http://127.0.0.1:8080
    python3 suite3.py --url URL --stage1-tests --stage2-tests --restart-cmd "docker kill -s KILL c && docker start c"
    python3 suite3.py --url URL --stage2-url http://127.0.0.1:8082 --stage1-url http://127.0.0.1:8081   # R220/D7
    python3 suite3.py --list          # coverage by ledger number
"""
import argparse
import concurrent.futures as cf
import json
import os
import random
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stage-1"))
sys.path.insert(0, os.path.join(HERE, "..", "stage-2"))
sys.path.insert(0, HERE)

import suite as s1                          # noqa: E402
import suite2 as s2                         # noqa: E402
from client import Client                   # noqa: E402
from model3 import Model3                   # noqa: E402

check, expect, Fail, Skip, parallel = s1.check, s1.expect, s1.Fail, s1.Skip, s1.parallel
FEED, SCAN, OPS, T1, T2 = s1.FEED, s1.SCAN, s1.OPS, s1.T1, s1.T2
base_reset = s1.base_reset
check_dep = s2.check_dep

TESTS = []


def test(*reqs, slow=False, needs=None):
    def deco(f):
        TESTS.append({"name": f.__name__, "reqs": reqs, "fn": f, "slow": slow, "browser": False, "needs": needs})
        return f
    return deco


def rq(pkg, lo=None, hi=None):
    return {"package": pkg, "range": {"introduced": lo, "fixed": hi}}


class W3(s2.W2):
    def __init__(self, c, reset=None):
        super().__init__(c, reset)
        self.m = Model3(self.reset_body)

    def release(self, pkg, ver, day=0, eco=None, status=201, code=None, key=None, requires=None):
        kw = {} if key is None else {"key": key}
        body = self._eco({"package": pkg, "version": ver, "day": day}, eco)
        if requires is not None:
            body["requires"] = requires
        r = self.c.post("/releases", body, FEED, **kw)
        expect(r, status, code, f"release {eco} {pkg} {ver} requires={requires}")
        if status == 201:
            self.m.release(eco or "plain", pkg, ver, day, requires)
            want = self.m.release_view(eco or "plain", pkg, ver, day)
            check(r.json == want, f"release record (R204): got {r.json} want {want}")
        return r

    def plan(self, day, slots, status=201, code=None):
        r = self.c.post("/plans", {"day": day, "slots": slots}, OPS)
        expect(r, status, code, f"plan day {day}")
        if status != 201:
            return r
        p = r.json.get("plan") if isinstance(r.json, dict) else None
        check(isinstance(p, dict) and p.get("day") == day and p.get("slots") == slots and isinstance(p.get("upgrades"), list),
              f"plan answer (R61): {r!r}")
        for u in p["upgrades"]:
            check(isinstance(u, dict) and set(u) == {"deployment_id", "ecosystem", "package", "version"},
                  f"upgrade fields: {u}")
        errs = self.m.check_plan(day, slots, p["upgrades"])
        check(not errs, f"plan day {day} slots {slots} breaks S3 rule 3/4 (R209-R212): {errs}\n plan={p['upgrades']}")
        self.m.planned(day, p)
        return r

    def carry_out(self, r, day):
        for dep, lst in self.m.apply_upgrades(r.json["plan"]["upgrades"], day).items():
            expect(self.c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN), 200)
        self.m.snap()

    def get_dep(self, dep, as_of=None, token=OPS):
        q = "" if as_of is None else f"?as_of={as_of}"
        r = self.c.get(f"/deployments/{dep}{q}", token)
        expect(r, 200, what=f"GET /deployments/{dep}{q}")
        return r

    def assert_matches(self, what="", as_of=None):
        q = {} if as_of is None else {"as_of": as_of}
        got = s1.all_exposures(self.c, OPS, **q)
        want = self.m.exposure_list(as_of=as_of)
        check(got == want, f"{what}: exposures{q} differ from model (R207/R215):\n got  {got}\n want {want}")
        r = self.c.get("/summary" + (f"?as_of={as_of}" if as_of is not None else ""), OPS)
        expect(r, 200)
        check(r.json == self.m.summary(as_of), f"{what}: summary{q} {r.json} want {self.m.summary(as_of)} (R216)")
        for dep in self.m.deps:
            check_dep(self.get_dep(dep, as_of).json, self.m.deployment_view(dep, as_of),
                      f"{what}: GET /deployments/{dep}{q} (R217)")


# ================================================================ A. requires on releases
@test("R201", "R202", "R203", "D8", "R26", "R27")
def requires_validation(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    bad = [
        ("requires not a list", {"package": "libz", "range": {"introduced": None, "fixed": None}}),
        ("requires a string", "libz"),
        ("entry not an object", ["libz"]),
        ("entry missing range", [{"package": "libz"}]),
        ("entry missing package", [{"range": {"introduced": None, "fixed": None}}]),
        ("D8 ecosystem key in entry", [{"package": "libz", "ecosystem": "plain", "range": {"introduced": None, "fixed": None}}]),
        ("unknown key in entry", [dict(rq("libz"), note="x")]),
        ("unknown key in range", [{"package": "libz", "range": {"introduced": None, "fixed": None, "x": 1}}]),
        ("range missing fixed", [{"package": "libz", "range": {"introduced": "1.0.0"}}]),
        ("range missing introduced", [{"package": "libz", "range": {"fixed": "1.0.0"}}]),
        ("range not an object", [{"package": "libz", "range": ["1.0.0", "2.0.0"]}]),
        ("range null", [{"package": "libz", "range": None}]),
        ("bad package name", [rq("LibZ")]),
        ("package not a string", [rq(5)]),
        ("bad version text", [rq("libz", "1.0")]),
        ("bad fixed text", [rq("libz", None, "v2.0.0")]),
        ("version is a number", [rq("libz", None, 2)]),
        ("introduced == fixed", [rq("libz", "1.0.0", "1.0.0")]),
        ("introduced > fixed", [rq("libz", "2.0.0", "1.0.0")]),
        ("R203 names own package", [rq("app")]),
        ("R203 package twice", [rq("libz", None, "2.0.0"), rq("libz", "3.0.0", None)]),
        ("R201 eleven entries", [rq(f"p{i}") for i in range(11)]),
    ]
    for what, req in bad:
        r = c.post("/releases", {"package": "app", "version": "1.0.0", "day": 0, "requires": req}, FEED)
        expect(r, 422, "validation_failed", f"{what} (R201-R203)")
    # nothing was released by the refusals
    w.release("app", "1.0.0", requires=[rq(f"p{i}") for i in range(10)])           # R201: exactly 10 is fine
    # R203: the named package need not be released; the range may be fully open
    w.release("app", "1.1.0", requires=[rq("never-released"), rq("libz", "1.0.0", None)])
    # R202 in the ecosystem's order: heron "1.0" == "1.0.0" so introduced is not older than fixed
    w.release("h", "1.0", eco="heron")
    expect(c.post("/releases", {"ecosystem": "heron", "package": "app", "version": "1", "day": 0,
                                "requires": [rq("h", "1.0", "1.0.0")]}, FEED), 422, "validation_failed",
           "heron range with equal bounds (R202)")
    expect(c.post("/releases", {"ecosystem": "wren", "package": "app", "version": "1.0.0", "day": 0,
                                "requires": [rq("w", "1.0.0", "1.0.0-rc.1")]}, FEED), 422, "validation_failed",
           "wren pre-release is older (R202)")
    expect(c.post("/releases", {"ecosystem": "wren", "package": "app", "version": "1.0.0", "day": 0,
                                "requires": [rq("w", None, "1.0a1")]}, FEED), 422, "validation_failed",
           "heron spelling is not a wren version (R202)")
    expect(c.post("/releases", {"ecosystem": "plain", "package": "app", "version": "2.0.0", "day": 0,
                                "requires": [rq("w", None, "1.0.0-rc.1")]}, FEED), 422, "validation_failed",
           "wren spelling is not a plain version (R202)")
    w.release("app", "1.0.0", eco="wren", requires=[rq("w", "1.0.0-rc.1", "1.0.0"), rq("libz", None, "2.0.0-0")])
    w.release("app", "1.0.0", eco="crane", requires=[rq("c", "1.0~rc1", "1.0")])
    # body before state: an invalid requires on an already released version is 422, on a stale day 422
    w.release("app", "1.0.0", status=409, code="already_released", requires=[])
    expect(c.post("/releases", {"package": "app", "version": "1.0.0", "day": 0, "requires": [rq("app")]}, FEED), 422,
           "validation_failed", "invalid requires before already_released (R29)")
    w.release("zz", "1.0.0", day=3)
    expect(c.post("/releases", {"package": "app", "version": "9.0.0", "day": 1, "requires": [rq("app")]}, FEED), 422,
           "validation_failed", "invalid requires before stale_time (R29)")
    w.release("app", "9.0.0", day=1, status=409, code="stale_time", requires=[rq("libz")])


@test("R204", "R201", "R110", "R70")
def requires_record_shape(c, o):
    w = W3(c)
    r = w.release("a", "1.0.0")                                         # absent -> []
    check(r.json["release"]["requires"] == [], f"requires [] when absent (R204): {r.json}")
    w.release("a", "1.1.0", requires=[])
    w.release("b", "2.0", eco="heron", requires=[rq("x", "1.0.0", "2"), rq("a", None, None)])   # text as written
    r1 = c.post("/releases", {"package": "c", "version": "1.0.0", "day": 0, "requires": [rq("a", "1.0.0", "1.1.0")]},
                FEED, key="req-key")
    expect(r1, 201)
    w.m.release("plain", "c", "1.0.0", 0, [rq("a", "1.0.0", "1.1.0")])
    check(r1.json == w.m.release_view("plain", "c", "1.0.0", 0), f"record: {r1.json}")
    r2 = c.post("/releases", {"package": "c", "version": "1.0.0", "day": 0, "requires": [rq("a", "1.0.0", "1.1.0")]},
                FEED, key="req-key")
    check(r2.status == 201 and r2.json == r1.json, f"replay repeats the record (R70): {r2!r}")


# ================================================================ B. top-level and via
def _vworld(c, eco=None):
    w = W3(c)
    return w


@test("R205", "R206", "R207", "R208")
def via_basic_and_s3_shape(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.release("api", "1.0.0", requires=[rq("libz", None, "1.1.0")])
    w.release("worker", "1.0.0", requires=[rq("libz", None, "1.1.0")])
    w.release("tool", "1.0.0")
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "1.0.0"), (None, "worker", "1.0.0"), (None, "tool", "1.0.0")])
    for p in ("libz", "api", "worker", "tool"):
        w.advisory(f"A-{p}", p, [{"introduced": None, "fixed": None}], day=0)
    w.assert_matches("S3 shape")
    ex = {e["package"]: e["via"] for e in w.exposures()}
    check(ex == {"libz": ["api", "worker"], "api": ["api"], "worker": ["worker"], "tool": ["tool"]},
          f"via (R207): {ex}")


@test("R205", "R206", "R207")
def via_chains_cycles_unrun_and_broken(c, o):
    w = W3(c)
    w.release("leaf", "1.0.0")
    w.release("mid", "1.0.0", requires=[rq("leaf", "5.0.0", None)])        # requirement does not hold: still counts
    w.release("top", "1.0.0", requires=[rq("mid")])
    w.release("ca", "1.0.0", requires=[rq("cb")])
    w.release("cb", "1.0.0", requires=[rq("ca")])                         # cycle, no top-level reaches it
    w.release("cc", "1.0.0", requires=[rq("cd")])
    w.release("cd", "1.0.0", requires=[rq("cc")])
    w.release("feeder", "1.0.0", requires=[rq("cc"), rq("ghost")])        # cycle reached from top-level feeder
    w.release("alone", "1.0.0", requires=[rq("not-run")])                 # names a package not run: alone is top-level
    w.release("self2", "1.0.0", requires=[rq("leaf")])                    # second root reaching leaf only
    pk = ["leaf", "mid", "top", "ca", "cb", "cc", "cd", "feeder", "alone", "self2"]
    w.scan("d1", [(None, p, "1.0.0") for p in pk])
    for p in pk:
        w.advisory(f"A-{p}", p, [{"introduced": None, "fixed": None}], day=0)
    ex = {e["package"]: e["via"] for e in w.exposures(deployment_id="d1")}
    want = {"leaf": ["self2", "top"], "mid": ["top"], "top": ["top"], "ca": [], "cb": [], "cc": ["feeder"],
            "cd": ["feeder"], "feeder": ["feeder"], "alone": ["alone"], "self2": ["self2"]}
    check(ex == want, f"via over chains/cycles (R206/R207):\n got  {ex}\n want {want}")
    w.assert_matches("chains")


@test("R205", "R207", "R109", "R101")
def via_per_ecosystem_and_same_version(c, o):
    w = W3(c)
    w.release("libz", "1.0.0", eco="wren")
    w.release("libz", "1.0", eco="heron")
    w.release("app", "1.0.0", eco="heron", requires=[rq("libz", None, None)])   # heron app -> heron libz
    w.release("cli", "1.0.0-rc.1", eco="wren", requires=[rq("libz")])
    # scan runs heron app at "1" (same version as "1.0.0": its requires apply, R205/R109)
    w.scan("d1", [("heron", "app", "1"), ("heron", "libz", "1.0"), ("wren", "libz", "1.0.0")])
    w.scan("d2", [("wren", "cli", "1.0.0-rc.1"), ("wren", "libz", "1.0.0"), ("heron", "libz", "1.0")])
    w.advisory("AH", "libz", [{"introduced": None, "fixed": None}], eco="heron")
    w.advisory("AW", "libz", [{"introduced": None, "fixed": None}], eco="wren")
    got = {(e["deployment_id"], e["ecosystem"]): e["via"] for e in w.exposures()}
    want = {("d1", "heron"): ["app"], ("d1", "wren"): ["libz"], ("d2", "heron"): ["libz"], ("d2", "wren"): ["cli"]}
    check(got == want, f"requires stay inside the ecosystem (R201/R205/R207): {got} want {want}")
    w.assert_matches("ecosystems")


@test("R208", "R215")
def via_recomputed_on_scan_and_kept_in_history(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.release("api", "1.0.0", requires=[rq("libz")])
    w.release("api", "2.0.0")
    w.scan("d1", [(None, "libz", "1.0.0")], day=0)
    w.advisory("A", "libz", [{"introduced": None, "fixed": None}], day=0)
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "1.0.0")], day=1)
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "2.0.0")], day=2)
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "1.0.0")], day=3)
    vias = [s1.all_exposures(c, OPS, deployment_id="d1", as_of=d)[0]["via"] for d in range(4)]
    check(vias == [["libz"], ["api"], ["libz"], ["api"]], f"via per day (R208/R215): {vias}")
    for d in range(4):
        w.assert_matches(f"as_of {d}", as_of=d)


# ================================================================ D. as_of
@test("R213", "D6", "R59", "R33", "R34", "R218")
def as_of_validation_and_order(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.scan("d1", [(None, "libz", "1.0.0")], day=2)
    w.advisory("A", "libz", [{"introduced": None, "fixed": None}], day=4)
    bad = ["-1", "5", "6", "999999999999", "1.5", "4.0", "abc", "", "true", "null", "1e0", "0x1", "[1]"]
    for v in bad:
        for path in ("/exposures", "/summary", "/deployments/d1"):
            sep = "&" if "?" in path else "?"
            expect(c.get(f"{path}{sep}as_of={v}", OPS), 422, "validation_failed", f"{path} as_of={v!r} (R213)")
    for v in ("0", "1", "4"):
        for path in ("/exposures", "/summary", "/deployments/d1"):
            expect(c.get(f"{path}?as_of={v}", OPS), 200, what=f"{path} as_of={v} (R213)")
    # D6: query 422 before the 404 of an unknown deployment_id filter
    expect(c.get("/exposures?deployment_id=nope&as_of=9", OPS), 422, "validation_failed", "D6 as_of before 404")
    expect(c.get("/exposures?deployment_id=nope&as_of=1", OPS), 404, "not_found", "valid as_of, unknown dep")
    expect(c.get("/exposures?deployment_id=nope&limit=0&as_of=1", OPS), 422, "validation_failed", "D6 limit")
    expect(c.get("/exposures?deployment_id=nope&ecosystem=npm&as_of=1", OPS), 422, "validation_failed", "D6 ecosystem")
    expect(c.get("/exposures?limit=0&as_of=-1", OPS), 422, "validation_failed", "limit and as_of both bad")
    # R218 / R33 / R34: auth before query validation; team may use as_of on its own data, summary ops only
    expect(c.get("/exposures?as_of=-1"), 401, "unauthenticated", "401 before 422")
    expect(c.get("/summary?as_of=-1", T1), 403, "forbidden", "403 before 422")
    expect(c.get("/summary?as_of=1", T1), 403, "forbidden", "summary ops only (R218)")
    r = c.get("/exposures?as_of=4", T1)
    expect(r, 200, what="team as_of on own exposures (R218)")
    check([e["deployment_id"] for e in r.json["exposures"]] == ["d1"], f"t1 sees d1 (R218): {r.json}")
    r = c.get("/exposures?as_of=4", T2)
    expect(r, 200)
    check(r.json["exposures"] == [], f"t2 sees none of t1's (R218): {r.json}")
    expect(c.get("/deployments/d1?as_of=4", T1), 200, what="team as_of on own deployment (R218)")
    r = c.get("/deployments/d1?as_of=4", T2)
    check(r.status in (403, 404), f"t2 reading d1 as_of is refused as without as_of: {r!r}")
    r0 = c.get("/deployments/d1", T2)
    check(r.status == r0.status, f"same refusal with and without as_of (R218): {r.status} vs {r0.status}")
    expect(c.get("/deployments/nope?as_of=1", OPS), 404, "not_found")
    # refused requests do not raise the as_of ceiling (R16/R213)
    w.release("libz", "1.0.0", day=9, status=409, code="already_released")
    expect(c.get("/summary?as_of=5", OPS), 422, "validation_failed", "refusal did not raise the highest accepted day")
    r = w.plan(6, 1)
    expect(c.get("/summary?as_of=6", OPS), 200, what="a plan is accepted: day 6 readable")


@test("R214", "R215", "R216", "R217", "R16")
def as_of_matches_live_reads_at_end_of_each_day(c, o):
    """Captures the live reads at the end of every day, then reads them back with as_of; also checks the model."""
    rnd = random.Random(o.seed + 31)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 2 + 1}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), 2))} for i in range(6)]
    w = W3(c, base_reset(deployments=deps))
    pkgs = ["pa", "pb", "pc", "pd"]
    for p in pkgs:
        w.releases(p, ["1.0.0", "1.1.0", "2.0.0"])
    w.release("pe", "1.0.0", requires=[rq("pa", None, "2.0.0"), rq("pb")])
    w.release("pe", "1.1.0", requires=[rq("pd", "1.1.0", None)])
    w.release("pe", "2.0.0", requires=[rq("pc")])
    captured = {}
    nadv = 0

    def capture(day):
        captured[day] = (s1.all_exposures(c, OPS), s1.summary(c),
                         {d["deployment_id"]: w.get_dep(d["deployment_id"]).json for d in deps},
                         s1.all_exposures(c, T1), s1.all_exposures(c, OPS, ecosystem="plain", deployment_id="dep2"))
    capture(0)
    for day in range(1, 16):
        for _ in range(rnd.randint(0, 4)):
            k = rnd.random()
            if k < 0.45:
                dep = rnd.choice(deps)["deployment_id"]
                ps = rnd.sample(pkgs + ["pe"], rnd.randint(0, 5))
                w.scan(dep, [(None, p, rnd.choice(["1.0.0", "1.1.0", "2.0.0"])) for p in ps], day)
            elif k < 0.65:
                nadv += 1
                w.advisory(f"ADV{nadv:02d}", rnd.choice(pkgs + ["pe"]),
                           [{"introduced": None, "fixed": rnd.choice(["1.1.0", "2.0.0", None])}],
                           sev=rnd.choice([10, 45, 75, 95]), day=day)
            elif k < 0.75 and w.m.advisories:
                aid = rnd.choice(sorted(w.m.advisories))
                if w.m.advisories[aid]["exploited_day"] is None:
                    w.exploit(aid, day)
            elif k < 0.9:
                dep = rnd.choice(deps)["deployment_id"]
                w.change(dep, day, criticality=rnd.randint(1, 5), windows=sorted(rnd.sample(range(7), 3)))
            else:
                if day not in w.m.plans:
                    w.carry_out(w.plan(day, rnd.choice([1, 2, 5])), day)
        # a refused request (stale) must not show in any day's history
        if w.m.day > 0:
            w.release("pa", "9.9.9", day=w.m.day - 1, status=409, code="stale_time")
        capture(day)
    top = w.m.day
    for d in range(0, top + 1):
        w.assert_matches(f"as_of {d}", as_of=d)
        if d in captured and captured[d][1]["day"] == d:   # else nothing was accepted on day d
            exps, summ, dp, t1, filt = captured[d]
            check(s1.all_exposures(c, OPS, as_of=d) == exps, f"as_of {d} exposures equal the live read then (R214/R215)")
            r = c.get(f"/summary?as_of={d}", OPS)
            check(r.json == summ, f"as_of {d} summary {r.json} equals the live summary then {summ} (R216)")
            for dep in dp:
                check(w.get_dep(dep, d).json == dp[dep], f"as_of {d} {dep} equals the live read then (R217)")
            check(s1.all_exposures(c, T1, as_of=d) == t1, f"as_of {d} team scope (R215/R218)")
            check(s1.all_exposures(c, OPS, ecosystem="plain", deployment_id="dep2", as_of=d) == filt,
                  f"as_of {d} filters apply (R215)")
        # pagination with as_of: limit 1 walks the same list
        if d % 5 == 0:
            check(s1.all_exposures(c, OPS, limit=1, as_of=d) == w.m.exposure_list(as_of=d), f"as_of {d} paged (R215)")


@test("R215", "R216", "R217", "R61")
def as_of_overdue_exploited_criticality_then(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.release("libz", "2.0.0")
    w.scan("d1", [(None, "libz", "1.0.0")], day=0)
    w.advisory("A", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=95, lik=10, day=1)   # fix_by 8
    w.change("d1", 3, criticality=5)
    w.exploit("A", 5)
    w.change("d1", 9, criticality=1, windows=[2])
    w.scan("d1", [(None, "libz", "2.0.0")], day=12)
    s = {d: c.get(f"/summary?as_of={d}", OPS).json for d in (0, 1, 4, 5, 8, 9, 11, 12)}
    want = {0: (0, 0, 0, 0), 1: (1, 0, 0, 3 * 95), 4: (1, 0, 0, 5 * 95), 5: (1, 0, 1, 5 * 95 * 10),
            8: (1, 0, 1, 5 * 95 * 10), 9: (1, 1, 1, 1 * 95 * 50), 11: (1, 1, 1, 95 * 50), 12: (0, 0, 0, 0)}
    for d, (n, od, ex, risk) in want.items():
        check(s[d] == {"day": d, "open_exposures": n, "overdue": od, "exploited_open": ex, "risk": risk},
              f"summary as_of {d}: {s[d]} want n={n} overdue={od} exploited={ex} risk={risk} (R216)")
    e = s1.all_exposures(c, OPS, as_of=8)[0]
    check(e["overdue"] is False and e["exploited"] is True and e["fix_by"] == 8 and e["opened_day"] == 1,
          f"as_of 8 exposure (R215): {e}")
    check(s1.all_exposures(c, OPS, as_of=9)[0]["overdue"] is True, "as_of 9 overdue (R215)")
    d = w.get_dep("d1", 4).json["deployment"]
    check(d["criticality"] == 5 and sorted(d["windows"]) == [0, 3] and d["last_scan_day"] == 0,
          f"deployment as_of 4 (R217): {d}")
    d = w.get_dep("d1", 11).json["deployment"]
    check(d["criticality"] == 1 and d["windows"] == [2] and d["packages"][0]["version"] == "1.0.0",
          f"deployment as_of 11 (R217): {d}")
    d = w.get_dep("d2", 12).json["deployment"]
    check(d["last_scan_day"] is None and d["packages"] == [], f"never scanned (R217): {d}")
    for x in range(13):
        w.assert_matches(f"as_of {x}", as_of=x)


# ================================================================ C. plans
def _s3_world(c, slots_eco=None, deps=None):
    deps = deps or [{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0]}]
    w = W3(c, base_reset(deployments=deps))
    e = slots_eco
    w.release("libz", "1.0.0", eco=e)
    w.release("api", "1.0.0", eco=e, requires=[rq("libz", None, "1.1.0")])
    w.release("worker", "1.0.0", eco=e, requires=[rq("libz", None, "1.1.0")])
    w.release("libz", "1.1.0", eco=e)
    w.release("libz", "2.0.0", eco=e)
    w.release("api", "2.0.0", eco=e, requires=[rq("libz", "1.1.0", None)])
    w.release("worker", "2.0.0", eco=e, requires=[rq("libz", "1.1.0", "2.0.0")])
    for d in deps:
        w.scan(d["deployment_id"], [(e, "libz", "1.0.0"), (e, "api", "1.0.0"), (e, "worker", "1.0.0")])
    w.advisory("A", "libz", [{"introduced": None, "fixed": "1.1.0"}], sev=80, eco=e, day=0)
    return w


@test("R209", "R210", "R211", "R212")
def s3_example_three_slots(c, o):
    for eco in (None, "wren"):
        w = _s3_world(c, eco)
        r = w.plan(7, 3)
        ups = sorted((u["package"], u["version"]) for u in r.json["plan"]["upgrades"])
        check(ups == [("api", "2.0.0"), ("libz", "1.1.0"), ("worker", "2.0.0")],
              f"S3 example with 3 slots ({eco or 'plain'}): the only legal closing set (R210): {ups}")
        w.carry_out(r, 7)
        check(w.exposures() == [], f"carried out together the exposure closes (R211): {w.exposures()}")


@test("R209", "R210", "R212")
def s3_example_two_slots(c, o):
    w = _s3_world(c)
    r = w.plan(7, 2)
    check(r.json["plan"]["upgrades"] == [], f"S3: with 2 slots no set fits and nothing else is legal: {r.json}")
    w = _s3_world(c, "wren")
    r = w.plan(7, 1)
    check(r.json["plan"]["upgrades"] == [], f"S3 wren, 1 slot: {r.json}")


@test("R210", "R117", "R118", "R119")
def s3_example_shared_slots(c, o):
    """Three deployments in wren: the same three moves share three slots across deployments."""
    deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 3, "windows": [0]} for i in range(3)]
    w = _s3_world(c, "wren", deps)
    r = w.plan(7, 3)
    n = len(r.json["plan"]["upgrades"])
    check(n in (3, 6, 9) and w.m.slots_used(r.json["plan"]["upgrades"]) == 3,
          f"whole closing sets sharing 3 wren slots (R210/R118): {r.json}")


@test("R209", "R212")
def rule3_of_and_on_requirements(c, o):
    w = W3(c, base_reset(deployments=[{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 3, "windows": [0]}
                                      for i in range(1, 6)]))
    w.releases("base", ["1.0.0", "1.5.0", "2.0.0"])
    w.release("app", "1.0.0", requires=[rq("base", None, "2.0.0")])
    w.release("needy", "1.0.0")
    w.release("needy", "2.0.0", requires=[rq("helper", "3.0.0", None)])     # requires a package d2 does not run
    w.release("helper", "1.0.0")
    w.release("helper", "3.0.0")
    w.release("broke", "1.0.0", requires=[rq("other", "5.0.0", None)])      # already broken, not involved
    w.release("other", "1.0.0")
    w.release("x", "1.0.0")
    w.release("x", "1.1.0")
    # d1/d5: base 2.0.0 would break app's requirement ON base; 1.5.0 closes AB legally
    w.scan("d1", [(None, "base", "1.0.0"), (None, "app", "1.0.0")])
    # d2: needy 2.0.0 requires helper which d2 does not run -> requirement OF it fails
    w.scan("d2", [(None, "needy", "1.0.0")])
    # d3: needy 2.0.0 + helper 3.0.0 together hold (R211)
    w.scan("d3", [(None, "needy", "1.0.0"), (None, "helper", "1.0.0")])
    # d4: an existing broken requirement not involving the upgraded package does not block
    w.scan("d4", [(None, "broke", "1.0.0"), (None, "other", "1.0.0"), (None, "x", "1.0.0")])
    # d5: base 1.5.0 closes without breaking app
    w.scan("d5", [(None, "base", "1.0.0"), (None, "app", "1.0.0")])
    w.advisory("AB", "base", [{"introduced": None, "fixed": "1.5.0"}], sev=90, day=0)
    w.advisory("AB2", "base", [{"introduced": "1.5.0", "fixed": "2.0.0"}], sev=10, day=0)
    w.advisory("AN", "needy", [{"introduced": None, "fixed": "2.0.0"}], sev=80, day=0)
    w.advisory("AX", "x", [{"introduced": None, "fixed": "1.1.0"}], sev=70, day=0)
    r = w.plan(7, 20)
    ups = {(u["deployment_id"], u["package"]): u["version"] for u in r.json["plan"]["upgrades"]}
    check(("d1", "base") not in ups or ups[("d1", "base")] == "1.5.0", f"d1 base never to 2.0.0 (R209 on): {ups}")
    check(ups.get(("d1", "base")) == "1.5.0", f"d1 base 1.5.0 closes AB legally (R210): {ups}")
    check(("d2", "needy") not in ups, f"d2 needy 2.0.0 breaks its own requirement (R209 of): {ups}")
    check(ups.get(("d3", "needy")) == "2.0.0" and ups.get(("d3", "helper")) == "3.0.0",
          f"d3 needs both moves together (R210/R211): {ups}")
    check(ups.get(("d4", "x")) == "1.1.0", f"d4 existing broken requirement does not block (R209): {ups}")
    check(ups.get(("d5", "base")) == "1.5.0", f"d5 base 1.5.0 (R210): {ups}")


@test("R211", "R209")
def requirements_checked_on_joint_result(c, o):
    """A move legal alone and a move legal alone that together break a requirement must not both be planned."""
    w = W3(c)
    w.release("a", "1.0.0", requires=[rq("b", None, "2.0.0")])
    w.release("a", "2.0.0", requires=[rq("b", None, "2.0.0")])
    w.release("b", "1.0.0")
    w.release("b", "2.0.0")
    w.release("b", "1.5.0")
    w.scan("d1", [(None, "a", "1.0.0"), (None, "b", "1.0.0")])
    w.advisory("AA", "a", [{"introduced": None, "fixed": "2.0.0"}], sev=50, day=0)
    w.advisory("AB", "b", [{"introduced": None, "fixed": "1.5.0"}], sev=60, day=0)
    r = w.plan(7, 2)
    ups = {u["package"]: u["version"] for u in r.json["plan"]["upgrades"]}
    check(ups == {"a": "2.0.0", "b": "1.5.0"}, f"joint result keeps b < 2.0.0 (R211/R210): {ups}")


@test("R212", "R125", "R127", "R123", "R117")
def earlier_rule3_limits_still_apply_to_sets(c, o):
    deps = [{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [1]},
            {"deployment_id": "d2", "team_id": "t1", "criticality": 3, "windows": [0]},
            {"deployment_id": "d3", "team_id": "t1", "criticality": 3, "windows": [0]}]
    w = _s3_world(c, None, deps)
    w.freeze("d2", 7, 7, 0)
    w.yank("worker", "2.0.0", day=0)
    w.release("worker", "2.1.0", day=0, requires=[rq("libz", "1.1.0", "1.2.0")])
    r = w.plan(7, 10)
    ups = sorted((u["deployment_id"], u["package"], u["version"]) for u in r.json["plan"]["upgrades"])
    check(ups == [("d3", "api", "2.0.0"), ("d3", "libz", "1.1.0"), ("d3", "worker", "2.1.0")],
          f"window/freeze/yank limits (R212): {ups}")


@test("R210", "R209", "R212", "R118", "R119")
def plans_random_with_requirements(c, o):
    """Random small fleets with requirements; every plan must satisfy the model's rule 3 and rule 4."""
    rnd = random.Random(o.seed + 7)
    for rnd_world in range(6):
        deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": rnd.randint(1, 5),
                 "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(4)]
        w = W3(c, base_reset(deployments=deps))
        eco = rnd.choice([None, "wren"])
        names = ["pa", "pb", "pc", "pd", "pe"]
        vers = ["1.0.0", "1.1.0", "2.0.0", "2.1.0"]
        for p in names:
            for v in vers:
                reqs = []
                for q in rnd.sample([n for n in names if n != p], rnd.randint(0, 2)):
                    lo, hi = sorted(rnd.sample(range(len(vers) + 1), 2))
                    reqs.append(rq(q, vers[lo] if lo < len(vers) and rnd.random() < 0.6 else None,
                                   vers[hi] if hi < len(vers) and rnd.random() < 0.7 else None))
                w.release(p, v, eco=eco, requires=reqs)
        for d in deps:
            w.scan(d["deployment_id"], [(eco, p, rnd.choice(vers[:2])) for p in rnd.sample(names, rnd.randint(2, 4))])
        for i, p in enumerate(names):
            w.advisory(f"A{i}", p, [{"introduced": None, "fixed": rnd.choice(vers[1:])}], eco=eco,
                       sev=rnd.randint(30, 100), day=0)
        day = 0
        for _ in range(4):
            day += 1
            r = w.plan(day, rnd.choice([1, 2, 3, 4, 8]))
            w.carry_out(r, day)
        w.assert_matches(f"world {rnd_world}")


@test("R213", "R214", "R32")
def as_of_after_reset(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.scan("d1", [(None, "libz", "1.0.0")], day=3)
    w.advisory("A", "libz", [{"introduced": None, "fixed": None}], day=5)
    w = W3(c)                                                  # reset: highest accepted day 0, history gone
    expect(c.get("/summary?as_of=1", OPS), 422, "validation_failed", "after reset only day 0 exists (R213/R32)")
    r = c.get("/summary?as_of=0", OPS)
    check(r.json == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0},
          f"day 0 after reset is empty, not the old day 0 (R214/R32): {r.json}")
    check(w.get_dep("d1", 0).json["deployment"]["last_scan_day"] is None, "old scans gone (R32)")


@test("R201", "R70", "R71", "R204")
def concurrent_same_key_release_with_requires(c, o):
    w = W3(c)
    body = {"ecosystem": "wren", "package": "app", "version": "1.0.0-rc.1", "day": 2, "requires": [rq("libz", "1.0.0", None)]}
    rs = parallel(30, lambda i: c.post("/releases", body, FEED, key="same-key"))
    check(all(r.status == 201 for r in rs) and len({r.text for r in rs}) == 1,
          f"30 concurrent repeats of one key: one release, the same answer (R70/R71): {sorted({(r.status, r.text) for r in rs})}")
    w.m.release("wren", "app", "1.0.0-rc.1", 2, body["requires"])
    check(rs[0].json == w.m.release_view("wren", "app", "1.0.0-rc.1", 2), f"record (R204): {rs[0].json}")
    other = dict(body, requires=[])
    r = c.post("/releases", other, FEED, key="same-key")
    expect(r, 409, what="same key, different body (R71)")
    rs = parallel(20, lambda i: c.post("/releases", dict(body, version=f"1.0.{i}"), FEED))
    check(all(r.status == 201 for r in rs), "20 distinct concurrent releases with requires")
    r = c.post("/releases", dict(body, version="1.0.0-rc.1"), FEED)
    expect(r, 409, "already_released")


@test("R214", "R222", "R13", "R73")
def sigkill_keeps_history_and_requires(c, o):
    if not o.restart_cmd:
        raise Skip("needs --restart-cmd")
    w = W3(c)
    w.release("libz", "1.0.0")
    w.release("api", "1.0.0", requires=[rq("libz", None, "2.0.0")])
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "1.0.0")], day=1)
    w.advisory("A", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=95, day=2)
    w.change("d1", 3, criticality=1, windows=[4])
    w.release("libz", "2.0.0", day=4)
    k = c.post("/releases", {"package": "api", "version": "2.0.0", "day": 4, "requires": [rq("libz", "2.0.0", None)]},
               FEED, key="kill-k")
    expect(k, 201)
    w.m.release("plain", "api", "2.0.0", 4, [rq("libz", "2.0.0", None)])
    w.m.snap()
    before = [(s1.all_exposures(c, OPS, as_of=d), c.get(f"/summary?as_of={d}", OPS).json,
               c.get(f"/deployments/d1?as_of={d}", OPS).json) for d in range(5)]
    s1.restart(c, o)
    after = [(s1.all_exposures(c, OPS, as_of=d), c.get(f"/summary?as_of={d}", OPS).json,
              c.get(f"/deployments/d1?as_of={d}", OPS).json) for d in range(5)]
    check(before == after, "as_of history survives SIGKILL (R13/R214)")
    r = c.post("/releases", {"package": "api", "version": "2.0.0", "day": 4, "requires": [rq("libz", "2.0.0", None)]},
               FEED, key="kill-k")
    check(r.status == 201 and r.json == k.json, f"replay after SIGKILL (R73): {r!r}")
    r = w.plan(11, 5)                       # requires survived the restart: the set must move both
    ups = sorted((u["package"], u["version"]) for u in r.json["plan"]["upgrades"])
    check(ups == [("api", "2.0.0"), ("libz", "2.0.0")], f"requires survive restart (R13): {ups}")
    for d in range(12):
        w.assert_matches(f"after restart as_of {d}", as_of=d)


@test("R205", "R207", "R209", "R210", "R212", "R214", "R215", "R216", "R217", "R118", "R123", "R127")
def random_walk_stage3_vs_model(c, o):
    rnd = random.Random(o.seed * 101)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 2 + 1}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(2, 5)))} for i in range(6)]
    w = W3(c, base_reset(deployments=deps))
    vers = {"plain": ["1.0.0", "1.1.0", "2.0.0", "2.1.0"], "wren": ["1.0.0-rc.1", "1.0.0", "1.1.0", "2.0.0"],
            "heron": ["1.0", "1.1rc1", "1.1", "2.0"], "crane": ["1.0~rc1", "1.0", "1.0-1", "2.0"]}
    names = ["pa", "pb", "pc", "pd"]
    released = {}
    day, nadv = 0, 0
    for step in range(260):
        if rnd.random() < 0.12:
            day += 1
        eco = rnd.choice(["plain", "wren", "heron", "crane"])
        pkg = rnd.choice(names)
        k = rnd.random()
        if k < 0.25:
            v = rnd.choice(vers[eco])
            if w.m.released_as(eco, pkg, v) is not None:
                continue
            reqs = []
            for q in rnd.sample([n for n in names if n != pkg], rnd.randint(0, 2)):
                a, b = sorted(rnd.sample(range(5), 2))
                reqs.append(rq(q, vers[eco][a] if a < 4 and rnd.random() < 0.5 else None,
                               vers[eco][b] if b < 4 and rnd.random() < 0.6 else None))
            w.release(pkg, v, day, eco, requires=reqs)
            released.setdefault((eco, pkg), []).append(v)
        elif k < 0.37:
            a, b = sorted(rnd.sample(range(4), 2))
            nadv += 1
            w.advisory(f"ADV{nadv:03d}", pkg, [{"introduced": None if rnd.random() < 0.5 else vers[eco][a],
                                                "fixed": vers[eco][b]}], eco=eco, sev=rnd.randint(0, 100), day=day)
        elif k < 0.40 and released.get((eco, pkg)):
            v = rnd.choice(released[(eco, pkg)])
            if (eco, pkg, w.m.released_as(eco, pkg, v)) not in w.m.yanked:
                w.yank(pkg, v, day, eco)
        elif k < 0.43:
            frm = day + rnd.randint(0, 3)
            w.freeze(rnd.choice(deps)["deployment_id"], frm, frm + rnd.randint(0, 2), day)
        elif k < 0.46 and w.m.advisories:
            aid = rnd.choice(sorted(w.m.advisories))
            if w.m.advisories[aid]["exploited_day"] is None:
                w.exploit(aid, day)
        elif k < 0.50:
            w.change(rnd.choice(deps)["deployment_id"], day, criticality=rnd.randint(1, 5))
        elif k < 0.80:
            e2 = rnd.choice(["plain", "wren"])
            pk = [(e2, p, rnd.choice(released[(e2, p)])) for p in rnd.sample(names, rnd.randint(1, 4))
                  if released.get((e2, p))]
            w.scan(rnd.choice(deps)["deployment_id"], pk, day)
        else:
            if day in w.m.plans:
                day += 1
            w.carry_out(w.plan(day, rnd.choice([1, 2, 3, 5, 9])), day)
        if step % 40 == 39:
            w.assert_matches(f"step {step} seed {o.seed}")
            d = rnd.randint(0, w.m.day)
            w.assert_matches(f"step {step} seed {o.seed} as_of {d}", as_of=d)
    for d in range(w.m.day + 1):
        w.assert_matches(f"end as_of {d}", as_of=d)


@test("R223", "R209", "R210", "R212", needs="baseline_url")
def baseline_policy_matches_model(c, o):
    """Against a build started with POLICY=baseline: every plan equals the examiner's R223 starting policy.
    Ties among fewest-upgrade sets are broken by package then oldest version in the model; worlds here
    are drawn so that such ties are rare, and any difference is printed in full for a spec reading."""
    cb = Client(o.baseline_url)
    rnd = random.Random(o.seed * 7919)
    diffs = []
    for world in range(8):
        deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": rnd.randint(1, 5),
                 "windows": sorted(rnd.sample(range(7), rnd.randint(3, 7)))} for i in range(5)]
        w = W3(cb, base_reset(deployments=deps))
        eco = rnd.choice([None, "wren"])
        names = ["pa", "pb", "pc", "pd", "pe"]
        vers = ["1.0.0", "1.1.0", "2.0.0", "2.1.0"]
        for p in names:
            for v in vers:
                reqs = []
                for q in rnd.sample([n for n in names if n != p], rnd.randint(0, 2)):
                    lo, hi = sorted(rnd.sample(range(len(vers) + 1), 2))
                    reqs.append(rq(q, vers[lo] if lo < len(vers) and rnd.random() < 0.6 else None,
                                   vers[hi] if hi < len(vers) and rnd.random() < 0.7 else None))
                w.release(p, v, eco=eco, requires=reqs)
        for d in deps:
            w.scan(d["deployment_id"], [(eco, p, rnd.choice(vers[:2])) for p in rnd.sample(names, rnd.randint(2, 5))])
        for i, p in enumerate(names):
            w.advisory(f"A{i}", p, [{"introduced": None, "fixed": rnd.choice(vers[1:])}], eco=eco,
                       sev=rnd.randint(30, 100), lik=rnd.randint(1, 50), day=0)
        for day in range(1, 6):
            slots = rnd.choice([1, 2, 3, 4, 8])
            want = w.m.starting_policy(day, slots)
            r = w.plan(day, slots)
            got = r.json["plan"]["upgrades"]
            if sorted(map(json.dumps, got)) != sorted(map(json.dumps, want)):
                diffs.append(f"world {world} day {day} slots {slots}:\n   product {got}\n   model   {want}")
            w.carry_out(r, day)
    check(not diffs, f"POLICY=baseline plans differ from the R223 model in {len(diffs)} plans:\n " + "\n ".join(diffs[:4]))


# ================================================================ E. export / import
@test("R222", "R74", "R75", "R76")
def stage3_roundtrip_keeps_requires_and_history(c, o):
    w = W3(c)
    w.release("libz", "1.0.0")
    w.release("api", "1.0.0", requires=[rq("libz", None, "2.0.0")])
    w.release("libz", "2.0.0", day=1)
    w.scan("d1", [(None, "libz", "1.0.0"), (None, "api", "1.0.0")], day=1)
    w.advisory("A", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=95, day=2)
    w.change("d1", 3, criticality=1)
    w.exploit("A", 4)
    k = c.post("/releases", {"package": "api", "version": "2.0.0", "day": 4, "requires": [rq("libz", "2.0.0", None)]},
               FEED, key="rel3-k")
    expect(k, 201)
    w.m.release("plain", "api", "2.0.0", 4, [rq("libz", "2.0.0", None)])

    def observe():
        return [(s1.all_exposures(c, OPS, as_of=d), c.get(f"/summary?as_of={d}", OPS).json,
                 c.get(f"/deployments/d1?as_of={d}", OPS).json) for d in range(0, 5)]
    before = observe()
    e = c.get("/_test/export")
    expect(e, 200)
    W3(c)
    expect(c.post("/_test/import", raw=e.text), 204, what="stage-3 import")
    check(observe() == before, "as_of history survives export/import (R222)")
    r = c.post("/releases", {"package": "api", "version": "2.0.0", "day": 4, "requires": [rq("libz", "2.0.0", None)]},
               FEED, key="rel3-k")
    check(r.status == 201 and r.json == k.json, f"replay keeps the record with requires (R222/R70): {r!r}")
    r = w.plan(7, 3)                         # requires survived: api 2.0.0 needs libz 2.0.0 together
    ups = sorted((u["package"], u["version"]) for u in r.json["plan"]["upgrades"])
    check(ups == [("api", "2.0.0"), ("libz", "2.0.0")],
          f"requires survived import (R222): {ups}")
    after = (s1.all_exposures(c, OPS), s1.summary(c))
    for doc in ["{}", "[]", "null", json.dumps({"format": "stage-3"}), json.dumps(base_reset()), e.text[: len(e.text) // 2]]:
        expect(c.post("/_test/import", raw=doc), 422, "validation_failed", f"foreign import {doc[:30]!r} (R222)")
    check((s1.all_exposures(c, OPS), s1.summary(c)) == after, "foreign imports changed nothing (R222)")


STAGE2_SCRIPT = [
    ("/releases", FEED, {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 0}),
    ("/releases", FEED, {"ecosystem": "wren", "package": "libz", "version": "1.1.0", "day": 0}),
    ("/releases", FEED, {"ecosystem": "heron", "package": "app", "version": "1.0", "day": 1}),
    ("/releases", FEED, {"package": "tool", "version": "0.1.0", "day": 1}),
    ("/deployments/d1/scans", SCAN, {"day": 1, "packages": [{"ecosystem": "wren", "package": "libz", "version": "1.0.0"},
                                                            {"ecosystem": "heron", "package": "app", "version": "1.0.0"},
                                                            {"package": "tool", "version": "0.1.0"}]}),
    ("/advisories", FEED, {"advisory_id": "W1", "ecosystem": "wren", "package": "libz",
                           "ranges": [{"introduced": None, "fixed": "1.1.0"}], "severity": 95, "likelihood": 300, "day": 2}),
    ("/advisories", FEED, {"advisory_id": "H1", "ecosystem": "heron", "package": "app",
                           "ranges": [{"introduced": None, "fixed": None}], "severity": 40, "likelihood": 3, "day": 3}),
    ("/yanks", FEED, {"ecosystem": "wren", "package": "libz", "version": "1.1.0", "day": 3}),
    ("/freezes", OPS, {"deployment_id": "d3", "from": 20, "until": 30, "day": 3}),           # future bound > day
    ("/deployments/d3/changes", OPS, {"day": 4, "criticality": 4}),
    ("/plans", OPS, {"day": 4, "slots": 2}),
    ("/releases", FEED, {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 4}),   # refusal 409
    ("/deployments/d2/scans", SCAN, {"day": 9, "packages": []}),                                # 200, day 9
    ("/releases", FEED, {"package": "tool", "version": "0.2.0", "day": 2}),                     # refusal stale
]


def _takeover(c, other, script, o):
    expect(other.post("/_test/reset", base_reset()), 204, what="old service reset")
    firsts = [other.post(p, b, tok, key=f"tk-{i}") for i, (p, tok, b) in enumerate(script)]
    old = (s1.all_exposures(other, OPS), s1.summary(other))
    e = other.get("/_test/export")
    expect(e, 200, what="old export")
    W3(c, base_reset(teams=[{"team_id": "t1", "token": "x1"}, {"team_id": "t2", "token": "x2"}],
                     feed_token="xf", scanner_token="xs", ops_token="xo"))
    expect(c.post("/_test/import", raw=e.text), 204, what="stage-3 import of an older export (R220/D7)")
    for i, (p, tok, b) in enumerate(script):
        r = c.post(p, b, tok, key=f"tk-{i}")
        check(r.status == firsts[i].status and r.json == firsts[i].json,
              f"replay of pre-export response {p} key tk-{i} must be exactly the old answer (R220/R204):\n"
              f" old {firsts[i]!r}\n new {r!r}")
    return firsts, old, e


@test("R220", "R221", "R204", "R16", needs="stage2_url")
def import_stage2_export(c, o):
    c2 = Client(o.stage2_url)
    firsts, old, e = _takeover(c, c2, STAGE2_SCRIPT, o)
    check(firsts[11].status == 409 and firsts[13].status == 409 and firsts[12].status == 200, "fixture as intended")
    got = s1.all_exposures(c, OPS)
    check([{k: v for k, v in x.items() if k != "via"} for x in got] == old[0],
          f"exposures continue (R220):\n got {got}\n old {old[0]}")
    check(all(x["via"] == [x["package"]] for x in got), f"imported releases require nothing: via is self (R220): {got}")
    check(s1.summary(c) == old[1], f"summary continues: {s1.summary(c)} vs {old[1]}")
    # R221: floor is the highest accepted day (9), not the freeze bound (30) nor refusals
    for d in (0, 4, 8):
        for path in ("/exposures", "/summary", "/deployments/d1"):
            expect(c.get(f"{path}?as_of={d}", OPS), 422, "validation_failed", f"{path} as_of {d} below floor (R221)")
    for path in ("/exposures", "/summary", "/deployments/d1"):
        expect(c.get(f"{path}?as_of=9", OPS), 200, what=f"{path} as_of 9 = floor (R221)")
    expect(c.get("/summary?as_of=10", OPS), 422, "validation_failed", "above highest accepted day")
    d1 = c.get("/deployments/d1?as_of=9", OPS).json["deployment"]
    check(sorted(p["ecosystem"] for p in d1["packages"]) == ["heron", "plain", "wren"], f"ecosystems kept (R220): {d1}")
    # quarter continues; new releases carry requires
    expect(c.post("/releases", {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 9}, FEED), 409,
           "already_released")
    expect(c.post("/releases", {"package": "tool", "version": "0.1.5", "day": 8}, FEED), 409, "stale_time")
    expect(c.post("/plans", {"day": 4, "slots": 1}, OPS), 409, what="old plan day kept")
    r = c.post("/releases", {"ecosystem": "wren", "package": "libz", "version": "1.2.0", "day": 10,
                             "requires": [rq("app2")]}, FEED)
    expect(r, 201)
    check(r.json["release"]["requires"] == [rq("app2")], f"new release keeps requires: {r.json}")
    expect(c.get("/summary?as_of=10", OPS), 200, what="as_of follows the quarter")
    # R221: the floor persists across a stage-3 export/import (and restart, when --restart-cmd is given)
    e3 = c.get("/_test/export")
    expect(e3, 200)
    W3(c)
    expect(c.post("/_test/import", raw=e3.text), 204)
    expect(c.get("/summary?as_of=8", OPS), 422, "validation_failed", "floor survives stage-3 export/import (R221)")
    expect(c.get("/summary?as_of=9", OPS), 200, what="floor survives (R221)")
    if o.restart_cmd:
        s1.restart(c, o)
        expect(c.get("/summary?as_of=8", OPS), 422, "validation_failed", "floor survives restart (R221)")
        expect(c.get("/summary?as_of=10", OPS), 200, what="history survives restart (R73/R221)")


STAGE1_SCRIPT = [(p, tok, b) for (_m, p, tok, b) in s2.STAGE1_SCRIPT]


@test("D7", "R221", "R220", needs="stage1_url")
def import_stage1_export(c, o):
    c1 = Client(o.stage1_url)
    firsts, old, e = _takeover(c, c1, STAGE1_SCRIPT, o)
    got = s1.all_exposures(c, OPS)
    check(all(x["ecosystem"] == "plain" and x["via"] == [x["package"]] for x in got), f"plain, nothing required (D7): {got}")
    top = max(b["day"] for (_p, _t, b), r in zip(STAGE1_SCRIPT, firsts) if r.status in (200, 201))
    expect(c.get(f"/summary?as_of={top - 1}", OPS), 422, "validation_failed", f"D7 floor {top}")
    expect(c.get(f"/summary?as_of={top}", OPS), 200, what="D7 floor")


# ================================================================ volume
@test("R219", "R12", slow=True)
def as_of_reads_at_full_volume(c, o):
    rnd = random.Random(11)
    teams = [{"team_id": f"team{i:02d}", "token": f"tok-v3-{i}"} for i in range(20)]
    deps = [{"deployment_id": f"dep{i:03d}", "team_id": f"team{i % 20:02d}", "criticality": 1 + i % 5,
             "windows": sorted(rnd.sample(range(7), 2))} for i in range(300)]
    W3(c, base_reset(teams=teams, deployments=deps))
    pkgs = [f"pkg{i:03d}" for i in range(100)]

    def rel(pv):
        p, j = pv
        i = int(p[3:])
        reqs = [rq(pkgs[(i + 1) % 100], None, None), rq(pkgs[(i + 7) % 100], "1.0.0", None)] if j % 3 == 0 else []
        return c.post("/releases", {"package": p, "version": f"1.{j}.0", "day": 0, "requires": reqs}, FEED)
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(rel, [(p, j) for p in pkgs for j in range(30)]))
    check(all(r.status == 201 for r in rs), "3000 releases")
    lows = [rnd.randint(0, 20) for _ in range(600)]

    def adv(i):
        return c.post("/advisories", {"advisory_id": f"V{i:03d}", "package": pkgs[i % 100],
                                      "ranges": [{"introduced": f"1.{lows[i]}.0", "fixed": f"1.{lows[i] + 6}.0"}],
                                      "severity": (i * 37) % 101, "likelihood": (i * 13) % 1001, "day": i * 60 // 600}, FEED)
    rs = [adv(i) for i in range(600)]                                  # sequential: days rise 0..59
    check(all(r.status == 201 for r in rs), "advisories")
    t_scan = []
    for day in range(60, 181, 30):
        sc = [[(p, rnd.randint(0, 12)) for p in rnd.sample(pkgs, 30)] for _ in range(300)]

        def scan(i):
            return c.post(f"/deployments/dep{i:03d}/scans",
                          {"day": day, "packages": [{"package": p, "version": f"1.{v}.0"} for p, v in sc[i]]}, SCAN)
        with cf.ThreadPoolExecutor(16) as ex:
            rs = list(ex.map(scan, range(300)))
        check(all(r.status == 200 for r in rs), "scans")
        t_scan.append(max(r.elapsed for r in rs))
    queries = []
    for i in range(50):
        d = rnd.randint(0, 180)
        k = i % 5
        if k == 0:
            queries.append((f"/exposures?limit=500&as_of={d}", OPS))
        elif k == 1:
            queries.append((f"/summary?as_of={d}", OPS))
        elif k == 2:
            queries.append((f"/deployments/dep{rnd.randint(0, 299):03d}?as_of={d}", OPS))
        elif k == 3:
            queries.append((f"/exposures?limit=500&after=dep150/V300&as_of={d}", OPS))
        else:
            t = rnd.randint(0, 19)
            queries.append((f"/exposures?limit=500&as_of={d}", f"tok-v3-{t}"))
    r = c.post("/plans", {"day": 180, "slots": 1000}, OPS)
    expect(r, 201)
    check(r.elapsed < 1.0, f"plan with requirements at full volume {r.elapsed:.3f}s (R224/R12)")
    rs = parallel(50, lambda i: c.get(*queries[i]))
    check(all(r.status == 200 for r in rs), f"as_of reads: {[r.status for r in rs if r.status != 200][:5]}")
    slow = sorted(((round(r.elapsed, 3), q[0]) for r, q in zip(rs, queries) if r.elapsed > 1.0), reverse=True)
    check(not slow, f"as_of reads over 1 s with 50 in flight (R219): {slow[:5]}")
    print(f"      R219: 50 concurrent as_of reads, slowest {max(r.elapsed for r in rs):.3f}s; slowest scan {max(t_scan):.3f}s")


# ================================================================ runner
class NormClient3(Client):
    """For running the stage-1/2 suites against stage 3: drop the fields stage 3 adds (tested here)."""

    def __init__(self, base, strip_plain=False):
        super().__init__(base)
        self.strip_plain = strip_plain

    def request(self, *a, **kw):
        r = super().request(*a, **kw)
        if r.json is not None:
            r.json = _strip3(r.json)
            if self.strip_plain:
                r.json = s2._strip(r.json)
        return r


def _strip3(x):
    if isinstance(x, dict):
        y = {k: _strip3(v) for k, v in x.items()}
        if "advisory_id" in y and "deployment_id" in y and isinstance(y.get("via"), list):
            del y["via"]
        if isinstance(y.get("release"), dict) and y["release"].get("requires") == []:
            del y["release"]["requires"]
        return y
    if isinstance(x, list):
        return [_strip3(v) for v in x]
    return x


def run(tests, c, o, label, res):
    return s2.run(tests, c, o, label, res)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--stage1-url", default=None, help="a running stage-1/ 09a4835 service (D7, and stage-2 R128)")
    ap.add_argument("--stage2-url", default=None, help="a running stage-2/ b0f0b12 service (R220)")
    ap.add_argument("--stage1-tests", action="store_true")
    ap.add_argument("--stage2-tests", action="store_true")
    ap.add_argument("--baseline-url", default=None, help="the product started with POLICY=baseline (R223)")
    ap.add_argument("--restart-cmd", default=None)
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("-k", action="append", default=[])
    ap.add_argument("--skip-slow", action="store_true")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--list", action="store_true")
    o = ap.parse_args()
    o.url = o.url.rstrip("/")
    if o.list:
        cov = {}
        for t in TESTS:
            for r in t["reqs"]:
                cov.setdefault(r, []).append(t["name"])
        for r in [f"R{n}" for n in range(201, 225)] + ["D6", "D7", "D8"]:
            print(f"{r:5s} {', '.join(cov.get(r, [])) or '-- ' + NOTES.get(r, 'NOT COVERED')}")
        return 0
    sel = lambda ts: [t for t in ts if not o.k or any(k in t["name"] or k in t["reqs"] for k in o.k)]
    res = []
    c = Client(o.url)
    if c.wait_healthy(60) is None:
        print("service not healthy")
        return 2
    run([t for t in sel(TESTS) if not (o.skip_slow and t["slow"])], c, o, "", res)
    clients = [c]
    if o.stage2_tests:
        c2 = NormClient3(o.url)
        clients.append(c2)
        run([t for t in sel(s2.TESTS)], c2, o, "stage2/", res)
    if o.stage1_tests:
        c1 = NormClient3(o.url, strip_plain=True)
        clients.append(c1)
        run([t for t in sel(s1.TESTS) if not (o.skip_slow and t["slow"])], c1, o, "stage1/", res)
    lat = sorted(((el, m, p) for cl in clients for el, m, p in cl.latencies if not p.startswith("/_test/")), reverse=True)
    over = [x for x in lat if x[0] > 1.0]
    print(f"\nrequests: {sum(len(cl.latencies) for cl in clients)}; slowest: " +
          ", ".join(f"{m} {p.split('?')[0]} {el:.3f}s" for el, m, p in lat[:3]))
    cnt = {s: sum(1 for r in res if r[2] == s) for s in ("PASS", "FAIL", "ERROR", "SKIP")}
    print("  ".join(f"{k} {v}" for k, v in cnt.items()))
    bad = sorted({r for _, t, st, _ in res if st in ("FAIL", "ERROR") for r in t["reqs"]})
    if bad:
        print("ledger numbers with a failing test: " + " ".join(bad))
    if over:
        print(f"R224/R12: {len(over)} requests over 1 s")
    return 1 if cnt["FAIL"] or cnt["ERROR"] or over else 0


NOTES = {
    "R223": "with --baseline-url; score3.py uses the baseline build as the zero mark.",
    "R224": "score3.py plays world_3.make_quarter(seed, profile=...) for every profile against two builds.",
}

if __name__ == "__main__":
    sys.exit(main())
