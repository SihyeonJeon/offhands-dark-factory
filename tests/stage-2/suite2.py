#!/usr/bin/env python3
"""Examiner's independent black-box suite for Exposure stage 2.

Written from spec/stage-2.md, spec/stage-1.md and ledger/stage-2.md only. Each test names the
ledger numbers it checks (R101..R141, D3..D5). The stage-1 suite (tests/stage-1/suite.py) is
also run, unchanged, against the stage-2 service with --stage1-tests: every stage-1 rule still
applies, and plain-ecosystem fields that stage 2 adds are stripped before stage-1 comparisons
(R103 itself is tested here).

    python3 suite2.py --url http://127.0.0.1:8080
    python3 suite2.py --url URL --stage1-tests --restart-cmd "docker kill -s KILL c && docker start c"
    python3 suite2.py --url URL --stage1-url http://127.0.0.1:8081    # R128 with a running stage-1/ 09a4835
    <venv>/bin/python suite2.py --url URL -k dashboard                 # browser tests need playwright + chrome

Dashboard tests use Playwright (starfield-buildathon-2026/.venv) driving /usr/bin/google-chrome;
without playwright they are skipped, not passed.
"""
import argparse
import json
import os
import random
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "stage-1"))
sys.path.insert(0, HERE)

import suite as s1                          # noqa: E402  (stage-1 suite, reused helpers and tests)
from client import Client, Resp             # noqa: E402
from model2 import Model2, vcmp, ECOSYSTEMS  # noqa: E402

check, expect, Fail, Skip, parallel = s1.check, s1.expect, s1.Fail, s1.Skip, s1.parallel
FEED, SCAN, OPS, T1, T2 = s1.FEED, s1.SCAN, s1.OPS, s1.T1, s1.T2
base_reset = s1.base_reset

TESTS = []


def test(*reqs, slow=False, browser=False, needs=None):
    def deco(f):
        TESTS.append({"name": f.__name__, "reqs": reqs, "fn": f, "slow": slow, "browser": browser, "needs": needs})
        return f
    return deco


ANY = object()


class W2:
    def __init__(self, c, reset=None):
        self.c = c
        self.reset_body = reset or base_reset()
        expect(c.post("/_test/reset", self.reset_body), 204, what="reset")
        self.m = Model2(self.reset_body)

    @staticmethod
    def _eco(body, eco):
        if eco is not None:
            body["ecosystem"] = eco
        return body

    def release(self, pkg, ver, day=0, eco=None, status=201, code=None, key=None):
        kw = {} if key is None else {"key": key}
        r = self.c.post("/releases", self._eco({"package": pkg, "version": ver, "day": day}, eco), FEED, **kw)
        expect(r, status, code, f"release {eco} {pkg} {ver}")
        if status == 201:
            self.m.release(eco or "plain", pkg, ver, day)
            want = self.m.release_view(eco or "plain", pkg, ver, day)
            check(r.json == want, f"release answer (R103/R110): got {r.json} want {want}")
        return r

    def releases(self, pkg, vers, day=0, eco=None):
        for v in vers:
            self.release(pkg, v, day, eco)

    def yank(self, pkg, ver, day=0, eco=None, status=200, code=None, released_as=None):
        r = self.c.post("/yanks", self._eco({"package": pkg, "version": ver, "day": day}, eco), FEED)
        expect(r, status, code, f"yank {eco} {pkg} {ver}")
        if status == 200:
            rel = self.m.released_as(eco or "plain", pkg, ver)
            self.m.yank(eco or "plain", pkg, ver, day)
            want = {"yank": {"ecosystem": eco or "plain", "package": pkg, "version": rel, "day": day}}
            check(r.json == want, f"yank answer names the release as released (R120): got {r.json} want {want}")
        return r

    def advisory(self, aid, pkg, ranges, sev=50, lik=100, day=0, eco=None, status=201, code=None):
        body = self._eco({"advisory_id": aid, "package": pkg, "ranges": ranges, "severity": sev,
                          "likelihood": lik, "day": day}, eco)
        r = self.c.post("/advisories", body, FEED)
        expect(r, status, code, f"advisory {aid} {eco} {pkg} {ranges}")
        if status == 201:
            self.m.publish(aid, eco or "plain", pkg, ranges, sev, lik, day)
            check(r.json == {"advisory": self.m.advisory_view(aid)},
                  f"advisory answer (R103/R110): got {r.json} want {self.m.advisory_view(aid)}")
        return r

    def exploit(self, aid, day):
        expect(self.c.post(f"/advisories/{aid}/exploited", {"day": day}, FEED), 200)
        self.m.exploit(aid, day)

    def scan(self, dep, pkgs, day=0, status=200, code=None):
        """pkgs: list of (eco or None, package, version)."""
        lst = []
        for eco, p, v in pkgs:
            e = {"package": p, "version": v}
            if eco is not None:
                e["ecosystem"] = eco
            lst.append(e)
        r = self.c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN)
        expect(r, status, code, f"scan {dep} {pkgs}")
        if status == 200:
            self.m.scan(dep, lst, day)
            check_dep(r.json, self.m.deployment_view(dep), f"scan answer {dep} (R103/R104/R110)")
        return r

    def change(self, dep, day, **kw):
        expect(self.c.post(f"/deployments/{dep}/changes", dict(kw, day=day), OPS), 200)
        self.m.change(dep, day, kw.get("criticality"), kw.get("windows"))

    def freeze(self, dep, frm, until, day, token=OPS, status=201, code=None):
        body = {"deployment_id": dep, "from": frm, "until": until, "day": day}
        r = self.c.post("/freezes", body, token)
        expect(r, status, code, f"freeze {body}")
        if status == 201:
            check(r.json == {"freeze": body}, f"freeze answer (R125): {r!r}")
            self.m.freeze(dep, frm, until, day)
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
                  f"upgrade fields (R103): {u}")
        errs = self.m.check_plan(day, slots, p["upgrades"])
        check(not errs, f"plan day {day} slots {slots} breaks S2 rule 3/4 (R117-R119/R123/R127): {errs}\n plan={p['upgrades']}")
        for u in p["upgrades"]:
            rel = self.m.released_as(u["ecosystem"], u["package"], u["version"])
            check(u["version"] == rel, f"upgrade names the release as released (R110/R140): {u} vs released {rel!r}")
        self.m.plans[day] = p
        self.m.advance(day)
        return r

    def exposures(self, token=OPS, **q):
        return s1.all_exposures(self.c, token, **q)

    def assert_matches(self, what=""):
        got = self.exposures()
        want = self.m.exposure_list()
        check(got == want, f"{what}: exposures differ from model (R2/R101/R103/R109):\n got  {got}\n want {want}")
        s = s1.summary(self.c)
        check(s == self.m.summary(), f"{what}: summary {s} want {self.m.summary()}")
        for dep in self.m.deps:
            r = self.c.get(f"/deployments/{dep}", OPS)
            expect(r, 200)
            check_dep(r.json, self.m.deployment_view(dep), f"{what}: GET /deployments/{dep}")


def check_dep(got, want, what):
    check(isinstance(got, dict) and isinstance(got.get("deployment"), dict), f"{what}: {got}")
    g, w = dict(got["deployment"]), dict(want)
    g["windows"] = sorted(g.get("windows") or [])
    w["windows"] = sorted(w["windows"])
    check(g == w, f"{what}:\n got  {got['deployment']}\n want {want}")


# ================================================================ ecosystems
BAD_ECOS = [None, "", "Plain", "PLAIN", "npm", "pypi", "deb", 5, True, ["plain"], {"x": 1}, " plain", "plain "]


@test("R102", "R105", "R26")
def ecosystem_value_validation(c, o):
    w = W2(c)
    w.release("libz", "1.0.0")
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}])
    for e in BAD_ECOS:
        expect(c.post("/releases", {"ecosystem": e, "package": "libz", "version": "2.0.0", "day": 0}, FEED), 422,
               "validation_failed", f"release ecosystem {e!r}")
        expect(c.post("/advisories", {"ecosystem": e, "advisory_id": "B", "package": "libz",
                                      "ranges": [{"introduced": None, "fixed": None}], "severity": 1, "likelihood": 1,
                                      "day": 0}, FEED), 422, "validation_failed", f"advisory ecosystem {e!r}")
        expect(c.post("/deployments/d1/scans", {"day": 0, "packages": [{"ecosystem": e, "package": "libz",
                                                                       "version": "1.0.0"}]}, SCAN),
               422, "validation_failed", f"scan entry ecosystem {e!r}")
        expect(c.post("/yanks", {"ecosystem": e, "package": "libz", "version": "1.0.0", "day": 0}, FEED), 422,
               "validation_failed", f"yank ecosystem {e!r}")
    for q in ["ecosystem=npm", "ecosystem=Plain", "ecosystem=", "ecosystem=plain%20"]:
        expect(c.get("/exposures?" + q, OPS), 422, "validation_failed", f"/exposures?{q}")
    for e in ECOSYSTEMS:
        expect(c.get("/exposures?ecosystem=" + e, OPS), 200, what=f"ecosystem filter {e}")
    w.assert_matches("refusals changed nothing")


@test("R101", "R102", "R103", "R104", "R109")
def same_name_distinct_packages(c, o):
    w = W2(c)
    w.release("libz", "1.0.0")                       # plain by default
    w.release("libz", "1.0.0", eco="plain", status=409, code="already_released")
    w.release("libz", "1.0.0", eco="wren")
    w.release("libz", "1.0", eco="heron")
    w.release("libz", "1.0", eco="crane")
    w.release("libz", "1.0.0", eco="heron", status=409, code="already_released")   # 1.0 == 1.0.0 in heron
    w.release("libz", "1.0-0", eco="crane", status=409, code="already_released")   # revision 0
    w.release("liba", "1.0", eco="heron")
    w.scan("d1", [("wren", "libz", "1.0.0"), ("crane", "libz", "1.0"), (None, "libz", "1.0.0"),
                  ("heron", "libz", "1.0"), ("heron", "liba", "1.0")], 1)
    got = c.get("/deployments/d1", OPS).json["deployment"]["packages"]
    order = [(p.get("ecosystem"), p["package"]) for p in got]
    check(order == [("crane", "libz"), ("heron", "liba"), ("heron", "libz"), ("plain", "libz"), ("wren", "libz")],
          f"packages ordered by ecosystem then package (R104): {order}")
    w.advisory("AW", "libz", [{"introduced": None, "fixed": None}], eco="wren", day=2)
    e = w.exposures()
    check(len(e) == 1 and e[0]["ecosystem"] == "wren" and e[0]["package"] == "libz",
          f"wren advisory exposes only wren libz (R101/R103): {e}")
    w.advisory("AP", "libz", [{"introduced": None, "fixed": "2.0.0"}], day=2)   # plain, no ecosystem field
    check(c.get("/advisories/AP", OPS).json["advisory"].get("ecosystem") == "plain", "advisory record carries plain (R103)")
    # scan entries listed twice: same name in two ecosystems is fine, same ecosystem twice is 422
    expect(c.post("/deployments/d2/scans", {"day": 2, "packages": [{"package": "libz", "version": "1.0.0"},
                                                                  {"ecosystem": "plain", "package": "libz", "version": "1.0.0"}]},
                  SCAN), 422, "validation_failed", "plain libz listed twice (once implicit)")
    expect(c.post("/deployments/d2/scans", {"day": 2, "packages": [{"ecosystem": "heron", "package": "libz", "version": "1.0"},
                                                                  {"ecosystem": "heron", "package": "libz", "version": "1.0.0"}]},
                  SCAN), 422, "validation_failed", "heron libz listed twice")
    w.scan("d2", [("heron", "libz", "1.0.0")], 2, status=200)                   # same version as released 1.0
    w.scan("d2", [("wren", "libz", "1.0")], 2, status=422, code="validation_failed")   # not a wren version
    w.scan("d2", [("crane", "libz", "2.0")], 2, status=409, code="unknown_release")
    w.assert_matches()


@test("R105", "R58", "R59")
def exposures_ecosystem_filter(c, o):
    deps = [{"deployment_id": f"d{i}", "team_id": "t1" if i % 2 else "t2", "criticality": 1, "windows": [0]} for i in range(4)]
    w = W2(c, base_reset(deployments=deps))
    for e, v in [("plain", "1.0.0"), ("wren", "1.0.0"), ("heron", "1.0"), ("crane", "1.0")]:
        w.release("libz", v, eco=e)
    for d in deps:
        w.scan(d["deployment_id"], [(e, "libz", v) for e, v in [("plain", "1.0.0"), ("wren", "1.0.0"), ("heron", "1.0"), ("crane", "1.0")]], 0)
    for i, e in enumerate(ECOSYSTEMS):
        for j in range(3):
            w.advisory(f"A{e}{j}", "libz", [{"introduced": None, "fixed": None}], eco=e, day=1)
    for e in ECOSYSTEMS:
        got = w.exposures(ecosystem=e)
        check(got == w.m.exposure_list(eco=e), f"ecosystem={e} (R105): {got}")
        r = c.get(f"/exposures?ecosystem={e}&deployment_id=d1&limit=2", OPS)
        exp = w.m.exposure_list(eco=e, dep_id="d1")
        check(r.json == {"exposures": exp[:2], "has_more": len(exp) > 2}, f"ecosystem+deployment_id+limit: {r!r}")
        r = c.get(f"/exposures?ecosystem={e}&after=d1/A{e}0&limit=500", OPS)
        all_e = w.m.exposure_list(eco=e)
        check(r.json["exposures"] == [x for x in all_e if (x["deployment_id"], x["advisory_id"]) > ("d1", f"A{e}0")],
              f"ecosystem+after: {r!r}")
        got = s1.all_exposures(c, T1, ecosystem=e)
        check(got == w.m.exposure_list(team="t1", eco=e), f"team view + ecosystem: {got}")


# ================================================================ versions
VALID = {
    "plain": ["0.0.0", "1.2.3", "999999999.0.0"],
    "wren": ["1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7", "0.0.0-0", "1.0.0-rc-1", "1.0.0--",
             "1.0.0-0a", "1.0.0-a.0", "1.0.0+01", "1.0.0+0.0.0", "1.0.0-x.7.z.92", "1.0.0-A-Z.a-z.0-9",
             "999999999.999999999.999999999"],
    "heron": ["2.0", "1.4.2", "1!0.3", "2.0rc1", "2.0.post3", "3.1.dev0", "0", "1.2.3.4.5", "1!2.0rc1",
              "0!1.0", "1.0a0", "1.0b999999999", "999999999"],
    "crane": ["1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "0", "007", "1.0~", "1+", "1.2-a", "1.2-~",
              "1.2-1.0+b1", "1a", "1.000000001", "0:1.0", "1.2-00"],
}
INVALID = {
    "plain": ["1.2", "1.2.3-rc.1", "01.2.3", "1.2.3+b", "2.0"],
    "wren": ["1.0", "1", "01.0.0", "1.00.0", "1.0.0-", "1.0.0+", "1.0.0-01", "1.0.0-rc.01", "1.0.0-rc..1",
             "1.0.0-rc_1", "1.0.0-ré", "v1.0.0", "1.0.0-1234567890", "1234567890.0.0", "1.0.0 ", " 1.0.0",
             "1.0.0-rc.1+", "1.0.0++a", "1.0.0-.a", "1.0.0-a.", "1.0.0\n", "1.0.0-１"],
    "heron": ["1.0-rc1", "1.0rc", "1.0.rc1", "1.0a1.post1", "1.0.post", "01.0", "1.2.3.4.5.6", "v1.0", "1.0c1",
              "1.0RC1", "1!", "!1.0", "1.0.dev", "1.0dev1", "1.0post1", "1.0a01", "01!1.0", "1.0.", ".1",
              "1.0-1", "1.0+local", "1.0 ", "1.0.post1.dev1", "1.0a1b1", "1234567890", "1.١"],
    "crane": ["a1.0", "1.0-", "1.0_1", "1:1:1", "01:1.0", "1.0-1-1", "1234567890", "1.0123456789", "1.0 ",
              ":1.0", "", "-1", "1.0-1_1", "~1", ".1", "+1", "1.0-12345678901", "1:", "1.0#", "1.0é"],
}
LONG = {"plain": None,
        "wren": "1.0.0-" + "a" * 59,          # 65 chars
        "heron": None,
        "crane": "1." + "a" * 63}           # 65 chars
LONG_OK = {"wren": "1.0.0-" + "a" * 58, "crane": "1." + "a" * 62}   # 64 chars


@test("R106", "R107", "R108", "R111", "R113", "R115")
def version_grammar_per_ecosystem(c, o):
    w = W2(c)
    for eco, vs in VALID.items():
        for i, v in enumerate(vs):
            w.release(f"ok{i}", v, eco=eco)
    for eco, vs in INVALID.items():
        for v in vs:
            expect(c.post("/releases", {"ecosystem": eco, "package": "bad", "version": v, "day": 0}, FEED), 422,
                   "validation_failed", f"{eco} version {v!r}")
    for eco, v in LONG.items():
        if v:
            check(len(v) == 65, "fixture")
            expect(c.post("/releases", {"ecosystem": eco, "package": "long", "version": v, "day": 0}, FEED), 422,
                   "validation_failed", f"{eco} 65-char version")
    for eco, v in LONG_OK.items():
        check(len(v) == 64, "fixture")
        w.release("long", v, eco=eco)
    # cross-ecosystem texts: a heron/crane version is not a plain one and vice versa
    expect(c.post("/releases", {"package": "x", "version": "1.0", "day": 0}, FEED), 422, "validation_failed", "plain 1.0")
    expect(c.post("/releases", {"ecosystem": "heron", "package": "x", "version": "1.0.0-rc.1", "day": 0}, FEED), 422,
           "validation_failed", "wren text as heron")


@test("R106")
def version_grammar_in_ranges_scans_yanks(c, o):
    w = W2(c)
    w.release("libz", "1.0", eco="heron")
    for eco, bad in [("heron", "1.0-rc1"), ("wren", "1.0"), ("crane", "a1"), ("plain", "1.0")]:
        expect(c.post("/advisories", {"ecosystem": eco, "advisory_id": "A1", "package": "libz",
                                      "ranges": [{"introduced": bad, "fixed": None}], "severity": 1, "likelihood": 1,
                                      "day": 0}, FEED), 422, "validation_failed", f"{eco} range bound {bad!r}")
        expect(c.post("/deployments/d1/scans", {"day": 0, "packages": [{"ecosystem": eco, "package": "libz", "version": bad}]},
                      SCAN), 422, "validation_failed", f"{eco} scan version {bad!r}")
        expect(c.post("/yanks", {"ecosystem": eco, "package": "libz", "version": bad, "day": 0}, FEED), 422,
               "validation_failed", f"{eco} yank version {bad!r}")
    # bounds are in the advisory's ecosystem: heron bounds on a heron advisory are fine
    w.advisory("A2", "libz", [{"introduced": "1!0", "fixed": "1!2.0rc1"}], eco="heron")
    expect(c.post("/advisories", {"advisory_id": "A3", "package": "libz", "ranges": [{"introduced": "1.0", "fixed": None}],
                                  "severity": 1, "likelihood": 1, "day": 0}, FEED), 422, "validation_failed",
           "heron bound on a plain advisory")


CHAINS = {
    "plain": ["0.0.0", "0.0.1", "0.1.0", "1.9.0", "1.10.0", "10.0.0"],
    "wren": ["1.0.0-A", "1.0.0-a", "1.0.0-alpha", "1.0.0-alpha.beta", "1.0.0-alpha.1", "1.0.0-alpha.2",
             "1.0.0-alpha.10", "1.0.0-alpha.10.a", "1.0.0-beta", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.2.0", "1.10.0",
             "2.0.0-a", "2.0.0-0", "2.0.0-1", "2.0.0-10", "2.0.0"],
    "heron": ["1.0.dev0", "1.0.dev10", "1.0a1", "1.0a2", "1.0a10", "1.0b1", "1.0rc1", "1.0", "1.0.post1",
              "1.0.post2", "1.0.1.dev0", "1.0.1", "1.1", "1.10", "2", "2.0.0.0.1", "10", "1!0.1", "2!0"],
    "crane": ["0.9", "1.0~~", "1.0~", "1.0~rc1", "1.0", "1.0-1", "1.0-1.1", "1.0-2", "1.0-10", "1.0B", "1.0a",
              "1.0b", "1.0.1", "1.0+x", "1.2", "1.10", "2.0", "1:0.1", "2:0.1"],
}
SAME = {
    "plain": [],
    "wren": [("1.0.0", "1.0.0+a"), ("1.0.0+a", "1.0.0+b"), ("1.0.0-rc.1", "1.0.0-rc.1+build.5")],
    "heron": [("2.0", "2"), ("2.0", "2.0.0"), ("2", "0!2.0"), ("1.0a1", "1.0.0a1"), ("1.2.3.4", "1.2.3.4.0")],
    "crane": [("1.02", "1.2"), ("1.2", "1.2-0"), ("0:1.2", "1.2"), ("1.2-00", "1.2"), ("1.0010", "1.10"),
              ("1.0-1", "1.0-01")],
}


@test("R109", "R112", "R114", "R116", "R19", "R21", "D3")
def version_orders_via_range_validation(c, o):
    """Adjacent chain pairs a<b: range [a,b) is accepted, [b,a) is 422; same versions: [a,a') is 422 both ways."""
    W2(c)
    n = 0
    for eco, chain in CHAINS.items():
        for a, b in zip(chain, chain[1:]):
            n += 1
            ok = c.post("/advisories", {"ecosystem": eco, "advisory_id": f"O{n}", "package": "p",
                                        "ranges": [{"introduced": a, "fixed": b}], "severity": 1, "likelihood": 1, "day": 0}, FEED)
            check(ok.status == 201, f"{eco}: {a} must be older than {b} (range [{a},{b}) accepted): {ok!r}")
            bad = c.post("/advisories", {"ecosystem": eco, "advisory_id": f"X{n}", "package": "p",
                                         "ranges": [{"introduced": b, "fixed": a}], "severity": 1, "likelihood": 1, "day": 0}, FEED)
            check(bad.status == 422, f"{eco}: {b} is newer than {a}, so introduced={b} fixed={a} is 422 (R21): {bad!r}")
    for eco, pairs in SAME.items():
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                n += 1
                r = c.post("/advisories", {"ecosystem": eco, "advisory_id": f"S{n}", "package": "p",
                                           "ranges": [{"introduced": x, "fixed": y}], "severity": 1, "likelihood": 1, "day": 0}, FEED)
                check(r.status == 422, f"{eco}: {x} and {y} are the same version, so [{x},{y}) is 422 (R109): {r!r}")


@test("R109", "R110", "R112", "R114", "R116", "D3")
def version_orders_via_exposure(c, o):
    """A deployment scanned at each chain element is exposed to range [chain[i], chain[i+1]) only at chain[i]."""
    deps = [{"deployment_id": f"d{i:02d}", "team_id": "t1", "criticality": 1, "windows": [0]} for i in range(20)]
    w = W2(c, base_reset(deployments=deps))
    day = 0
    for eco, chain in CHAINS.items():
        pkg = f"ord-{eco}"
        w.releases(pkg, chain, day, eco)
        for i, v in enumerate(chain):
            w.scan(f"d{i:02d}", [(eco, pkg, v)], day)
        mid = len(chain) // 2
        w.advisory(f"R-{eco}", pkg, [{"introduced": chain[mid - 2], "fixed": chain[mid + 1]}], eco=eco, day=day)
        got = sorted(e["deployment_id"] for e in w.exposures(ecosystem=eco))
        want = [f"d{i:02d}" for i in range(mid - 2, mid + 1)]
        check(got == want, f"{eco}: range [{chain[mid - 2]}, {chain[mid + 1]}) holds exactly {chain[mid - 2:mid + 1]}: got {got}")
        for i in range(len(chain)):
            w.scan(f"d{i:02d}", [], day)
    # same version written differently: released text kept, scanned text kept (R110)
    w.release("h", "2.0", eco="heron")
    w.scan("d00", [("heron", "h", "2.0.0")], 0)
    check(c.get("/deployments/d00", OPS).json["deployment"]["packages"] == [{"ecosystem": "heron", "package": "h", "version": "2.0.0"}],
          "scan keeps its own text 2.0.0 for released 2.0 (R110)")
    w.advisory("H1", "h", [{"introduced": "2", "fixed": "2.0.post1"}], eco="heron")
    e = w.exposures(ecosystem="heron")
    check(len(e) == 1 and e[0]["version"] == "2.0.0", f"exposure version as scanned (R110): {e}")
    check(c.get("/advisories/H1", OPS).json["advisory"]["ranges"] == [{"introduced": "2", "fixed": "2.0.post1"}],
          "ranges kept as published (R110)")
    w.assert_matches()


# ================================================================ plans and slots
def _slot_world(c, n_deps=6, windows=None):
    deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 1 + i % 5, "windows": windows or [0, 1, 2, 3, 4, 5, 6]}
            for i in range(n_deps)]
    return W2(c, base_reset(deployments=deps))


@test("R117", "R118", "R119")
def shared_slots_example(c, o):
    """S2 example: heron libz->2.0 on d1,d2,d3 = 1 slot; heron libz->2.1 on d4 = 2nd; crane libz->2.0 = 3rd."""
    w = _slot_world(c, 6)
    w.releases("libz", ["1.0", "2.0", "2.1"], eco="heron")
    w.releases("libz", ["1.0", "2.0"], eco="crane")
    for d in ("d1", "d2", "d3"):
        w.scan(d, [("heron", "libz", "1.0")])
    w.scan("d4", [("heron", "libz", "2.0")])
    w.scan("d5", [("crane", "libz", "1.0")])
    w.advisory("H", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron", sev=90)
    w.advisory("H2", "libz", [{"introduced": "2.0", "fixed": "2.1"}], eco="heron", sev=80)
    w.advisory("C", "libz", [{"introduced": None, "fixed": "2.0"}], eco="crane", sev=70)
    r = w.plan(0, 3)
    ups = r.json["plan"]["upgrades"]
    # every exposed deployment+package fits in 3 slots, so rule 4 requires all 5 to be covered (in 2 or 3 slots:
    # heron libz -> 2.1 on d1-d4 is one legal slot that closes both heron advisories)
    check(len(ups) == 5 and w.m.slots_used(ups) <= 3, f"3 slots cover all 5 deployment+package pairs (R117/R119): {ups}")
    r = w.plan(1, 1)
    check(w.m.slots_used(r.json["plan"]["upgrades"]) == 1, f"slots 1: {r.json}")
    r = w.plan(2, 2)
    check(w.m.slots_used(r.json["plan"]["upgrades"]) == 2, f"slots 2: {r.json}")


@test("R117", "R118", "R119")
def plain_upgrades_take_own_slots(c, o):
    w = _slot_world(c, 6)
    w.releases("libz", ["1.0.0", "2.0.0"])
    for i in range(6):
        w.scan(f"d{i}", [(None, "libz", "1.0.0")])
    w.advisory("P", "libz", [{"introduced": None, "fixed": "2.0.0"}])
    r = w.plan(0, 4)
    check(len(r.json["plan"]["upgrades"]) == 4, f"plain: 4 slots = 4 upgrades (R117): {r.json}")
    r = w.plan(1, 10)
    check(len(r.json["plan"]["upgrades"]) == 6, f"plain: all 6 within 10 slots: {r.json}")


@test("R117", "R119", "R109")
def same_version_shares_slot_across_ecosystem_packages(c, o):
    """wren/heron/crane: one slot per (ecosystem, package, version); 8 deployments fit in one slot."""
    w = _slot_world(c, 8)
    w.releases("libw", ["1.0.0", "1.1.0", "1.2.0"], eco="wren")
    for i in range(8):
        w.scan(f"d{i}", [("wren", "libw", "1.0.0")])
    w.advisory("W", "libw", [{"introduced": None, "fixed": "1.1.0"}], eco="wren")
    r = w.plan(0, 1)
    ups = r.json["plan"]["upgrades"]
    check(w.m.slots_used(ups) == 1, f"{ups}")
    # rule 4 does not force the other 7 (the plan already takes all slots); the checker enforces legality only


@test("R117", "R119")
def slots_fill_when_closable_random(c, o):
    rnd = random.Random(o.seed)
    w = _slot_world(c, 10, windows=None)
    vers = {"plain": ["1.0.0", "1.1.0", "2.0.0"], "wren": ["1.0.0", "1.1.0-rc.1", "1.1.0", "2.0.0"],
            "heron": ["1.0", "1.1rc1", "1.1", "2.0"], "crane": ["1.0", "1.1~rc1", "1.1", "2.0"]}
    for eco, vs in vers.items():
        for p in ("pa", "pb"):
            w.releases(p, vs, eco=eco)
    for i in range(10):
        pk = []
        for eco, vs in vers.items():
            for p in ("pa", "pb"):
                if rnd.random() < 0.6:
                    pk.append((eco, p, vs[0]))
        w.scan(f"d{i}", pk)
    n = 0
    for eco, vs in vers.items():
        for p in ("pa", "pb"):
            n += 1
            w.advisory(f"V{n}", p, [{"introduced": None, "fixed": vs[rnd.randint(1, len(vs) - 1)]}], eco=eco, sev=rnd.randint(0, 100))
    for day, slots in enumerate([1, 2, 3, 5, 8, 0, 100]):
        w.plan(day, slots)


# ================================================================ yanks
@test("R120", "R121", "R109", "R103")
def yank_basics(c, o):
    w = W2(c)
    w.release("libz", "2.0", eco="heron", day=1)
    w.release("libz", "1.0.0", day=1)
    w.yank("libz", "2.0.0", eco="heron", day=9)          # same version as released 2.0 -> answer names "2.0"
    w.yank("libz", "2", eco="heron", day=9, status=409, code="already_yanked")
    w.yank("libz", "2.1", eco="heron", day=9, status=409, code="unknown_release")
    w.yank("libz", "2.0", eco="crane", day=9, status=409, code="unknown_release")   # other ecosystem
    w.yank("libz", "1.0.0", day=10)                       # plain, no ecosystem field
    w.yank("libz", "1.0.0", eco="plain", day=10, status=409, code="already_yanked")
    w.yank("libq", "1.0.0", day=10, status=409, code="unknown_release")
    for body, what in [({"package": "libz", "day": 10}, "missing version"),
                       ({"version": "1.0.0", "day": 10}, "missing package"),
                       ({"package": "libz", "version": "1.0.0"}, "missing day"),
                       ({"package": "libz", "version": "1.0.0", "day": 10, "x": 1}, "extra field"),
                       ({"package": "LIBZ", "version": "1.0.0", "day": 10}, "bad package"),
                       ({"package": "libz", "version": "1.0", "day": 10}, "not a plain version"),
                       ({"package": "libz", "version": "1.0.0", "day": -1}, "negative day"),
                       ({"package": "libz", "version": "1.0.0", "day": 1.5}, "float day")]:
        expect(c.post("/yanks", body, FEED), 422, "validation_failed", f"yank {what}")
    check(s1.summary(c)["day"] == 10, "refusals do not raise day")


@test("R122", "R68", "R70", "R71", "R72", "R15", "R16", "R33", "R34", "R29")
def yank_auth_idempotency_stale(c, o):
    w = W2(c)
    w.release("libz", "1.0.0", day=0)
    w.release("libz", "1.1.0", day=0)
    body = {"package": "libz", "version": "1.0.0", "day": 5}
    for tok in (OPS, SCAN, T1):
        expect(c.post("/yanks", body, tok), 403, "forbidden", f"yank by {tok}")
    expect(c.post("/yanks", body, None), 401, "unauthenticated")
    expect(c.post("/yanks", body, FEED, key=None), 422, "validation_failed", "no Idempotency-Key")
    expect(c.post("/yanks", body, FEED, key="k" * 201), 422, "validation_failed", "201-char key")
    r1 = c.post("/yanks", body, FEED, key="yk")
    expect(r1, 200)
    r2 = c.post("/yanks", body, FEED, key="yk")
    check(r2.status == 200 and r2.json == r1.json, f"replay, not already_yanked (R70): {r2!r}")
    expect(c.post("/yanks", dict(body, version="1.1.0"), FEED, key="yk"), 409, "idempotency_key_reuse")
    w.release("libz", "1.2.0", day=7)
    expect(c.post("/yanks", {"package": "libz", "version": "1.1.0", "day": 6}, FEED), 409, "stale_time")
    expect(c.post("/yanks", {"package": "libz", "version": "9.9.9", "day": 6}, FEED), 409, "stale_time",
           "stale beats unknown_release (R29)")
    r3 = c.post("/yanks", body, FEED, key="yk")
    check(r3.status == 200 and r3.json == r1.json, f"replay after day moved on (R72): {r3!r}")
    expect(c.post("/yanks", {"package": "libz", "version": "9.9.9", "day": 7}, FEED), 409, "unknown_release")
    check(s1.summary(c)["day"] == 7, "failed yanks did not raise the day (R16)")


@test("R123", "R124", "R118", "R140")
def yanked_never_planned_but_scannable(c, o):
    w = _slot_world(c, 3)
    w.releases("libz", ["1.0", "1.1", "1.2", "2.0"], eco="heron")
    for d in ("d0", "d1", "d2"):
        w.scan(d, [("heron", "libz", "1.0")])
    w.advisory("H", "libz", [{"introduced": None, "fixed": "1.1"}], eco="heron", sev=95)
    w.yank("libz", "1.1", eco="heron", day=0)
    r = w.plan(0, 5)
    for u in r.json["plan"]["upgrades"]:
        check(u["version"] != "1.1", f"yanked 1.1 never planned (R123): {u}")
    check(r.json["plan"]["upgrades"], "1.2 still closes, so rule 4 needs an upgrade")
    w.yank("libz", "1.2", eco="heron", day=1)
    w.yank("libz", "2.0", eco="heron", day=1)
    r = w.plan(1, 5)
    check(r.json["plan"]["upgrades"] == [], f"every closer yanked: no upgrade possible (R123): {r.json}")
    w.scan("d0", [("heron", "libz", "1.1")], 1)            # a scan may report a yanked release (R124)
    w.scan("d1", [("heron", "libz", "1.1.0")], 1)          # same version, other text
    w.assert_matches()


# ================================================================ freezes
@test("R125", "R126", "D4", "R26", "R27", "R33", "R34")
def freeze_validation_and_auth(c, o):
    w = W2(c)
    w.freeze("d1", 12, 15, 10)
    w.freeze("d1", 10, 10, 10)                                     # from == day, until == from
    w.freeze("d3", 11, 20, 10, token=T2)                           # team for its own deployment
    for body, what in [({"deployment_id": "d1", "from": 9, "until": 15, "day": 10}, "from < day"),
                       ({"deployment_id": "d1", "from": 12, "until": 11, "day": 10}, "until < from"),
                       ({"deployment_id": "d1", "from": 12, "until": 15}, "missing day"),
                       ({"deployment_id": "d1", "until": 15, "day": 10}, "missing from"),
                       ({"deployment_id": "d1", "from": 12, "day": 10}, "missing until"),
                       ({"from": 12, "until": 15, "day": 10}, "missing deployment_id"),
                       ({"deployment_id": "d1", "from": 12, "until": 15, "day": 10, "x": 0}, "extra field"),
                       ({"deployment_id": "d1", "from": "12", "until": 15, "day": 10}, "from string"),
                       ({"deployment_id": "d1", "from": 12.0, "until": 15, "day": 10}, "from float"),
                       ({"deployment_id": "d1", "from": 12, "until": True, "day": 10}, "until bool"),
                       ({"deployment_id": "d 1", "from": 12, "until": 15, "day": 10}, "bad id"),
                       ({"deployment_id": 1, "from": 12, "until": 15, "day": 10}, "id number")]:
        expect(c.post("/freezes", body, OPS), 422, "validation_failed", f"freeze {what}")
    ok = {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}
    for tok in (FEED, SCAN):
        expect(c.post("/freezes", ok, tok), 403, "forbidden", "feed/scanner may not freeze")
    expect(c.post("/freezes", ok, None), 401, "unauthenticated")
    expect(c.post("/freezes", ok, OPS, key=None), 422, "validation_failed", "no Idempotency-Key")
    w.freeze("d3", 12, 15, 10, token=T1, status=404, code="not_found")      # other team's deployment
    w.freeze("nope", 12, 15, 10, status=404, code="not_found")
    w.freeze("nope", 12, 15, 10, token=T1, status=404, code="not_found")
    # D4: from/until checks are body checks (before stale); unknown deployment is a state check (after stale)
    w.release("libz", "1.0.0", day=20)
    expect(c.post("/freezes", {"deployment_id": "d1", "from": 18, "until": 30, "day": 19}, OPS), 422, "validation_failed",
           "from < day beats stale_time (D4)")
    expect(c.post("/freezes", {"deployment_id": "nope", "from": 25, "until": 30, "day": 19}, OPS), 409, "stale_time",
           "stale beats unknown deployment (D4)")
    expect(c.post("/freezes", {"deployment_id": "d3", "from": 25, "until": 30, "day": 19}, T1), 409, "stale_time",
           "stale beats other team's deployment (D4)")
    check(s1.summary(c)["day"] == 20, "day")


@test("R126", "R69", "R70", "R71")
def freeze_idempotency_per_team(c, o):
    w = W2(c)
    b1 = {"deployment_id": "d1", "from": 3, "until": 4, "day": 1}
    b3 = {"deployment_id": "d3", "from": 3, "until": 4, "day": 1}
    r1 = c.post("/freezes", b1, T1, key="fk")
    expect(r1, 201)
    r3 = c.post("/freezes", b3, T2, key="fk")
    expect(r3, 201, what="t2's keys are its own (R126/R69)")
    expect(c.post("/freezes", b1, OPS, key="fk"), 201, what="ops's keys are its own")
    r = c.post("/freezes", b1, T1, key="fk")
    check(r.status == 201 and r.json == r1.json, f"team replay (R70): {r!r}")
    expect(c.post("/freezes", dict(b1, until=5), T1, key="fk"), 409, "idempotency_key_reuse")
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-new", "day": 2}, OPS), 200)
    r = c.post("/freezes", b1, "t1-new", key="fk")
    check(r.status == 201 and r.json == r1.json, f"team keeps its keys after rotation (R69): {r!r}")


@test("R127", "R118", "R17")
def freeze_blocks_plans_inclusive(c, o):
    w = _slot_world(c, 2)
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d0", [(None, "libz", "1.0.0")])
    w.scan("d1", [(None, "libz", "1.0.0")])
    w.advisory("A", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=95)
    w.freeze("d0", 2, 4, 1)
    w.freeze("d0", 6, 6, 1)
    for day in range(1, 9):
        r = w.plan(day, 5)
        deps = {u["deployment_id"] for u in r.json["plan"]["upgrades"]}
        frozen = day in (2, 3, 4, 6)
        check(("d0" in deps) == (not frozen), f"day {day}: d0 frozen={frozen}, plan deps {deps} (R127)")
        check("d1" in deps, f"day {day}: d1 never frozen (R119): {deps}")


# ================================================================ starting policy reference check
@test("R139", "R140", "R118", "R119")
def random_walk_matches_model(c, o):
    rnd = random.Random(o.seed)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 3}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(1, 4)))} for i in range(10)]
    teams = [{"team_id": f"t{i}", "token": f"tok-rw2-{i}"} for i in range(3)]
    w = W2(c, base_reset(teams=teams, deployments=deps))
    vers = {"plain": [f"1.{i}.0" for i in range(8)], "wren": ["1.0.0-rc.1", "1.0.0", "1.0.1-a", "1.0.1-1", "1.0.1",
                                                              "1.1.0", "2.0.0-0", "2.0.0"],
            "heron": ["1.0.dev1", "1.0a1", "1.0", "1.0.post1", "1.1rc1", "1.1", "2", "1!0"],
            "crane": ["1.0~rc1", "1.0", "1.0-1", "1.0a", "1.0.1", "1.0+b", "1:0.1", "2:0"]}
    released = {(e, p): [] for e in vers for p in ("pa", "pb")}
    day, nadv = 0, 0
    for step in range(200):
        if rnd.random() < 0.15:
            day += 1
        k = rnd.random()
        eco, pkg = rnd.choice(sorted(released))
        if k < 0.25:
            v = rnd.choice(vers[eco])
            st = 409 if w.m.released_as(eco, pkg, v) else 201
            w.release(pkg, v, day, eco, status=st, code=None if st == 201 else "already_released")
            if st == 201:
                released[(eco, pkg)].append(v)
        elif k < 0.38:
            a, b = sorted(rnd.sample(vers[eco], 2), key=lambda x: vers[eco].index(x))
            nadv += 1
            w.advisory(f"ADV{nadv:03d}", pkg, [{"introduced": None if rnd.random() < 0.3 else a, "fixed": b}], eco=eco,
                       sev=rnd.randint(0, 100), day=day)
        elif k < 0.42 and released[(eco, pkg)]:
            v = rnd.choice(released[(eco, pkg)])
            rel = w.m.released_as(eco, pkg, v)
            st = 409 if (eco, pkg, rel) in w.m.yanked else 200
            w.yank(pkg, v, day, eco, status=st, code=None if st == 200 else "already_yanked")
        elif k < 0.45:
            dep = rnd.choice(deps)["deployment_id"]
            frm = day + rnd.randint(0, 3)
            w.freeze(dep, frm, frm + rnd.randint(0, 3), day)
        elif k < 0.47 and w.m.advisories:
            aid = rnd.choice(sorted(w.m.advisories))
            if w.m.advisories[aid]["exploited_day"] is None:
                w.exploit(aid, day)
        elif k < 0.80:
            dep = rnd.choice(deps)["deployment_id"]
            pk = [(e, p, rnd.choice(released[(e, p)])) for (e, p) in rnd.sample(sorted(released), 4) if released[(e, p)]]
            w.scan(dep, pk, day)
        else:
            if day in w.m.plans:
                day += 1
            r = w.plan(day, rnd.choice([0, 1, 2, 3, 6, 40]))
            for dep, lst in w.m.apply_upgrades(r.json["plan"]["upgrades"], day).items():
                expect(c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN), 200)
        if step % 25 == 24:
            w.assert_matches(f"step {step} seed {o.seed}")
    w.assert_matches("end")


# ================================================================ export / import
@test("R129", "R74", "R75", "R76")
def stage2_roundtrip(c, o):
    w = _slot_world(c, 3)
    w.releases("libz", ["1.0", "2.0", "2.1"], eco="heron")
    w.release("libw", "1.0.0-rc.1", eco="wren")
    w.scan("d0", [("heron", "libz", "1.0"), ("wren", "libw", "1.0.0-rc.1")])
    w.advisory("H", "libz", [{"introduced": None, "fixed": "2.0"}], eco="heron", sev=91)
    w.yank("libz", "2.0", eco="heron", day=1)
    w.freeze("d1", 3, 5, 1)
    yk = c.post("/yanks", {"ecosystem": "heron", "package": "libz", "version": "2.1", "day": 2}, FEED, key="yank-k")
    expect(yk, 200)
    w.m.yank("heron", "libz", "2.1", 2)
    before = (w.exposures(), s1.summary(c), [c.get(f"/deployments/d{i}", OPS).json for i in range(3)])
    e = c.get("/_test/export")
    expect(e, 200)
    W2(c)
    expect(c.post("/_test/import", raw=e.text), 204)
    after = (w.exposures(), s1.summary(c), [c.get(f"/deployments/d{i}", OPS).json for i in range(3)])
    check(before == after, f"stage-2 state after import (R129):\n {before}\n {after}")
    r = c.post("/yanks", {"ecosystem": "heron", "package": "libz", "version": "2.1", "day": 2}, FEED, key="yank-k")
    check(r.status == 200 and r.json == yk.json, f"yank replay after import: {r!r}")
    w.yank("libz", "2.0.0", eco="heron", day=2, status=409, code="already_yanked")
    r = w.plan(3, 5)
    check(r.json["plan"]["upgrades"] == [], f"yanks kept: no closer left; freeze kept: {r.json}")
    for doc in ["{}", "[]", json.dumps({"format": "stage-1", "state": {}}), json.dumps(base_reset())]:
        expect(c.post("/_test/import", raw=doc), 422, "validation_failed", f"foreign import {doc[:40]}")
    check(w.exposures() == after[0], "foreign imports changed nothing")


STAGE1_SCRIPT = [
    ("POST", "/releases", FEED, {"package": "libz", "version": "1.0.0", "day": 0}),
    ("POST", "/releases", FEED, {"package": "libz", "version": "1.2.0", "day": 0}),
    ("POST", "/releases", FEED, {"package": "liby", "version": "0.1.0", "day": 1}),
    ("POST", "/deployments/d1/scans", SCAN, {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"},
                                                                    {"package": "liby", "version": "0.1.0"}]}),
    ("POST", "/deployments/d3/scans", SCAN, {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"}]}),
    ("POST", "/advisories", FEED, {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": None, "fixed": "1.2.0"}],
                                   "severity": 95, "likelihood": 300, "day": 2}),
    ("POST", "/advisories", FEED, {"advisory_id": "A2", "package": "liby", "ranges": [{"introduced": None, "fixed": None}],
                                   "severity": 20, "likelihood": 10, "day": 2}),
    ("POST", "/advisories/A1/exploited", FEED, {"day": 3}),
    ("POST", "/deployments/d3/changes", OPS, {"day": 3, "criticality": 4}),
    ("POST", "/tokens", OPS, {"team_id": "t1", "token": "t1-s1-rot", "day": 3}),
    ("POST", "/plans", OPS, {"day": 3, "slots": 2}),
    ("POST", "/releases", FEED, {"package": "libz", "version": "1.0.0", "day": 4}),           # refusal: already_released
    ("POST", "/deployments/d2/scans", SCAN, {"day": 2, "packages": []}),                     # refusal: stale_time
    ("POST", "/plans", OPS, {"day": 7, "slots": 1}),
]


@test("R128", "R70", "R73", "R101", "R103", needs="stage1_url")
def import_stage1_export(c, o):
    """Builds state on a real stage-1/ service, exports it, imports into stage 2, replays every key."""
    c1 = Client(o.stage1_url)
    expect(c1.post("/_test/reset", base_reset()), 204, what="stage-1 reset")
    firsts = []
    for i, (m, p, tok, b) in enumerate(STAGE1_SCRIPT):
        r = c1.post(p, b, tok, key=f"s1-key-{i}")
        firsts.append(r)
    check(firsts[11].status == 409 and firsts[12].status == 409, "fixture refusals happened on stage 1")
    s1_exp = s1.all_exposures(c1, OPS)
    s1_sum = s1.summary(c1)
    e = c1.get("/_test/export")
    expect(e, 200, what="stage-1 export")
    W2(c, base_reset(teams=[{"team_id": "t1", "token": "x1"}, {"team_id": "t2", "token": "x2"}],
                     feed_token="xf", scanner_token="xs", ops_token="xo"))
    expect(c.post("/_test/import", raw=e.text), 204, what="stage-2 import of a stage-1 export (R128)")
    toks = {FEED: FEED, SCAN: SCAN, OPS: OPS}
    for i, (m, p, tok, b) in enumerate(STAGE1_SCRIPT):
        r = c.post(p, b, toks[tok], key=f"s1-key-{i}")
        check(r.status == firsts[i].status and r.json == firsts[i].json,
              f"replay of pre-export response {p} key s1-key-{i} must be exactly the stage-1 answer (R128):\n"
              f" stage-1 {firsts[i]!r}\n stage-2 {r!r}")
    got = s1.all_exposures(c, OPS)
    want = [dict(x, ecosystem="plain") for x in s1_exp]
    norm = lambda xs: [dict(sorted(x.items())) for x in xs]
    check(norm(got) == norm(want), f"exposures continue as plain (R128/R103):\n got  {got}\n want {want}")
    check(s1.summary(c) == s1_sum, f"summary continues: {s1.summary(c)} vs {s1_sum}")
    d1 = c.get("/deployments/d1", "t1-s1-rot")
    expect(d1, 200, what="rotated stage-1 token works after takeover")
    check(d1.json["deployment"]["packages"] == [{"ecosystem": "plain", "package": "liby", "version": "0.1.0"},
                                                {"ecosystem": "plain", "package": "libz", "version": "1.0.0"}],
          f"packages are plain (R128): {d1!r}")
    expect(c.get("/deployments/d1", T1), 401, "unauthenticated", "old t1 token stays unknown")
    expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 7}, FEED), 409, "already_released")
    expect(c.post("/releases", {"ecosystem": "plain", "package": "libz", "version": "1.2.0", "day": 7}, FEED), 409,
           "already_released", "stage-1 package is plain")
    expect(c.post("/releases", {"ecosystem": "heron", "package": "libz", "version": "1.2", "day": 7}, FEED), 201,
           what="heron libz is a different package")
    expect(c.post("/releases", {"package": "libz", "version": "1.3.0", "day": 6}, FEED), 409, "stale_time", "day kept")
    expect(c.post("/plans", {"day": 7, "slots": 1}, OPS), 409, "already_planned")
    r = c.post("/deployments/d1/scans", {"day": 8, "packages": [{"package": "libz", "version": "1.2.0"}]}, SCAN)
    expect(r, 200, what="quarter continues")
    check(all(x["advisory_id"] != "A1" or x["deployment_id"] != "d1" for x in s1.all_exposures(c, OPS)), "A1 closed on d1")


# ================================================================ dashboard
def _dash_world(c):
    deps = [{"deployment_id": f"dep{i:02d}", "team_id": "t1" if i % 2 else "t2", "criticality": 1 + i % 5,
             "windows": [0]} for i in range(30)]
    w = W2(c, base_reset(deployments=deps))
    w.release("libz", "1.0.0")
    w.release("libh", "1.0", eco="heron")
    w.release("libc", "1.0-1", eco="crane")
    for d in deps:
        w.scan(d["deployment_id"], [(None, "libz", "1.0.0"), ("heron", "libh", "1.0"), ("crane", "libc", "1.0-1")], 0)
    w.advisory("AP", "libz", [{"introduced": None, "fixed": None}], sev=95, day=1)       # fix_by 8, overdue later
    w.advisory("AH", "libh", [{"introduced": None, "fixed": None}], sev=50, day=1, eco="heron")
    w.advisory("AC", "libc", [{"introduced": None, "fixed": None}], sev=10, day=1, eco="crane")
    w.exploit("AH", 2)
    w.release("bump", "0.0.1", day=9)
    return w


class Browser:
    def __init__(self, o):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise Skip("playwright not importable: run with starfield-buildathon-2026/.venv/bin/python")
        self.pw = sync_playwright().start()
        self.b = self.pw.chromium.launch(executable_path=o.chrome, headless=True)
        self.page = self.b.new_page()
        self.requests = []
        self.page.on("request", lambda r: self.requests.append(r.url))

    def close(self):
        self.b.close()
        self.pw.stop()


def _visible(page, prefix):
    loc = page.locator(f'[data-testid^="{prefix}"]')
    return [loc.nth(i).get_attribute("data-testid") for i in range(loc.count()) if loc.nth(i).is_visible()]


def _rows(page):
    """data-testids of the direct children of the exposures container."""
    return page.evaluate("""() => {
        const c = document.querySelector('[data-testid="exposures"]');
        if (!c) return null;
        return Array.from(c.children).map(e => e.getAttribute('data-testid'));
    }""")


def _open(page, token):
    page.get_by_test_id("dashboard-token").fill(token)
    page.get_by_test_id("dashboard-open").click()


def _wait(pred, what, timeout=5.0):
    t0 = time.monotonic()
    last = None
    while time.monotonic() - t0 < timeout:
        try:
            last = pred()
            if last:
                return last
        except Exception as e:  # noqa
            last = e
        time.sleep(0.1)
    raise Fail(f"timed out waiting for {what} (last: {last})")


def _expected_rows(c, eco):
    q = "/exposures?limit=50" + (f"&ecosystem={eco}" if eco else "")
    return c.get(q, OPS).json["exposures"]


def _check_rows(page, c, eco):
    want = _expected_rows(c, eco)
    ids = [f"exposure-{e['deployment_id']}/{e['advisory_id']}" for e in want]
    _wait(lambda: _rows(page) == ids, f"rows for ecosystem {eco!r} == first 50 of GET /exposures (R135)", 8)
    for e in want[:12]:
        base = f"exposure-{e['deployment_id']}/{e['advisory_id']}"
        cell = lambda s: page.locator(f'[data-testid="{base}-{s}"]').inner_text().strip()
        check(cell("package") == f"{e['ecosystem']} {e['package']}", f"{base}-package: {cell('package')!r} (R136)")
        check(cell("version") == e["version"], f"{base}-version: {cell('version')!r} (R136)")
        check(cell("due") == str(e["fix_by"]), f"{base}-due: {cell('due')!r} want {e['fix_by']} (R136)")
        st = "exploited" if e["exploited"] else "overdue" if e["overdue"] else "open"
        check(cell("state") == st, f"{base}-state: {cell('state')!r} want {st} (R136)")


def _check_summary(page, c):
    s = s1.summary(c)
    for k, tid in [("day", "summary-day"), ("open_exposures", "summary-open-exposures"), ("overdue", "summary-overdue"),
                   ("exploited_open", "summary-exploited-open"), ("risk", "summary-risk")]:
        _wait(lambda: page.get_by_test_id(tid).inner_text().strip() == str(s[k]),
              f"{tid} == {s[k]} as plain decimal (R133)")


@test("R130", "R131", "R132", "R133", "R134", "R135", "R136", "R137", "D5", browser=True)
def dashboard_flow(c, o):
    w = _dash_world(c)
    br = Browser(o)
    try:
        p = br.page
        r = p.goto(o.url + "/dashboard")
        check(r is not None and r.status == 200, f"GET /dashboard 200 without token (R130): {r and r.status}")
        p.wait_for_load_state("networkidle")
        check(not _visible(p, "summary-") and not _visible(p, "exposure-"), "nothing visible before open (R137)")
        check(not p.get_by_test_id("dashboard-error").is_visible() if p.get_by_test_id("dashboard-error").count() else True,
              "dashboard-error hidden before any open (R132)")
        tok = p.get_by_test_id("dashboard-token")
        check(tok.count() == 1 and tok.evaluate("e => e.tagName") == "INPUT", "dashboard-token is an input (R131)")
        for bad in (T1, FEED, SCAN, "", "not-a-token"):
            _open(p, bad)
            _wait(lambda: p.get_by_test_id("dashboard-error").is_visible(), f"dashboard-error visible for token {bad!r} (R132)")
            check(p.get_by_test_id("dashboard-error").inner_text().strip(), "dashboard-error has a message")
            time.sleep(0.3)
            check(not _visible(p, "summary-") and not _visible(p, "exposure-"),
                  f"no fleet shown with the error for token {bad!r} (R132/R137): {_visible(p, 'summary-')} {_visible(p, 'exposure-')[:3]}")
        _open(p, OPS)
        _check_summary(p, c)
        _wait(lambda: not (p.get_by_test_id("dashboard-error").count() and p.get_by_test_id("dashboard-error").is_visible()),
              "error hidden after a successful open (R132)")
        sel = p.get_by_test_id("exposures-ecosystem")
        check(sel.evaluate("e => e.tagName") == "SELECT", "exposures-ecosystem is a select (R134)")
        vals = sel.evaluate("e => Array.from(e.options).map(o => o.value)")
        check(sorted(vals) == sorted(["", "plain", "wren", "heron", "crane"]) and len(vals) == 5, f"select options (R134): {vals}")
        _check_rows(p, c, "")
        for eco in ("heron", "crane", "wren", "plain"):
            sel.select_option(eco)
            _check_rows(p, c, eco)
        sel.select_option("heron")
        _check_rows(p, c, "heron")
        # change the fleet, refresh: token and filter kept, numbers updated
        w.scan("dep01", [], 10)
        w.release("libh", "2.0", eco="heron", day=10)
        p.get_by_test_id("dashboard-refresh").click()
        _check_summary(p, c)
        check(sel.input_value() == "heron", f"filter kept after refresh (R131): {sel.input_value()!r}")
        check(p.get_by_test_id("dashboard-token").input_value() == OPS, "token kept after refresh (R131)")
        _check_rows(p, c, "heron")
        # a later failed open hides the fleet again
        _open(p, T2)
        _wait(lambda: p.get_by_test_id("dashboard-error").is_visible(), "error after a bad token")
        time.sleep(0.3)
        check(not _visible(p, "summary-") and not _visible(p, "exposure-"), "fleet hidden with the error (R132)")
        from urllib.parse import urlsplit
        own = urlsplit(o.url).netloc
        foreign = [u for u in br.requests if not u.startswith(("data:", "blob:")) and urlsplit(u).netloc != own]
        check(not foreign, f"dashboard loads only from the service (R130): {foreign[:5]}")
    finally:
        br.close()


@test("R136", "R135", "R57", browser=True)
def dashboard_states_and_cap(c, o):
    deps = [{"deployment_id": f"d{i:02d}", "team_id": "t1", "criticality": 2, "windows": [0]} for i in range(70)]
    w = W2(c, base_reset(deployments=deps))
    w.release("libw", "1.0.0-rc.1", eco="wren")
    for d in deps:
        w.scan(d["deployment_id"], [("wren", "libw", "1.0.0-rc.1")], 0)
    w.advisory("OV", "libw", [{"introduced": None, "fixed": "1.0.0"}], sev=95, eco="wren", day=0)   # fix_by 7
    w.advisory("OP", "libw", [{"introduced": None, "fixed": None}], sev=10, eco="wren", day=0)
    w.advisory("EX", "libw", [{"introduced": None, "fixed": None}], sev=60, eco="wren", day=0)
    w.exploit("EX", 1)
    w.release("bump", "0.0.1", day=8)       # day 8 > 7: OV overdue
    br = Browser(o)
    try:
        p = br.page
        p.goto(o.url + "/dashboard")
        _open(p, OPS)
        _check_summary(p, c)
        _check_rows(p, c, "")          # 210 exposures: only the first 50 rows
        states = {}
        for e in _expected_rows(c, "wren")[:50]:
            base = f"exposure-{e['deployment_id']}/{e['advisory_id']}-state"
            states[e["advisory_id"]] = p.locator(f'[data-testid="{base}"]').inner_text().strip()
        check(states == {"EX": "exploited", "OP": "open", "OV": "overdue"}, f"state words (R136): {states}")
    finally:
        br.close()


@test("R138", browser=True)
def dashboard_empty_and_phone_width(c, o):
    W2(c)
    br = Browser(o)
    try:
        p = br.page
        for width, height in [(375, 740), (1280, 800)]:
            p.set_viewport_size({"width": width, "height": height})
            p.goto(o.url + "/dashboard")
            _open(p, OPS)
            _wait(lambda: p.get_by_test_id("summary-open-exposures").inner_text().strip() == "0", "summary 0 on empty fleet")
            check(_rows(p) == [] or _rows(p) is None or all(not (r or "").startswith("exposure-") for r in _rows(p)),
                  f"no exposure rows on an empty fleet: {_rows(p)}")
            over = p.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check(over <= 1, f"no horizontal overflow at {width}px (R138, lead quality rule): {over}px")
    finally:
        br.close()


# ================================================================ runner
class NormClient(Client):
    """For running the stage-1 suite against stage 2: strip ecosystem 'plain' beside a package (R103 tested here)."""

    def request(self, *a, **kw):
        r = super().request(*a, **kw)
        if r.json is not None:
            r.json = _strip(r.json)
        return r


def _strip(x):
    if isinstance(x, dict):
        y = {k: _strip(v) for k, v in x.items()}
        if y.get("ecosystem") == "plain" and "package" in y:
            del y["ecosystem"]
        return y
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


def run(tests, c, o, label, res):
    for t in tests:
        t0 = time.monotonic()
        try:
            if t.get("needs") and not getattr(o, t["needs"], None):
                raise Skip(f"needs --{t['needs'].replace('_', '-')}")
            t["fn"](c, o)
            st, msg = "PASS", ""
        except Skip as e:
            st, msg = "SKIP", str(e)
        except Fail as e:
            st, msg = "FAIL", str(e)
        except Exception as e:  # noqa
            st, msg = "ERROR", f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}"
        res.append((label, t, st, msg))
        print(f"{st:5s} {label}{t['name']} [{' '.join(t['reqs'])}] {time.monotonic() - t0:.1f}s", flush=True)
        if msg and st != "PASS":
            print("      " + msg[:3000].replace("\n", "\n      "), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--stage1-url", default=None, help="a running stage-1/ 09a4835 service, for R128")
    ap.add_argument("--stage1-tests", action="store_true", help="also run tests/stage-1/suite.py tests against --url")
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
        for r in [f"R{n}" for n in range(101, 142)] + ["D3", "D4", "D5"]:
            print(f"{r:5s} {', '.join(cov.get(r, [])) or '-- ' + NOTES.get(r, 'NOT COVERED')}")
        return 0
    sel = lambda ts: [t for t in ts if not o.k or any(k in t["name"] or k in t["reqs"] for k in o.k)]
    res = []
    c = Client(o.url)
    if c.wait_healthy(60) is None:
        print("service not healthy")
        return 2
    run(sel(TESTS), c, o, "", res)
    c1 = NormClient(o.url)
    if o.stage1_tests:
        ts = [t for t in sel(s1.TESTS) if not (o.skip_slow and t["slow"])]
        run(ts, c1, o, "stage1/", res)
    lat = sorted(((el, m, p) for cl in (c, c1) for el, m, p in cl.latencies if not p.startswith("/_test/")), reverse=True)
    over = [x for x in lat if x[0] > 1.0]
    print(f"\nrequests: {len(c.latencies) + len(c1.latencies)}; slowest: " +
          ", ".join(f"{m} {p.split('?')[0]} {el:.3f}s" for el, m, p in lat[:3]))
    cnt = {s: sum(1 for r in res if r[2] == s) for s in ("PASS", "FAIL", "ERROR", "SKIP")}
    print("  ".join(f"{k} {v}" for k, v in cnt.items()))
    bad = sorted({r for _, t, st, _ in res if st in ("FAIL", "ERROR") for r in t["reqs"]})
    if bad:
        print("ledger numbers with a failing test: " + " ".join(bad))
    if over:
        print(f"R141/R12: {len(over)} requests over 1 s")
    return 1 if cnt["FAIL"] or cnt["ERROR"] or over else 0


NOTES = {
    "R141": "score2.py plays world_2.make_quarter against builds and a starting-policy baseline service (refserver2.py or POLICY=baseline).",
}

if __name__ == "__main__":
    sys.exit(main())
