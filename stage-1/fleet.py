import os
from collections import defaultdict
from bisect import bisect_left, bisect_right

from validation import require, version


def affected(v, advisory):
    return any((not r["introduced"] or version(r["introduced"]) <= v)
               and (not r["fixed"] or v < version(r["fixed"]))
               for r in advisory["ranges"])


def deadline(day, severity):
    return day + (7 if severity >= 90 else 30 if severity >= 70
                  else 90 if severity >= 40 else 180)


def weight(a, due, day):
    return a["severity"] * (10 if a["exploited_day"] is not None else 1) * (
        5 if day > due else 1)


class Fleet:
    def __init__(self, reset=None):
        self.day = 0
        self.planned = set()
        self.versions = defaultdict(set)
        self.advisories = {}
        self.by_package = defaultdict(dict)
        self.open = defaultdict(dict)
        self.running = defaultdict(dict)
        self.deps = {}
        self.tokens = {}
        self.callers = {}
        self.used = set()
        self.replies = {}
        if reset:
            for role in ("ops", "feed", "scanner"):
                self.assign((role, None), reset[role + "_token"])
            for t in reset["teams"]:
                self.assign(("team", t["team_id"]), t["token"])
            for d in reset["deployments"]:
                self.deps[d["deployment_id"]] = dict(d, packages=[], last_scan_day=None)

    def assign(self, caller, token):
        require(token not in self.used, 409, "token_taken")
        self.used.add(token)
        self.callers.pop(self.tokens.get(caller), None)
        self.tokens[caller] = token
        self.callers[token] = caller

    def visible(self, dep, team):
        return dep in self.deps and (team is None or self.deps[dep]["team_id"] == team)

    def exposures(self, team, dep, after, limit):
        rows = []
        for d in sorted(self.deps):
            if (dep and d != dep) or not self.visible(d, team) or d < after[0]:
                continue
            ids = sorted(self.open[d])
            start = bisect_right(ids, after[1]) if d == after[0] else 0
            for aid in ids[start:]:
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                a = self.advisories[aid]
                p = a["package"]
                opened, due = self.open[d][aid]
                rows.append(dict(deployment_id=d, advisory_id=aid, package=p,
                                 version=self.running[d][p], opened_day=opened, fix_by=due,
                                 exploited=a["exploited_day"] is not None, overdue=self.day > due))
        return dict(exposures=rows, has_more=False)

    def summary(self):
        total = overdue = exploited = risk = 0
        for d, rows in self.open.items():
            criticality = self.deps[d]["criticality"]
            total += len(rows)
            for aid, (_, due) in rows.items():
                a = self.advisories[aid]
                overdue += self.day > due
                exploited += a["exploited_day"] is not None
                risk += criticality * weight(a, due, self.day)
        return dict(day=self.day, open_exposures=total, overdue=overdue,
                    exploited_open=exploited, risk=risk)

    def reconcile(self, d, aid, day):
        a = self.advisories[aid]
        v = self.running[d].get(a["package"])
        if v and affected(version(v), a):
            self.open[d].setdefault(aid, (day, deadline(day, a["severity"])))
        else:
            self.open[d].pop(aid, None)

    def mutate(self, op, ident, b, restoring=False):
        day = b["day"]
        require(day >= self.day, 409, "stale_time")
        if op == "tokens":
            caller = (b.get("role", "team"), b.get("team_id"))
            require(caller in self.tokens, 404, "not_found")
            self.assign(caller, b["token"])
            answer = 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        elif op == "releases":
            versions = self.versions[b["package"]]
            require(b["version"] not in versions, 409, "already_released")
            versions.add(b["version"])
            answer = 201, {"release": b}
        elif op == "advisories":
            aid = b["advisory_id"]
            require(aid not in self.advisories, 409, "already_exists")
            a = dict(b, published_day=day, exploited_day=None)
            del a["day"]
            self.advisories[aid] = self.by_package[b["package"]][aid] = a
            for d in self.deps:
                self.reconcile(d, aid, day)
            answer = 201, {"advisory": a}
        elif op == "exploited":
            a = self.advisories[ident]
            require(a["exploited_day"] is None, 409, "already_exploited")
            a["exploited_day"] = day
            answer = 200, {"advisory": a}
        elif op in ("scans", "changes"):
            d = self.deps[ident]
            if op == "changes":
                d.update({k: v for k, v in b.items() if k != "day"})
            else:
                new = {i["package"]: i["version"] for i in b["packages"]}
                require(all(v in self.versions.get(p, ()) for p, v in new.items()),
                        409, "unknown_release")
                old = self.running[ident]
                self.running[ident] = new
                for p in old.keys() | new.keys():
                    if old.get(p) != new.get(p):
                        for aid in self.by_package[p]:
                            self.reconcile(ident, aid, day)
                d.update(packages=sorted(b["packages"], key=lambda i: i["package"]),
                         last_scan_day=day)
            answer = 200, {"deployment": d}
        else:
            require(day not in self.planned, 409, "already_planned")
            upgrades = [] if restoring else self.plan(day, b["slots"])
            self.planned.add(day)
            answer = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = day
        return answer

    def starting_policy(self, day, slots):
        # Section 14. Only the highest-ranked closer per deployment/package
        # can ever be selected, so discard the rest before sorting.
        best = {}
        targets = {}
        for d, dep in self.deps.items():
            if day % 7 not in dep["windows"]:
                continue
            for aid, (_, due) in self.open[d].items():
                a = self.advisories[aid]
                p = a["package"]
                current = self.running[d][p]
                if (aid, current) not in targets:
                    targets[aid, current] = min(
                        (v for v in self.versions[p] if version(v) > version(current)
                         and not affected(version(v), a)), key=version, default=None)
                target = targets[aid, current]
                if target:
                    row = (-dep["criticality"] * weight(a, due, day), d, aid, p, target)
                    best[d, p] = min(best.get((d, p), row), row)
        return [dict(deployment_id=d, package=p, version=v)
                for _, d, _, p, v in sorted(best.values())[:slots]]

    def choices(self, package):
        # A bit per advisory. Union its intervals before recording where
        # each bit turns on or off, even if the intervals overlap.
        releases = sorted(self.versions[package], key=version)
        versions = list(map(version, releases))
        changes = [0] * (len(versions) + 1)
        ids = list(self.by_package[package])
        for i, aid in enumerate(ids):
            intervals = []
            for r in self.advisories[aid]["ranges"]:
                lo = bisect_left(versions, version(r["introduced"])) if r["introduced"] else 0
                hi = bisect_left(versions, version(r["fixed"])) if r["fixed"] else len(versions)
                intervals.append((lo, hi))
            end = 0
            for lo, hi in sorted(intervals):
                lo = max(lo, end)
                if lo < hi:
                    changes[lo] ^= 1 << i
                    changes[hi] ^= 1 << i
                    end = hi
        mask = 0
        masks, latest = {}, {}
        for v, delta in zip(releases, changes):
            mask ^= delta
            masks[v] = mask
            latest[mask] = v
        # A clean newest release maximizes gain and wins every tie.
        if releases and masks[releases[-1]] == 0:
            latest = {0: releases[-1]}
        return ids, masks, latest

    def plan(self, day, slots):
        if os.getenv("POLICY") == "baseline":
            return self.starting_policy(day, slots)
        if not slots:
            return []
        choices = {}
        scores = {}
        candidates = []
        for d, dep in self.deps.items():
            windows = dep["windows"]
            if day % 7 not in windows:
                continue
            gap = next(n for n in range(1, 8) if (day+n) % 7 in windows)
            packages = {self.advisories[aid]["package"] for aid in self.open[d]}
            for p in packages:
                if p not in choices:
                    choices[p] = self.choices(p)
                ids, masks, latest = choices[p]
                current = self.running[d][p]
                before = masks[current]
                # Equal exposure deadlines and windows imply equal costs,
                # independent of deployment criticality (applied below).
                key = (p, current, gap, tuple(self.open[d][aid][1] for aid in ids
                                               if aid in self.open[d]))
                if key in scores:
                    gain, target = scores[key]
                    candidates.append((-gain * dep["criticality"], d, p, target))
                    continue
                values = {}

                def cost(mask):
                    # Approximate additional risk before the next opportunity,
                    # with a three-day allowance for competition for slots.
                    total = 0
                    while mask:
                        bit = mask & -mask
                        mask ^= bit
                        if bit not in values:
                            aid = ids[bit.bit_length()-1]
                            a = self.advisories[aid]
                            due = (self.open[d][aid][1] if aid in self.open[d]
                                   else deadline(day, a["severity"]))
                            days = gap + 3
                            late = min(days, max(0, day + days - 1 - due))
                            impact = (10000 if a["exploited_day"] is not None
                                      else 1000 + 2 * a["likelihood"])
                            values[bit] = impact * a["severity"] * (days + 4 * late)
                        total += values[bit]
                    return total

                # A newer target with identical coverage dominates an older one.
                # Even a net-negative choice may be required by rule 4.
                best = None
                for after, target in latest.items():
                    if version(target) <= version(current) or not before & ~after:
                        continue
                    gain = cost(before & ~after) - cost(after & ~before)
                    row = gain, version(target), target
                    if best is None or row > best:
                        best = row
                if best:
                    scores[key] = best[0], best[2]
                    candidates.append((-best[0] * dep["criticality"], d, p, best[2]))
        return [dict(deployment_id=d, package=p, version=v)
                for _, d, p, v in sorted(candidates)[:slots]]
