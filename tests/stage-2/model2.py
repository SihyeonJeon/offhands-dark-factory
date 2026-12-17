"""Executable reference model of Exposure stage 2, from spec/stage-2.md (S2) and stage-1.md (§n).

Versions per ecosystem (plain, wren, heron, crane), packages keyed by (ecosystem, name),
slot counting, yanks, freezes, and the S2 starting policy. Pure Python, no I/O.
"""
import functools
import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM = r"(?:0|[1-9][0-9]{0,8})"

_PLAIN = re.compile(rf"({NUM})\.({NUM})\.({NUM})")
_WREN = re.compile(rf"({NUM})\.({NUM})\.({NUM})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?")
_HERON = re.compile(rf"(?:({NUM})!)?({NUM}(?:\.{NUM}){{0,4}})(?:(a|b|rc)({NUM})|\.(post|dev)({NUM}))?")
_CRANE = re.compile(rf"(?:({NUM}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
_DIGITRUN = re.compile(r"[0-9]+")


def _parse_plain(v):
    m = _PLAIN.fullmatch(v)
    return None if not m else tuple(int(x) for x in m.groups())


def _parse_wren(v):
    m = _WREN.fullmatch(v)
    if not m:
        return None
    core = tuple(int(x) for x in m.groups()[:3])
    pre = m.group(4)
    ids = None
    if pre is not None:
        ids = []
        for i in pre.split("."):
            if i.isdigit():
                if not re.fullmatch(NUM, i):
                    return None
                ids.append((1, int(i)))       # numeric: NEWER than alphanumeric (S2, D3)
            else:
                ids.append((0, i))
    return (core, ids)


def _parse_heron(v):
    m = _HERON.fullmatch(v)
    if not m:
        return None
    epoch = int(m.group(1)) if m.group(1) else 0
    rel = [int(x) for x in m.group(2).split(".")]
    rel += [0] * (5 - len(rel))
    rank = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}
    kind = m.group(3) or m.group(5)
    num = m.group(4) or m.group(6)
    return (epoch, tuple(rel), rank[kind], int(num) if num else 0)


def _parse_crane(v):
    m = _CRANE.fullmatch(v)
    if not m:
        return None
    up, rev = m.group(2), m.group(3) if m.group(3) is not None else "0"
    for part in (up, rev):
        if any(len(r) > 9 for r in _DIGITRUN.findall(part)):
            return None
    return (int(m.group(1)) if m.group(1) else 0, up, rev)


PARSERS = {"plain": _parse_plain, "wren": _parse_wren, "heron": _parse_heron, "crane": _parse_crane}


@functools.lru_cache(maxsize=None)
def parse(eco, v):
    if not isinstance(v, str) or len(v) > 64 or eco not in PARSERS:
        return None
    return PARSERS[eco](v)


def is_version(eco, v):
    return parse(eco, v) is not None


def _cmp(a, b):
    return (a > b) - (a < b)


def _wren_cmp(a, b):
    c = _cmp(a[0], b[0])
    if c:
        return c
    pa, pb = a[1], b[1]
    if pa is None or pb is None:
        return 0 if pa is pb else (1 if pa is None else -1)
    for x, y in zip(pa, pb):
        if x[0] != y[0]:
            return 1 if x[0] == 1 else -1
        c = _cmp(x[1], y[1])
        if c:
            return c
    return _cmp(len(pa), len(pb))


def _crane_char(c):
    if c == "~":
        return -1
    if c.isalpha():
        return 1 + ord(c)
    if c == ".":
        return 1000
    if c == "+":
        return 1001
    raise ValueError(c)


def _crane_part_cmp(a, b):
    i = j = 0
    while i < len(a) or j < len(b):
        # non-digit run
        ra = ""
        while i < len(a) and not a[i].isdigit():
            ra += a[i]
            i += 1
        rb = ""
        while j < len(b) and not b[j].isdigit():
            rb += b[j]
            j += 1
        for k in range(max(len(ra), len(rb))):
            ca = _crane_char(ra[k]) if k < len(ra) else 0
            cb = _crane_char(rb[k]) if k < len(rb) else 0
            if ca != cb:
                return _cmp(ca, cb)
        da = ""
        while i < len(a) and a[i].isdigit():
            da += a[i]
            i += 1
        db = ""
        while j < len(b) and b[j].isdigit():
            db += b[j]
            j += 1
        c = _cmp(int(da or 0), int(db or 0))
        if c:
            return c
    return 0


def _crane_cmp(a, b):
    c = _cmp(a[0], b[0])
    if c:
        return c
    return _crane_part_cmp(a[1], b[1]) or _crane_part_cmp(a[2], b[2])


@functools.lru_cache(maxsize=1 << 20)
def vcmp(eco, a, b):
    pa, pb = parse(eco, a), parse(eco, b)
    assert pa is not None and pb is not None, (eco, a, b)
    if eco == "wren":
        return _wren_cmp(pa, pb)
    if eco == "crane":
        return _crane_cmp(pa, pb)
    return _cmp(pa, pb)


def vkey(eco):
    return functools.cmp_to_key(lambda a, b: vcmp(eco, a, b))


def in_range(eco, v, r):
    lo, hi = r.get("introduced"), r.get("fixed")
    return (lo is None or vcmp(eco, v, lo) >= 0) and (hi is None or vcmp(eco, v, hi) < 0)


def in_any(eco, v, ranges):
    return any(in_range(eco, v, r) for r in ranges)


def fix_by(opened_day, severity):
    if severity >= 90:
        return opened_day + 7
    if severity >= 70:
        return opened_day + 30
    if severity >= 40:
        return opened_day + 90
    return opened_day + 180


class Model2:
    def __init__(self, reset_body):
        self.teams = {t["team_id"]: t["token"] for t in reset_body["teams"]}
        self.deps = {}
        for d in reset_body["deployments"]:
            self.deps[d["deployment_id"]] = {
                "deployment_id": d["deployment_id"], "team_id": d["team_id"],
                "criticality": d["criticality"], "windows": list(d["windows"]),
                "packages": {}, "last_scan_day": None}
        self.day = 0
        self.releases = {}   # (eco, pkg) -> [text as released]
        self.yanked = set()  # (eco, pkg, released text)
        self.advisories = {}
        self.exposures = {}  # (dep, adv) -> record
        self.plans = {}
        self.freezes = []    # (dep, from, until)

    # ---- helpers
    def released_as(self, eco, pkg, v):
        """The released text that is the same version as v, or None."""
        for r in self.releases.get((eco, pkg), ()):
            if vcmp(eco, r, v) == 0:
                return r
        return None

    def advance(self, day):
        self.day = max(self.day, day)

    # ---- operations (input assumed valid; return error code or None)
    def release(self, eco, pkg, v, day):
        if self.released_as(eco, pkg, v) is not None:
            return "already_released"
        self.releases.setdefault((eco, pkg), []).append(v)
        self.advance(day)

    def yank(self, eco, pkg, v, day):
        r = self.released_as(eco, pkg, v)
        if r is None:
            return "unknown_release"
        if (eco, pkg, r) in self.yanked:
            return "already_yanked"
        self.yanked.add((eco, pkg, r))
        self.advance(day)

    def publish(self, aid, eco, pkg, ranges, sev, lik, day):
        if aid in self.advisories:
            return "already_exists"
        self.advisories[aid] = {"advisory_id": aid, "ecosystem": eco, "package": pkg,
                                "ranges": [{"introduced": r.get("introduced"), "fixed": r.get("fixed")} for r in ranges],
                                "severity": sev, "likelihood": lik, "published_day": day, "exploited_day": None}
        self.advance(day)
        for dep in self.deps:
            self._refresh(dep, aid, day)

    def exploit(self, aid, day):
        a = self.advisories[aid]
        if a["exploited_day"] is not None:
            return "already_exploited"
        a["exploited_day"] = day
        self.advance(day)

    def scan(self, dep, packages, day):
        """packages: list of {ecosystem?, package, version}."""
        for p in packages:
            if self.released_as(p.get("ecosystem", "plain"), p["package"], p["version"]) is None:
                return "unknown_release"
        self.deps[dep]["packages"] = {(p.get("ecosystem", "plain"), p["package"]): p["version"] for p in packages}
        self.deps[dep]["last_scan_day"] = day
        self.advance(day)
        for aid in self.advisories:
            self._refresh(dep, aid, day)

    def change(self, dep, day, criticality=None, windows=None):
        if criticality is not None:
            self.deps[dep]["criticality"] = criticality
        if windows is not None:
            self.deps[dep]["windows"] = list(windows)
        self.advance(day)

    def freeze(self, dep, frm, until, day):
        self.freezes.append((dep, frm, until))
        self.advance(day)

    def _refresh(self, dep, aid, day):
        a = self.advisories[aid]
        key = (a["ecosystem"], a["package"])
        v = self.deps[dep]["packages"].get(key)
        holds = v is not None and in_any(a["ecosystem"], v, a["ranges"])
        k = (dep, aid)
        if holds and k not in self.exposures:
            self.exposures[k] = {"deployment_id": dep, "advisory_id": aid, "ecosystem": a["ecosystem"],
                                 "package": a["package"], "version": v, "opened_day": day,
                                 "fix_by": fix_by(day, a["severity"])}
        elif holds:
            self.exposures[k]["version"] = v
        elif k in self.exposures:
            del self.exposures[k]

    # ---- reads
    def deployment_view(self, dep):
        d = self.deps[dep]
        return {"deployment_id": dep, "team_id": d["team_id"], "criticality": d["criticality"],
                "windows": list(d["windows"]),
                "packages": [{"ecosystem": e, "package": p, "version": d["packages"][(e, p)]}
                             for e, p in sorted(d["packages"])],
                "last_scan_day": d["last_scan_day"]}

    def release_view(self, eco, pkg, v, day):
        return {"release": {"ecosystem": eco, "package": pkg, "version": v, "day": day}}

    def advisory_view(self, aid):
        return dict(self.advisories[aid])

    def exposure_view(self, k):
        e = dict(self.exposures[k])
        e["exploited"] = self.advisories[k[1]]["exploited_day"] is not None
        e["overdue"] = self.day > e["fix_by"]
        return e

    def exposure_list(self, team=None, dep_id=None, eco=None):
        out = []
        for k in sorted(self.exposures):
            e = self.exposures[k]
            if dep_id is not None and k[0] != dep_id:
                continue
            if team is not None and self.deps[k[0]]["team_id"] != team:
                continue
            if eco is not None and e["ecosystem"] != eco:
                continue
            out.append(self.exposure_view(k))
        return out

    def weight(self, k, d):
        e = self.exposures[k]
        a = self.advisories[k[1]]
        w = self.deps[k[0]]["criticality"] * a["severity"]
        if a["exploited_day"] is not None and a["exploited_day"] <= d:
            w *= 10
        if d > e["fix_by"]:
            w *= 5
        return w

    def risk(self, d=None):
        d = self.day if d is None else d
        return sum(self.weight(k, d) for k in self.exposures)

    def summary(self):
        ex = [self.exposure_view(k) for k in self.exposures]
        return {"day": self.day, "open_exposures": len(ex), "overdue": sum(e["overdue"] for e in ex),
                "exploited_open": sum(e["exploited"] for e in ex), "risk": self.risk()}

    # ---- plans
    def frozen(self, dep, day):
        return any(f[0] == dep and f[1] <= day <= f[2] for f in self.freezes)

    def eligible(self, dep, day):
        return day % 7 in self.deps[dep]["windows"] and not self.frozen(dep, day)

    def candidates(self, eco, pkg, run):
        """Released, not yanked versions newer than run, oldest first, as released."""
        vs = [r for r in self.releases.get((eco, pkg), ())
              if (eco, pkg, r) not in self.yanked and vcmp(eco, r, run) > 0]
        return sorted(vs, key=vkey(eco))

    @staticmethod
    def slot_key(u, eco_cmp_canon):
        if u["ecosystem"] == "plain":
            return ("plain", u["deployment_id"], u["package"])
        return (u["ecosystem"], u["package"], eco_cmp_canon(u))

    def _canon(self, u):
        """Canonical text for the same-version group of an upgrade (its released text)."""
        r = self.released_as(u["ecosystem"], u["package"], u["version"])
        return r if r is not None else u["version"]

    def slots_used(self, upgrades):
        return len({self.slot_key(u, self._canon) for u in upgrades})

    def check_plan(self, day, slots, upgrades):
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
        if used < slots:
            for (dep, aid), e in sorted(self.exposures.items()):
                eco, pkg = e["ecosystem"], e["package"]
                if (dep, eco, pkg) in seen or not self.eligible(dep, day):
                    continue
                a = self.advisories[aid]
                run = self.deps[dep]["packages"][(eco, pkg)]
                cl = [v for v in self.candidates(eco, pkg, run) if not in_any(eco, v, a["ranges"])]
                if cl:
                    errs.append(f"rule 4: {used} < {slots} slots but {dep} {eco} {pkg} -> {cl[0]} would close {aid}")
                    break
        return errs

    def starting_policy(self, day, slots):
        """S2 'A starting policy' (S2 + §14)."""
        memo = {}
        orig = self.candidates

        def cached(eco, pkg, run):
            k = (eco, pkg, run)
            if k not in memo:
                memo[k] = orig(eco, pkg, run)
            return memo[k]
        self.candidates = cached
        try:
            return self._starting_policy(day, slots)
        finally:
            del self.candidates

    def _starting_policy(self, day, slots):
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
        ups, keys, seen = [], set(), set()
        for _, dep, aid in cands:
            e = self.exposures[(dep, aid)]
            a = self.advisories[aid]
            eco, pkg = e["ecosystem"], e["package"]
            if (dep, eco, pkg) in seen:
                continue
            run = self.deps[dep]["packages"][(eco, pkg)]
            for v in self.candidates(eco, pkg, run):
                if in_any(eco, v, a["ranges"]):
                    continue
                u = {"deployment_id": dep, "ecosystem": eco, "package": pkg, "version": v}
                k = self.slot_key(u, self._canon)
                if k in keys or len(keys) < slots:
                    keys.add(k)
                    seen.add((dep, eco, pkg))
                    ups.append(u)
                    break
        return ups

    def apply_upgrades(self, upgrades, day):
        by = {}
        for u in upgrades:
            by.setdefault(u["deployment_id"], {})[(u["ecosystem"], u["package"])] = u["version"]
        scans = {}
        for dep, ch in sorted(by.items()):
            pk = dict(self.deps[dep]["packages"])
            pk.update(ch)
            lst = [{"ecosystem": e, "package": p, "version": pk[(e, p)]} for e, p in sorted(pk)]
            self.scan(dep, lst, day)
            scans[dep] = lst
        return scans
