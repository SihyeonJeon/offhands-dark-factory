import os
from history import History
from planning import Plan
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

    def exposures(self, team, dep, after, limit, ecosystem, day, known):
        rows = []
        for d in sorted(self.deps):
            if (dep and d != dep) or not self.visible(d, team) or d < after[0]:
                continue
            _, running, via, opened_rows = self.at(d, day, known)
            ids = sorted(opened_rows if not ecosystem else
                         opened_rows.keys() & self.by_ecosystem[ecosystem])
            start = bisect_right(ids, after[1]) if d == after[0] else 0
            for aid in ids[start:]:
                a = self.advisories[aid]
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                p = package(a)
                opened, due, _ = opened_rows[aid]
                until = self.until(d, aid, day)
                rows.append(dict(deployment_id=d, advisory_id=aid, ecosystem=p[0], package=p[1],
                                 version=running[p], via=via[p], opened_day=opened, fix_by=due,
                                 exploited=self.flagged(aid, day, known), accepted_until=until,
                                 overdue=until is None and day > due))
        return dict(exposures=rows, has_more=False)

    def reconcile(self, d, aid, day, a):
        v = self.running[d].get(package(a))
        active = v and a["withdrawn_day"] is None and affected(version(a["ecosystem"], v), a)
        previous = self.open[d].get(aid)
        if active:
            opened = previous[0] if previous else day
            row = opened, deadline(opened, a["severity"]), a["severity"]
            if previous != row:
                self.writable(d, day)
                self.open[d][aid] = row
        elif previous:
            self.writable(d, day)
            del self.open[d][aid]

    def revise(self, aid, day, a):
        self.advisories[aid] = self.by_package[package(a)][aid] = a
        self.revisions[aid].append((day, self.sequence, a))
        self.feed.append((day, self.sequence, "feed", (aid, a)))
        for d in self.deps:
            self.reconcile(d, aid, day, a)

    def mutate(self, op, ident, b, restoring=False, team=None):
        day = b["day"]
        minimum = max(self.known_floor, self.day-14) if op == "scans" else self.day
        require(day >= minimum, 409, "stale_time")
        self.sequence += 1
        if op in ("advisories", "amendments", "withdrawal", "scans", "acceptances"):
            self.cache.clear()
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
            a = dict(b, ecosystem=package(b)[0], published_day=day, exploited_day=None,
                     amended_day=None, withdrawn_day=None)
            del a["day"]
            self.by_ecosystem[a["ecosystem"]].add(aid)
            self.revise(aid, day, a)
            answer = 201, {"advisory": a}
        elif op in ("amendments", "withdrawal", "exploited"):
            a = self.advisories[ident].copy()
            require(a["withdrawn_day"] is None, 409, "withdrawn")
            if op == "exploited":
                require(a["exploited_day"] is None, 409, "already_exploited")
                since = b.get("since", day)
                require(since >= a["published_day"], 409, "before_publication")
                a["exploited_day"] = since
                self.discovered[ident] = day
                self.flag_days.append(day)
                self.advisories[ident] = self.by_package[package(a)][ident] = a
            else:
                if op == "amendments":
                    a.update({k: v for k, v in b.items() if k != "day"}, amended_day=day)
                else:
                    a["withdrawn_day"] = day
                self.revise(ident, day, a)
            answer = 200, {"advisory": a}
        elif op == "acceptances":
            d, aid = b["deployment_id"], b["advisory_id"]
            require(self.visible(d, team), 404, "not_found")
            require(aid in self.open[d], 409, "not_exposed")
            spans = self.accepted[d].setdefault(aid, [])
            spans.append((day, max(b["until"], spans[-1][1] if spans else day)))
            answer = 201, {"acceptance": {"deployment_id": d, "advisory_id": aid,
                                          "from": day, "until": b["until"]}}
        elif op in ("scans", "changes"):
            if op == "changes":
                data = {k: v for k, v in b.items() if k != "day"}
            else:
                new = {package(i): i["version"] for i in b["packages"]}
                require(all(version(p[0], v) in self.versions.get(p, ()) for p, v in new.items()),
                        409, "unknown_release")
                data = new, self.roots(new), [dict(ecosystem=e, package=p, version=new[e,p])
                                               for e, p in sorted(new)]
            self.update_local(ident, day, op, data)
            answer = 200, {"deployment": self.deps[ident]}
        else:
            require(day not in self.planned, 409, "already_planned")
            upgrades = [] if restoring else self.plan(day, b["slots"])
            self.planned.add(day)
            answer = 201, {"plan": dict(b, upgrades=upgrades)}
        self.day = max(self.day, day)
        return answer

    def eligible(self, d, day):
        return (day % 7 in self.deps[d]["windows"] and
                not any(lo <= day <= hi for lo, hi in self.freezes.get(d, ())))

    def upgrade(self, d, p, order):
        return dict(deployment_id=d, ecosystem=p[0], package=p[1],
                    version=self.versions[p][order])

    def choices(self, package):
        # A bit per advisory. Union its intervals before recording where
        # each bit turns on or off, even if the intervals overlap.
        versions = sorted(self.versions[package])
        changes = [0] * (len(versions) + 1)
        ids = [aid for aid, a in self.by_package[package].items() if a["withdrawn_day"] is None]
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
        if not slots:
            return []
        planner = Plan(self, day, slots)
        if os.getenv("POLICY") == "baseline":
            return planner.baseline()
        choices = {}
        scores = {}
        candidates = []
        for d, dep in self.deps.items():
            windows = dep["windows"]
            if not self.eligible(d, day):
                continue
            gap = next(n for n in range(1, 8) if (day+n) % 7 in windows)
            if not self.open[d]:
                continue
            for p, current in planner.current[d].items():
                if not self.by_package.get(p):
                    continue
                if p not in choices:
                    choices[p] = self.choices(p)
                ids, masks, latest = choices[p]
                before = masks[current]
                if not before:
                    continue
                # An acceptance belongs to the pair even if this move
                # would reopen it. Exclude both saved and newly incurred
                # accepted risk when valuing the target.
                accepted = 0
                if self.accepted[d]:
                    for index, aid in enumerate(ids):
                        if self.until(d, aid, day) is not None:
                            accepted |= 1 << index
                    before &= ~accepted
                    if not before:
                        continue
                # Equal exposure deadlines and windows imply equal costs,
                # independent of deployment criticality (applied below).
                key = (p, current, gap, accepted, tuple(self.open[d][aid][1] for aid in ids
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
                    after &= ~accepted
                    if target <= current or not before & ~after:
                        continue
                    gain = cost(before & ~after) - cost(after & ~before)
                    row = gain, target
                    if best is None or row > best:
                        best = row
                if best:
                    scores[key] = best[0], best[1]
                    candidates.append((-best[0] * dep["criticality"], d, p, best[1]))

        return planner.optimize(candidates, choices)
