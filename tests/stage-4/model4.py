"""Executable reference model of Exposure stage 4, from spec/stage-4.md (S4) and ledger/stage-4.md.

State is not kept incrementally. The model keeps the log of accepted requests in acceptance order
and replays it by moment (day, then acceptance order) for every read (R308-R313):
  - "now": all requests, day read = highest accepted day;
  - as_of d: requests with day <= d (late exploit flags apply by their exploited_day, R307);
  - known k: only the acceptance-order prefix before the first accepted request with day > k (R319).
Releases, requires, yanks and freezes are never late, so the stage-2/3 registries (and rule 3/4
search and starting policy of model3) are reused on the "now" state. Pure Python, no I/O.
"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stage-3"))
from model3 import Model3, in_any  # noqa: E402
from model2 import fix_by  # noqa: E402


class Model4(Model3):
    LATE = 14

    def __init__(self, reset_body):                      # noqa  (does not call Model2.__init__)
        self.teams = {t["team_id"]: t["token"] for t in reset_body["teams"]}
        self.base = {d["deployment_id"]: {"deployment_id": d["deployment_id"], "team_id": d["team_id"],
                                          "criticality": d["criticality"], "windows": list(d["windows"]),
                                          "packages": {}, "last_scan_day": None}
                     for d in reset_body["deployments"]}
        self.day = 0
        self.releases, self.yanked, self.requires = {}, set(), {}
        self.plans, self.freezes = {}, []
        self.log = []
        self.floor = 0          # R221 as_of floor (stage-3 import)
        self.scan_floor = 0     # R328: no scan before the imported document's highest day
        self.known_floor = 0    # R328: known >= that day
        self.hist = {}
        self._cache = {}
        self._override = None

    # ------------------------------------------------------------------ log
    def _log(self, kind, day, **kw):
        self.log.append(dict(kw, kind=kind, day=day, seq=len(self.log)))
        self.day = max(self.day, day)
        self._cache.clear()

    def snap(self):
        pass

    def advance(self, day):
        self.day = max(self.day, day)

    # ------------------------------------------------------------------ operations (valid input assumed)
    def release(self, eco, pkg, v, day, requires=None):
        if self.released_as(eco, pkg, v) is not None:
            return "already_released"
        self.releases.setdefault((eco, pkg), []).append(v)
        self.requires[(eco, pkg, v)] = [{"package": r["package"],
                                         "range": {"introduced": r["range"].get("introduced"),
                                                   "fixed": r["range"].get("fixed")}} for r in (requires or [])]
        self._log("release", day)

    def yank(self, eco, pkg, v, day):
        r = self.released_as(eco, pkg, v)
        if r is None:
            return "unknown_release"
        if (eco, pkg, r) in self.yanked:
            return "already_yanked"
        self.yanked.add((eco, pkg, r))
        self._log("yank", day)

    def freeze(self, dep, frm, until, day):
        self.freezes.append((dep, frm, until))
        self._log("freeze", day)

    def publish(self, aid, eco, pkg, ranges, sev, lik, day):
        if any(e["kind"] == "publish" and e["aid"] == aid for e in self.log):
            return "already_exists"
        self._log("publish", day, aid=aid, eco=eco, pkg=pkg, likelihood=lik, severity=sev,
                  ranges=[{"introduced": r.get("introduced"), "fixed": r.get("fixed")} for r in ranges])

    def amend(self, aid, day, ranges=None, severity=None):
        self._log("amend", day, aid=aid, severity=severity,
                  ranges=None if ranges is None else [{"introduced": r.get("introduced"), "fixed": r.get("fixed")}
                                                      for r in ranges])

    def withdraw(self, aid, day):
        self._log("withdraw", day, aid=aid)

    def exploit(self, aid, day, since=None):
        self._log("exploit", day, aid=aid, since=day if since is None else since)

    def scan(self, dep, packages, day):
        for p in packages:
            if self.released_as(p.get("ecosystem", "plain"), p["package"], p["version"]) is None:
                return "unknown_release"
        self._log("scan", day, dep=dep,
                  packages={(p.get("ecosystem", "plain"), p["package"]): p["version"] for p in packages})

    def change(self, dep, day, criticality=None, windows=None):
        self._log("change", day, dep=dep, criticality=criticality, windows=None if windows is None else list(windows))

    def accept(self, dep, aid, until, day):
        self._log("accept", day, dep=dep, aid=aid, until=until)

    def other(self, day, what="other"):
        self._log(what, day)

    def planned(self, day, plan):
        self.plans[day] = plan
        self._log("plan", day)

    # ------------------------------------------------------------------ status rules the suite needs
    def scan_stale(self, day):
        return day < self.day - self.LATE or day < self.scan_floor

    def advisory_state(self, aid):
        """'unknown' | 'withdrawn' | 'live' from the full log."""
        if not any(e["kind"] == "publish" and e["aid"] == aid for e in self.log):
            return "unknown"
        if any(e["kind"] == "withdraw" and e["aid"] == aid for e in self.log):
            return "withdrawn"
        return "live"

    def known_ok(self, as_of, known):
        return (self.as_of_ok(as_of) and isinstance(known, int) and not isinstance(known, bool)
                and as_of <= known <= self.day and known >= self.known_floor)

    # ------------------------------------------------------------------ replay (R308-R313, R319)
    def prefix(self, known):
        if known is None:
            return self.log
        for i, e in enumerate(self.log):
            if e["day"] > known:
                return self.log[:i]
        return self.log

    def compute(self, as_of=None, known=None):
        key = (as_of, known)
        if key in self._cache:
            return self._cache[key]
        d = self.day if as_of is None else as_of
        entries = self.prefix(known)
        deps = copy.deepcopy(self.base)
        advs = {}
        exp = {}
        accs = []
        expl = {}
        for e in entries:
            if e["kind"] == "exploit":
                expl[e["aid"]] = e["since"]
            if e["kind"] == "accept":
                accs.append((e["dep"], e["aid"], e["day"], e["until"]))

        def refresh(dep, aid, day):
            a = advs[aid]
            v = deps[dep]["packages"].get((a["ecosystem"], a["package"]))
            holds = a["withdrawn_day"] is None and v is not None and in_any(a["ecosystem"], v, a["ranges"])
            k = (dep, aid)
            if holds and k not in exp:
                exp[k] = {"deployment_id": dep, "advisory_id": aid, "ecosystem": a["ecosystem"],
                          "package": a["package"], "version": v, "opened_day": day}
            elif holds:
                exp[k]["version"] = v
            elif k in exp:
                del exp[k]

        for e in sorted((e for e in entries if e["day"] <= d), key=lambda e: (e["day"], e["seq"])):
            k = e["kind"]
            if k == "scan":
                deps[e["dep"]]["packages"] = dict(e["packages"])
                deps[e["dep"]]["last_scan_day"] = e["day"]
                for aid in advs:
                    refresh(e["dep"], aid, e["day"])
            elif k == "publish":
                advs[e["aid"]] = {"advisory_id": e["aid"], "ecosystem": e["eco"], "package": e["pkg"],
                                  "ranges": copy.deepcopy(e["ranges"]), "severity": e["severity"],
                                  "likelihood": e["likelihood"], "published_day": e["day"],
                                  "exploited_day": None, "amended_day": None, "withdrawn_day": None}
                for dep in deps:
                    refresh(dep, e["aid"], e["day"])
            elif k == "amend":
                a = advs[e["aid"]]
                if e["ranges"] is not None:
                    a["ranges"] = copy.deepcopy(e["ranges"])
                if e["severity"] is not None:
                    a["severity"] = e["severity"]
                a["amended_day"] = e["day"]
                for dep in deps:
                    refresh(dep, e["aid"], e["day"])
            elif k == "withdraw":
                advs[e["aid"]]["withdrawn_day"] = e["day"]
                for dep in deps:
                    refresh(dep, e["aid"], e["day"])
            elif k == "change":
                if e["criticality"] is not None:
                    deps[e["dep"]]["criticality"] = e["criticality"]
                if e["windows"] is not None:
                    deps[e["dep"]]["windows"] = list(e["windows"])
        for aid, a in advs.items():
            a["exploited_day"] = expl.get(aid)
        for k, x in exp.items():
            x["fix_by"] = fix_by(x["opened_day"], advs[k[1]]["severity"])
        st = {"d": d, "deps": deps, "advs": advs, "exp": exp, "accs": accs}
        self._cache[key] = st
        return st

    # ------------------------------------------------------------------ "now" state for model2/3 plan code
    @property
    def deps(self):
        return self.compute()["deps"]

    @property
    def exposures(self):
        return self._override if self._override is not None else self.compute()["exp"]

    @property
    def advisories(self):
        return self.compute()["advs"]

    # ------------------------------------------------------------------ reads
    @staticmethod
    def accepted_until(st, k, d):
        us = [u for (dep, aid, frm, u) in st["accs"] if (dep, aid) == k and frm <= d <= u]
        return max(us) if us else None

    def _view(self, st, k):
        d = st["d"]
        e = dict(st["exp"][k])
        a = st["advs"][k[1]]
        acc = self.accepted_until(st, k, d)
        e["exploited"] = a["exploited_day"] is not None and a["exploited_day"] <= d
        e["overdue"] = d > e["fix_by"] and acc is None
        e["via"] = self.via_map(st["deps"][k[0]]["packages"])[(e["ecosystem"], e["package"])]
        e["accepted_until"] = acc
        return e

    def _weight(self, st, k):
        d = st["d"]
        if self.accepted_until(st, k, d) is not None:
            return 0
        e, a = st["exp"][k], st["advs"][k[1]]
        w = st["deps"][k[0]]["criticality"] * a["severity"]
        if a["exploited_day"] is not None and a["exploited_day"] <= d:
            w *= 10
        if d > e["fix_by"]:
            w *= 5
        return w

    def exposure_list(self, team=None, dep_id=None, eco=None, as_of=None, known=None):
        st = self.compute(as_of, known)
        out = []
        for k in sorted(st["exp"]):
            if dep_id is not None and k[0] != dep_id:
                continue
            if team is not None and st["deps"][k[0]]["team_id"] != team:
                continue
            if eco is not None and st["exp"][k]["ecosystem"] != eco:
                continue
            out.append(self._view(st, k))
        return out

    def summary(self, as_of=None, known=None):
        st = self.compute(as_of, known)
        ex = [self._view(st, k) for k in st["exp"]]
        return {"day": st["d"], "open_exposures": len(ex), "overdue": sum(e["overdue"] for e in ex),
                "exploited_open": sum(e["exploited"] for e in ex), "risk": sum(self._weight(st, k) for k in st["exp"])}

    def risk(self, d=None):
        return self.summary()["risk"]

    def deployment_view(self, dep, as_of=None):
        d = self.compute(as_of)["deps"][dep]
        return {"deployment_id": dep, "team_id": d["team_id"], "criticality": d["criticality"],
                "windows": list(d["windows"]),
                "packages": [{"ecosystem": e, "package": p, "version": d["packages"][(e, p)]}
                             for e, p in sorted(d["packages"])],
                "last_scan_day": d["last_scan_day"]}

    def advisory_view(self, aid):
        return dict(self.compute()["advs"][aid])

    def open_now(self, dep, aid):
        return (dep, aid) in self.compute()["exp"]

    # ------------------------------------------------------------------ plans (R325, R330)
    def _accepted_on(self, k, day):
        return any((dep, aid) == k and frm <= day <= u for (dep, aid, frm, u) in self.compute()["accs"])

    def _without_accepted(self, day):
        return {k: v for k, v in self.compute()["exp"].items() if not self._accepted_on(k, day)}

    def check_plan(self, day, slots, upgrades):
        self._override = self._without_accepted(day)
        try:
            return super().check_plan(day, slots, upgrades)
        finally:
            self._override = None

    def starting_policy(self, day, slots):
        self._override = self._without_accepted(day)
        try:
            return super().starting_policy(day, slots)
        finally:
            self._override = None

    def apply_upgrades(self, upgrades, day):
        by = {}
        for u in upgrades:
            by.setdefault(u["deployment_id"], {})[(u["ecosystem"], u["package"])] = u["version"]
        scans = {}
        for dep, ch in sorted(by.items()):
            pk = dict(self.deps[dep]["packages"])
            pk.update(ch)
            lst = [{"ecosystem": e, "package": p, "version": pk[(e, p)]} for e, p in sorted(pk)]
            scans[dep] = lst
        for dep, lst in scans.items():
            self.scan(dep, lst, day)
        return scans
