#!/usr/bin/env python3
"""Examiner's independent black-box suite for Exposure stage 4.

Written from spec/stage-4.md (S4), the stage-1..3 specs and ledger/stage-4.md @ b1ed61e only, before
reading any stage-4 product code, the supplied stage-4 checks or world_4.py. Each test names the
ledger numbers it checks (R301..R331, D9..D12). The stage-1..3 suites run against the stage-4 service
with --stage1-tests/--stage2-tests/--stage3-tests; fields stage 4 adds (amended_day/withdrawn_day on
advisories when null, accepted_until on exposures when null) are stripped there and tested here.
Two stage-1 tests are not run against stage 4 because S4 changes the rule they check
("A scan's day may be up to 14 lower than the highest accepted day"): stale_time_every_endpoint and
check_order (both send a scan one day late and expect 409); late_scan_window here checks the new rule.

    python3 suite4.py --url http://127.0.0.1:8080
    <venv>/bin/python suite4.py --url URL --stage1-tests --stage2-tests --stage3-tests --restart-cmd CMD \
        --stage3-url URL3 --stage2-url URL2 --stage1-url URL1 --baseline-url URLB
"""
import argparse
import concurrent.futures as cf
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for sub in ("stage-1", "stage-2", "stage-3"):
    sys.path.insert(0, os.path.join(HERE, "..", sub))
sys.path.insert(0, HERE)

import suite as s1                          # noqa: E402
import suite2 as s2                         # noqa: E402
import suite3 as s3                         # noqa: E402
from client import Client                   # noqa: E402
from model4 import Model4                   # noqa: E402

check, expect, Fail, Skip, parallel = s1.check, s1.expect, s1.Fail, s1.Skip, s1.parallel
FEED, SCAN, OPS, T1, T2 = s1.FEED, s1.SCAN, s1.OPS, s1.T1, s1.T2
base_reset, rq, check_dep = s1.base_reset, s3.rq, s2.check_dep
OPEN = [{"introduced": None, "fixed": None}]
READ_LIMIT = 0.8      # D14 (ledger 6ae95a2): late-quarter reads at 50 concurrent stay under 0.8 s

TESTS = []


def test(*reqs, slow=False, needs=None):
    def deco(f):
        TESTS.append({"name": f.__name__, "reqs": reqs, "fn": f, "slow": slow, "browser": False, "needs": needs})
        return f
    return deco


class W4(s3.W3):
    def __init__(self, c, reset=None):
        super().__init__(c, reset)
        self.m = Model4(self.reset_body)

    def scan(self, dep, pkgs, day=0, status=200, code=None):
        lst = []
        for eco, p, v in pkgs:
            e = {"package": p, "version": v}
            if eco is not None:
                e["ecosystem"] = eco
            lst.append(e)
        late = day < self.m.day
        r = self.c.post(f"/deployments/{dep}/scans", {"day": day, "packages": lst}, SCAN)
        expect(r, status, code, f"scan {dep} day {day} {pkgs}")
        if status == 200:
            self.m.scan(dep, lst, day)
            if not late:     # S4 does not say what a late scan's answer shows; on time it is the deployment now
                check_dep(r.json, self.m.deployment_view(dep), f"scan answer {dep}")
        return r

    def exploit(self, aid, day, since=None, status=200, code=None):
        b = {"day": day} if since is None else {"day": day, "since": since}
        r = self.c.post(f"/advisories/{aid}/exploited", b, FEED)
        expect(r, status, code, f"exploit {aid} {b}")
        if status == 200:
            self.m.exploit(aid, day, since)
            check(r.json == {"advisory": self.m.advisory_view(aid)}, f"exploit answer (R306): {r.json} want {self.m.advisory_view(aid)}")
        return r

    def amend(self, aid, day, ranges=None, severity=None, status=200, code=None, token=FEED, key=None):
        b = {"day": day}
        if ranges is not None:
            b["ranges"] = ranges
        if severity is not None:
            b["severity"] = severity
        kw = {} if key is None else {"key": key}
        r = self.c.post(f"/advisories/{aid}/amendments", b, token, **kw)
        expect(r, status, code, f"amend {aid} {b}")
        if status == 200:
            self.m.amend(aid, day, ranges, severity)
            check(r.json == {"advisory": self.m.advisory_view(aid)}, f"amendment answer (R301/R305): {r.json} want {self.m.advisory_view(aid)}")
        return r

    def withdraw(self, aid, day, status=200, code=None, token=FEED):
        r = self.c.post(f"/advisories/{aid}/withdrawal", {"day": day}, token)
        expect(r, status, code, f"withdraw {aid} day {day}")
        if status == 200:
            self.m.withdraw(aid, day)
            check(r.json == {"advisory": self.m.advisory_view(aid)}, f"withdrawal answer (R302/R305): {r.json}")
        return r

    def accept(self, dep, aid, until, day, token=OPS, status=201, code=None, key=None):
        b = {"deployment_id": dep, "advisory_id": aid, "until": until, "day": day}
        kw = {} if key is None else {"key": key}
        r = self.c.post("/acceptances", b, token, **kw)
        expect(r, status, code, f"accept {b}")
        if status == 201:
            self.m.accept(dep, aid, until, day)
            want = {"acceptance": {"deployment_id": dep, "advisory_id": aid, "from": day, "until": until}}
            check(r.json == want, f"acceptance answer (R320): {r.json} want {want}")
        return r

    def known_matches(self, as_of, known, what=""):
        got = s1.all_exposures(self.c, OPS, as_of=as_of, known=known)
        want = self.m.exposure_list(as_of=as_of, known=known)
        check(got == want, f"{what}: exposures as_of={as_of} known={known} (R319):\n got  {got}\n want {want}")
        r = self.c.get(f"/summary?as_of={as_of}&known={known}", OPS)
        expect(r, 200)
        check(r.json == self.m.summary(as_of, known), f"{what}: summary as_of={as_of} known={known}: {r.json} want {self.m.summary(as_of, known)}")

    def all_matches(self, what=""):
        self.assert_matches(what)
        for d in range(self.m.floor, self.m.day + 1):
            self.assert_matches(f"{what} as_of {d}", as_of=d)
            for k in sorted({d, max(d, self.m.known_floor), self.m.day, min(self.m.day, d + 2)}):
                if self.m.known_ok(d, k):
                    self.known_matches(d, k, what)


def adv(w, aid, pkg="libz", ranges=None, sev=50, day=0, eco=None, lik=10):
    return w.advisory(aid, pkg, ranges or OPEN, sev=sev, lik=lik, day=day, eco=eco)


# ================================================================ A. amendments and withdrawals
@test("R301", "R303", "R304", "R305", "R26", "R27", "R29", "R33", "R34", "R16")
def amendment_withdrawal_validation_auth_order(c, o):
    w = W4(c)
    w.release("libz", "1.0.0")
    w.release("h", "1.0", eco="heron")
    adv(w, "A", day=1)
    adv(w, "H", pkg="h", eco="heron", day=1)
    w.release("x", "1.0.0", day=3)
    bad = [
        ("neither ranges nor severity", {"day": 3}),
        ("empty ranges", {"day": 3, "ranges": []}),
        ("eleven ranges", {"day": 3, "ranges": [{"introduced": None, "fixed": f"1.{i}.0"} for i in range(1, 12)]}),
        ("bad version", {"day": 3, "ranges": [{"introduced": "1.0", "fixed": None}]}),
        ("introduced == fixed", {"day": 3, "ranges": [{"introduced": "1.0.0", "fixed": "1.0.0"}]}),
        ("range missing key", {"day": 3, "ranges": [{"introduced": None}]}),
        ("unknown key in range", {"day": 3, "ranges": [{"introduced": None, "fixed": None, "x": 1}]}),
        ("severity 101", {"day": 3, "severity": 101}),
        ("severity -1", {"day": 3, "severity": -1}),
        ("severity float", {"day": 3, "severity": 50.5}),
        ("severity bool", {"day": 3, "severity": True}),
        ("severity null", {"day": 3, "severity": None}),
        ("ranges null", {"day": 3, "ranges": None}),
        ("unknown field", {"day": 3, "severity": 5, "likelihood": 3}),
        ("missing day", {"severity": 5}),
        ("day string", {"day": "3", "severity": 5}),
    ]
    for what, b in bad:
        expect(c.post("/advisories/A/amendments", b, FEED), 422, "validation_failed", f"amendment {what} (R301)")
    expect(c.post("/advisories/H/amendments", {"day": 3, "ranges": [{"introduced": "1.0.0", "fixed": "1"}]}, FEED), 422,
           "validation_failed", "heron 1.0.0 == 1: introduced not older (R301 in the advisory's ecosystem)")
    expect(c.post("/advisories/H/amendments", {"day": 3, "ranges": [{"introduced": None, "fixed": "1.0.0-rc.1"}]}, FEED), 422,
           "validation_failed", "wren spelling is not heron")
    for what, b in [("extra field", {"day": 3, "severity": 5}), ("missing day", {}), ("day float", {"day": 3.5})]:
        expect(c.post("/advisories/A/withdrawal", b, FEED), 422, "validation_failed", f"withdrawal {what} (R302)")
    for p, b in [("/advisories/A/amendments", {"day": 3, "severity": 5}), ("/advisories/A/withdrawal", {"day": 3})]:
        expect(c.post(p, b), 401, "unauthenticated", f"{p} no token")
        for tok in (SCAN, OPS, T1):
            expect(c.post(p, b, tok), 403, "forbidden", f"{p} {tok} (R303)")
        expect(c.post(p.replace("/A/", "/NOPE/"), b, FEED), 404, "not_found", f"{p} unknown id (R303)")
        expect(c.post(p.replace("/A/", "/NOPE/"), {"bogus": 1}, FEED), 404, "not_found", "404 before 422 (R29)")
        expect(c.post(p, b, FEED, key=None), 422, "validation_failed", "Idempotency-Key required (R303)")
        expect(c.post(p, dict(b, day=2), FEED), 409, "stale_time", f"{p} stale (R303)")
    r = c.post("/advisories/A/amendments", {"day": 3, "severity": 5}, FEED, key="")
    expect(r, 422, "validation_failed", "empty Idempotency-Key (R303/§12)")
    w.amend("A", 3, severity=91, key="am-1")
    r = c.post("/advisories/A/amendments", {"day": 3, "severity": 91}, FEED, key="am-1")
    check(r.status == 200 and r.json["advisory"]["severity"] == 91 and r.json["advisory"]["amended_day"] == 3,
          f"amendment replay (R303/§12): {r!r}")
    expect(c.post("/advisories/A/amendments", {"day": 3, "severity": 92}, FEED, key="am-1"), 409, what="key reuse")
    w.amend("A", 4, ranges=[{"introduced": None, "fixed": "2.0.0"}])
    check(w.m.advisory_view("A")["severity"] == 91, "R310 partial amendments accumulate")
    r = c.get("/advisories/A", OPS)
    check(r.json == {"advisory": w.m.advisory_view("A")}, f"GET advisory after amendments (R305): {r.json}")
    w.withdraw("A", 5)
    r = c.get("/advisories/A", OPS)
    check(r.json["advisory"]["withdrawn_day"] == 5 and r.json["advisory"]["amended_day"] == 4, f"R305: {r.json}")
    # R304 / D9: withdrawn first, for every advisory state change
    w.amend("A", 6, severity=10, status=409, code="withdrawn")
    w.withdraw("A", 6, status=409, code="withdrawn")
    w.exploit("A", 6, status=409, code="withdrawn")
    w.exploit("A", 6, since=0, status=409, code="withdrawn")
    # body before stale before state (R29)
    expect(c.post("/advisories/A/amendments", {"day": 1}, FEED), 422, "validation_failed", "422 before stale/withdrawn")
    expect(c.post("/advisories/A/amendments", {"day": 1, "severity": 3}, FEED), 409, "stale_time", "stale before withdrawn")
    r = c.get("/advisories/H", OPS)
    check(r.json["advisory"]["amended_day"] is None and r.json["advisory"]["withdrawn_day"] is None,
          f"fields always present, null (R305): {r.json}")
    w.all_matches("validation world")


@test("R301", "R310", "R312", "R311", "R215")
def amendments_move_exposures_and_fix_by(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "1.2.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    w.scan("d2", [(None, "libz", "1.2.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "1.1.0"}], sev=50, day=1)    # d1 only, fix_by 91
    w.amend("A", 3, ranges=[{"introduced": None, "fixed": "1.5.0"}])               # d2 opens on 3
    w.amend("A", 5, severity=95)                                                     # fix_by now 1+7=8 / 3+7=10
    w.release("q", "1.0.0", day=9)
    ex = {e["deployment_id"]: e for e in w.exposures()}
    check(ex["d1"]["opened_day"] == 1 and ex["d1"]["fix_by"] == 8 and ex["d1"]["overdue"] is True,
          f"severity amendment moves fix_by and overdue (R312): {ex['d1']}")
    check(ex["d2"]["opened_day"] == 3 and ex["d2"]["fix_by"] == 10 and ex["d2"]["overdue"] is False, f"{ex['d2']}")
    e4 = {e["deployment_id"]: e for e in s1.all_exposures(c, OPS, as_of=4)}
    check(e4["d1"]["fix_by"] == 91 and e4["d2"]["fix_by"] == 93, f"as_of 4 uses severity of day 4 (R312): {e4}")
    w.amend("A", 9, ranges=[{"introduced": "1.1.0", "fixed": None}])               # d1 closes, d2 stays, sev 95 kept
    ex = {e["deployment_id"]: e for e in w.exposures()}
    check(set(ex) == {"d2"} and ex["d2"]["opened_day"] == 3 and ex["d2"]["fix_by"] == 10,
          f"ranges-only amendment keeps severity 95 and d2's opening (R310/R311): {ex}")
    w.all_matches("amendments")


@test("R302", "R310", "R313", "R215")
def withdrawal_closes_and_stays_closed(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "1.1.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", sev=95, day=1)
    w.exploit("A", 2)
    w.withdraw("A", 4)
    check(w.exposures() == [], "withdrawal closes (R302)")
    w.scan("d1", [(None, "libz", "1.1.0")], 5)
    w.scan("d1", [(None, "libz", "1.0.0")], 6)
    w.scan("d2", [(None, "libz", "1.0.0")], 6)
    check(w.exposures() == [], "later scans do not reopen (R302/R310)")
    check(len(s1.all_exposures(c, OPS, as_of=3)) == 1, "the past keeps it (R313)")
    w.accept("d1", "A", 10, 6, status=409, code="not_exposed")
    w.all_matches("withdrawal")


# ================================================================ B. late exploits
@test("R306", "R307", "D9", "R26")
def late_exploit_since(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", sev=40, day=3)
    adv(w, "B", sev=40, day=3)
    w.release("x", "1.0.0", day=10)
    for since in (-1, 11, 1.5, "4", True, None):
        expect(c.post("/advisories/A/exploited", {"day": 10, "since": since}, FEED), 422, "validation_failed",
               f"since {since!r} (R306)")
    expect(c.post("/advisories/A/exploited", {"day": 10, "since": 2}, FEED), 409, "before_publication", "since < published")
    expect(c.post("/advisories/A/exploited", {"day": 9, "since": 2}, FEED), 409, "stale_time", "stale before state")
    w.exploit("A", 10, since=5)
    check(w.m.advisory_view("A")["exploited_day"] == 5, "exploited_day = since")
    w.exploit("A", 10, since=2, status=409, code="already_exploited")   # D9: already_exploited before before_publication
    w.exploit("B", 10, since=3)                                         # since == published_day is fine
    w.exploit("B", 11, status=409, code="already_exploited")
    for d, want in ((4, False), (5, True), (9, True), (10, True)):
        e = [x for x in s1.all_exposures(c, OPS, as_of=d) if x["advisory_id"] == "A"][0]
        check(e["exploited"] is want, f"as_of {d}: exploited {e['exploited']} want {want} (R307)")
    r = c.get("/summary?as_of=6", OPS).json
    check(r["exploited_open"] == 2 and r["risk"] == 3 * 40 * 10 * 2, f"late flag weights past days (R307): {r}")
    w.known_matches(6, 9, "a flag accepted on day 10 is not known on day 9 (R319)")
    r = c.get("/summary?as_of=6&known=9", OPS).json
    check(r["exploited_open"] == 0, f"known 9 does not see the day-10 flag (R319): {r}")
    w.all_matches("late exploit")


# ================================================================ D. late scans
@test("R314", "R315", "R316", "R317", "R16")
def late_scan_window(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "1.1.0"])
    w.release("x", "1.0.0", day=20)
    w.scan("d1", [(None, "libz", "1.0.0")], 6)                     # 20-14: allowed
    w.scan("d1", [(None, "libz", "1.1.0")], 5, status=409, code="stale_time")
    for p, tok, b in [("/releases", FEED, {"package": "x", "version": "1.1.0", "day": 19}),
                      ("/deployments/d1/changes", OPS, {"day": 19, "criticality": 1}),
                      ("/plans", OPS, {"day": 19, "slots": 1})]:
        expect(c.post(p, b, tok), 409, "stale_time", f"{p} one day late: other requests keep §3 (R314)")
    w.scan("d1", [(None, "libz", "1.1.0")], 10)
    expect(c.post("/releases", {"package": "x", "version": "1.2.0", "day": 19}, FEED), 409, "stale_time",
           "late scans do not lower the highest day (R315)")
    d = w.get_dep("d1").json["deployment"]
    check(d["last_scan_day"] == 10 and d["packages"][0]["version"] == "1.1.0", f"R316: {d}")
    w.scan("d1", [(None, "libz", "1.0.0")], 8)                     # late, earlier than day 10: no effect now
    d = w.get_dep("d1").json["deployment"]
    check(d["last_scan_day"] == 10 and d["packages"][0]["version"] == "1.1.0", f"older late scan changes nothing now (R315/R316): {d}")
    check(w.get_dep("d1", 9).json["deployment"]["packages"][0]["version"] == "1.0.0", "as_of 9 sees the day-8 scan")
    check(w.get_dep("d1", 9).json["deployment"]["last_scan_day"] == 8, "as_of 9 last_scan_day (R316)")
    # R317: replay of a scan precedes stale_time
    b = {"day": 7, "packages": [{"package": "libz", "version": "1.0.0"}]}
    r1 = c.post("/deployments/d2/scans", b, SCAN, key="late-k")
    expect(r1, 200)
    w.m.scan("d2", b["packages"], 7)
    w.release("y", "1.0.0", day=30)
    r2 = c.post("/deployments/d2/scans", b, SCAN, key="late-k")
    check(r2.status == 200 and r2.json == r1.json, f"replay before stale_time (R317): {r2!r}")
    expect(c.post("/deployments/d2/scans", b, SCAN), 409, "stale_time", "day 7 now 23 behind")
    w.all_matches("late scans")


@test("R311", "R313", "R309", "R215", "R216")
def late_scan_moves_opening_earlier_and_splits(c, o):
    w = W4(c, base_reset(deployments=[{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 2, "windows": [0]}
                                      for i in range(1, 6)]))
    w.releases("libz", ["1.0.0", "1.1.0", "2.0.0"])
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=95, day=1)
    # d1: scanned on day 10; a late scan of day 4 moves the opening to 4 (fix_by 11 -> overdue on 12)
    w.scan("d1", [(None, "libz", "1.0.0")], 10)
    w.scan("d1", [(None, "libz", "1.0.0")], 4)
    w.release("x", "1.0.0", day=12)
    e = w.exposures(deployment_id="d1")[0]
    check(e["opened_day"] == 4 and e["fix_by"] == 11 and e["overdue"] is True, f"opened_day moves earlier (R311): {e}")
    # d2: vulnerable on 2..; late scan of day 6 reports a safe version, day 9 vulnerable again -> split
    w.scan("d2", [(None, "libz", "1.0.0")], 12)
    w.scan("d2", [(None, "libz", "2.0.0")], 6)
    w.scan("d2", [(None, "libz", "1.1.0")], 9)
    w.scan("d2", [(None, "libz", "1.0.0")], 3)
    e = w.exposures(deployment_id="d2")[0]
    check(e["opened_day"] == 9 and e["version"] == "1.0.0", f"split history: open run starts on 9 (R311): {e}")
    check(s1.all_exposures(c, OPS, deployment_id="d2", as_of=5)[0]["opened_day"] == 3, "first run opened 3")
    check(s1.all_exposures(c, OPS, deployment_id="d2", as_of=6) == [], "closed on 6..8 (R311)")
    check(s1.all_exposures(c, OPS, deployment_id="d2", as_of=9)[0]["version"] == "1.1.0", "version then (R215)")
    # d3: same-day close and reopen resets the opening (ledger b1ed61e note)
    w.scan("d3", [(None, "libz", "1.0.0")], 12)
    w.scan("d3", [(None, "libz", "2.0.0")], 12)
    w.scan("d3", [(None, "libz", "1.0.0")], 12)
    w.scan("d3", [(None, "libz", "1.0.0")], 5)
    w.scan("d3", [(None, "libz", "2.0.0")], 5)
    e = w.exposures(deployment_id="d3")[0]
    check(e["opened_day"] == 12, f"same-day split: the run that holds now opened on 12 (R311): {e}")
    # d4: same-day ordering by acceptance: two late scans on day 7, the later accepted wins
    w.scan("d4", [(None, "libz", "2.0.0")], 12)
    w.scan("d4", [(None, "libz", "1.0.0")], 7)
    w.scan("d4", [(None, "libz", "2.0.0")], 7)
    check(s1.all_exposures(c, OPS, deployment_id="d4", as_of=8) == [], "same day: later accepted scan wins (R308)")
    w.all_matches("splits")


# ================================================================ E. known
@test("R318", "R213", "D10", "R16")
def known_validation(c, o):
    w = W4(c)
    w.release("libz", "1.0.0")
    w.scan("d1", [(None, "libz", "1.0.0")], 2)
    adv(w, "A", day=4)
    for q in ("known=3", "as_of=2&known=1", "as_of=2&known=5", "as_of=2&known=-1", "as_of=2&known=2.0",
              "as_of=2&known=x", "as_of=2&known=", "as_of=5&known=4", "as_of=-1&known=3"):
        for p in ("/exposures", "/summary"):
            expect(c.get(f"{p}?{q}", OPS), 422, "validation_failed", f"{p}?{q} (R318)")
    for q in ("as_of=2&known=2", "as_of=2&known=4", "as_of=4&known=4", "as_of=0&known=0"):
        for p in ("/exposures", "/summary"):
            expect(c.get(f"{p}?{q}", OPS), 200, what=f"{p}?{q}")
    expect(c.get("/exposures?deployment_id=nope&as_of=2&known=9", OPS), 422, "validation_failed", "query 422 before 404 (D6)")
    expect(c.get("/summary?as_of=2&known=3", T1), 403, "forbidden", "summary ops only")
    r0, r1 = c.get("/deployments/d1?as_of=3", OPS), c.get("/deployments/d1?as_of=3&known=2", OPS)
    check(r0.status == r1.status == 200 and r0.json == r1.json, f"D10: known ignored like any other unknown parameter: {r1!r}")
    r2 = c.get("/deployments/d1?as_of=3&bogus=2", OPS)
    check(r2.status == r1.status, "D10: same treatment as an unrecognised parameter")


@test("R319", "D12", "R313", "R314")
def known_equals_what_was_read_then(c, o):
    """Just before the first request with a day above the highest accepted day k, reads of every day d <= k are
    captured; later, the same reads with known=k must return exactly those (late scans dated <= k that were
    accepted before that request belong to the prefix, R319), while plain as_of shows what is known now."""
    rnd = random.Random(o.seed + 404)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 2 + 1}", "criticality": rnd.randint(1, 5),
             "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(5)]
    w = W4(c, base_reset(deployments=deps))
    for p in ("pa", "pb", "pc"):
        w.releases(p, ["1.0.0", "1.1.0", "2.0.0"])
    seen = {}

    def pre(dd):
        """Call before a request dated dd: when it raises the highest day k, the prefix for known=k is complete."""
        k = w.m.day
        if dd > k:
            for d in range(0, k + 1):
                seen[(d, k)] = (s1.all_exposures(c, OPS, as_of=d), c.get(f"/summary?as_of={d}", OPS).json)
    nadv = 0
    for day in range(1, 19):
        for _ in range(rnd.randint(1, 5)):
            k = rnd.random()
            dep = rnd.choice(deps)["deployment_id"]
            if k < 0.4:
                sd = max(0, day - rnd.choice([0, 0, 1, 3, 9, 14]))
                if sd < w.m.day - 14:
                    sd = day
                pre(sd)
                w.scan(dep, [(None, p, rnd.choice(["1.0.0", "1.1.0", "2.0.0"])) for p in rnd.sample(["pa", "pb", "pc"], 2)], sd)
            elif k < 0.55:
                nadv += 1
                pre(day)
                adv(w, f"V{nadv}", rnd.choice(["pa", "pb", "pc"]), [{"introduced": None, "fixed": rnd.choice(["1.1.0", "2.0.0"])}],
                    sev=rnd.choice([20, 50, 80, 95]), day=day)
            elif k < 0.65 and nadv:
                aid = f"V{rnd.randint(1, nadv)}"
                if w.m.advisory_state(aid) == "live":
                    sev = rnd.choice([10, 75, 99]) if rnd.random() < 0.6 else None
                    rg = [{"introduced": None, "fixed": rnd.choice(["1.1.0", "2.0.0"])}] if sev is None or rnd.random() < 0.5 else None
                    pre(day)
                    w.amend(aid, day, severity=sev, ranges=rg)
            elif k < 0.70 and nadv:
                aid = f"V{rnd.randint(1, nadv)}"
                pub = [e["day"] for e in w.m.log if e["kind"] == "publish" and e["aid"] == aid][0]
                done = any(e["kind"] == "exploit" and e["aid"] == aid for e in w.m.log)
                if w.m.advisory_state(aid) == "live" and not done:
                    pre(day)
                    w.exploit(aid, day, since=rnd.randint(pub, day))
            elif k < 0.80:
                opn = sorted(w.m.compute()["exp"])
                if opn:
                    dp, aid = rnd.choice(opn)
                    pre(day)
                    w.accept(dp, aid, day + rnd.randint(0, 6), day)
            elif k < 0.85 and nadv:
                aid = f"V{rnd.randint(1, nadv)}"
                if w.m.advisory_state(aid) == "live" and rnd.random() < 0.3:
                    pre(day)
                    w.withdraw(aid, day)
            elif k < 0.92:
                pre(day)
                w.change(dep, day, criticality=rnd.randint(1, 5))
            else:
                if day not in w.m.plans:
                    pre(day)
                    w.carry_out(w.plan(day, rnd.choice([1, 2, 4])), day)
    pre(w.m.day + 1)
    check(len(seen) > 30, f"enough captured prefixes: {len(seen)}")
    for (d, k), (ex, sm) in sorted(seen.items()):
        got = s1.all_exposures(c, OPS, as_of=d, known=k)
        check(got == ex, f"as_of={d}&known={k} must equal the as_of={d} read made before the first request dated after {k}"
                         f" (R319/D12):\n then {ex}\n now  {got}")
        r = c.get(f"/summary?as_of={d}&known={k}", OPS).json
        check(r == sm, f"summary as_of={d}&known={k}: {r} vs then {sm} (R319)")
    w.all_matches(f"known walk seed {o.seed}")


@test("R319")
def known_prefix_cut_by_first_success_not_refusals(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "1.1.0"])
    adv(w, "A", ranges=[{"introduced": None, "fixed": "1.1.0"}], sev=50, day=1)
    w.release("x", "1.0.0", day=5)
    w.release("x", "1.0.0", day=8, status=409, code="already_released")     # refusal with day > 5: does not cut
    w.scan("d1", [(None, "libz", "1.0.0")], 3)                               # late, day 3 <= known 5: included
    w.release("y", "1.0.0", day=6)                                           # first success with day > 5: cut here
    w.scan("d2", [(None, "libz", "1.0.0")], 4)                               # late but after the cut: excluded
    got = {e["deployment_id"] for e in s1.all_exposures(c, OPS, as_of=5, known=5)}
    check(got == {"d1"}, f"known=5 prefix: d1 (late scan before the cut) only (R319): {got}")
    got = {e["deployment_id"] for e in s1.all_exposures(c, OPS, as_of=5, known=6)}
    check(got == {"d1", "d2"}, f"known=6 sees both (R319): {got}")
    w.all_matches("prefix")


# ================================================================ F. acceptances
@test("R320", "R321", "R26", "R27", "R29", "R33", "R34", "R70", "R71")
def acceptance_validation_auth_order(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    w.scan("d3", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", day=2)
    adv(w, "B", pkg="other", day=2)
    good = {"deployment_id": "d1", "advisory_id": "A", "until": 9, "day": 3}
    bad = [("until < day", dict(good, until=2)), ("until float", dict(good, until=9.0)), ("until string", dict(good, until="9")),
           ("until bool", dict(good, until=True)), ("missing until", {k: v for k, v in good.items() if k != "until"}),
           ("missing advisory", {k: v for k, v in good.items() if k != "advisory_id"}),
           ("missing deployment", {k: v for k, v in good.items() if k != "deployment_id"}),
           ("missing day", {k: v for k, v in good.items() if k != "day"}), ("unknown field", dict(good, reason="x")),
           ("bad id", dict(good, deployment_id="")), ("advisory id not a string", dict(good, advisory_id=5))]
    for what, b in bad:
        expect(c.post("/acceptances", b, OPS), 422, "validation_failed", f"acceptance {what} (R320)")
    expect(c.post("/acceptances", good), 401, "unauthenticated")
    for tok in (FEED, SCAN):
        expect(c.post("/acceptances", good, tok), 403, "forbidden", f"{tok} (R320)")
    expect(c.post("/acceptances", dict(good, deployment_id="d3"), T1), 404, "not_found", "another team's to a team (R321)")
    expect(c.post("/acceptances", dict(good, deployment_id="nope"), OPS), 404, "not_found", "unknown deployment")
    expect(c.post("/acceptances", dict(good, advisory_id="B"), OPS), 409, "not_exposed", "no exposure (R321)")
    expect(c.post("/acceptances", dict(good, advisory_id="ZZ"), OPS), 409, "not_exposed", "unknown advisory (R321)")
    expect(c.post("/acceptances", dict(good, deployment_id="d2"), OPS), 409, "not_exposed", "never scanned")
    expect(c.post("/acceptances", dict(good, day=1), OPS), 409, "stale_time", "stale before not_exposed (R29)")
    expect(c.post("/acceptances", dict(good, day=1, deployment_id="nope"), OPS), 409, "stale_time", "stale before 404 body ref")
    expect(c.post("/acceptances", dict(good, until=1, deployment_id="nope"), OPS), 422, "validation_failed", "422 first")
    expect(c.post("/acceptances", good, OPS, key=""), 422, "validation_failed", "empty Idempotency-Key")
    r1 = w.accept("d1", "A", 9, 3, token=T1, key="acc-k")                    # team for its own deployment
    r2 = c.post("/acceptances", good, T1, key="acc-k")
    check(r2.status == 201 and r2.json == r1.json, f"replay (R70): {r2!r}")
    expect(c.post("/acceptances", dict(good, until=10), T1, key="acc-k"), 409, what="key reuse with another body (R71)")
    w.accept("d3", "A", 3, 3)                                                  # until == day is fine; ops for any team
    w.accept("d1", "A", 5, 3)                                                  # a second acceptance of the pair
    w.all_matches("acceptances")


@test("R322", "R323", "R324", "R216", "R215")
def accepted_exposures_weigh_zero(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    w.scan("d2", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=95, day=1)    # fix_by 8
    w.exploit("A", 2)
    w.accept("d1", "A", 12, 5)
    w.accept("d1", "A", 20, 9)                                                       # overlapping: highest until wins
    w.accept("d1", "A", 10, 10)
    w.release("x", "1.0.0", day=15)
    e = w.exposures(deployment_id="d1")[0]
    check(e["accepted_until"] == 20 and e["overdue"] is False and e["exploited"] is True, f"R322-R324: {e}")
    s = s1.summary(c)
    check(s["open_exposures"] == 2 and s["exploited_open"] == 2 and s["overdue"] == 1 and s["risk"] == 5 * 95 * 50,
          f"summary: accepted counts but weighs 0 (R324): {s}")
    for d, want in ((4, None), (5, 12), (8, 12), (9, 20), (12, 20)):
        e = s1.all_exposures(c, OPS, deployment_id="d1", as_of=d)[0]
        check(e["accepted_until"] == want, f"as_of {d} accepted_until {e['accepted_until']} want {want} (R323)")
    e = s1.all_exposures(c, OPS, deployment_id="d2", as_of=9)[0]
    check(e["accepted_until"] is None and e["overdue"] is True, f"other deployment unaffected: {e}")
    w.release("y", "1.0.0", day=21)
    e = w.exposures(deployment_id="d1")[0]
    check(e["accepted_until"] is None and e["overdue"] is True, f"after until it counts again (R322): {e}")
    w.known_matches(12, 12, "acceptances in prefix")
    w.known_matches(9, 9, "acceptance of day 10 not known on day 9 (D12)")
    w.all_matches("accepted")


@test("R313", "R319", "R311", "R310", "R312", "R302", "R306", "R322", "R323", "D12")
def warm_history_corrected_by_every_mutation_kind(c, o):
    """Past answers read (and possibly cached) before a mutation must reflect it afterwards: after every kind of
    write, every as_of day and several known days are compared with the model (cache invalidation, R313/R319)."""
    w = W4(c)
    w.releases("libz", ["1.0.0", "2.0.0", "3.0.0"])
    for d in ("d1", "d2", "d3"):
        w.scan(d, [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=60, day=1)
    adv(w, "B", ranges=[{"introduced": None, "fixed": "3.0.0"}], sev=30, day=1)
    w.release("x", "1.0.0", day=10)
    w.all_matches("warm")
    steps = [
        ("late scan closes A on d1 from day 3", lambda: w.scan("d1", [(None, "libz", "2.0.0")], 3)),
        ("late scan d2 day 5", lambda: w.scan("d2", [(None, "libz", "2.0.0")], 5)),
        ("earlier late scan d2 day 4 (split)", lambda: w.scan("d2", [(None, "libz", "1.0.0")], 4)),
        ("same-day late scan d2 day 4 again", lambda: w.scan("d2", [(None, "libz", "3.0.0")], 4)),
        ("amend A severity", lambda: w.amend("A", 10, severity=90)),
        ("amend B ranges", lambda: w.amend("B", 10, ranges=[{"introduced": None, "fixed": "2.0.0"}])),
        ("exploit A since 4", lambda: w.exploit("A", 10, since=4)),
        ("accept d3/A", lambda: w.accept("d3", "A", 14, 10)),
        ("change d3 criticality", lambda: w.change("d3", 10, criticality=1)),
        ("withdraw B", lambda: w.withdraw("B", 11)),
        ("late scan d3 day 1", lambda: w.scan("d3", [(None, "libz", "2.0.0")], 1)),
        ("on-time scan reopens d1", lambda: w.scan("d1", [(None, "libz", "1.0.0")], 12)),
        ("late scan after reopen, day 11", lambda: w.scan("d1", [(None, "libz", "2.0.0")], 11)),
    ]
    for what, f in steps:
        f()
        w.all_matches(f"after {what}")


@test("R322", "R311", "R313")
def acceptance_covers_reopened_exposure_in_span(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=95, day=1)
    w.accept("d1", "A", 30, 3)
    w.scan("d1", [(None, "libz", "2.0.0")], 5)
    w.scan("d1", [(None, "libz", "1.0.0")], 20)
    e = w.exposures()[0]
    check(e["opened_day"] == 20 and e["accepted_until"] == 30, f"a new run of the pair in the span is accepted (R322): {e}")
    w.all_matches("reopen")


@test("R325", "R210", "R330")
def rule4_ignores_accepted_exposures(c, o):
    deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 3, "windows": [0]} for i in (1, 2)]
    w = W4(c, base_reset(deployments=deps))
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    w.scan("d2", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=95, day=1)
    w.accept("d1", "A", 7, 1)
    w.accept("d2", "A", 6, 1)
    r = w.plan(7, 5)        # d1 accepted on 7: rule 4 does not count it; d2's acceptance ended on 6: must close
    ups = {u["deployment_id"] for u in r.json["plan"]["upgrades"]}
    check("d2" in ups, f"d2 not accepted on day 7: rule 4 requires closing it (R325): {r.json}")
    w.accept("d2", "A", 14, 7)
    w.plan(14, 5)            # every exposure accepted on 14: rule 4 asks for nothing; the model checks rule 3


# ================================================================ G. failed upgrades
@test("R326", "R210")
def failed_upgrade_is_proposed_again(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=95, day=0)
    r = w.plan(7, 1)
    check(r.json["plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": "2.0.0"}],
          f"plan: {r.json}")
    w.scan("d1", [(None, "libz", "1.0.0")], 8)           # the team failed: the scanner reports what runs
    check(len(w.exposures()) == 1, "still exposed; the service did not assume the upgrade (R326)")
    r = w.plan(10, 1)
    check(len(r.json["plan"]["upgrades"]) == 1, f"proposed again (R326/R210): {r.json}")
    w.all_matches("failed upgrade")


# ================================================================ random walk
@test("R301", "R302", "R306", "R307", "R308", "R309", "R310", "R311", "R312", "R313", "R314", "R315", "R316",
      "R319", "R322", "R323", "R324", "R325", "R209", "R210")
def random_walk_stage4_vs_model(c, o):
    rnd = random.Random(o.seed * 4441)
    deps = [{"deployment_id": f"dep{i}", "team_id": f"t{i % 2 + 1}", "criticality": rnd.randint(1, 5),
             "windows": sorted(rnd.sample(range(7), rnd.randint(2, 6)))} for i in range(6)]
    w = W4(c, base_reset(deployments=deps))
    names, vers = ["pa", "pb", "pc"], ["1.0.0", "1.1.0", "2.0.0", "2.1.0"]
    for p in names:
        for v in vers:
            reqs = [rq(q, None, rnd.choice(["2.0.0", None])) for q in rnd.sample([n for n in names if n != p], rnd.randint(0, 1))]
            w.release(p, v, requires=reqs)
    day, nadv = 0, 0
    for step in range(220):
        if rnd.random() < 0.15:
            day += 1
        k = rnd.random()
        dep = rnd.choice(deps)["deployment_id"]
        if k < 0.35:
            sd = max(day - rnd.choice([0, 0, 0, 2, 7, 14]), w.m.day - 14, 0)
            w.scan(dep, [(None, p, rnd.choice(vers)) for p in rnd.sample(names, rnd.randint(1, 3))], sd)
        elif k < 0.47:
            nadv += 1
            a, b = sorted(rnd.sample(range(5), 2))
            adv(w, f"V{nadv:02d}", rnd.choice(names), [{"introduced": vers[a] if a < 4 and rnd.random() < 0.4 else None,
                                                        "fixed": vers[b] if b < 4 else None}],
                sev=rnd.randint(0, 100), day=day)
        elif k < 0.55 and nadv:
            aid = f"V{rnd.randint(1, nadv):02d}"
            if w.m.advisory_state(aid) == "live":
                if rnd.random() < 0.1:
                    w.withdraw(aid, day)
                else:
                    sev = rnd.randint(0, 100) if rnd.random() < 0.6 else None
                    rg = [{"introduced": None, "fixed": rnd.choice(vers[1:])}] if sev is None or rnd.random() < 0.5 else None
                    w.amend(aid, day, severity=sev, ranges=rg)
        elif k < 0.60 and nadv:
            aid = f"V{rnd.randint(1, nadv):02d}"
            pub = [e["day"] for e in w.m.log if e["kind"] == "publish" and e["aid"] == aid][0]
            if w.m.advisory_state(aid) == "live" and not any(e["kind"] == "exploit" and e["aid"] == aid for e in w.m.log):
                w.exploit(aid, day, since=rnd.choice([None, rnd.randint(pub, day)]))
        elif k < 0.68:
            opn = sorted(w.m.compute()["exp"])
            if opn:
                dp, aid = rnd.choice(opn)
                w.accept(dp, aid, day + rnd.randint(0, 9), day)
        elif k < 0.72:
            w.change(dep, day, criticality=rnd.randint(1, 5))
        else:
            if day in w.m.plans:
                day += 1
            r = w.plan(day, rnd.choice([1, 2, 3, 6]))
            ups = [u for u in r.json["plan"]["upgrades"] if rnd.random() < 0.8]     # some upgrades fail (R326)
            for d2, lst in w.m.apply_upgrades(ups, day).items():
                expect(c.post(f"/deployments/{d2}/scans", {"day": day, "packages": lst}, SCAN), 200)
        if step % 55 == 54:
            w.assert_matches(f"step {step} seed {o.seed}")
    w.all_matches(f"walk seed {o.seed}")


# ================================================================ H. takeover, round trip
@test("R329", "R74", "R75", "R76")
def stage4_roundtrip(c, o):
    w = W4(c)
    w.releases("libz", ["1.0.0", "2.0.0"])
    w.scan("d1", [(None, "libz", "1.0.0")], 0)
    adv(w, "A", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=60, day=1)
    adv(w, "B", sev=30, day=1)
    w.amend("A", 3, severity=95)
    w.withdraw("B", 4)
    w.release("x", "1.0.0", day=12)
    w.scan("d2", [(None, "libz", "1.0.0")], 2)
    w.scan("d1", [(None, "libz", "2.0.0")], 5)
    w.scan("d1", [(None, "libz", "1.0.0")], 5)
    w.exploit("A", 12, since=6)
    w.accept("d2", "A", 20, 12)
    k = c.post("/acceptances", {"deployment_id": "d1", "advisory_id": "A", "until": 13, "day": 12}, OPS, key="rt-k")
    expect(k, 201)
    w.m.accept("d1", "A", 13, 12)

    def observe():
        return [(s1.all_exposures(c, OPS, as_of=d, known=kn), c.get(f"/summary?as_of={d}&known={kn}", OPS).json)
                for d in range(13) for kn in sorted({d, 12})] + [c.get("/advisories/A", OPS).json, c.get("/advisories/B", OPS).json]
    before = observe()
    e = c.get("/_test/export")
    expect(e, 200)
    W4(c)
    expect(c.post("/_test/import", raw=e.text), 204)
    check(observe() == before, "stage-4 export/import round-trips history, known prefixes, amendments (R329)")
    r = c.post("/acceptances", {"deployment_id": "d1", "advisory_id": "A", "until": 13, "day": 12}, OPS, key="rt-k")
    check(r.status == 201 and r.json == k.json, f"replay after import: {r!r}")
    expect(c.post("/deployments/d2/scans", {"day": 0, "packages": []}, SCAN), 200, what="late window survives import (day 12-14<0)")
    for doc in ["{}", "[]", json.dumps(base_reset()), e.text[: len(e.text) // 3]]:
        expect(c.post("/_test/import", raw=doc), 422, "validation_failed", f"foreign document (R329)")


S3_SCRIPT = [
    ("/releases", FEED, {"package": "libz", "version": "1.0.0", "day": 0}),
    ("/releases", FEED, {"package": "libz", "version": "2.0.0", "day": 0, "requires": []}),
    ("/releases", FEED, {"package": "api", "version": "1.0.0", "day": 1, "requires": [rq("libz", None, "2.0.0")]}),
    ("/deployments/d1/scans", SCAN, {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"},
                                                            {"package": "api", "version": "1.0.0"}]}),
    ("/advisories", FEED, {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": None, "fixed": "2.0.0"}],
                           "severity": 95, "likelihood": 30, "day": 2}),
    ("/advisories/A1/exploited", FEED, {"day": 3}),
    ("/deployments/d3/scans", SCAN, {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}]}),
    ("/plans", OPS, {"day": 5, "slots": 3}),
    ("/releases", FEED, {"package": "libz", "version": "1.0.0", "day": 5}),              # refusal
    ("/deployments/d2/scans", SCAN, {"day": 3, "packages": []}),                        # refusal on stage 3 (stale)
]


@test("R327", "R328", "R305", "R204", "R221", needs="stage3_url")
def import_stage3_export(c, o):
    c3 = Client(o.stage3_url)
    firsts, old, e = s3._takeover(c, c3, S3_SCRIPT, o)
    check(firsts[8].status == 409 and firsts[9].status == 409, "fixture refusals happened on stage 3")
    got = s1.all_exposures(c, OPS)
    check([{k: v for k, v in x.items() if k != "accepted_until"} for x in got] == old[0] and
          all(x["accepted_until"] is None for x in got), f"exposures continue (R327): {got} vs {old[0]}")
    a = c.get("/advisories/A1", OPS).json["advisory"]
    check(a["amended_day"] is None and a["withdrawn_day"] is None and a["exploited_day"] == 3, f"never amended (R327): {a}")
    # R328: scan before day 5 -> stale even though within 14; known >= 5; as_of keeps the old history (no new floor)
    expect(c.post("/deployments/d2/scans", {"day": 4, "packages": []}, SCAN), 409, "stale_time", "scan before document day (R328)")
    expect(c.get("/summary?as_of=2&known=4", OPS), 422, "validation_failed", "known < document day (R328)")
    expect(c.get("/summary?as_of=2&known=5", OPS), 200, what="as_of 2 still readable: no new as_of floor (R328)")
    expect(c.get("/summary?as_of=2", OPS), 200, what="as_of 2 (R328)")
    expect(c.post("/deployments/d2/scans", {"day": 5, "packages": []}, SCAN), 200, what="scan on the document day")
    expect(c.post("/advisories/A1/amendments", {"day": 6, "severity": 20}, FEED), 200, what="quarter continues")
    e4 = c.get("/_test/export")
    W4(c)
    expect(c.post("/_test/import", raw=e4.text), 204)
    expect(c.post("/deployments/d2/scans", {"day": 4, "packages": []}, SCAN), 409, "stale_time", "floor survives stage-4 export/import")
    expect(c.get("/summary?as_of=3&known=4", OPS), 422, "validation_failed", "known floor survives")
    if o.restart_cmd:
        s1.restart(c, o)
        expect(c.post("/deployments/d2/scans", {"day": 4, "packages": []}, SCAN), 409, "stale_time", "floor survives SIGKILL")
        expect(c.get("/summary?as_of=3&known=4", OPS), 422, "validation_failed", "known floor survives SIGKILL")
        expect(c.get("/summary?as_of=3&known=5", OPS), 200, what="history survives SIGKILL")


@test("D11", "R328", needs="stage2_url")
def import_stage2_export_floors(c, o):
    c2 = Client(o.stage2_url)
    firsts, old, e = s3._takeover(c, c2, s3.STAGE2_SCRIPT, o)
    expect(c.post("/deployments/d1/scans", {"day": 8, "packages": []}, SCAN), 409, "stale_time", "D11 scan floor 9")
    expect(c.post("/deployments/d1/scans", {"day": 9, "packages": []}, SCAN), 200, what="D11 scan on day 9")
    expect(c.get("/summary?as_of=9&known=9", OPS), 200, what="D11 known 9")


@test("D11", "R328", needs="stage1_url")
def import_stage1_export_floors(c, o):
    c1 = Client(o.stage1_url)
    firsts, old, e = s3._takeover(c, c1, s3.STAGE1_SCRIPT, o)
    expect(c.post("/deployments/d1/scans", {"day": 6, "packages": []}, SCAN), 409, "stale_time", "D11 scan floor 7")
    expect(c.post("/deployments/d1/scans", {"day": 7, "packages": []}, SCAN), 200, what="D11 scan on day 7")


# ================================================================ baseline differential
@test("D13", "R13", "R73", "R305", "R320", "R319", "R306", "R314")
def sigkill_keeps_every_stage4_answer(c, o):
    """D13 (ledger a7eedc7): every acknowledged stage-4 write survives a SIGKILL restart: 40 concurrent
    acceptances, an amendment, a withdrawal, a late scan, an exploit with since, and a write answered just
    before the kill. After the restart the service matches the model now, as_of and known, and every key
    replays its first answer."""
    if not o.restart_cmd:
        raise Skip("no --restart-cmd given")
    deps = [{"deployment_id": f"k{i}", "team_id": f"t{i % 2 + 1}", "criticality": 1 + i % 5,
             "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(10)]
    w = W4(c, base_reset(deployments=deps))
    w.releases("libz", ["1.0.0", "2.0.0"])
    for i in range(10):
        w.scan(f"k{i}", [(None, "libz", "1.0.0")], 1)
    for j in range(6):
        adv(w, f"K{j}", ranges=[{"introduced": None, "fixed": "2.0.0"}], sev=40 + j, day=2)
    w.amend("K0", 3, severity=90)
    w.withdraw("K5", 3)
    pairs = [(f"k{i}", f"K{j}", 6 + (i + j) % 5) for i in range(10) for j in range(4)]
    rs = parallel(len(pairs), lambda n: c.post("/acceptances", {"deployment_id": pairs[n][0], "advisory_id": pairs[n][1],
                                                                "until": pairs[n][2], "day": 6}, OPS, key=f"d13-acc-{n}"))
    for (dep, aid, until), r in zip(pairs, rs):
        want = {"acceptance": {"deployment_id": dep, "advisory_id": aid, "from": 6, "until": until}}
        check(r.status == 201 and r.json == want, f"concurrent acceptance {dep}/{aid}: {r!r}")
        w.m.accept(dep, aid, until, 6)
    w.scan("k9", [(None, "libz", "2.0.0")], 2)                      # late scan, 4 below the highest day
    w.exploit("K1", 6, since=2)
    last = w.amend("K2", 6, ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"}], key="d13-last")
    before = (s1.all_exposures(c, OPS), c.get("/summary", OPS).json)
    s1.restart(c, o)
    check((s1.all_exposures(c, OPS), c.get("/summary", OPS).json) == before, "exposures and summary survive SIGKILL (D13)")
    w.all_matches("after SIGKILL (D13)")
    for n, (dep, aid, until) in enumerate(pairs):
        r = c.post("/acceptances", {"deployment_id": dep, "advisory_id": aid, "until": until, "day": 6}, OPS, key=f"d13-acc-{n}")
        check(r.status == 201 and r.json == rs[n].json, f"acceptance replay after SIGKILL (R73): {r!r}")
    r = c.post("/advisories/K2/amendments", {"day": 6, "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}]}, FEED, key="d13-last")
    check(r.status == 200 and r.json == last.json, f"last answer before the kill replays (D13/R73): {r!r}")
    expect(c.post("/plans", {"day": 5, "slots": 1}, OPS), 409, "stale_time", "highest day 6 survives SIGKILL")
    expect(c.post("/advisories/K5/amendments", {"day": 6, "severity": 1}, FEED), 409, "withdrawn", "withdrawal survives SIGKILL")


@test("R330", "R223", needs="baseline_url")
def baseline_policy_matches_model(c, o):
    cb = Client(o.baseline_url)
    rnd = random.Random(o.seed * 3301)
    diffs = []
    for world in range(6):
        deps = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": rnd.randint(1, 5),
                 "windows": sorted(rnd.sample(range(7), rnd.randint(4, 7)))} for i in range(5)]
        w = W4(cb, base_reset(deployments=deps))
        names, vers = ["pa", "pb", "pc", "pd"], ["1.0.0", "1.1.0", "2.0.0", "2.1.0"]
        for p in names:
            for v in vers:
                reqs = [rq(q, None, rnd.choice(["2.0.0", "2.1.0", None])) for q in rnd.sample([n for n in names if n != p], rnd.randint(0, 2))]
                w.release(p, v, requires=reqs)
        for d in deps:
            w.scan(d["deployment_id"], [(None, p, rnd.choice(vers[:2])) for p in rnd.sample(names, rnd.randint(2, 4))])
        for i, p in enumerate(names):
            adv(w, f"A{i}", p, [{"introduced": None, "fixed": rnd.choice(vers[1:])}], sev=rnd.randint(30, 100), lik=5)
        for day in range(1, 7):
            opn = sorted(w.m.compute()["exp"])
            for dp, aid in rnd.sample(opn, min(len(opn), 2)):
                w.accept(dp, aid, day + rnd.randint(0, 3), day)
            slots = rnd.choice([1, 2, 3, 5])
            want = w.m.starting_policy(day, slots)
            r = w.plan(day, slots)
            got = r.json["plan"]["upgrades"]
            if sorted(map(json.dumps, got)) != sorted(map(json.dumps, want)):
                diffs.append(f"world {world} day {day} slots {slots}:\n   product {got}\n   model   {want}")
            w.carry_out(r, day)
    check(not diffs, f"POLICY=baseline plans differ from the R330 model in {len(diffs)} plans:\n " + "\n ".join(diffs[:4]))


# ================================================================ volume
@test("R331", "R12", "R219", "R11", "R13", "D13", "D14", slow=True)
def late_scans_and_known_reads_at_full_volume(c, o):
    rnd = random.Random(13)
    teams = [{"team_id": f"team{i:02d}", "token": f"tok-v4-{i}"} for i in range(20)]
    deps = [{"deployment_id": f"dep{i:03d}", "team_id": f"team{i % 20:02d}", "criticality": 1 + i % 5,
             "windows": sorted(rnd.sample(range(7), 2))} for i in range(300)]
    W4(c, base_reset(teams=teams, deployments=deps))
    pkgs = [f"pkg{i:03d}" for i in range(100)]
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(lambda pv: c.post("/releases", {"package": pv[0], "version": f"1.{pv[1]}.0", "day": 0}, FEED),
                         [(p, j) for p in pkgs for j in range(30)]))
    check(all(r.status == 201 for r in rs), "3000 releases")
    lows = [rnd.randint(0, 20) for _ in range(600)]
    rs = [c.post("/advisories", {"advisory_id": f"V{i:03d}", "package": pkgs[i % 100],
                                 "ranges": [{"introduced": f"1.{lows[i]}.0", "fixed": f"1.{lows[i] + 6}.0"}],
                                 "severity": (i * 37) % 101, "likelihood": 1 + i % 50, "day": i * 60 // 600}, FEED) for i in range(600)]
    check(all(r.status == 201 for r in rs), "600 advisories")
    worst = []
    for day in range(60, 181, 20):
        sc = [[(p, rnd.randint(0, 12)) for p in rnd.sample(pkgs, 30)] for _ in range(300)]

        def scan(i, dd):
            return c.post(f"/deployments/dep{i:03d}/scans",
                          {"day": dd, "packages": [{"package": p, "version": f"1.{v}.0"} for p, v in sc[i]]}, SCAN)
        with cf.ThreadPoolExecutor(16) as ex:
            rs = list(ex.map(lambda i: scan(i, day), range(300)))
        check(all(r.status == 200 for r in rs), "scans")
        worst.append(max(r.elapsed for r in rs))
        with cf.ThreadPoolExecutor(16) as ex:                      # late scans 10 days back
            rs = list(ex.map(lambda i: scan(i, day - 10), range(0, 300, 3)))
        check(all(r.status == 200 for r in rs), "late scans")
        worst.append(max(r.elapsed for r in rs))
        for i in range(0, 600, 60):
            c.post(f"/advisories/V{i:03d}/amendments", {"day": day, "severity": (i * 7) % 101}, FEED)
    r = c.post("/plans", {"day": 180, "slots": 1000}, OPS)
    expect(r, 201)
    worst.append(r.elapsed)
    queries = []
    for i in range(50):
        d = rnd.randint(0, 180)
        kn = rnd.randint(d, 180)
        queries.append([f"/exposures?limit=500&as_of={d}&known={kn}", f"/summary?as_of={d}&known={kn}",
                        f"/exposures?limit=500&as_of={d}", f"/deployments/dep{i:03d}?as_of={d}"][i % 4])
    rs = parallel(50, lambda i: c.get(queries[i], OPS))
    check(all(r.status == 200 for r in rs), f"reads: {[r.status for r in rs if r.status != 200][:5]}")
    slow = sorted((round(r.elapsed, 3), q) for r, q in zip(rs, queries) if r.elapsed > READ_LIMIT)
    check(not slow and max(worst) < 1.0, f"at full volume: reads over {READ_LIMIT}s (D14) {slow[:4]}, writes max {max(worst):.3f} (R331: 1 s)")
    print(f"      R331: 50 concurrent as_of/known reads slowest {max(r.elapsed for r in rs):.3f}s; writes/plan max {max(worst):.3f}s")
    # R331/R12 history after invalidation: late scans and criticality changes on the last day, then 50 concurrent
    # summaries for 50 different past days (each must be answered under 1 s even when no history is cached).
    hist_fail = []
    for rnd_i in range(2):
        with cf.ThreadPoolExecutor(16) as ex:
            rs = list(ex.map(lambda i: scan(i, 180 - 1 - i % 13), range(rnd_i, 300, 6)))
            rs += list(ex.map(lambda i: c.post(f"/deployments/dep{i:03d}/changes",
                                               {"day": 180, "criticality": 1 + (i + rnd_i) % 5}, OPS), range(rnd_i, 240, 3)))
        check(all(r.status == 200 for r in rs), f"late scans and changes on day 180: {[r.status for r in rs if r.status != 200][:5]}")
        days = list(range(rnd_i, 180, 180 // 50))[:50]
        rs = parallel(50, lambda i: c.get(f"/summary?as_of={days[i]}", OPS))
        check(all(r.status == 200 for r in rs), "historical summaries")
        hist = {d: r.json for r, d in zip(rs, days)}           # compared cold after the restart (cache correctness)
        slow = sorted(((round(r.elapsed, 3), d) for r, d in zip(rs, days)), reverse=True)
        print(f"      R331: 50 concurrent distinct-day summaries after late scans/changes: slowest {slow[:3]}")
        if slow[0][0] >= READ_LIMIT:   # asserted at the end so the restart measurements below still run
            hist_fail.append(f"{sum(1 for x in slow if x[0] > READ_LIMIT)} of 50 distinct-day summaries over {READ_LIMIT}s (D14; R331 1 s): {slow[:4]}")
    # second burst shape: flags, acceptances and amendments on day 180, then 50 identical concurrent known reads
    page = c.get("/exposures?limit=500", OPS).json["exposures"]
    pairs = sorted({(x["deployment_id"], x["advisory_id"]) for x in page})[:50]
    with cf.ThreadPoolExecutor(16) as ex:
        rs = list(ex.map(lambda pr: c.post("/acceptances", {"deployment_id": pr[0], "advisory_id": pr[1], "until": 190,
                                                            "day": 180}, OPS), pairs))
    check(all(r.status == 201 for r in rs), f"acceptances on day 180: {[r.status for r in rs if r.status != 201][:5]}")
    flagged = [x["advisory_id"] for x in c.get("/exposures?limit=500", OPS).json["exposures"] if not x["exploited"]]
    for aid in sorted(set(flagged))[:10]:
        r = c.post(f"/advisories/{aid}/exploited", {"day": 180, "since": 170}, FEED)
        check(r.status in (200, 409), f"exploit {aid}: {r!r}")
    for i in range(5, 600, 60):
        c.post(f"/advisories/V{i:03d}/amendments", {"day": 180, "severity": (i * 11) % 101}, FEED)
    rs = parallel(50, lambda i: c.get("/summary?as_of=170&known=179" if i % 2 else "/summary?as_of=170&known=180", OPS))
    check(all(r.status == 200 for r in rs), "known summaries")
    mx = max(r.elapsed for r in rs)
    print(f"      R331: 50 concurrent identical as_of=170 known=179/180 summaries after flags/acceptances/amendments: slowest {mx:.3f}s")
    if mx >= READ_LIMIT:
        hist_fail.append(f"50 concurrent as_of=170&known summaries slowest {mx:.3f}s (D14 {READ_LIMIT}s; R331 1 s)")
    hist["k179"] = rs[1].json
    if not o.restart_cmd:
        check(not hist_fail, "; ".join(hist_fail))
        return
    # D13/R11/R12 at full volume: SIGKILL after the whole quarter (no ordinary checkpoint may have run), then
    # healthy within 60 s, the same answers, reads under 1 s, export/import/reset under 10 s.
    probe = ["/summary", "/summary?as_of=90&known=120", "/exposures?limit=500&as_of=150", "/deployments/dep007"]
    before = [c.get(q, OPS).json for q in probe]
    import time as _t

    def wal(at):                     # evidence only, outside the public interface; never asserted
        if getattr(o, "wal_file", None):
            sz = os.path.getsize(o.wal_file) if os.path.exists(o.wal_file) else 0
            print(f"      WAL {sz / 1e6:.1f} MB {at}")
    wal("before SIGKILL")
    t0 = _t.monotonic()
    s1.restart(c, o)
    print(f"      D13/R11: healthy {(_t.monotonic() - t0):.2f}s after SIGKILL at full volume")
    after = [c.get(q, OPS) for q in probe]
    check([r.json for r in after] == before, "full-volume state survives SIGKILL (D13/R13)")
    cold = {d: c.get(f"/summary?as_of={d}" if d != "k179" else "/summary?as_of=170&known=179", OPS).json for d in hist}
    bad = [d for d in hist if cold[d] != hist[d]]
    check(not bad, f"summaries read under load after late scans differ from cold reads after restart (R301-R331 caching): days {bad[:6]}")
    check(max(r.elapsed for r in after) < 1.0, f"first reads after restart over 1 s (R12): {[round(r.elapsed, 3) for r in after]}")
    rs = parallel(50, lambda i: c.get(queries[i], OPS))
    check(all(r.status == 200 for r in rs) and max(r.elapsed for r in rs) < READ_LIMIT,
          f"50 concurrent reads after restart (D14 {READ_LIMIT}s): max {max(r.elapsed for r in rs):.3f}s")
    e = c.get("/_test/export")
    expect(e, 200)
    # reset first: it replaces the journal over the full-quarter WAL. Then import the full-volume document into
    # the empty service (re-importing the identical current document may be a no-op, so it is not timed).
    wal("before reset")
    t2 = _t.monotonic()
    W4(c)
    t_reset = _t.monotonic() - t2
    wal("after reset, before import")
    t1 = _t.monotonic()
    expect(c.post("/_test/import", raw=e.text), 204)
    t_imp = _t.monotonic() - t1
    wal("after import")
    check([c.get(q, OPS).json for q in probe] == before, "full-volume document imported after reset keeps the answers")
    check(e.elapsed < 10 and t_imp < 10 and t_reset < 10, f"export {e.elapsed:.2f}s import {t_imp:.2f}s reset {t_reset:.2f}s (R12: 10 s)")
    print(f"      R12: export {e.elapsed:.2f}s ({len(e.text) / 1e6:.1f} MB), reset over full WAL {t_reset:.2f}s, import of the "
          f"full-volume document {t_imp:.2f}s; reads after restart max {max(r.elapsed for r in rs):.3f}s; first reads "
          f"{[round(r.elapsed, 3) for r in after]}")
    check(not hist_fail, "; ".join(hist_fail))


# ================================================================ runner
class NormClient4(Client):
    """Run the stage-1..3 suites against stage 4: drop the null-valued fields stage 4 adds (tested here)."""

    def __init__(self, base, strip_plain=False, strip3=True):
        super().__init__(base)
        self.strip_plain, self.strip3 = strip_plain, strip3

    def request(self, *a, **kw):
        r = super().request(*a, **kw)
        if r.json is not None:
            r.json = _strip4(r.json)
            if self.strip3:                  # stage-1/2 suites: also drop stage-3 fields (via, requires [])
                r.json = s3._strip3(r.json)
            if self.strip_plain:
                r.json = s2._strip(r.json)
        return r


def _strip4(x):
    if isinstance(x, dict):
        y = {k: _strip4(v) for k, v in x.items()}
        if "advisory_id" in y and "published_day" in y:
            for f in ("amended_day", "withdrawn_day"):
                if f in y and y[f] is None:
                    del y[f]
        if "advisory_id" in y and "deployment_id" in y and "accepted_until" in y and y["accepted_until"] is None:
            del y["accepted_until"]
        return y
    if isinstance(x, list):
        return [_strip4(v) for v in x]
    return x


SUPERSEDED_STAGE1 = {"stale_time_every_endpoint", "check_order"}   # S4 "Late scans": a scan 1 day late is accepted


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    for n in (1, 2, 3):
        ap.add_argument(f"--stage{n}-url", default=None)
        ap.add_argument(f"--stage{n}-tests", action="store_true")
    ap.add_argument("--baseline-url", default=None)
    ap.add_argument("--restart-cmd", default=None)
    ap.add_argument("--wal-file", default=None, help="report only: print this file's size at the full-volume restart points")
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
        for r in [f"R{n}" for n in range(301, 332)] + ["D9", "D10", "D11", "D12", "D13", "D14"]:
            print(f"{r:5s} {', '.join(cov.get(r, [])) or '-- ' + NOTES.get(r, 'NOT COVERED')}")
        return 0
    sel = lambda ts: [t for t in ts if (not o.k or any(k in t["name"] or k in t["reqs"] for k in o.k))
                      and not (o.skip_slow and t.get("slow"))]
    res = []
    c = Client(o.url)
    if c.wait_healthy(60) is None:
        print("service not healthy")
        return 2
    s2.run(sel(TESTS), c, o, "", res)
    clients = [c]
    o3 = argparse.Namespace(**vars(o))
    o3.stage1_url, o3.stage2_url = o.stage1_url, o.stage2_url
    if o.stage3_tests:
        c3 = NormClient4(o.url, strip3=False)
        clients.append(c3)
        o3b = argparse.Namespace(**vars(o3))
        o3b.baseline_url = None          # the stage-3 R223 differential compares a stage-3 baseline; R330 is tested here
        s2.run(sel(s3.TESTS), c3, o3b, "stage3/", res)
    if o.stage2_tests:
        c2 = NormClient4(o.url)
        clients.append(c2)
        s2.run(sel(s2.TESTS), c2, o, "stage2/", res)
    if o.stage1_tests:
        c1 = NormClient4(o.url, strip_plain=True)
        clients.append(c1)
        s2.run([t for t in sel(s1.TESTS) if t["name"] not in SUPERSEDED_STAGE1], c1, o, "stage1/", res)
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
        print(f"R331/R12: {len(over)} requests over 1 s")
    return 1 if cnt["FAIL"] or cnt["ERROR"] or over else 0


NOTES = {
    "R331": "score4.py plays world_4 quarters of every profile against two builds (after this suite exists).",
}

if __name__ == "__main__":
    sys.exit(main())
