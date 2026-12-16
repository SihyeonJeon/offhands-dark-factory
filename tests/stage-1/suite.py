#!/usr/bin/env python3
"""Examiner's independent black-box suite for Exposure stage 1.

Written from spec/stage-1.md and ledger/stage-1.md only. Every test names the ledger
numbers (R1..R77) it checks. Talks to the product only over HTTP.

    python3 suite.py --url http://127.0.0.1:8080
    python3 suite.py --url URL --restart-cmd "docker kill -s KILL exp1 && docker start exp1"
    python3 suite.py --url URL -k R29 -k idem     # run tests whose name or R tag matches
    python3 suite.py --list                       # list tests and coverage

Exit code 0 when no test failed.
"""
import argparse
import concurrent.futures as cf
import json
import random
import subprocess
import sys
import threading
import time
import traceback
import uuid

from client import Client
from model import Model, vkey

TESTS = []


def test(*reqs, slow=False, restart=False):
    def deco(f):
        TESTS.append({"name": f.__name__, "reqs": reqs, "fn": f, "slow": slow, "restart": restart,
                      "doc": (f.__doc__ or "").strip()})
        return f
    return deco


class Fail(AssertionError):
    pass


class Skip(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


def expect(r, status, code=None, what=""):
    pre = f"{what}: " if what else ""
    check(r.status == status, f"{pre}expected {status}{' ' + code if code else ''}, got {r!r}")
    if status >= 400:
        e = r.json.get("error") if isinstance(r.json, dict) else None
        check(isinstance(e, dict) and isinstance(e.get("code"), str) and isinstance(e.get("message"), str),
              f"{pre}error body must be {{'error': {{'code','message'}}}} (R25), got {r!r}")
        if code:
            check(e["code"] == code, f"{pre}expected code {code}, got {e['code']} ({r!r})")
    return r


# ---------------------------------------------------------------- fixtures
FEED, SCAN, OPS, T1, T2 = "tok-feed", "tok-scanner", "tok-ops", "tok-t1", "tok-t2"


def base_reset(**over):
    b = {
        "teams": [{"team_id": "t1", "token": T1}, {"team_id": "t2", "token": T2}],
        "deployments": [
            {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
            {"deployment_id": "d2", "team_id": "t1", "criticality": 5, "windows": [1]},
            {"deployment_id": "d3", "team_id": "t2", "criticality": 2, "windows": [0, 1, 2, 3, 4, 5, 6]},
        ],
        "feed_token": FEED, "scanner_token": SCAN, "ops_token": OPS,
    }
    b.update(over)
    return b


class W:
    """A test world: the service under test plus the reference model kept in step."""

    def __init__(self, c, reset=None):
        self.c = c
        self.reset_body = reset or base_reset()
        r = c.post("/_test/reset", self.reset_body)
        expect(r, 204, what="reset")
        self.m = Model(self.reset_body)

    # each helper sends one request, checks it against the model, applies it to the model
    def release(self, pkg, ver, day, status=201, code=None, key=None):
        kw = {} if key is None else {"key": key}
        r = self.c.post("/releases", {"package": pkg, "version": ver, "day": day}, FEED, **kw)
        expect(r, status, code, f"release {pkg} {ver} day {day}")
        if status == 201:
            check(r.json == {"release": {"package": pkg, "version": ver, "day": day}}, f"release body (R40): {r!r}")
            self.m.release(pkg, ver, day)
        return r

    def releases(self, pkg, vers, day):
        for v in vers:
            self.release(pkg, v, day)

    def advisory(self, aid, pkg, ranges, sev=50, lik=100, day=0, status=201, code=None):
        body = {"advisory_id": aid, "package": pkg, "ranges": ranges, "severity": sev, "likelihood": lik, "day": day}
        r = self.c.post("/advisories", body, FEED)
        expect(r, status, code, f"advisory {aid}")
        if status == 201:
            self.m.publish(aid, pkg, ranges, sev, lik, day)
            check(r.json == {"advisory": self.m.advisory_view(aid)}, f"advisory body (R42): {r!r}")
        return r

    def exploit(self, aid, day, status=200, code=None):
        r = self.c.post(f"/advisories/{aid}/exploited", {"day": day}, FEED)
        expect(r, status, code, f"exploit {aid}")
        if status == 200:
            self.m.exploit(aid, day)
            check(r.json == {"advisory": self.m.advisory_view(aid)}, f"exploited body (R45): {r!r}")
        return r

    def scan(self, dep, pkgs, day, status=200, code=None):
        lst = [{"package": p, "version": v} for p, v in pkgs.items()] if isinstance(pkgs, dict) else pkgs
        r = self.c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN)
        expect(r, status, code, f"scan {dep}")
        if status == 200:
            self.m.scan(dep, lst, day)
            check_dep(r.json, self.m.deployment_view(dep), "scan response (R47)")
        return r

    def change(self, dep, day, status=200, code=None, **kw):
        body = dict(kw, day=day)
        r = self.c.post(f"/deployments/{dep}/changes", body, OPS)
        expect(r, status, code, f"change {dep}")
        if status == 200:
            self.m.change(dep, day, kw.get("criticality"), kw.get("windows"))
            check_dep(r.json, self.m.deployment_view(dep), "change response (R51)")
        return r

    def plan(self, day, slots, status=201, code=None, validate=True):
        r = self.c.post("/plans", {"day": day, "slots": slots}, OPS)
        expect(r, status, code, f"plan day {day}")
        if status == 201:
            p = r.json.get("plan") if isinstance(r.json, dict) else None
            check(isinstance(p, dict) and set(p) == {"day", "slots", "upgrades"}, f"plan body (R61): {r!r}")
            check(p["day"] == day and p["slots"] == slots, f"plan echo (R61): {r!r}")
            check(isinstance(p["upgrades"], list), f"upgrades list (R61): {r!r}")
            for u in p["upgrades"]:
                check(isinstance(u, dict) and set(u) == {"deployment_id", "package", "version"}, f"upgrade item (R61): {u}")
            if validate:
                errs = self.m.check_plan(day, slots, p["upgrades"])
                check(not errs, f"plan day {day} slots {slots} breaks S§1 (R3/R4): {errs}; plan={p['upgrades']}")
            self.m.plans[day] = p
            self.m.advance(day)
        return r

    # reads
    def exposures(self, token=OPS, **q):
        return all_exposures(self.c, token, **q)

    def assert_matches(self, what=""):
        got = self.exposures()
        want = self.m.exposure_list()
        check(got == want, f"{what} exposures differ from model (R2/R54-R58):\n got  {got}\n want {want}")
        s = self.c.get("/summary", OPS)
        expect(s, 200, what="summary")
        check(s.json == self.m.summary(), f"{what} summary (R66): got {s.json} want {self.m.summary()}")
        for dep in self.m.deps:
            r = self.c.get(f"/deployments/{dep}", OPS)
            expect(r, 200, what=f"GET deployment {dep}")
            check_dep(r.json, self.m.deployment_view(dep), f"{what} GET /deployments/{dep} (R50)")


def check_dep(got, want, what):
    check(isinstance(got, dict) and isinstance(got.get("deployment"), dict), f"{what}: no deployment object: {got}")
    g = dict(got["deployment"])
    w = dict(want)
    # windows order is not fixed by the spec (D2 is a lead decision); compare as sets
    if isinstance(g.get("windows"), list):
        g["windows"] = sorted(g["windows"])
    w["windows"] = sorted(w["windows"])
    check(g == w, f"{what}:\n got  {got['deployment']}\n want {want}")


def all_exposures(c, token=OPS, limit=500, **q):
    out, after = [], None
    for _ in range(10000):
        qs = [f"limit={limit}"] + [f"{k}={v}" for k, v in q.items()]
        if after:
            qs.append("after=" + after)
        r = c.get("/exposures?" + "&".join(qs), token)
        expect(r, 200, what="GET /exposures")
        check(set(r.json) == {"exposures", "has_more"}, f"exposures body keys (R58): {r!r}")
        out += r.json["exposures"]
        if not r.json["has_more"]:
            return out
        check(r.json["exposures"], "has_more true with an empty page (R58)")
        last = r.json["exposures"][-1]
        after = f"{last['deployment_id']}/{last['advisory_id']}"
    raise Fail("pagination did not end")


def summary(c):
    r = c.get("/summary", OPS)
    expect(r, 200, what="summary")
    return r.json


def parallel(n, fn):
    """Run fn(i) for i in range(n) with all n requests released at once."""
    bar = threading.Barrier(n)

    def run(i):
        bar.wait()
        return fn(i)
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(run, range(n)))


# ================================================================ tests
# ---------- runtime contract, reset
@test("R24")
def health_no_auth(c, o):
    expect(c.get("/health"), 200)


@test("R30", "R32")
def reset_replaces_everything(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 3)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=4)
    w.scan("d1", {"libz": "1.0.0"}, 5)
    w.plan(6, 1)
    key = "same-key-after-reset"
    w.release("liby", "1.0.0", 6, key=key)
    w2 = W(c, base_reset(teams=[{"team_id": "t1", "token": "tok-new-t1"}, {"team_id": "t2", "token": T2}],
                         deployments=[{"deployment_id": "d1", "team_id": "t1", "criticality": 1, "windows": [6]}]))
    s = summary(c)
    check(s == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, f"summary after reset (R32): {s}")
    expect(c.get("/deployments/d2", OPS), 404, "not_found", "deployment dropped by reset")
    expect(c.get("/deployments/d1", T1), 401, "unauthenticated", "old team token after reset")
    r = c.get("/deployments/d1", "tok-new-t1")
    expect(r, 200)
    check_dep(r.json, w2.m.deployment_view("d1"), "deployment after reset")
    expect(c.get("/advisories/A1", OPS), 404, "not_found", "advisory after reset")
    w2.release("libz", "1.0.0", 0)            # no already_released, day 0 not stale
    w2.plan(6, 1)                              # no already_planned
    w2.release("liby", "1.0.0", 6, key=key)    # idempotency records cleared: fresh 201
    check(c.get("/exposures", OPS).json == {"exposures": [], "has_more": False}, "no exposures after reset")


INVALID_RESETS = [
    ("missing feed_token", lambda b: b.pop("feed_token")),
    ("missing teams", lambda b: b.pop("teams")),
    ("extra top field", lambda b: b.update(extra=1)),
    ("extra team field", lambda b: b["teams"][0].update(extra=1)),
    ("extra deployment field", lambda b: b["deployments"][0].update(extra=1)),
    ("duplicate team id", lambda b: b["teams"].append({"team_id": "t1", "token": "x9"})),
    ("duplicate deployment id", lambda b: b["deployments"].append(dict(b["deployments"][0]))),
    ("team token equals feed token", lambda b: b["teams"][0].update(token=b["feed_token"])),
    ("ops token equals scanner token", lambda b: b.update(ops_token=b["scanner_token"])),
    ("two teams same token", lambda b: b["teams"][1].update(token=b["teams"][0]["token"])),
    ("empty token", lambda b: b.update(scanner_token="")),
    ("non-string token", lambda b: b.update(ops_token=5)),
    ("empty team id", lambda b: b["teams"][0].update(team_id="")),
    ("team id bad chars", lambda b: b["teams"][0].update(team_id="t 1")),
    ("deployment id too long", lambda b: b["deployments"][0].update(deployment_id="d" * 65)),
    ("unknown team in deployment", lambda b: b["deployments"][0].update(team_id="t9")),
    ("criticality 0", lambda b: b["deployments"][0].update(criticality=0)),
    ("criticality 6", lambda b: b["deployments"][0].update(criticality=6)),
    ("criticality bool", lambda b: b["deployments"][0].update(criticality=True)),
    ("criticality float", lambda b: b["deployments"][0].update(criticality=2.5)),
    ("criticality string", lambda b: b["deployments"][0].update(criticality="3")),
    ("windows empty", lambda b: b["deployments"][0].update(windows=[])),
    ("windows 7", lambda b: b["deployments"][0].update(windows=[7])),
    ("windows -1", lambda b: b["deployments"][0].update(windows=[-1])),
    ("windows duplicate", lambda b: b["deployments"][0].update(windows=[2, 2])),
    ("windows not list", lambda b: b["deployments"][0].update(windows=3)),
    ("teams not list", lambda b: b.update(teams={"t1": "x"})),
]


@test("R30", "R31")
def reset_invalid_changes_nothing(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 2)
    for name, mut in INVALID_RESETS:
        b = json.loads(json.dumps(base_reset(feed_token="nf", scanner_token="ns", ops_token="no",
                                             teams=[{"team_id": "t1", "token": "n1"}, {"team_id": "t2", "token": "n2"}])))
        mut(b)
        expect(c.post("/_test/reset", b), 422, "validation_failed", f"reset with {name}")
    expect(c.post("/_test/reset", raw="{not json"), 422, "validation_failed", "reset malformed JSON")
    expect(c.post("/_test/reset", raw="[]"), 422, "validation_failed", "reset array body")
    # nothing changed: old tokens work, release still there, day still 2
    w.release("libz", "1.0.0", 2, status=409, code="already_released")
    check(summary(c)["day"] == 2, "highest day kept after invalid resets")


@test("R30")
def reset_needs_no_auth_and_accepts_empty_lists(c, o):
    r = c.post("/_test/reset", {"teams": [], "deployments": [], "feed_token": "f", "scanner_token": "s", "ops_token": "o"})
    expect(r, 204, what="reset with no teams")
    expect(c.get("/summary", "o"), 200)


@test("R25", "R28")
def unknown_path_ids_404(c, o):
    W(c)
    expect(c.get("/deployments/nope", OPS), 404, "not_found")
    expect(c.get("/advisories/nope", OPS), 404, "not_found")
    expect(c.post("/deployments/nope/scans", {"day": 1, "packages": []}, SCAN), 404, "not_found")
    expect(c.post("/deployments/nope/changes", {"day": 1, "criticality": 2}, OPS), 404, "not_found")
    expect(c.post("/advisories/nope/exploited", {"day": 1}, FEED), 404, "not_found")
    expect(c.get("/exposures?deployment_id=nope", OPS), 404, "not_found")


# ---------- auth
PROTECTED = [
    ("POST", "/releases", {"package": "p", "version": "1.0.0", "day": 0}),
    ("POST", "/advisories", {"advisory_id": "AX", "package": "p", "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 1, "likelihood": 1, "day": 0}),
    ("POST", "/advisories/A0/exploited", {"day": 0}),
    ("GET", "/advisories/A0", None),
    ("POST", "/deployments/d1/scans", {"day": 0, "packages": []}),
    ("POST", "/deployments/d1/changes", {"day": 0, "criticality": 2}),
    ("GET", "/deployments/d1", None),
    ("GET", "/exposures", None),
    ("GET", "/summary", None),
    ("POST", "/tokens", {"team_id": "t2", "token": "brand-new", "day": 0}),
    ("POST", "/plans", {"day": 0, "slots": 0}),
]
ALLOWED = {
    "feed": {"/releases", "/advisories", "/advisories/A0/exploited"},
    "scanner": {"/deployments/d1/scans"},
    "team": {"/deployments/d1", "/exposures"},
    "ops": {"/advisories/A0", "/deployments/d1/changes", "/deployments/d1", "/exposures", "/summary", "/tokens", "/plans"},
}


def _auth_world(c):
    w = W(c)
    w.advisory("A0", "q", [{"introduced": None, "fixed": None}], day=0)
    return w


@test("R33", "R25")
def auth_missing_or_unknown_401(c, o):
    _auth_world(c)
    for m, p, b in PROTECTED:
        expect(c.request(m, p, body=b), 401, "unauthenticated", f"{m} {p} without token")
        expect(c.request(m, p, body=b, token="who-is-this"), 401, "unauthenticated", f"{m} {p} unknown token")
        expect(c.request(m, p, body=b, headers={"Authorization": "Basic " + OPS}), 401, "unauthenticated",
               f"{m} {p} non-Bearer scheme")
        expect(c.request(m, p, body=b, headers={"Authorization": OPS}), 401, "unauthenticated",
               f"{m} {p} bare token without Bearer")


@test("R33", "R34")
def permission_matrix(c, o):
    toks = {"feed": FEED, "scanner": SCAN, "team": T1, "ops": OPS}
    for who, tok in toks.items():
        for m, p, b in PROTECTED:
            _auth_world(c)
            r = c.request(m, p, body=b, token=tok)
            if p in ALLOWED[who]:
                check(r.status in (200, 201), f"{who} may call {m} {p} (R34) but got {r!r}")
            else:
                expect(r, 403, "forbidden", f"{who} calling {m} {p}")


@test("R35", "R58", "R59")
def team_sees_only_own(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)
    for d in ("d1", "d2", "d3"):
        w.scan(d, {"libz": "1.0.0"}, 1)
    expect(c.get("/deployments/d3", T1), 404, "not_found", "t1 reading t2's deployment")
    expect(c.get("/deployments/d1", T2), 404, "not_found", "t2 reading t1's deployment")
    expect(c.get("/deployments/d1", T1), 200)
    expect(c.get("/exposures?deployment_id=d3", T1), 404, "not_found", "t1 filtering on t2's deployment")
    expect(c.get("/exposures?deployment_id=nope", T1), 404, "not_found", "t1 filtering on unknown deployment")
    got = all_exposures(c, T1)
    check([e["deployment_id"] for e in got] == ["d1", "d2"], f"t1 sees only d1,d2 (R58): {got}")
    check(got == w.m.exposure_list(team="t1"), f"t1 exposures: {got}")
    got = all_exposures(c, T2)
    check([e["deployment_id"] for e in got] == ["d3"], f"t2 sees only d3: {got}")
    check(len(all_exposures(c, OPS)) == 3, "ops sees all")


# ---------- tokens
@test("R36")
def tokens_success_shape(c, o):
    W(c)
    r = c.post("/tokens", {"team_id": "t1", "token": "fresh-team-token", "day": 12}, OPS)
    expect(r, 200)
    check(r.json == {"token": {"team_id": "t1", "day": 12}}, f"team token answer (R36): {r!r}")
    check("fresh-team-token" not in r.text, "answer must not repeat the token")
    for role in ("feed", "scanner"):
        r = c.post("/tokens", {"role": role, "token": f"fresh-{role}", "day": 12}, OPS)
        expect(r, 200, what=f"rotate {role}")
        check(r.json == {"token": {"role": role, "day": 12}}, f"role token answer (R36, ledger f377d71): {r!r}")
        check(f"fresh-{role}" not in r.text, "answer must not repeat the token")


TOKEN_INVALID = [
    ("both role and team_id", {"role": "feed", "team_id": "t1", "token": "n", "day": 1}),
    ("neither role nor team_id", {"token": "n", "day": 1}),
    ("role ops", {"role": "ops", "token": "n", "day": 1}),
    ("role team", {"role": "team", "token": "n", "day": 1}),
    ("role t1", {"role": "t1", "token": "n", "day": 1}),
    ("role null", {"role": None, "token": "n", "day": 1}),
    ("feed field", {"feed": True, "token": "n", "day": 1}),
    ("empty token", {"team_id": "t1", "token": "", "day": 1}),
    ("token number", {"team_id": "t1", "token": 7, "day": 1}),
    ("token null", {"team_id": "t1", "token": None, "day": 1}),
    ("missing token", {"team_id": "t1", "day": 1}),
    ("missing day", {"team_id": "t1", "token": "n"}),
    ("extra field", {"team_id": "t1", "token": "n", "day": 1, "x": 1}),
    ("team_id number", {"team_id": 1, "token": "n", "day": 1}),
    ("team_id bad pattern", {"team_id": "t/1", "token": "n", "day": 1}),
    ("negative day", {"team_id": "t1", "token": "n", "day": -1}),
]


@test("R36", "R26", "R27")
def tokens_invalid_bodies(c, o):
    W(c)
    for name, b in TOKEN_INVALID:
        expect(c.post("/tokens", b, OPS), 422, "validation_failed", f"tokens {name}")
    expect(c.get("/deployments/d1", T1), 200, what="t1 token still valid")
    check(summary(c)["day"] == 0, "422s do not raise day")


@test("R37")
def tokens_unknown_team_404(c, o):
    W(c)
    expect(c.post("/tokens", {"team_id": "t9", "token": "n", "day": 1}, OPS), 404, "not_found")


@test("R38")
def tokens_taken(c, o):
    W(c)
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-second", "day": 1}, OPS), 200)
    for tok, what in [(T1, "t1's old token"), ("t1-second", "t1's current token"), (T2, "another team's"),
                      (OPS, "ops token"), (FEED, "feed token"), (SCAN, "scanner token")]:
        expect(c.post("/tokens", {"team_id": "t2", "token": tok, "day": 2}, OPS), 409, "token_taken", f"team token = {what}")
        expect(c.post("/tokens", {"role": "feed", "token": tok, "day": 2}, OPS), 409, "token_taken", f"feed token = {what}")
    expect(c.get("/deployments/d3", T2), 200, what="t2 unchanged after refusals")
    expect(c.post("/releases", {"package": "p", "version": "1.0.0", "day": 2}, FEED), 201, what="feed unchanged")


@test("R39")
def tokens_rotation(c, o):
    w = W(c)
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-b", "day": 1}, OPS), 200)
    expect(c.get("/deployments/d1", T1), 401, "unauthenticated", "old t1 token")
    expect(c.get("/deployments/d1", "t1-b"), 200, what="new t1 token reads own")
    expect(c.get("/deployments/d3", "t1-b"), 404, "not_found", "new t1 token is still t1")
    expect(c.get("/summary", "t1-b"), 403, "forbidden", "new t1 token acts as team, not ops")
    expect(c.post("/tokens", {"role": "feed", "token": "feed-b", "day": 1}, OPS), 200)
    expect(c.post("/releases", {"package": "p", "version": "1.0.0", "day": 1}, FEED), 401, "unauthenticated", "old feed")
    expect(c.post("/releases", {"package": "p", "version": "1.0.0", "day": 1}, "feed-b"), 201, what="new feed")
    expect(c.post("/tokens", {"role": "scanner", "token": "scan-b", "day": 1}, OPS), 200)
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": []}, SCAN), 401, "unauthenticated", "old scanner")
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": []}, "scan-b"), 200, what="new scanner")
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": []}, "feed-b"), 403, "forbidden", "feed is not scanner")
    # rotate twice: second-generation token works, first-generation is gone
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-c", "day": 2}, OPS), 200)
    expect(c.get("/deployments/d1", "t1-b"), 401, "unauthenticated")
    expect(c.get("/deployments/d1", "t1-c"), 200)
    expect(c.get("/deployments/d3", T2), 200, what="other team untouched")


# ---------- releases, versions, names
BAD_VERSIONS = ["1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "00.0.0", "v1.2.3", "1.2.3-rc1", "1.2.3+b",
                " 1.2.3", "1.2.3 ", "1.2.3\n", "1.2.-3", "-1.2.3", "+1.2.3", "1..3", "", "1.2.x", "1.2.",
                ".1.2", "1234567890.0.0", "0.1234567890.0", "0.0.1234567890", "１.2.3", "1.2.٣",
                "1,2,3", "1.2.3.", "a.b.c"]
GOOD_VERSIONS = ["0.0.0", "999999999.999999999.999999999", "10.0.0", "1.10.0", "100000000.0.1"]
BAD_PACKAGES = ["", "A", "Libz", "-libz", "lib_z", "lib.z", "lib z", "a" * 65, "café", "lib/z", "libz\n"]
GOOD_PACKAGES = ["a", "0", "a-", "0-0", "lib--z", "a" * 64]
BAD_IDS = ["", "a" * 65, "a/b", "a b", "a#b", "a?b", "é", "a\n", "a%2Fb"]
GOOD_IDS = ["A", "a" * 64, "A.b:c_d-1", "9", "..", "-"]


@test("R40", "R18", "R22")
def release_validation(c, o):
    w = W(c)
    for v in BAD_VERSIONS:
        expect(c.post("/releases", {"package": "libz", "version": v, "day": 0}, FEED), 422, "validation_failed",
               f"version {v!r}")
    for v in GOOD_VERSIONS:
        w.release("libz", v, 0)
    for p in BAD_PACKAGES:
        expect(c.post("/releases", {"package": p, "version": "1.0.0", "day": 0}, FEED), 422, "validation_failed",
               f"package {p!r}")
    for p in GOOD_PACKAGES:
        w.release(p, "1.0.0", 0)


@test("R40", "R26", "R27", "R14")
def release_body_shapes(c, o):
    W(c)
    good = {"package": "libz", "version": "1.0.0", "day": 0}
    for k in good:
        b = dict(good)
        b.pop(k)
        expect(c.post("/releases", b, FEED), 422, "validation_failed", f"missing {k}")
    for k, bad in [("package", 5), ("package", None), ("version", 100), ("version", None), ("version", ["1.0.0"])]:
        expect(c.post("/releases", dict(good, **{k: bad}), FEED), 422, "validation_failed", f"{k}={bad!r}")
    expect(c.post("/releases", dict(good, extra=1), FEED), 422, "validation_failed", "unknown field")
    for raw in ["", "{", "null", "[]", "\"x\"", "42", "{\"package\": \"libz\",}"]:
        expect(c.post("/releases", token=FEED, raw=raw), 422, "validation_failed", f"raw body {raw!r}")
    expect(c.post("/releases", good, FEED), 201, what="valid release after all refusals")


BAD_DAYS = [("-1", -1), ("string", "1"), ("bool", True), ("null", None), ("float", 1.5), ("list", [1]), ("object", {})]


@test("R14", "R26", "R7")
def day_type_validation(c, o):
    W(c)
    for name, d in BAD_DAYS:
        expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": d}, FEED), 422,
               "validation_failed", f"release day {name}")
        expect(c.post("/plans", {"day": d, "slots": 1}, OPS), 422, "validation_failed", f"plan day {name}")
    check(summary(c)["day"] == 0, "no day raised")


@test("R26", "R7")
def day_float_integral_rejected(c, o):
    """Ledger R26: floats are not integers, even 1.0."""
    W(c)
    expect(c.post("/releases", token=FEED, raw='{"package": "libz", "version": "1.0.0", "day": 1.0}'),
           422, "validation_failed", "day 1.0")


@test("R14")
def day_required_everywhere(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}])
    cases = [
        (FEED, "/releases", {"package": "libz", "version": "2.0.0"}),
        (FEED, "/advisories", {"advisory_id": "A2", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
                               "severity": 1, "likelihood": 1}),
        (FEED, "/advisories/A1/exploited", {}),
        (SCAN, "/deployments/d1/scans", {"packages": []}),
        (OPS, "/deployments/d1/changes", {"criticality": 2}),
        (OPS, "/tokens", {"team_id": "t1", "token": "nn"}),
        (OPS, "/plans", {"slots": 1}),
    ]
    for tok, p, b in cases:
        expect(c.post(p, b, tok), 422, "validation_failed", f"{p} without day")


@test("R41", "R40")
def release_duplicates(c, o):
    w = W(c)
    w.release("libz", "1.2.0", 0)
    w.release("libz", "1.2.0", 1, status=409, code="already_released")
    w.release("libz", "1.2.1", 1)
    w.release("liba", "1.2.0", 1)   # same version, other package
    check(summary(c)["day"] == 1, "day after releases")


# ---------- advisories
@test("R42", "R46")
def advisory_create_and_get(c, o):
    w = W(c)
    r = w.advisory("A1", "never-released", [{"introduced": "1.0.0", "fixed": "1.2.0"}], sev=75, lik=120, day=3)
    check(r.json["advisory"]["published_day"] == 3 and r.json["advisory"]["exploited_day"] is None, f"{r!r}")
    g = c.get("/advisories/A1", OPS)
    expect(g, 200)
    check(g.json == {"advisory": w.m.advisory_view("A1")}, f"GET advisory (R46): {g!r}")
    expect(c.get("/advisories/A2", OPS), 404, "not_found")
    ten = [{"introduced": f"{i}.0.0", "fixed": f"{i}.5.0"} for i in range(10)]
    w.advisory("A10", "libz", ten, sev=0, lik=0, day=3)
    w.advisory("A11", "libz", [{"introduced": None, "fixed": None}], sev=100, lik=1000, day=3)
    w.advisory("A12", "libz", [{"introduced": None, "fixed": "1.0.0"}, {"introduced": "2.0.0", "fixed": None}], day=3)
    for aid in GOOD_IDS:
        w.advisory(aid, "libz", [{"introduced": None, "fixed": None}], day=3)


@test("R42", "R21", "R18", "R22", "R26", "R27")
def advisory_validation(c, o):
    W(c)
    good = {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
            "severity": 50, "likelihood": 500, "day": 0}
    rng = lambda i, f: {"introduced": i, "fixed": f}
    bad = [
        ("no ranges", {"ranges": []}),
        ("11 ranges", {"ranges": [rng(f"{i}.0.0", f"{i}.1.0") for i in range(11)]}),
        ("ranges not list", {"ranges": rng(None, None)}),
        ("introduced == fixed", {"ranges": [rng("1.0.0", "1.0.0")]}),
        ("introduced > fixed", {"ranges": [rng("1.10.0", "1.9.0")]}),
        ("introduced > fixed (patch)", {"ranges": [rng("1.0.10", "1.0.9")]}),
        ("range missing fixed", {"ranges": [{"introduced": "1.0.0"}]}),
        ("range missing introduced", {"ranges": [{"fixed": "1.0.0"}]}),
        ("range extra field", {"ranges": [{"introduced": None, "fixed": None, "last_affected": None}]}),
        ("range bad version", {"ranges": [rng("1.0", None)]}),
        ("range version number", {"ranges": [rng(1, None)]}),
        ("range not object", {"ranges": ["1.0.0"]}),
        ("severity 101", {"severity": 101}), ("severity -1", {"severity": -1}),
        ("severity float", {"severity": 50.5}), ("severity bool", {"severity": True}),
        ("severity string", {"severity": "50"}), ("severity null", {"severity": None}),
        ("likelihood 1001", {"likelihood": 1001}), ("likelihood -1", {"likelihood": -1}),
        ("likelihood float", {"likelihood": 0.5}),
        ("bad package", {"package": "LibZ"}), ("bad id", {"advisory_id": "A 1"}), ("long id", {"advisory_id": "A" * 65}),
        ("id number", {"advisory_id": 1}),
        ("extra field", {"cvss": 5}),
        ("exploited_day given", {"exploited_day": None}),
        ("published_day given", {"published_day": 0}),
    ]
    for name, patch in bad:
        expect(c.post("/advisories", dict(good, **patch), FEED), 422, "validation_failed", f"advisory {name}")
    for k in good:
        b = dict(good)
        b.pop(k)
        expect(c.post("/advisories", b, FEED), 422, "validation_failed", f"advisory missing {k}")
    for bid in BAD_IDS:
        expect(c.post("/advisories", dict(good, advisory_id=bid), FEED), 422, "validation_failed", f"advisory_id {bid!r}")
    expect(c.post("/advisories", good, FEED), 201, what="valid advisory")


@test("R43")
def advisory_duplicate(c, o):
    w = W(c)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=1)
    w.advisory("A1", "liby", [{"introduced": None, "fixed": None}], day=2, status=409, code="already_exists")
    g = c.get("/advisories/A1", OPS)
    check(g.json["advisory"]["package"] == "libz", "first advisory kept")
    w.advisory("a1", "libz", [{"introduced": None, "fixed": None}], day=2)  # ids are case-sensitive


@test("R45", "R57")
def exploited_flag(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.scan("d1", {"libz": "1.0.0"}, 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=2)
    check(w.exposures()[0]["exploited"] is False, "not exploited yet")
    w.exploit("A1", 9)
    check(w.exposures()[0]["exploited"] is True, "exploited after flag (R57)")
    w.exploit("A1", 10, status=409, code="already_exploited")
    check(c.get("/advisories/A1", OPS).json["advisory"]["exploited_day"] == 9, "first exploited_day kept")
    w.exploit("A9", 10, status=404, code="not_found")
    expect(c.post("/advisories/A1/exploited", {"day": 10, "x": 1}, FEED), 422, "validation_failed", "extra field")
    expect(c.post("/advisories/A1/exploited", {}, FEED), 422, "validation_failed", "no day")
    w.assert_matches("after exploit")


# ---------- scans and deployments
@test("R47", "R50", "R1", "R23")
def scan_replaces_and_orders(c, o):
    w = W(c)
    g = c.get("/deployments/d1", OPS)
    expect(g, 200)
    check_dep(g.json, w.m.deployment_view("d1"), "fresh deployment (last_scan_day null)")
    check(g.json["deployment"]["last_scan_day"] is None, "last_scan_day null before first scan")
    for p in ["liba", "lib-a", "lib10", "lib9", "a", "z", "0lib"]:
        w.release(p, "1.0.0", 0)
    w.release("lib9", "1.10.0", 0)
    w.scan("d1", {"z": "1.0.0", "lib9": "1.10.0", "lib10": "1.0.0", "liba": "1.0.0", "lib-a": "1.0.0", "a": "1.0.0", "0lib": "1.0.0"}, 4)
    got = [p["package"] for p in c.get("/deployments/d1", OPS).json["deployment"]["packages"]]
    check(got == ["0lib", "a", "lib-a", "lib10", "lib9", "liba", "z"], f"packages in string order (R23/R50): {got}")
    w.scan("d1", {"lib9": "1.0.0"}, 5)
    w.scan("d2", [], 5)
    w.scan("d1", [], 6)
    check(c.get("/deployments/d1", OPS).json["deployment"]["last_scan_day"] == 6, "empty scan sets last_scan_day (R50)")
    w.assert_matches("after replacing scans")
    w.change("d1", 7, criticality=1)
    check(c.get("/deployments/d1", OPS).json["deployment"]["packages"] == [], "change does not alter packages (R1)")


@test("R48", "R49", "R26", "R27", "R18", "R22")
def scan_validation(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.release("liby", "2.0.0", 0)
    bad = [
        ("package twice", [{"package": "libz", "version": "1.0.0"}, {"package": "libz", "version": "1.0.0"}]),
        ("package twice, different versions", [{"package": "libz", "version": "1.0.0"}, {"package": "libz", "version": "2.0.0"}]),
        ("entry missing version", [{"package": "libz"}]),
        ("entry extra field", [{"package": "libz", "version": "1.0.0", "arch": "x86"}]),
        ("bad version", [{"package": "libz", "version": "1.0"}]),
        ("bad package", [{"package": "LIBZ", "version": "1.0.0"}]),
        ("entry not object", ["libz@1.0.0"]),
        ("packages not list", {"libz": "1.0.0"}),
        ("packages null", None),
    ]
    for name, pk in bad:
        expect(c.post("/deployments/d1/scans", {"day": 1, "packages": pk}, SCAN), 422, "validation_failed", f"scan {name}")
    expect(c.post("/deployments/d1/scans", {"day": 1}, SCAN), 422, "validation_failed", "scan without packages")
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": [], "x": 0}, SCAN), 422, "validation_failed", "scan extra")
    w.scan("d1", {"libz": "1.0.0"}, 1)
    w.scan("d1", {"libz": "1.0.1"}, 2, status=409, code="unknown_release")
    w.scan("d1", {"libz": "2.0.0"}, 2, status=409, code="unknown_release")  # released for liby only
    w.scan("d1", {"libx": "1.0.0"}, 2, status=409, code="unknown_release")
    w.scan("d1", {"libz": "1.0.0", "libx": "1.0.0"}, 2, status=409, code="unknown_release")
    w.assert_matches("refused scans changed nothing")
    check(summary(c)["day"] == 1, "refused scans do not raise day (R16)")


@test("R51", "R26", "R27", "R31")
def change_validation(c, o):
    w = W(c)
    for name, b in [("neither field", {}), ("criticality 0", {"criticality": 0}), ("criticality 6", {"criticality": 6}),
                    ("criticality bool", {"criticality": True}), ("criticality float", {"criticality": 2.0}),
                    ("windows empty", {"windows": []}), ("windows 7", {"windows": [7]}), ("windows dup", {"windows": [1, 1]}),
                    ("windows -1", {"windows": [-1]}), ("windows not list", {"windows": 1}),
                    ("windows strings", {"windows": ["1"]}), ("extra", {"criticality": 2, "team_id": "t2"}),
                    ("valid + bad", {"criticality": 2, "windows": [8]})]:
        expect(c.post("/deployments/d1/changes", dict(b, day=1), OPS), 422, "validation_failed", f"change {name}")
    w.assert_matches("refused changes")
    w.change("d1", 1, criticality=5)
    w.change("d1", 2, windows=[6, 0, 2])
    w.change("d1", 3, criticality=1, windows=[0, 1, 2, 3, 4, 5, 6])
    w.assert_matches("after changes")


@test("D2", "R50", "R51")
def windows_returned_in_given_order(c, o):
    """Lead decision D2: windows are returned in the order last given."""
    w = W(c, base_reset(deployments=[{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [5, 1]}]))
    r = c.get("/deployments/d1", OPS)
    check(r.json["deployment"]["windows"] == [5, 1], f"windows from reset in given order (D2): {r!r}")
    r = c.post("/deployments/d1/changes", {"day": 1, "windows": [6, 0, 3]}, OPS)
    expect(r, 200)
    check(r.json["deployment"]["windows"] == [6, 0, 3], f"change answer windows in given order (D2): {r!r}")
    check(c.get("/deployments/d1", T1).json["deployment"]["windows"] == [6, 0, 3], "GET after change (D2)")


@test("R52", "R53", "R65", "R66")
def change_moves_weight_not_fix_by(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.release("libz", "2.0.0", 0)
    w.scan("d1", {"libz": "1.0.0"}, 1)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=95, day=2)
    fb = w.exposures()[0]["fix_by"]
    check(fb == 9, f"fix_by 2+7 (R56): {fb}")
    check(summary(c)["risk"] == 3 * 95, "risk with criticality 3")
    w.change("d1", 3, criticality=5)
    check(summary(c)["risk"] == 5 * 95, f"risk uses new criticality (R52): {summary(c)}")
    check(w.exposures()[0]["fix_by"] == 9, "fix_by unchanged by change (R53)")
    w.change("d1", 4, windows=[5])
    check(w.exposures()[0]["fix_by"] == 9, "fix_by unchanged by windows change (R53)")
    # plans after the change use the new windows: day 7 (mod 0) no longer in d1's windows
    r = w.plan(7, 5)
    check(r.json["plan"]["upgrades"] == [], f"d1 windows [5] exclude day 7 (R52): {r!r}")
    r = w.plan(12, 5)   # 12 mod 7 = 5
    check(r.json["plan"]["upgrades"] == [{"deployment_id": "d1", "package": "libz", "version": "2.0.0"}], f"{r!r}")
    w.assert_matches()


# ---------- exposures
@test("R44", "R54", "R2", "R20", "R19")
def exposure_open_close_reopen(c, o):
    w = W(c)
    w.releases("libz", ["1.0.0", "1.1.0", "1.2.0", "1.9.0", "1.10.0", "2.0.0"], 0)
    w.scan("d1", {"libz": "1.0.0"}, 1)
    w.advisory("A1", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], sev=75, day=3)
    e = w.exposures()
    check(len(e) == 1 and e[0]["opened_day"] == 3 and e[0]["fix_by"] == 33, f"opened by publication on day 3 (R44): {e}")
    w.scan("d1", {"libz": "1.2.0"}, 5)           # == fixed: outside
    check(w.exposures() == [], "closed at fixed version (R20)")
    w.scan("d1", {"libz": "1.1.0"}, 8)           # back inside: new exposure
    e = w.exposures()
    check(len(e) == 1 and e[0]["opened_day"] == 8 and e[0]["fix_by"] == 38, f"reopened is new exposure (R54): {e}")
    w.advisory("A2", "libz", [{"introduced": "1.9.0", "fixed": "1.10.0"}], sev=40, day=9)
    check(len(w.exposures()) == 1, "1.1.0 not in [1.9.0,1.10.0)")
    w.scan("d1", {"libz": "1.9.0"}, 10)
    w.assert_matches("1.9.0 in [1.9.0,1.10.0) numerically (R19)")
    w.scan("d1", {"libz": "1.10.0"}, 11)
    w.assert_matches("1.10.0 is >= fixed 1.10.0 numerically (R19)")
    check(w.exposures() == [], "nothing open at 1.10.0")
    w.advisory("A3", "libz", [{"introduced": None, "fixed": None}], sev=10, day=12)
    w.advisory("A4", "libz", [{"introduced": "2.0.0", "fixed": None}], sev=10, day=12)
    w.advisory("A5", "libz", [{"introduced": None, "fixed": "1.10.0"}], sev=10, day=12)
    w.advisory("A6", "libz", [{"introduced": None, "fixed": "1.10.1"}], sev=10, day=12)
    w.advisory("A7", "libz", [{"introduced": "1.10.0", "fixed": "1.10.1"}], sev=10, day=12)
    w.assert_matches("boundary ranges (R20)")
    check([e["advisory_id"] for e in w.exposures()] == ["A3", "A6", "A7"], f"{w.exposures()}")
    w.scan("d1", [], 13)
    check(w.exposures() == [], "empty scan closes everything")


@test("R60", "R5", "R55")
def exposure_version_change_inside_range(c, o):
    w = W(c)
    w.releases("libz", ["1.0.0", "1.1.0", "3.0.0", "3.5.0"], 0)
    w.scan("d1", {"libz": "1.0.0"}, 1)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}, {"introduced": "3.0.0", "fixed": "4.0.0"}], sev=95, day=2)
    w.scan("d1", {"libz": "1.1.0"}, 4)
    e = w.exposures()
    check(len(e) == 1 and e[0]["opened_day"] == 2 and e[0]["fix_by"] == 9 and e[0]["version"] == "1.1.0",
          f"same exposure, new version (R60): {e}")
    w.scan("d1", {"libz": "3.5.0"}, 5)           # jumps into the other range: still exposed throughout
    e = w.exposures()
    check(len(e) == 1 and e[0]["opened_day"] == 2 and e[0]["version"] == "3.5.0", f"still the same exposure: {e}")
    w.advisory("A2", "libz", [{"introduced": None, "fixed": "3.6.0"}, {"introduced": "3.0.0", "fixed": "4.0.0"}], sev=10, day=6)
    e2 = [x for x in w.exposures() if x["advisory_id"] == "A2"]
    check(len(e2) == 1 and e2[0]["opened_day"] == 6, f"overlapping ranges give one exposure (R60): {e2}")
    w.assert_matches("overlapping ranges")
    check(set(e[0]) == {"deployment_id", "advisory_id", "package", "version", "opened_day", "fix_by", "exploited", "overdue"},
          f"exposure fields (R55): {sorted(e[0])}")


@test("R56")
def fix_by_by_severity(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.scan("d1", {"libz": "1.0.0"}, 0)
    exp = {}
    for sev, add in [(100, 7), (90, 7), (89, 30), (70, 30), (69, 90), (40, 90), (39, 180), (1, 180), (0, 180)]:
        aid = f"S{sev:03d}"
        w.advisory(aid, "libz", [{"introduced": None, "fixed": None}], sev=sev, day=5)
        exp[aid] = 5 + add
    got = {e["advisory_id"]: e["fix_by"] for e in w.exposures()}
    check(got == exp, f"fix_by (R56): got {got} want {exp}")


@test("R57", "R65", "R66", "R15")
def overdue_boundary_and_multipliers(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.scan("d1", {"libz": "1.0.0"}, 1)              # d1 criticality 3
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], sev=95, day=1)   # fix_by 8
    w.release("bump", "0.0.8", 8)
    e = w.exposures()[0]
    check(e["overdue"] is False, f"day 8 == fix_by: not overdue (R57): {e}")
    check(summary(c) == {"day": 8, "open_exposures": 1, "overdue": 0, "exploited_open": 0, "risk": 285}, f"{summary(c)}")
    w.release("bump", "0.0.9", 9)
    check(w.exposures()[0]["overdue"] is True, "day 9 > fix_by 8: overdue")
    check(summary(c) == {"day": 9, "open_exposures": 1, "overdue": 1, "exploited_open": 0, "risk": 285 * 5}, f"{summary(c)}")
    w.exploit("A1", 9)
    check(summary(c) == {"day": 9, "open_exposures": 1, "overdue": 1, "exploited_open": 1, "risk": 285 * 50}, f"{summary(c)}")
    w.release("bump", "0.0.10", 9)                    # equal day accepted (R15)
    w.assert_matches()


@test("R58", "R23")
def exposure_order(c, o):
    deps = [{"deployment_id": i, "team_id": "t1", "criticality": 1, "windows": [0]}
            for i in ["d9", "d10", "D1", "d1", "d-1", "d_1", "d.1", "d:1"]]
    w = W(c, base_reset(deployments=deps))
    w.release("libz", "1.0.0", 0)
    for d in deps:
        w.scan(d["deployment_id"], {"libz": "1.0.0"}, 0)
    for aid in ["A9", "A10", "a1", "A1", "B"]:
        w.advisory(aid, "libz", [{"introduced": None, "fixed": None}], day=1)
    got = [(e["deployment_id"], e["advisory_id"]) for e in w.exposures()]
    want = sorted((d["deployment_id"], a) for d in deps for a in ["A9", "A10", "a1", "A1", "B"])
    check(got == want, f"order by deployment_id then advisory_id, plain string compare (R58/R23):\n got  {got}\n want {want}")
    first = c.get("/exposures", OPS).json["exposures"][0]
    check((first["deployment_id"], first["advisory_id"]) == ("D1", "A1"), f"first exposure: {first}")


@test("R59")
def exposure_pagination(c, o):
    deps = [{"deployment_id": f"d{i:02d}", "team_id": "t1", "criticality": 1, "windows": [0]} for i in range(3)]
    w = W(c, base_reset(deployments=deps))
    w.release("libz", "1.0.0", 0)
    for d in deps:
        w.scan(d["deployment_id"], {"libz": "1.0.0"}, 0)
    for i in range(45):
        w.advisory(f"A{i:02d}", "libz", [{"introduced": None, "fixed": None}], day=1)
    full = w.m.exposure_list()          # 135
    r = c.get("/exposures", OPS)
    expect(r, 200)
    check(r.json["exposures"] == full[:100] and r.json["has_more"] is True, "default limit 100 (R59)")
    r = c.get("/exposures?limit=500", OPS)
    check(r.json["exposures"] == full and r.json["has_more"] is False, "limit 500 returns all 135")
    r = c.get("/exposures?limit=135", OPS)
    check(len(r.json["exposures"]) == 135 and r.json["has_more"] is False, "exactly limit remaining: has_more false")
    r = c.get("/exposures?limit=134", OPS)
    check(len(r.json["exposures"]) == 134 and r.json["has_more"] is True, "one more remaining: has_more true")
    check(all_exposures(c, OPS, limit=1) == full, "walking limit=1 pages")
    check(all_exposures(c, OPS, limit=7) == full, "walking limit=7 pages")
    r = c.get("/exposures?limit=5&after=d01/A40", OPS)
    i = full.index(next(e for e in full if (e["deployment_id"], e["advisory_id"]) == ("d01", "A40")))
    check(r.json["exposures"] == full[i + 1:i + 6], f"after continues strictly after: {r!r}")
    # after a key that is not an open exposure: continue with what sorts after it
    r = c.get("/exposures?limit=3&after=d01/A405", OPS)
    j = next(k for k, e in enumerate(full) if (e["deployment_id"], e["advisory_id"]) > ("d01", "A405"))
    check(r.json["exposures"] == full[j:j + 3], f"after a non-existent key: {r!r}")
    r = c.get("/exposures?after=zzz/zzz", OPS)
    check(r.json == {"exposures": [], "has_more": False}, f"after past the end: {r!r}")
    r = c.get("/exposures?deployment_id=d01&limit=500", OPS)
    check(r.json["exposures"] == [e for e in full if e["deployment_id"] == "d01"], "deployment_id filter")
    r = c.get("/exposures?deployment_id=d01&after=d01/A43", OPS)
    check(r.json["exposures"] == [e for e in full if e["deployment_id"] == "d01"][44:], f"filter + after: {r!r}")
    for q in ["limit=0", "limit=501", "limit=-1", "limit=abc", "limit=1.5", "limit=", "after=d01", "after=d01/",
              "after=/A01", "after=a/b/c", "after=", "after=d%2001/A01"]:
        expect(c.get("/exposures?" + q, OPS), 422, "validation_failed", f"/exposures?{q}")
    expect(c.get("/exposures?limit=1", OPS), 200)
    expect(c.get("/exposures?limit=500", OPS), 200)
    r = c.get("/exposures?deployment_id=d00", T2)
    expect(r, 404, "not_found", "other team's deployment filter")


# ---------- plans
@test("R61", "R62")
def plan_basics(c, o):
    w = W(c)
    r = w.plan(0, 0)
    check(r.json == {"plan": {"day": 0, "slots": 0, "upgrades": []}}, f"{r!r}")
    w.plan(0, 3, status=409, code="already_planned")
    for s in [-1, 1001, 1.5, True, "1", None]:
        expect(c.post("/plans", {"day": 1, "slots": s}, OPS), 422, "validation_failed", f"slots {s!r}")
    expect(c.post("/plans", {"day": 1, "slots": 1, "x": 0}, OPS), 422, "validation_failed", "extra field")
    expect(c.post("/plans", {"day": 1}, OPS), 422, "validation_failed", "no slots")
    w.plan(1, 1000)
    w.plan(1, 1, status=409, code="already_planned")
    w.plan(2, 0)


@test("R3", "R4", "R17", "R63", "R64", "R1")
def plan_rules_targeted(c, o):
    w = W(c)   # d1 windows [0,3] crit 3; d2 [1] crit 5; d3 all days crit 2
    w.releases("libz", ["1.0.0", "1.1.0", "1.5.0", "2.0.0", "2.1.0"], 0)
    w.releases("liby", ["0.9.0", "1.0.0"], 0)
    for d in ("d1", "d2", "d3"):
        w.scan(d, {"libz": "1.0.0", "liby": "1.0.0"}, 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": "1.5.0"}], sev=60, day=0)
    w.advisory("A2", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=80, day=0)
    w.advisory("A3", "liby", [{"introduced": "0.5.0", "fixed": None}], sev=99, day=0)   # no newer release closes it
    before = {d: c.get(f"/deployments/{d}", OPS).json for d in ("d1", "d2", "d3")}
    # day 7: mod 7 = 0 -> d1 and d3 in window, d2 not
    r = w.plan(7, 1)
    ups = r.json["plan"]["upgrades"]
    check(len(ups) == 1, f"slots 1 with closable exposures -> exactly 1 upgrade (R4): {ups}")
    r = w.plan(8, 10)    # mod 1: d2, d3
    check(sorted(u["deployment_id"] for u in r.json["plan"]["upgrades"] if u["package"] == "libz") == ["d2", "d3"], f"{r!r}")
    r = w.plan(9, 10)    # mod 2: d3 only
    check({u["deployment_id"] for u in r.json["plan"]["upgrades"]} <= {"d3"}, f"{r!r}")
    r = w.plan(12, 10)   # mod 5: d3 only
    check({u["deployment_id"] for u in r.json["plan"]["upgrades"]} <= {"d3"}, f"{r!r}")
    r = w.plan(14, 10)   # mod 0: d1, d3
    ups = r.json["plan"]["upgrades"]
    deps = sorted(u["deployment_id"] for u in ups)
    check(deps == ["d1", "d3"], f"only in-window deployments, one libz upgrade each (R3/R4/R17): {ups}")
    check(all(u["package"] == "libz" for u in ups), f"liby has no closing newer release -> not required: {ups}")
    r = w.plan(17, 0)
    check(r.json["plan"]["upgrades"] == [], "slots 0")
    after = {d: c.get(f"/deployments/{d}", OPS).json for d in ("d1", "d2", "d3")}
    check(before == after, "plans change nothing a deployment runs (R64/R1)")
    w.assert_matches("after plans")


@test("R3", "R4")
def plan_never_downgrades_or_invents(c, o):
    w = W(c)
    w.releases("libz", ["1.0.0", "1.6.0", "1.7.0"], 0)
    w.scan("d3", {"libz": "1.6.0"}, 0)
    w.advisory("A1", "libz", [{"introduced": "1.5.0", "fixed": None}], sev=99, day=0)
    r = w.plan(0, 5)
    check(r.json["plan"]["upgrades"] == [] or all(vkey(u["version"]) > vkey("1.6.0") for u in r.json["plan"]["upgrades"]),
          f"older 1.0.0 would close but is not newer (R3): {r!r}")
    w.advisory("A2", "libz", [{"introduced": "1.6.0", "fixed": "1.8.0"}], sev=99, day=1)
    r = w.plan(1, 5)    # fix 1.8.0 not released: nothing may be invented
    for u in r.json["plan"]["upgrades"]:
        check(u["version"] in ("1.7.0",), f"only released versions (R3): {u}")
    w.release("libz", "1.8.0", 2)
    r = w.plan(2, 5)
    check(len(r.json["plan"]["upgrades"]) == 1, f"one upgrade per deployment+package even with two closable advisories (R3/R4): {r!r}")
    w.release("libz", "9.0.0", 3)
    r = w.plan(3, 5)
    check(len(r.json["plan"]["upgrades"]) == 1, f"{r!r}")


@test("R4")
def plan_fills_slots_when_closable(c, o):
    deps = [{"deployment_id": f"d{i:03d}", "team_id": "t1", "criticality": 1 + i % 5, "windows": [i % 7, (i + 3) % 7]}
            for i in range(40)]
    w = W(c, base_reset(deployments=deps))
    for p in ("pa", "pb", "pc"):
        w.releases(p, ["1.0.0", "1.1.0", "1.2.0", "2.0.0"], 0)
    for d in deps:
        w.scan(d["deployment_id"], {"pa": "1.0.0", "pb": "1.1.0", "pc": "1.2.0"}, 0)
    w.advisory("XA", "pa", [{"introduced": None, "fixed": "1.1.0"}], sev=50, day=0)
    w.advisory("XB", "pb", [{"introduced": "1.1.0", "fixed": "2.0.0"}], sev=91, day=0)
    w.advisory("XC", "pc", [{"introduced": "1.0.0", "fixed": "1.2.1"}, {"introduced": "2.0.0", "fixed": None}], sev=30, day=0)
    for day in range(1, 15):
        w.plan(day, [1, 3, 8, 1000][day % 4])
    w.assert_matches()


# ---------- day handling
@test("R15", "R16")
def stale_time_every_endpoint(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)
    w.release("libz", "1.1.0", 10)
    cases = [
        (FEED, "/releases", {"package": "libz", "version": "2.0.0", "day": 9}),
        (FEED, "/advisories", {"advisory_id": "A2", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
                               "severity": 1, "likelihood": 1, "day": 9}),
        (FEED, "/advisories/A1/exploited", {"day": 9}),
        (SCAN, "/deployments/d1/scans", {"day": 9, "packages": [{"package": "libz", "version": "1.0.0"}]}),
        (OPS, "/deployments/d1/changes", {"day": 9, "criticality": 1}),
        (OPS, "/tokens", {"team_id": "t1", "token": "nt", "day": 9}),
        (OPS, "/plans", {"day": 9, "slots": 5}),
    ]
    for tok, p, b in cases:
        expect(c.post(p, b, tok), 409, "stale_time", f"{p} day 9 < 10")
    w.assert_matches("stale refusals changed nothing")
    expect(c.get("/deployments/d1", T1), 200, what="t1 token not rotated")
    for tok, p, b in cases:   # same requests at the highest day are accepted (equal day allowed)
        r = c.post(p, dict(b, day=10), tok)
        check(r.status in (200, 201), f"{p} at day 10 == highest: {r!r}")


@test("R16")
def failures_do_not_raise_day(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)
    w.exploit("A1", 0)
    w.plan(0, 1)
    w.release("libz", "1.0.0", 50, status=409, code="already_released")
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=51, status=409, code="already_exists")
    w.exploit("A1", 52, status=409, code="already_exploited")
    w.scan("d1", {"libz": "9.9.9"}, 53, status=409, code="unknown_release")
    expect(c.post("/tokens", {"team_id": "t9", "token": "x", "day": 54}, OPS), 404, "not_found")
    expect(c.post("/tokens", {"team_id": "t1", "token": T2, "day": 55}, OPS), 409, "token_taken")
    w.plan(0, 1, status=409, code="already_planned")
    expect(c.post("/releases", {"package": "LIBZ", "version": "1.0.0", "day": 57}, FEED), 422)
    expect(c.post("/deployments/zz/scans", {"day": 58, "packages": []}, SCAN), 404)
    expect(c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 59}, SCAN), 403)
    expect(c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 60}, "nobody"), 401)
    check(summary(c)["day"] == 0, f"no failure raised the day (R16): {summary(c)}")
    w.release("libz", "2.0.0", 1)
    check(summary(c)["day"] == 1, "a 201 raises it")


@test("R7", "R14", "R56")
def large_day_exact(c, o):
    w = W(c)
    big = 2 ** 60 + 1
    w.release("libz", "1.0.0", big)
    w.scan("d1", {"libz": "1.0.0"}, big)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], sev=95, day=big)
    e = w.exposures()[0]
    check(e["opened_day"] == big and e["fix_by"] == big + 7, f"exact day arithmetic (R7): {e}")
    check(summary(c)["day"] == big, f"{summary(c)}")
    w.release("libz", "1.0.1", big - 1, status=409, code="stale_time")


# ---------- check order
@test("R29")
def check_order(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)
    w.plan(5, 0)
    w.release("libz", "1.1.0", 10)
    bad_body = {"package": "LIBZ", "version": "x", "day": -1, "extra": 1}
    # token first
    expect(c.post("/deployments/nope/scans", bad_body, "unknown-token", key=None), 401, "unauthenticated", "401 beats 404/422")
    expect(c.post("/releases", bad_body, None, key=None), 401, "unauthenticated", "401 beats 422 and missing key")
    # permission next
    expect(c.post("/deployments/nope/scans", bad_body, FEED, key=None), 403, "forbidden", "403 beats 404/422")
    expect(c.get("/advisories/nope", T1), 403, "forbidden", "403 beats 404 on GET")
    expect(c.get("/deployments/nope", SCAN), 403, "forbidden", "403 beats 404 on GET deployment")
    expect(c.post("/advisories/nope/exploited", {"day": 1}, OPS), 403, "forbidden", "ops may not flag exploited")
    # path ids before body
    expect(c.post("/deployments/nope/scans", bad_body, SCAN, key=None), 404, "not_found", "404 beats 422 and missing key")
    expect(c.post("/advisories/nope/exploited", {"day": "x"}, FEED), 404, "not_found", "404 beats 422")
    expect(c.post("/deployments/nope/changes", {"day": 1}, OPS), 404, "not_found", "404 beats 422 (change w/o fields)")
    # body before stale_time and before state
    expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 1, "x": 1}, FEED), 422, "validation_failed",
           "422 beats stale_time / already_released")
    expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED, key=None), 422, "validation_failed",
           "missing key beats stale_time")
    expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED, key="k" * 201), 422,
           "validation_failed", "201-char key beats stale_time")
    # stale_time before state the request needs
    expect(c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 9}, FEED), 409, "stale_time",
           "stale beats already_released")
    expect(c.post("/advisories", {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
                                  "severity": 1, "likelihood": 1, "day": 9}, FEED), 409, "stale_time", "stale beats already_exists")
    expect(c.post("/deployments/d1/scans", {"day": 9, "packages": [{"package": "nope", "version": "1.0.0"}]}, SCAN),
           409, "stale_time", "stale beats unknown_release")
    expect(c.post("/tokens", {"team_id": "t9", "token": "zz", "day": 9}, OPS), 409, "stale_time", "stale beats unknown team 404")
    expect(c.post("/tokens", {"team_id": "t1", "token": OPS, "day": 9}, OPS), 409, "stale_time", "stale beats token_taken")
    expect(c.post("/plans", {"day": 5, "slots": 1}, OPS), 409, "stale_time", "stale beats already_planned")
    w.exploit("A1", 10)
    expect(c.post("/advisories/A1/exploited", {"day": 9}, FEED), 409, "stale_time", "stale beats already_exploited")
    # repeated key before stale_time
    k = "order-key"
    expect(c.post("/releases", {"package": "libq", "version": "1.0.0", "day": 10}, FEED, key=k), 201)
    w.m.release("libq", "1.0.0", 10)
    expect(c.post("/releases", {"package": "libq", "version": "2.0.0", "day": 3}, FEED, key=k), 409,
           "idempotency_key_reuse", "key reuse beats stale_time")
    # body before repeated key
    expect(c.post("/releases", {"package": "libq", "version": "2.0.0", "day": 10, "x": 1}, FEED, key=k), 422,
           "validation_failed", "422 beats key reuse")


# ---------- idempotency
MUTATIONS = [
    (FEED, "/releases", {"package": "libk", "version": "1.0.0", "day": 1}),
    (FEED, "/advisories", {"advisory_id": "AK", "package": "libk", "ranges": [{"introduced": None, "fixed": None}],
                           "severity": 1, "likelihood": 1, "day": 1}),
    (FEED, "/advisories/A1/exploited", {"day": 1}),
    (SCAN, "/deployments/d1/scans", {"day": 1, "packages": []}),
    (OPS, "/deployments/d1/changes", {"day": 1, "criticality": 1}),
    (OPS, "/tokens", {"team_id": "t1", "token": "kk", "day": 1}),
    (OPS, "/plans", {"day": 1, "slots": 1}),
]


def _idem_world(c):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)
    return w


@test("R68")
def idempotency_key_required(c, o):
    _idem_world(c)
    for tok, p, b in MUTATIONS:
        expect(c.post(p, b, tok, key=None), 422, "validation_failed", f"{p} without Idempotency-Key")
        expect(c.post(p, b, tok, key=""), 422, "validation_failed", f"{p} empty Idempotency-Key")
        expect(c.post(p, b, tok, key="x" * 201), 422, "validation_failed", f"{p} 201-char Idempotency-Key")
    check(summary(c)["day"] == 0, "nothing accepted")
    for tok, p, b in MUTATIONS:
        r = c.post(p, b, tok, key=p.ljust(200, "y"))
        check(r.status in (200, 201), f"{p} with valid key: {r!r}")


@test("R70")
def idempotent_replay_success_every_endpoint(c, o):
    w = _idem_world(c)
    first = {}
    for i, (tok, p, b) in enumerate(MUTATIONS):
        r = c.post(p, b, tok, key=f"rk-{i}")
        check(r.status in (200, 201), f"{p}: {r!r}")
        first[p] = r
    snap = (all_exposures(c), summary(c), c.get("/deployments/d1", OPS).json, c.get("/advisories/AK", OPS).json)
    tokens = {FEED: FEED, SCAN: SCAN, OPS: OPS}
    for i, (tok, p, b) in enumerate(MUTATIONS):
        r = c.post(p, b, tokens[tok], key=f"rk-{i}")
        check(r.status == first[p].status and r.json == first[p].json, f"replay of {p} (R70): first {first[p]!r} now {r!r}")
    snap2 = (all_exposures(c), summary(c), c.get("/deployments/d1", OPS).json, c.get("/advisories/AK", OPS).json)
    check(snap == snap2, "replays changed nothing")
    expect(c.get("/deployments/d1", "kk"), 200, what="rotated token still the one from first request")


@test("R70", "R1")
def idempotent_replay_refusal_and_no_rollback(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    k = "scan-refused"
    r1 = c.post("/deployments/d1/scans", {"day": 1, "packages": [{"package": "libz", "version": "2.0.0"}]}, SCAN, key=k)
    expect(r1, 409, "unknown_release")
    w.release("libz", "2.0.0", 2)
    r2 = c.post("/deployments/d1/scans", {"day": 1, "packages": [{"package": "libz", "version": "2.0.0"}]}, SCAN, key=k)
    check(r2.status == 409 and r2.json == r1.json, f"refusal replayed, not re-executed (R70): {r2!r}")
    w.assert_matches("refusal replay changed nothing")
    # a stale_time refusal is replayed too
    k2 = "stale-refused"
    r1 = c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 1}, FEED, key=k2)
    expect(r1, 409, "stale_time")
    r2 = c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 1}, FEED, key=k2)
    check(r2.status == 409 and r2.json == r1.json, f"stale refusal replayed: {r2!r}")
    # replaying an old scan does not roll the deployment back
    ks = "scan-old"
    r1 = c.post("/deployments/d1/scans", {"day": 3, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, key=ks)
    expect(r1, 200)
    w.m.scan("d1", [{"package": "libz", "version": "1.0.0"}], 3)
    w.scan("d1", {"libz": "2.0.0"}, 4)
    r2 = c.post("/deployments/d1/scans", {"day": 3, "packages": [{"package": "libz", "version": "1.0.0"}]}, SCAN, key=ks)
    check(r2.status == 200 and r2.json == r1.json, f"old scan replayed with its first answer: {r2!r}")
    w.assert_matches("deployment still runs 2.0.0 after the replay (R1)")
    check(summary(c)["day"] == 4, "replay at day 3 did not trip stale nor move day")


@test("R70")
def idempotent_replay_no_second_effect(c, o):
    w = _idem_world(c)
    body = {"advisory_id": "A2", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
            "severity": 50, "likelihood": 1, "day": 1}
    r1 = c.post("/advisories", body, FEED, key="adv")
    r2 = c.post("/advisories", body, FEED, key="adv")
    check(r1.status == 201 and r2.status == 201 and r1.json == r2.json, f"advisory replay is 201 not already_exists: {r2!r}")
    p1 = c.post("/plans", {"day": 1, "slots": 3}, OPS, key="pl")
    p2 = c.post("/plans", {"day": 1, "slots": 3}, OPS, key="pl")
    check(p1.status == 201 and p2.status == 201 and p1.json == p2.json, f"plan replay is the same plan: {p2!r}")
    t1 = c.post("/tokens", {"team_id": "t2", "token": "t2-new", "day": 1}, OPS, key="tk")
    t2 = c.post("/tokens", {"team_id": "t2", "token": "t2-new", "day": 1}, OPS, key="tk")
    check(t1.status == 200 and t2.status == 200 and t1.json == t2.json, f"token replay not token_taken: {t2!r}")
    w.m.publish("A2", "libz", body["ranges"], 50, 1, 1)
    w.assert_matches()


@test("R71")
def idempotency_key_reuse(c, o):
    _idem_world(c)
    expect(c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, FEED, key="K"), 201)
    expect(c.post("/releases", {"package": "libz", "version": "2.0.1", "day": 1}, FEED, key="K"), 409, "idempotency_key_reuse",
           "different body")
    expect(c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 2}, FEED, key="K"), 409, "idempotency_key_reuse",
           "different day")
    expect(c.post("/advisories", {"advisory_id": "AZ", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
                                  "severity": 1, "likelihood": 1, "day": 1}, FEED, key="K"), 409, "idempotency_key_reuse",
           "different path")
    expect(c.post("/advisories/A1/exploited", {"day": 1}, FEED, key="K"), 409, "idempotency_key_reuse", "different path 2")
    expect(c.get("/advisories/AZ", OPS), 404, what="refused advisory not created")
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": []}, SCAN, key="S"), 200)
    expect(c.post("/deployments/d2/scans", {"day": 1, "packages": []}, SCAN, key="S"), 409, "idempotency_key_reuse",
           "same key, other deployment path")
    check(c.get("/deployments/d2", OPS).json["deployment"]["last_scan_day"] is None, "d2 not scanned")
    # the refusal of a reuse is not itself recorded over the first answer
    r = c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, FEED, key="K")
    check(r.status == 201 and r.json == {"release": {"package": "libz", "version": "2.0.0", "day": 1}}, f"original replay: {r!r}")


@test("R69", "R39")
def idempotency_scoped_to_caller(c, o):
    w = _idem_world(c)
    # same key text used by different callers: independent
    expect(c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, FEED, key="shared"), 201)
    expect(c.post("/deployments/d1/scans", {"day": 1, "packages": []}, SCAN, key="shared"), 200, what="scanner own key space")
    expect(c.post("/plans", {"day": 1, "slots": 0}, OPS, key="shared"), 201, what="ops own key space")
    # keys survive token rotation
    expect(c.post("/tokens", {"role": "feed", "token": "feed-2", "day": 2}, OPS), 200)
    r = c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, "feed-2", key="shared")
    check(r.status == 201 and r.json == {"release": {"package": "libz", "version": "2.0.0", "day": 1}},
          f"feed's key kept after rotation (R69): {r!r}")
    expect(c.post("/releases", {"package": "libz", "version": "2.0.9", "day": 2}, "feed-2", key="shared"), 409,
           "idempotency_key_reuse", "rotated feed, same key, other body")
    expect(c.post("/tokens", {"role": "scanner", "token": "scan-2", "day": 2}, OPS), 200)
    r = c.post("/deployments/d1/scans", {"day": 1, "packages": []}, "scan-2", key="shared")
    check(r.status == 200, f"scanner key kept after rotation: {r!r}")


@test("R72")
def replay_beats_stale(c, o):
    w = _idem_world(c)
    r1 = c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, FEED, key="early")
    expect(r1, 201)
    w.m.release("libz", "2.0.0", 1)
    w.release("libz", "3.0.0", 20)
    r2 = c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 1}, FEED, key="early")
    check(r2.status == 201 and r2.json == r1.json, f"retry of day-1 request after day 20 (R72): {r2!r}")
    p1 = c.post("/plans", {"day": 20, "slots": 2}, OPS, key="p20")
    expect(p1, 201)
    w.release("libz", "4.0.0", 30)
    p2 = c.post("/plans", {"day": 20, "slots": 2}, OPS, key="p20")
    check(p2.status == 201 and p2.json == p1.json, f"plan retry after day moved on: {p2!r}")
    check(summary(c)["day"] == 30, "replays do not move the day")


# ---------- concurrency
@test("R6", "R11", "R70")
def concurrent_same_key(c, o):
    _idem_world(c)
    body = {"advisory_id": "AC", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
            "severity": 50, "likelihood": 1, "day": 1}
    rs = parallel(50, lambda i: c.post("/advisories", body, FEED, key="same-concurrent"))
    sts = sorted({r.status for r in rs})
    check(sts == [201], f"50 identical keyed requests all get the first answer 201 (R6/R70): statuses {sts}")
    check(len({r.text for r in rs}) == 1 or len({json.dumps(r.json, sort_keys=True) for r in rs}) == 1, "identical bodies")
    expect(c.get("/advisories/AC", OPS), 200)
    expect(c.post("/advisories", body, FEED), 409, "already_exists", "one advisory exists")


@test("R6", "R11", "R41")
def concurrent_conflicting(c, o):
    w = W(c)
    rs = parallel(50, lambda i: c.post("/releases", {"package": "libz", "version": "1.0.0", "day": 1}, FEED))
    n201 = sum(r.status == 201 for r in rs)
    check(n201 == 1 and all(r.status in (201, 409) for r in rs), f"exactly one release 201 (R6): {[r.status for r in rs]}")
    check(all(r.json["error"]["code"] == "already_released" for r in rs if r.status == 409), "others already_released")
    rs = parallel(50, lambda i: c.post("/plans", {"day": 2, "slots": 1}, OPS))
    check(sum(r.status == 201 for r in rs) == 1, f"exactly one plan for day 2: {[r.status for r in rs]}")
    rs = parallel(50, lambda i: c.post("/releases", {"package": "libz", "version": f"2.0.{i}", "day": 3}, FEED))
    check(all(r.status == 201 for r in rs), f"50 distinct releases all 201: {[r.status for r in rs]}")
    rs = parallel(50, lambda i: c.post("/releases", {"package": "libz", "version": f"2.0.{i}", "day": 3}, FEED))
    check(all(r.status == 409 for r in rs), "all 50 now exist")
    tok = parallel(50, lambda i: c.post("/tokens", {"team_id": "t1", "token": "race-token", "day": 3}, OPS))
    check(sum(r.status == 200 for r in tok) == 1, f"one token grant, rest token_taken: {[r.status for r in tok]}")


@test("R6", "R2", "R5", "R11")
def concurrent_mixed_matches_model(c, o):
    deps = [{"deployment_id": f"d{i:02d}", "team_id": "t1" if i % 2 else "t2", "criticality": 1 + i % 5,
             "windows": [i % 7]} for i in range(50)]
    w = W(c, base_reset(deployments=deps))
    w.releases("libz", ["1.0.0", "1.1.0", "2.0.0"], 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=80, day=0)
    rs = parallel(50, lambda i: c.post(f"/deployments/d{i:02d}/scans",
                                       {"day": 1, "packages": [{"package": "libz", "version": ["1.0.0", "1.1.0", "2.0.0"][i % 3]}]}, SCAN))
    check(all(r.status == 200 for r in rs), f"{[r.status for r in rs if r.status != 200]}")
    for i in range(50):
        w.m.scan(f"d{i:02d}", [{"package": "libz", "version": ["1.0.0", "1.1.0", "2.0.0"][i % 3]}], 1)
    def read(i):
        if i % 3 == 0:
            return c.get("/exposures", OPS)
        if i % 3 == 1:
            return c.get("/summary", OPS)
        return c.get(f"/deployments/d{i:02d}", OPS)
    rs = parallel(50, read)
    check(all(r.status == 200 for r in rs), "reads under load")
    w.assert_matches("after 50 concurrent scans")


@test("R11", "R12")
def fifty_in_flight_under_a_second(c, o):
    w = W(c)
    w.release("libz", "1.0.0", 0)
    for d in ("d1", "d2", "d3"):
        w.scan(d, {"libz": "1.0.0"}, 0)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": None}], day=0)

    rnd_ = [0]

    def one(i):
        k = i % 5
        if k == 0:
            return c.get("/exposures", OPS)
        if k == 1:
            return c.get("/summary", OPS)
        if k == 2:
            return c.post("/releases", {"package": "libz", "version": f"1.{rnd_[0] + 1}.{i}", "day": 0}, FEED)
        if k == 3:
            return c.get("/deployments/d1", T1)
        return c.get("/health")
    for _ in range(3):
        rs = parallel(50, one)
        rnd_[0] += 1
        check(all(r.status in (200, 201) for r in rs), f"{[r for r in rs if r.status not in (200, 201)][:3]}")
        slow = [r for r in rs if r.elapsed > 1.0]
        check(not slow, f"requests over 1 s with 50 in flight (R11/R12): {[(r.path, round(r.elapsed, 3)) for r in slow][:5]}")


# ---------- model comparison (random)
@test("R1", "R2", "R3", "R4", "R5", "R6", "R54", "R56", "R57", "R58", "R65", "R66")
def random_walk_matches_model(c, o):
    rnd = random.Random(o.seed)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 3}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(1, 3)))} for i in range(12)]
    teams = [{"team_id": f"t{i}", "token": f"tok-rw-{i}"} for i in range(3)]
    w = W(c, base_reset(teams=teams, deployments=deps))
    pkgs = ["alpha", "beta", "gamma", "delta"]
    vers = {p: [] for p in pkgs}
    day = 0
    nadv = 0
    for step in range(220):
        k = rnd.random()
        if rnd.random() < 0.15:
            day += rnd.randint(1, 3)
        if k < 0.25:
            p = rnd.choice(pkgs)
            v = f"{rnd.randint(0, 3)}.{rnd.randint(0, 12)}.{rnd.randint(0, 3)}"
            st = 409 if v in vers[p] else 201
            w.release(p, v, day, status=st, code=None if st == 201 else "already_released")
            if st == 201:
                vers[p].append(v)
        elif k < 0.40:
            p = rnd.choice(pkgs)
            rs = []
            for _ in range(rnd.randint(1, 3)):
                a = sorted([(rnd.randint(0, 3), rnd.randint(0, 12), 0) for _ in range(2)])
                lo = None if rnd.random() < 0.2 else "%d.%d.%d" % a[0]
                hi = None if rnd.random() < 0.2 else "%d.%d.%d" % a[1]
                if lo and hi and vkey(lo) >= vkey(hi):
                    hi = None
                rs.append({"introduced": lo, "fixed": hi})
            nadv += 1
            w.advisory(f"ADV-{nadv:03d}", p, rs, sev=rnd.randint(0, 100), lik=rnd.randint(0, 1000), day=day)
        elif k < 0.45 and w.m.advisories:
            aid = rnd.choice(sorted(w.m.advisories))
            st = 200 if w.m.advisories[aid]["exploited_day"] is None else 409
            w.exploit(aid, day, status=st, code=None if st == 200 else "already_exploited")
        elif k < 0.80:
            dep = rnd.choice(deps)["deployment_id"]
            pk = {}
            for p in rnd.sample(pkgs, rnd.randint(0, 4)):
                if vers[p]:
                    pk[p] = rnd.choice(vers[p])
            w.scan(dep, pk, day)
        elif k < 0.85:
            dep = rnd.choice(deps)["deployment_id"]
            if rnd.random() < 0.5:
                w.change(dep, day, criticality=rnd.randint(1, 5))
            else:
                w.change(dep, day, windows=sorted(rnd.sample(range(7), rnd.randint(1, 7))))
        else:
            if day in w.m.plans:
                day += 1
            r = w.plan(day, rnd.choice([0, 1, 2, 3, 5, 50]))
            # the teams carry out the plan; the scanner reports
            for dep, lst in w.m.apply_upgrades(r.json["plan"]["upgrades"], day).items():
                rr = c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN)
                expect(rr, 200, what="scan after plan")
        if step % 20 == 19:
            w.assert_matches(f"step {step} (seed {o.seed})")
            for t in teams:
                got = all_exposures(c, t["token"])
                check(got == w.m.exposure_list(team=t["team_id"]), f"team {t['team_id']} view (R58)")
    w.assert_matches("end of walk")


# ---------- volume
@test("R12", "R11", slow=True)
def volume_at_stated_maximum(c, o):
    rnd = random.Random(7)
    teams = [{"team_id": f"team{i:02d}", "token": f"tok-v-{i}"} for i in range(20)]
    deps = [{"deployment_id": f"dep{i:03d}", "team_id": f"team{i % 20:02d}", "criticality": 1 + i % 5,
             "windows": sorted(rnd.sample(range(7), 2))} for i in range(300)]
    w = W(c, base_reset(teams=teams, deployments=deps))
    pkgs = [f"pkg{i:03d}" for i in range(100)]
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(lambda pv: c.post("/releases", {"package": pv[0], "version": f"1.{pv[1]}.0", "day": 0}, FEED),
                         [(p, j) for p in pkgs for j in range(30)]))
    check(all(r.status == 201 for r in rs), "3000 releases")

    def adv(i):
        lo = rnd_l[i]
        return c.post("/advisories", {"advisory_id": f"V{i:03d}", "package": pkgs[i % 100],
                                      "ranges": [{"introduced": f"1.{lo}.0", "fixed": f"1.{lo + 6}.0"}],
                                      "severity": (i * 37) % 101, "likelihood": (i * 13) % 1001, "day": 0}, FEED)
    rnd_l = [rnd.randint(0, 20) for _ in range(600)]
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(adv, range(600)))
    check(all(r.status == 201 for r in rs), "600 advisories")

    def scan(i):
        ps = rnd_s[i]
        return c.post(f"/deployments/dep{i:03d}/scans",
                      {"day": 1, "packages": [{"package": p, "version": f"1.{v}.0"} for p, v in ps]}, SCAN)
    rnd_s = [[(p, rnd.randint(0, 12)) for p in rnd.sample(pkgs, 30)] for _ in range(300)]
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(scan, range(300)))
    check(all(r.status == 200 for r in rs), "300 scans of 30 packages")
    timings = []
    for day in range(2, 182, 30):
        r = c.post("/plans", {"day": day, "slots": 1000}, OPS)
        expect(r, 201)
        timings.append(("plan 1000", r.elapsed))
    r = c.get("/summary", OPS)
    timings.append(("summary", r.elapsed))
    r = c.get("/exposures?limit=500", OPS)
    timings.append(("exposures 500", r.elapsed))
    r = c.get("/exposures?limit=500&after=dep150/V300", OPS)
    timings.append(("exposures after", r.elapsed))
    r = c.post("/releases", {"package": "pkg000", "version": "9.0.0", "day": 182}, FEED)
    timings.append(("release", r.elapsed))
    r = c.post("/advisories", {"advisory_id": "VX", "package": "pkg001", "ranges": [{"introduced": None, "fixed": None}],
                               "severity": 99, "likelihood": 1, "day": 182}, FEED)
    timings.append(("advisory hitting many deployments", r.elapsed))
    slow = [(n, round(t, 3)) for n, t in timings if t > 1.0]
    check(not slow, f"requests over 1 s at stated data volume (R12): {slow}")
    ex_t = time.monotonic()
    e = c.get("/_test/export")
    expect(e, 200)
    check(time.monotonic() - ex_t < 10, "export under 10 s")
    r = c.post("/_test/import", raw=e.text)
    check(r.status == 204 and r.elapsed < 10, f"import at volume under 10 s: {r.status} {r.elapsed:.2f}s")
    r = c.post("/_test/reset", base_reset())
    check(r.status == 204 and r.elapsed < 10, "reset under 10 s")


# ---------- export / import
def _rich_world(c):
    w = W(c)
    w.releases("libz", ["1.0.0", "1.1.0", "2.0.0"], 0)
    w.release("liby", "0.1.0", 0)
    w.scan("d1", {"libz": "1.0.0", "liby": "0.1.0"}, 1)
    w.scan("d3", {"libz": "1.1.0"}, 1)
    w.advisory("A1", "libz", [{"introduced": None, "fixed": "2.0.0"}], sev=92, day=2)
    w.advisory("A2", "liby", [{"introduced": "0.0.1", "fixed": None}], sev=15, day=2)
    w.exploit("A1", 3)
    w.change("d3", 3, criticality=4, windows=[2, 5])
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-rot", "day": 3}, OPS, key="tok-k"), 200)
    w.plan(4, 2)
    r = c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 5}, FEED, key="rel-k")
    expect(r, 201)
    w.m.release("libz", "3.0.0", 5)
    return w, r


def _observe(c):
    return {
        "exposures": all_exposures(c, OPS), "summary": summary(c),
        "deps": [c.get(f"/deployments/{d}", OPS).json for d in ("d1", "d2", "d3")],
        "advs": [c.get(f"/advisories/{a}", OPS).json for a in ("A1", "A2")],
        "t1": all_exposures(c, "t1-rot"),
    }


@test("R74", "R75")
def export_import_roundtrip(c, o):
    w, rel = _rich_world(c)
    before = _observe(c)
    e = c.get("/_test/export")
    expect(e, 200)
    check(isinstance(e.json, (dict, list)), "export is JSON (R74)")
    # wipe, then import
    W(c, base_reset(teams=[{"team_id": "t1", "token": "zz1"}, {"team_id": "t2", "token": "zz2"}],
                    feed_token="zf", scanner_token="zs", ops_token="zo"))
    expect(c.post("/_test/import", raw=e.text), 204, what="import (R75)")
    after = _observe(c)
    check(before == after, f"state after import differs (R75):\n before {before}\n after  {after}")
    expect(c.get("/deployments/d1", T1), 401, "unauthenticated", "rotated-out token still unknown after import")
    expect(c.get("/summary", "zo"), 401, "unauthenticated", "tokens from the wiped reset gone")
    r = c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 5}, FEED, key="rel-k")
    check(r.status == rel.status and r.json == rel.json, f"idempotent replay after import (R74/R75): {r!r}")
    expect(c.post("/releases", {"package": "libz", "version": "3.0.1", "day": 4}, FEED), 409, "stale_time", "highest day kept")
    expect(c.post("/releases", {"package": "libz", "version": "2.0.0", "day": 5}, FEED), 409, "already_released")
    expect(c.post("/plans", {"day": 5, "slots": 0}, OPS), 201)
    expect(c.post("/advisories/A1/exploited", {"day": 5}, FEED), 409, "already_exploited")
    expect(c.post("/tokens", {"team_id": "t2", "token": T1, "day": 5}, OPS), 409, "token_taken", "token history kept")
    expect(c.post("/tokens", {"team_id": "t1", "token": "t1-rot", "day": 3}, OPS, key="tok-k"), 200,
           what="token replay after import")
    # the imported service keeps evolving like the original
    w.scan("d1", {"libz": "2.0.0", "liby": "0.1.0"}, 6)
    w.m.plans[5] = True
    w.assert_matches("after import + more work")


@test("R74", "R75")
def import_mid_plan_day(c, o):
    w, _ = _rich_world(c)
    w.plan(5, 3)
    e = c.get("/_test/export")
    expect(c.post("/_test/import", raw=e.text), 204, what="re-import own export in place")
    expect(c.post("/plans", {"day": 5, "slots": 1}, OPS), 409, "already_planned", "plan history kept")
    w.assert_matches("after in-place import")


@test("R76")
def import_foreign_documents(c, o):
    w, _ = _rich_world(c)
    before = _observe(c)
    e = c.get("/_test/export")
    foreign = ["", "{", "null", "[]", "{}", '{"teams": []}', json.dumps(base_reset()), '"export"', "42",
               json.dumps({"format": "something-else", "data": {}})]
    if isinstance(e.json, dict):
        foreign.append(json.dumps(dict(e.json, **{"unexpected-extra-field": 1})))
        foreign.append(json.dumps({k: v for k, v in list(e.json.items())[:-1]}) if len(e.json) > 1 else "{}")
    for doc in foreign:
        expect(c.post("/_test/import", raw=doc), 422, "validation_failed", f"import of {doc[:60]!r}")
    check(_observe(c) == before, "failed imports changed nothing (R76)")


# ---------- restart (needs --restart-cmd)
def restart(c, o):
    if not o.restart_cmd:
        raise Skip("no --restart-cmd given")
    rc = subprocess.run(o.restart_cmd, shell=True).returncode
    check(rc == 0, f"restart command failed ({rc})")
    t = c.wait_healthy(60)
    check(t is not None, "not healthy within 60 s after restart (R11)")


@test("R13", "R73", restart=True)
def sigkill_restart_keeps_every_answer(c, o):
    w, rel = _rich_world(c)
    before = _observe(c)
    # burst of concurrent writes, then kill straight after the answers arrive
    rs = parallel(50, lambda i: c.post("/releases", {"package": "burst", "version": f"1.0.{i}", "day": 5}, FEED,
                                       key=f"burst-{i}"))
    check(all(r.status == 201 for r in rs), "burst releases")
    last = c.post("/deployments/d2/scans", {"day": 6, "packages": [{"package": "burst", "version": "1.0.49"}]}, SCAN, key="last")
    expect(last, 200)
    for i in range(50):
        w.m.release("burst", f"1.0.{i}", 5)
    w.m.scan("d2", [{"package": "burst", "version": "1.0.49"}], 6)
    restart(c, o)
    after = _observe(c)
    check(before["exposures"] == after["exposures"] and before["advs"] == after["advs"], "exposures/advisories survive SIGKILL (R13)")
    w.assert_matches("after SIGKILL restart")
    for i in range(50):
        r = c.post("/releases", {"package": "burst", "version": f"1.0.{i}", "day": 5}, FEED, key=f"burst-{i}")
        check(r.status == 201 and r.json == rs[i].json, f"replay after restart (R73): {r!r}")
    r = c.post("/deployments/d2/scans", {"day": 6, "packages": [{"package": "burst", "version": "1.0.49"}]}, SCAN, key="last")
    check(r.status == 200 and r.json == last.json, f"last answer before kill is replayed (R13/R73): {r!r}")
    expect(c.post("/releases", {"package": "x", "version": "1.0.0", "day": 5}, FEED), 409, "stale_time", "highest day survives")
    expect(c.get("/deployments/d1", T1), 401, "unauthenticated", "rotation survives")
    expect(c.get("/deployments/d1", "t1-rot"), 200)
    expect(c.post("/plans", {"day": 4, "slots": 0}, OPS, key="p4b"), 409, "stale_time")
    r = c.post("/releases", {"package": "libz", "version": "3.0.0", "day": 5}, FEED, key="rel-k")
    check(r.status == 201 and r.json == rel.json, "older replay too")


@test("R13", restart=True)
def restart_after_reset_and_import(c, o):
    w, _ = _rich_world(c)
    e = c.get("/_test/export")
    W(c)
    expect(c.post("/_test/import", raw=e.text), 204)
    before = _observe(c)
    restart(c, o)
    check(_observe(c) == before, "imported state survives SIGKILL (R13)")
    W(c)
    restart(c, o)
    check(summary(c) == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0, "risk": 0}, "reset survives restart")
    expect(c.get("/deployments/d1", "t1-rot"), 401, "unauthenticated", "pre-reset tokens gone after restart")


# ================================================================ runner
COVERAGE_NOTES = {
    "R8": "Not testable over HTTP: run_docker.sh builds stage-1/Dockerfile and starts it (RUN.md is read by the gate).",
    "R9": "run_docker.sh starts the image with -e PORT=<port> and waits for /health.",
    "R10": "Not testable through the public HTTP interface (a published port needs a network); left to the harness.",
    "R67": "score.py (quarter loss of the service's plans vs the S§14 starting policy on the same generated inputs).",
    "R77": "score.py; the held quarters of world_1.py are the harness's measure.",
    "R78": "Provenance; not testable through the API.",
    "D1": "tokens_success_shape, tokens_invalid_bodies (role in feed/scanner or team_id).",
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--restart-cmd", default=None, help="shell command that SIGKILLs and restarts the service")
    ap.add_argument("-k", action="append", default=[], help="run tests whose name or ledger tag contains this")
    ap.add_argument("--skip-slow", action="store_true")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("-x", action="store_true", help="stop at first failure")
    o = ap.parse_args()

    if o.list:
        cov = {}
        for t in TESTS:
            for r in t["reqs"]:
                cov.setdefault(r, []).append(t["name"])
        for t in TESTS:
            print(f"{t['name']:45s} {' '.join(t['reqs'])}")
        print()
        for r in [f"R{n}" for n in range(1, 79)] + ["D1", "D2"]:
            print(f"{r:4s} {', '.join(cov.get(r, [])) or '-- ' + COVERAGE_NOTES.get(r, 'NOT COVERED')}")
        return 0

    c = Client(o.url)
    if c.wait_healthy(60) is None:
        print(f"service at {o.url} not healthy within 60 s")
        return 2
    sel = [t for t in TESTS if not o.k or any(k in t["name"] or k in t["reqs"] for k in o.k)]
    if o.skip_slow:
        sel = [t for t in sel if not t["slow"]]
    res = {"PASS": [], "FAIL": [], "SKIP": [], "ERROR": []}
    for t in sel:
        t0 = time.monotonic()
        try:
            t["fn"](c, o)
            st, msg = "PASS", ""
        except Skip as e:
            st, msg = "SKIP", str(e)
        except Fail as e:
            st, msg = "FAIL", str(e)
        except Exception as e:  # noqa
            st, msg = "ERROR", f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
        res[st].append((t, msg))
        print(f"{st:5s} {t['name']} [{' '.join(t['reqs'])}] {time.monotonic() - t0:.1f}s", flush=True)
        if msg and st != "PASS":
            print("      " + msg.replace("\n", "\n      "), flush=True)
        if o.x and st in ("FAIL", "ERROR"):
            break
    lat = sorted(((el, m, p) for el, m, p in c.latencies if not p.startswith("/_test/")), reverse=True)
    over = [x for x in lat if x[0] > 1.0]
    print(f"\nrequests: {len(c.latencies)}; slowest non-/_test/: " +
          ", ".join(f"{m} {p.split('?')[0]} {el:.3f}s" for el, m, p in lat[:3]))
    if over:
        print(f"R12: {len(over)} requests over 1 s (any is a failure of the per-request timeout)")
    failed_reqs = sorted({r for t, _ in res["FAIL"] + res["ERROR"] for r in t["reqs"]}, key=lambda r: (r[0], int(r[1:])))
    print(f"PASS {len(res['PASS'])}  FAIL {len(res['FAIL'])}  ERROR {len(res['ERROR'])}  SKIP {len(res['SKIP'])}")
    if failed_reqs:
        print("ledger numbers with a failing test: " + " ".join(failed_reqs))
    return 1 if res["FAIL"] or res["ERROR"] or over else 0


if __name__ == "__main__":
    sys.exit(main())
