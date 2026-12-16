"""Executable reference model of Exposure stage 1, written from the spec alone.

Spec: starfield-buildathon-2026/challenges/exposure/spec/stage-1.md (cited as S§n).
Pure Python, no I/O. Used by suite.py (expected values), score.py (quarter loss,
starting policy) and refserver.py (self-check of the suite).
"""
import re

VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def is_version(s):
    # S§3: fullmatch, ASCII digits only (re [0-9] is ASCII), nothing else.
    return isinstance(s, str) and VERSION_RE.fullmatch(s) is not None


def is_package(s):
    return isinstance(s, str) and PACKAGE_RE.fullmatch(s) is not None


def is_id(s):
    return isinstance(s, str) and ID_RE.fullmatch(s) is not None


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def vkey(v):
    """S§3: compare component by component, as numbers."""
    return tuple(int(p) for p in v.split("."))


def in_range(v, r):
    """S§3 Ranges."""
    k = vkey(v)
    lo, hi = r.get("introduced"), r.get("fixed")
    return (lo is None or k >= vkey(lo)) and (hi is None or k < vkey(hi))


def in_any(v, ranges):
    return any(in_range(v, r) for r in ranges)


def fix_by(opened_day, severity):
    """S§9."""
    if severity >= 90:
        return opened_day + 7
    if severity >= 70:
        return opened_day + 30
    if severity >= 40:
        return opened_day + 90
    return opened_day + 180


class Model:
    """State per S§4 reset, mutated only through the documented operations.

    Methods assume their input is already valid and permitted; they return None on
    success or an error code string for the state refusals of the spec.
    """

    def __init__(self, reset_body):
        self.teams = {t["team_id"]: t["token"] for t in reset_body["teams"]}
        self.deps = {}
        for d in reset_body["deployments"]:
            self.deps[d["deployment_id"]] = {
                "deployment_id": d["deployment_id"], "team_id": d["team_id"],
                "criticality": d["criticality"], "windows": list(d["windows"]),
                "packages": {}, "last_scan_day": None,
            }
        self.day = 0
        self.releases = {}      # package -> set(version)
        self.advisories = {}    # id -> record
        self.exposures = {}     # (dep, adv) -> record (open only)
        self.plans = {}         # day -> plan

    # ---------- state changes ----------
    def advance(self, day):
        self.day = max(self.day, day)

    def release(self, package, version, day):
        if version in self.releases.get(package, set()):
            return "already_released"
        self.releases.setdefault(package, set()).add(version)
        self.advance(day)
        return None

    def publish(self, adv_id, package, ranges, severity, likelihood, day):
        if adv_id in self.advisories:
            return "already_exists"
        self.advisories[adv_id] = {
            "advisory_id": adv_id, "package": package,
            "ranges": [dict(introduced=r.get("introduced"), fixed=r.get("fixed")) for r in ranges],
            "severity": severity, "likelihood": likelihood,
            "published_day": day, "exploited_day": None,
        }
        self.advance(day)
        for dep_id in self.deps:
            self._refresh(dep_id, adv_id, day)
        return None

    def exploit(self, adv_id, day):
        a = self.advisories[adv_id]
        if a["exploited_day"] is not None:
            return "already_exploited"
        a["exploited_day"] = day
        self.advance(day)
        return None

    def scan(self, dep_id, packages, day):
        for p in packages:
            if p["version"] not in self.releases.get(p["package"], set()):
                return "unknown_release"
        d = self.deps[dep_id]
        d["packages"] = {p["package"]: p["version"] for p in packages}
        d["last_scan_day"] = day
        self.advance(day)
        for adv_id in self.advisories:
            self._refresh(dep_id, adv_id, day)
        return None

    def change(self, dep_id, day, criticality=None, windows=None):
        d = self.deps[dep_id]
        if criticality is not None:
            d["criticality"] = criticality
        if windows is not None:
            d["windows"] = list(windows)
        self.advance(day)
        return None

    def _refresh(self, dep_id, adv_id, day):
        """S§1 rule 2 and S§9: open, update version, or close."""
        a = self.advisories[adv_id]
        d = self.deps[dep_id]
        v = d["packages"].get(a["package"])
        holds = v is not None and in_any(v, a["ranges"])
        key = (dep_id, adv_id)
        if holds and key not in self.exposures:
            self.exposures[key] = {"deployment_id": dep_id, "advisory_id": adv_id,
                                   "package": a["package"], "version": v,
                                   "opened_day": day, "fix_by": fix_by(day, a["severity"])}
        elif holds:
            self.exposures[key]["version"] = v
        elif key in self.exposures:
            del self.exposures[key]

    # ---------- reads ----------
    def deployment_view(self, dep_id):
        d = self.deps[dep_id]
        return {"deployment_id": d["deployment_id"], "team_id": d["team_id"],
                "criticality": d["criticality"], "windows": list(d["windows"]),
                "packages": [{"package": p, "version": d["packages"][p]} for p in sorted(d["packages"])],
                "last_scan_day": d["last_scan_day"]}

    def advisory_view(self, adv_id):
        return dict(self.advisories[adv_id])

    def exposure_view(self, key):
        e = self.exposures[key]
        a = self.advisories[key[1]]
        out = dict(e)
        out["exploited"] = a["exploited_day"] is not None
        out["overdue"] = self.day > e["fix_by"]
        return out

    def exposure_list(self, team=None, dep_id=None):
        keys = sorted(self.exposures)
        out = []
        for k in keys:
            if dep_id is not None and k[0] != dep_id:
                continue
            if team is not None and self.deps[k[0]]["team_id"] != team:
                continue
            out.append(self.exposure_view(k))
        return out

    def weight(self, key, d):
        """S§11, with the criticality the deployment has now (== on day d for d >= last change)."""
        e = self.exposures[key]
        a = self.advisories[key[1]]
        w = self.deps[key[0]]["criticality"] * a["severity"]
        if a["exploited_day"] is not None and a["exploited_day"] <= d:
            w *= 10
        if d > e["fix_by"]:
            w *= 5
        return w

    def risk(self, d=None):
        d = self.day if d is None else d
        return sum(self.weight(k, d) for k in self.exposures)

    def summary(self):
        exps = [self.exposure_view(k) for k in self.exposures]
        return {"day": self.day, "open_exposures": len(exps),
                "overdue": sum(1 for e in exps if e["overdue"]),
                "exploited_open": sum(1 for e in exps if e["exploited"]),
                "risk": self.risk()}

    # ---------- plans ----------
    def in_window(self, dep_id, day):
        return day % 7 in self.deps[dep_id]["windows"]

    def newer_released(self, package, version):
        k = vkey(version)
        return sorted((v for v in self.releases.get(package, ()) if vkey(v) > k), key=vkey)

    def starting_policy(self, day, slots):
        """S§14, verbatim."""
        cands = []
        for key, e in self.exposures.items():
            dep_id, adv_id = key
            if not self.in_window(dep_id, day):
                continue
            a = self.advisories[adv_id]
            run = self.deps[dep_id]["packages"][a["package"]]
            closers = [v for v in self.newer_released(a["package"], run) if not in_any(v, a["ranges"])]
            if closers:
                cands.append((-self.weight(key, day), dep_id, adv_id, a["package"], closers[0]))
        cands.sort()
        ups, seen = [], set()
        for _, dep_id, _, pkg, ver in cands:
            if len(ups) >= slots:
                break
            if (dep_id, pkg) in seen:
                continue
            seen.add((dep_id, pkg))
            ups.append({"deployment_id": dep_id, "package": pkg, "version": ver})
        return ups

    def check_plan(self, day, slots, upgrades):
        """Return a list of violations of S§1 rules 3 and 4 (empty when the plan is legal)."""
        errs = []
        if len(upgrades) > slots:
            errs.append(f"rule 3: {len(upgrades)} upgrades > slots {slots}")
        seen = set()
        for u in upgrades:
            dep, pkg, ver = u.get("deployment_id"), u.get("package"), u.get("version")
            if dep not in self.deps:
                errs.append(f"rule 3: unknown deployment {dep}")
                continue
            if (dep, pkg) in seen:
                errs.append(f"rule 3: two upgrades for {dep}/{pkg}")
            seen.add((dep, pkg))
            if not self.in_window(dep, day):
                errs.append(f"rule 3: {dep} windows {self.deps[dep]['windows']} exclude day {day} (mod 7 = {day % 7})")
            run = self.deps[dep]["packages"].get(pkg)
            if run is None:
                errs.append(f"rule 3: {dep} does not run {pkg}")
                continue
            if not is_version(ver) or ver not in self.releases.get(pkg, ()):
                errs.append(f"rule 3: {pkg} {ver} is not released")
            elif vkey(ver) <= vkey(run):
                errs.append(f"rule 3: {dep}/{pkg} {ver} is not newer than running {run}")
        if len(upgrades) < slots:
            for (dep, adv), e in sorted(self.exposures.items()):
                pkg = e["package"]
                if (dep, pkg) in seen or not self.in_window(dep, day):
                    continue
                a = self.advisories[adv]
                run = self.deps[dep]["packages"][pkg]
                closers = [v for v in self.newer_released(pkg, run) if not in_any(v, a["ranges"])]
                if closers:
                    errs.append(f"rule 4: {len(upgrades)} < slots {slots} but {dep}/{pkg} -> {closers[0]} would close {adv}")
                    break
        return errs

    def apply_upgrades(self, upgrades, day):
        """The teams carry out a plan and the scanner reports (S§10). Returns per-deployment scans."""
        by_dep = {}
        for u in upgrades:
            by_dep.setdefault(u["deployment_id"], {})[u["package"]] = u["version"]
        scans = {}
        for dep, ch in sorted(by_dep.items()):
            pk = dict(self.deps[dep]["packages"])
            pk.update(ch)
            lst = [{"package": p, "version": pk[p]} for p in sorted(pk)]
            self.scan(dep, lst, day)
            scans[dep] = lst
        return scans
