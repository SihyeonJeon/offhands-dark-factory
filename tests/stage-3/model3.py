"""Executable reference model of Exposure stage 3, from spec/stage-3.md (S3), stage-2.md and stage-1.md.

Adds to the stage-2 model (tests/stage-2/model2.py): requirements on releases, top-level packages
and `via`, rule 3 with requirements checked on a deployment's joint result, rule 4 over sets of
upgrades of one deployment, the history `as_of` reads need, and the S3 starting policy.
Pure Python, no I/O.
"""
import copy
import itertools
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "stage-2"))
from model2 import Model2, vcmp, vkey, in_range, in_any, is_version, ECOSYSTEMS  # noqa: E402,F401


class SearchTooBig(Exception):
    pass


class Model3(Model2):
    SEARCH_CAP = 200000

    def __init__(self, reset_body):
        super().__init__(reset_body)
        self.requires = {}   # (eco, pkg, released text) -> list of {"package", "range"}
        self.hist = {}       # day -> snapshot at the end of that day (after the last accepted request)
        self.floor = 0       # R221: as_of floor after a takeover import
        self.snap()

    # ---------------------------------------------------------------- history (R214-R217)
    def snap(self):
        self.hist[self.day] = {
            "deps": copy.deepcopy(self.deps),
            "exposures": copy.deepcopy(self.exposures),
            "exploited": {a: x["exploited_day"] for a, x in self.advisories.items()},
        }

    def at(self, d):
        """State at the end of day d: the last snapshot with day <= d."""
        ks = [k for k in self.hist if k <= d]
        return self.hist[max(ks)] if ks else self.hist[min(self.hist)]

    def as_of_ok(self, d):
        return isinstance(d, int) and not isinstance(d, bool) and max(0, self.floor) <= d <= self.day

    # ---------------------------------------------------------------- operations
    def release(self, eco, pkg, v, day, requires=None):
        err = super().release(eco, pkg, v, day)
        if err:
            return err
        self.requires[(eco, pkg, v)] = [{"package": r["package"],
                                         "range": {"introduced": r["range"].get("introduced"),
                                                   "fixed": r["range"].get("fixed")}}
                                        for r in (requires or [])]
        self.snap()

    def yank(self, *a, **kw):
        err = super().yank(*a, **kw)
        if not err:
            self.snap()
        return err

    def publish(self, *a, **kw):
        err = super().publish(*a, **kw)
        if not err:
            self.snap()
        return err

    def exploit(self, *a, **kw):
        err = super().exploit(*a, **kw)
        if not err:
            self.snap()
        return err

    def scan(self, *a, **kw):
        err = super().scan(*a, **kw)
        if not err:
            self.snap()
        return err

    def change(self, *a, **kw):
        super().change(*a, **kw)
        self.snap()

    def freeze(self, *a, **kw):
        super().freeze(*a, **kw)
        self.snap()

    def advance(self, day):
        super().advance(day)

    def planned(self, day, plan):
        self.plans[day] = plan
        self.advance(day)
        self.snap()

    # ---------------------------------------------------------------- requirements, via (R205-R208)
    def reqs_of(self, eco, pkg, v):
        r = self.released_as(eco, pkg, v)
        return self.requires.get((eco, pkg, r), []) if r is not None else []

    def edges(self, pk):
        """pk: {(eco, pkg): version}. Requires-edges between packages run: (eco,P) -> [(eco,Q), ...]."""
        out = {}
        for (e, p), v in pk.items():
            out[(e, p)] = [(e, r["package"]) for r in self.reqs_of(e, p, v) if (e, r["package"]) in pk]
        return out

    def via_map(self, pk):
        ed = self.edges(pk)
        required = {q for qs in ed.values() for q in qs}
        top = [k for k in pk if k not in required]
        reach = {k: set() for k in pk}
        for t in top:
            seen, stack = {t}, [t]
            while stack:
                x = stack.pop()
                for y in ed[x]:
                    if y not in seen:
                        seen.add(y)
                        stack.append(y)
            for x in seen:
                reach[x].add(t[1])
        return {k: sorted(v) for k, v in reach.items()}

    def requirements_ok(self, pk, upgraded):
        """R209: on the joint result pk, requirements OF and ON upgraded packages hold. Returns errors."""
        errs = []
        for (e, p), v in sorted(pk.items()):
            for r in self.reqs_of(e, p, v):
                q = (e, r["package"])
                if (e, p) not in upgraded and q not in upgraded:
                    continue
                if q not in pk or not in_range(e, pk[q], r["range"]):
                    errs.append(f"requirement {e} {p} {v} -> {r['package']} {r['range']} broken "
                                f"(runs {pk.get(q)})")
        return errs

    # ---------------------------------------------------------------- reads
    def exposure_view(self, k, st=None, d=None):
        st = st or {"deps": self.deps, "exposures": self.exposures,
                    "exploited": {a: x["exploited_day"] for a, x in self.advisories.items()}}
        d = self.day if d is None else d
        e = dict(st["exposures"][k])
        ex = st["exploited"].get(k[1])
        e["exploited"] = ex is not None and ex <= d
        e["overdue"] = d > e["fix_by"]
        e["via"] = self.via_map(st["deps"][k[0]]["packages"])[(e["ecosystem"], e["package"])]
        return e

    def exposure_list(self, team=None, dep_id=None, eco=None, as_of=None):
        st = self.at(as_of) if as_of is not None else None
        exps = st["exposures"] if st else self.exposures
        deps = st["deps"] if st else self.deps
        out = []
        for k in sorted(exps):
            e = exps[k]
            if dep_id is not None and k[0] != dep_id:
                continue
            if team is not None and deps[k[0]]["team_id"] != team:
                continue
            if eco is not None and e["ecosystem"] != eco:
                continue
            out.append(self.exposure_view(k, st, as_of))
        return out

    def weight_at(self, st, k, d):
        e = st["exposures"][k]
        a = self.advisories[k[1]]
        w = st["deps"][k[0]]["criticality"] * a["severity"]
        ex = st["exploited"].get(k[1])
        if ex is not None and ex <= d:
            w *= 10
        if d > e["fix_by"]:
            w *= 5
        return w

    def summary(self, as_of=None):
        if as_of is None:
            return super().summary()
        st = self.at(as_of)
        ex = [self.exposure_view(k, st, as_of) for k in st["exposures"]]
        return {"day": as_of, "open_exposures": len(ex), "overdue": sum(e["overdue"] for e in ex),
                "exploited_open": sum(e["exploited"] for e in ex),
                "risk": sum(self.weight_at(st, k, as_of) for k in st["exposures"])}

    def deployment_view(self, dep, as_of=None):
        if as_of is None:
            return super().deployment_view(dep)
        d = self.at(as_of)["deps"][dep]
        return {"deployment_id": dep, "team_id": d["team_id"], "criticality": d["criticality"],
                "windows": list(d["windows"]),
                "packages": [{"ecosystem": e, "package": p, "version": d["packages"][(e, p)]}
                             for e, p in sorted(d["packages"])],
                "last_scan_day": d["last_scan_day"]}

    def release_view(self, eco, pkg, v, day):
        return {"release": {"ecosystem": eco, "package": pkg, "version": v, "day": day,
                            "requires": copy.deepcopy(self.requires.get((eco, pkg, v), []))}}

    # ---------------------------------------------------------------- plans (R209-R212)
    def joint(self, dep, upgrades):
        pk = dict(self.deps[dep]["packages"])
        up = set()
        for u in upgrades:
            if u["deployment_id"] == dep:
                pk[(u["ecosystem"], u["package"])] = u["version"]
                up.add((u["ecosystem"], u["package"]))
        return pk, up

    def rule3_errors(self, day, slots, upgrades):
        errs = []
        seen = set()
        for u in upgrades:
            dep, eco, pkg, ver = u.get("deployment_id"), u.get("ecosystem"), u.get("package"), u.get("version")
            if dep not in self.deps:
                errs.append(f"rule 3: unknown deployment {dep}")
                continue
            if (dep, eco, pkg) in seen:
                errs.append(f"rule 3: two upgrades for {dep} {eco} {pkg}")
            seen.add((dep, eco, pkg))
            if day % 7 not in self.deps[dep]["windows"]:
                errs.append(f"rule 3: {dep} windows {self.deps[dep]['windows']} exclude day {day}")
            if self.frozen(dep, day):
                errs.append(f"rule 3: {dep} is frozen on day {day}")
            run = self.deps[dep]["packages"].get((eco, pkg))
            if run is None:
                errs.append(f"rule 3: {dep} does not run {eco} {pkg}")
                continue
            if not is_version(eco, ver):
                errs.append(f"rule 3: {ver!r} is not a {eco} version")
                continue
            r = self.released_as(eco, pkg, ver)
            if r is None:
                errs.append(f"rule 3: {eco} {pkg} {ver} not released")
            elif (eco, pkg, r) in self.yanked:
                errs.append(f"rule 3: {eco} {pkg} {ver} is yanked")
            elif vcmp(eco, ver, run) <= 0:
                errs.append(f"rule 3: {dep} {eco} {pkg} {ver} not newer than running {run}")
        if errs:
            return errs
        used = self.slots_used(upgrades)
        if used > slots:
            errs.append(f"rule 3: upgrades take {used} slots > {slots}")
        for dep in sorted({u["deployment_id"] for u in upgrades}):
            pk, up = self.joint(dep, upgrades)
            errs += [f"rule 3 (R209) on {dep}: {x}" for x in self.requirements_ok(pk, up)]
        return errs

    def _allowed_add(self, day, slots, plan, extra):
        """Rule 3 for plan + extra, but only the parts extra can change (plan is already legal)."""
        allu = plan + extra
        if self.slots_used(allu) > slots:
            return False
        dep = extra[0]["deployment_id"]
        pk, up = self.joint(dep, allu)
        return not self.requirements_ok(pk, up)

    def closing_set(self, day, slots, plan, dep, aid, cap=None):
        """Fewest-upgrade set S of new upgrades of dep, rule-3-allowed together with plan, closing (dep, aid).
        Enumeration order: size, then packages by (eco, name), then versions oldest first. None if none."""
        if not self.eligible(dep, day):
            return None
        e = self.exposures.get((dep, aid))
        if e is None:
            return None
        a = self.advisories[aid]
        x = (e["ecosystem"], e["package"])
        inplan = {(u["ecosystem"], u["package"]) for u in plan if u["deployment_id"] == dep}
        if x in inplan:
            return None
        pk = self.deps[dep]["packages"]
        opts = {k: self.candidates(k[0], k[1], pk[k]) for k in pk if k not in inplan}
        xopts = [v for v in opts[x] if not in_any(x[0], v, a["ranges"])]
        if not xopts:
            return None
        others = sorted(k for k in opts if k != x and opts[k])
        budget = [cap or self.SEARCH_CAP]
        for size in range(0, len(others) + 1):
            for combo in itertools.combinations(others, size):
                keys = sorted((x,) + combo)
                choices = [xopts if k == x else opts[k] for k in keys]
                for vs in itertools.product(*choices):
                    budget[0] -= 1
                    if budget[0] < 0:
                        raise SearchTooBig(f"{dep} {aid}")
                    S = [{"deployment_id": dep, "ecosystem": k[0], "package": k[1], "version": v}
                         for k, v in zip(keys, vs)]
                    if self._allowed_add(day, slots, plan, S):
                        return S
        return None

    def check_plan(self, day, slots, upgrades):
        errs = self.rule3_errors(day, slots, upgrades)
        if errs:
            return errs
        used = self.slots_used(upgrades)
        if used < slots:
            for (dep, aid) in sorted(self.exposures):
                S = self.closing_set(day, slots, upgrades, dep, aid)
                if S:
                    errs.append(f"rule 4 (R210): {used} < {slots} slots but adding {S} closes {dep} {aid}")
                    break
        return errs

    # ---------------------------------------------------------------- starting policy (R223)
    def policy_list(self, day):
        cands = []
        for (dep, aid), e in self.exposures.items():
            if not self.eligible(dep, day):
                continue
            a = self.advisories[aid]
            eco, pkg = e["ecosystem"], e["package"]
            run = self.deps[dep]["packages"][(eco, pkg)]
            if any(not in_any(eco, v, a["ranges"]) for v in self.candidates(eco, pkg, run)):
                cands.append((-self.weight((dep, aid), day), dep, aid))
        cands.sort()
        return [(dep, aid) for _, dep, aid in cands]

    def _starting_policy(self, day, slots):
        lst = self.policy_list(day)
        plan = []
        while True:
            added = False
            for dep, aid in lst:
                e = self.exposures[(dep, aid)]
                a = self.advisories[aid]
                eco, pkg = e["ecosystem"], e["package"]
                if any(u["deployment_id"] == dep and u["ecosystem"] == eco and u["package"] == pkg for u in plan):
                    continue
                run = self.deps[dep]["packages"][(eco, pkg)]
                for v in self.candidates(eco, pkg, run):
                    if in_any(eco, v, a["ranges"]):
                        continue
                    u = {"deployment_id": dep, "ecosystem": eco, "package": pkg, "version": v}
                    if self._allowed_add(day, slots, plan, [u]):
                        plan.append(u)
                        added = True
                        break
            if added:
                continue
            for dep, aid in lst:
                S = self.closing_set(day, slots, plan, dep, aid)
                if S:
                    plan += S
                    added = True
                    break
            if not added:
                return plan
