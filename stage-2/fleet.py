import os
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


class Fleet:
    def __init__(self, reset=None):
        self.day = 0
        self.planned = set()
        self.versions = defaultdict(dict)
        self.yanked = defaultdict(set)
        self.freezes = defaultdict(list)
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

    def exposures(self, team, dep, after, limit, ecosystem):
        rows = []
        for d in sorted(self.deps):
            if (dep and d != dep) or not self.visible(d, team) or d < after[0]:
                continue
            ids = sorted(self.open[d])
            start = bisect_right(ids, after[1]) if d == after[0] else 0
            for aid in ids[start:]:
                a = self.advisories[aid]
                if ecosystem and ecosystem != a["ecosystem"]:
                    continue
                if len(rows) == limit:
                    return dict(exposures=rows, has_more=True)
                p = package(a)
                opened, due = self.open[d][aid]
                rows.append(dict(deployment_id=d, advisory_id=aid, ecosystem=p[0], package=p[1],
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
        v = self.running[d].get(package(a))
        if v and affected(version(a["ecosystem"], v), a):
            self.open[d].setdefault(aid, (day, deadline(day, a["severity"])))
        else:
            self.open[d].pop(aid, None)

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
                answer = 201, {"release": dict(b, ecosystem=p[0])}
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
            self.advisories[aid] = self.by_package[package(b)][aid] = a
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
                new = {package(i): i["version"] for i in b["packages"]}
                require(all(version(p[0], v) in self.versions.get(p, ()) for p, v in new.items()),
                        409, "unknown_release")
                old = self.running[ident]
                self.running[ident] = new
                for p in old.keys() | new.keys():
                    if old.get(p) != new.get(p):
                        for aid in self.by_package[p]:
                            self.reconcile(ident, aid, day)
                d.update(packages=[dict(ecosystem=e, package=p, version=new[e,p])
                                   for e, p in sorted(new)],
                         last_scan_day=day)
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

    plan = starting_policy
