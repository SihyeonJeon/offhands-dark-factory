import os
from history import History
from collections import defaultdict
from bisect import bisect_left, bisect_right

from validation import require, version, package


def affected(v, advisory):
    return any((not r["introduced"] or version(advisory["ecosystem"], r["introduced"]) <= v)
               and (not r["fixed"] or v < version(advisory["ecosystem"], r["fixed"]))
               for r in advisory["ranges"])


def deadline(day, severity):
    return day + (7 if severity >= 90 else 30 if severity >= 70
                  else 90 if severity >= 40 else 180)


def weight(a, due, day):
    return a["severity"] * (10 if a["exploited_day"] is not None else 1) * (
        5 if day > due else 1)


class Fleet(History):
    def __init__(self, reset=None):
        super().__init__()
        self.day = 0
        self.planned = set()
        self.versions = defaultdict(dict)
        self.yanked = defaultdict(set)
        self.freezes = defaultdict(list)
        self.advisories = {}
        self.by_ecosystem = defaultdict(set)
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
                self.record(d["deployment_id"], 0)

    def assign(self, caller, token):
        require(token not in self.used, 409, "token_taken")
        self.used.add(token)
        self.callers.pop(self.tokens.get(caller), None)
        self.tokens[caller] = token
        self.callers[token] = caller

    def visible(self, dep, team):
        return dep in self.deps and (team is None or self.deps[dep]["team_id"] == team)

    def exposures(self, team, dep, after, limit, ecosystem, day):
        rows = []
        for d in sorted(self.deps):
            if (dep and d != dep) or not self.visible(d, team) or d < after[0]:
                continue
            _, running, via, opened_rows = self.at(d, day)
            ids = sorted(opened_rows if not ecosystem else
                         opened_rows.keys() & self.by_ecosystem[ecosystem])
            start = bisect_right(ids, after[1]) if d == after[0] else 0
            for aid in ids[start:]:
                a = self.advisories[aid]
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                p = package(a)
                opened, due = opened_rows[aid]
                flag = a["exploited_day"]
                rows.append(dict(deployment_id=d, advisory_id=aid, ecosystem=p[0], package=p[1],
                                 version=running[p], via=via[p], opened_day=opened, fix_by=due,
                                 exploited=flag is not None and flag <= day, overdue=day > due))
        return dict(exposures=rows, has_more=False)

    def reconcile(self, d, aid, day):
        a = self.advisories[aid]
        v = self.running[d].get(package(a))
        active = bool(v and affected(version(a["ecosystem"], v), a))
        if active == (aid in self.open[d]):
            return
        self.writable(d, day)
        if active:
            due = deadline(day, a["severity"])
            self.open[d][aid] = day, due
        else:
            _, due = self.open[d].pop(aid)
        sign = 1 if active else -1
        flagged = a["exploited_day"] is not None
        risk = self.deps[d]["criticality"] * a["severity"] * (10 if flagged else 1)
        self.account(day, due, sign, sign * flagged, sign * risk)

    def mutate(self, op, ident, b, restoring=False, team=None):
        day = b["day"]
        require(day >= self.day, 409, "stale_time")
        if op == "tokens":
            caller = (b.get("role", "team"), b.get("team_id"))
            require(caller in self.tokens, 404, "not_found")
            self.assign(caller, b["token"])
            answer = 200, {"token": {k: v for k, v in b.items() if k != "token"}}
        elif op in ("releases", "yanks"):
            p = package(b)
            order = version(p[0], b["version"])
            versions = self.versions[p]
            if op == "releases":
                require(order not in versions, 409, "already_released")
                versions[order] = b["version"]
                deps = b.get("requires", [])
                self.needs[p, order] = {(p[0], x["package"]): x["range"] for x in deps}
                answer = 201, {"release": dict(b, ecosystem=p[0], requires=deps)}
            else:
                require(order in versions, 409, "unknown_release")
                require(order not in self.yanked[p], 409, "already_yanked")
                self.yanked[p].add(order)
                answer = 200, {"yank": dict(b, ecosystem=p[0], version=versions[order])}
        elif op == "freezes":
            dep = b["deployment_id"]
            require(self.visible(dep, team), 404, "not_found")
            self.freezes[dep].append((b["from"], b["until"]))
            answer = 201, {"freeze": b}
        elif op == "advisories":
            aid = b["advisory_id"]
            require(aid not in self.advisories, 409, "already_exists")
            a = dict(b, ecosystem=package(b)[0], published_day=day, exploited_day=None)
            del a["day"]
            self.by_ecosystem[a["ecosystem"]].add(aid)
            self.advisories[aid] = self.by_package[package(b)][aid] = a
            for d in self.deps:
                self.reconcile(d, aid, day)
            answer = 201, {"advisory": a}
        elif op == "exploited":
            a = self.advisories[ident]
            require(a["exploited_day"] is None, 409, "already_exploited")
            for d, rows in self.open.items():
                if ident in rows:
                    self.account(day, rows[ident][1], 0, 1,
                                 9 * a["severity"] * self.deps[d]["criticality"])
            a["exploited_day"] = day
            answer = 200, {"advisory": a}
        elif op in ("scans", "changes"):
            d = self.deps[ident]
            if op == "changes":
                delta = b.get("criticality", d["criticality"]) - d["criticality"]
                if delta:
                    for aid, (_, due) in self.open[ident].items():
                        a = self.advisories[aid]
                        self.account(day, due, 0, 0, delta * weight(a, due, 0))
                d.update({k: v for k, v in b.items() if k != "day"})
            else:
                new = {package(i): i["version"] for i in b["packages"]}
                require(all(version(p[0], v) in self.versions.get(p, ()) for p, v in new.items()),
                        409, "unknown_release")
                old = self.running[ident]
                self.running[ident] = new
                self.via[ident] = self.roots(new)
                for p in old.keys() | new.keys():
                    if old.get(p) != new.get(p):
                        for aid in self.by_package[p]:
                            self.reconcile(ident, aid, day)
                d.update(packages=[dict(ecosystem=e, package=p, version=new[e,p])
                                   for e, p in sorted(new)],
                         last_scan_day=day)
            self.record(ident, day)
            answer = 200, {"deployment": d}
        else:
            require(day not in self.planned, 409, "already_planned")
            upgrades = [] if restoring else self.plan(day, b["slots"])
            self.planned.add(day)
            answer = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = day
        return answer

    def eligible(self, d, day):
        return (day % 7 in self.deps[d]["windows"] and
                not any(lo <= day <= hi for lo, hi in self.freezes.get(d, ())))

    def upgrade(self, d, p, order):
        return dict(deployment_id=d, ecosystem=p[0], package=p[1],
                    version=self.versions[p][order])

    def starting_policy(self, day, slots):
        if not slots:
            return []
        ranked = []
        for d, dep in self.deps.items():
            if self.eligible(d, day):
                for aid, (_, due) in self.open[d].items():
                    risk = dep["criticality"] * weight(self.advisories[aid], due, day)
                    ranked.append((-risk, d, aid))
        available = {p: sorted(versions.keys() - self.yanked[p])
                     for p, versions in self.versions.items()}
        used = set()
        done = set()
        upgrades = []
        for _, d, aid in sorted(ranked):
            a = self.advisories[aid]
            p = package(a)
            if (d, p) in done:
                continue
            current = version(p[0], self.running[d][p])
            for target in available[p]:
                slot = (p, target, d if p[0] == "plain" else None)
                if len(used) == slots and slot not in used:
                    continue
                if target > current and not affected(target, a):
                    upgrades.append(self.upgrade(d, p, target))
                    done.add((d, p))
                    used.add(slot)
                    break
        return upgrades

    def choices(self, package):
        # A bit per advisory. Union its intervals before recording where
        # each bit turns on or off, even if the intervals overlap.
        versions = sorted(self.versions[package])
        changes = [0] * (len(versions) + 1)
        ids = list(self.by_package[package])
        for i, aid in enumerate(ids):
            intervals = []
            for r in self.advisories[aid]["ranges"]:
                lo = bisect_left(versions, version(package[0], r["introduced"])) if r["introduced"] else 0
                hi = bisect_left(versions, version(package[0], r["fixed"])) if r["fixed"] else len(versions)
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
        for v, delta in zip(versions, changes):
            mask ^= delta
            masks[v] = mask
            if v not in self.yanked[package]:
                latest[mask] = v
        # A clean newest release maximizes gain and wins every tie.
        if latest and latest.get(0) == max(latest.values()):
            latest = {0: latest[0]}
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
            if not self.eligible(d, day):
                continue
            gap = next(n for n in range(1, 8) if (day+n) % 7 in windows)
            packages = {package(self.advisories[aid]) for aid in self.open[d]}
            for p in packages:
                if p not in choices:
                    choices[p] = self.choices(p)
                ids, masks, latest = choices[p]
                current = version(p[0], self.running[d][p])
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
                    if target <= current or not before & ~after:
                        continue
                    gain = cost(before & ~after) - cost(after & ~before)
                    row = gain, target
                    if best is None or row > best:
                        best = row
                if best:
                    scores[key] = best[0], best[1]
                    candidates.append((-best[0] * dep["criticality"], d, p, best[1]))

        # Each pair nominated exactly one slot. Groups are disjoint, so
        # selecting the largest combined gains cannot double-book a pair.
        groups = defaultdict(list)
        for cost, d, p, target in candidates:
            groups[p, target, d if p[0] == "plain" else ""].append((cost, d))
        ranked = sorted((sum(c for c, _ in rows), slot) for slot, rows in groups.items())
        upgrades = []
        taken = set()
        for _, slot in ranked[:slots]:
            p, target, _ = slot
            for _, d in sorted(groups[slot]):
                upgrades.append(self.upgrade(d, p, target))
                taken.add((d, p))
        # A shared slot with a clean target can also help deployments
        # that have no currently fixable advisory, without extra time.
        for _, (p, target, owner) in ranked[:slots]:
            if owner or choices[p][1][target]:
                continue
            for d in sorted(self.deps):
                text = self.running[d].get(p)
                if (text and (d, p) not in taken and self.eligible(d, day)
                        and version(p[0], text) < target):
                    upgrades.append(self.upgrade(d, p, target))
                    taken.add((d, p))
        return upgrades
