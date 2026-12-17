"""Plan construction. All internal versions are ecosystem order keys."""
from collections import defaultdict
from bisect import bisect_right
from validation import version, package


def holds(eco, value, bounds):
    return (value is not None
            and (not bounds["introduced"] or value >= version(eco, bounds["introduced"]))
            and (not bounds["fixed"] or value < version(eco, bounds["fixed"])))


class Plan:
    def __init__(self, fleet, day, slots):
        self.f = fleet
        self.day = day
        self.slots = slots
        self.used = set()
        self.selected = defaultdict(dict)
        self.available = {p: sorted(versions.keys() - fleet.yanked[p])
                          for p, versions in fleet.versions.items()}
        self.current = {}
        self.parents = {}
        self.options = {}
        for d in fleet.deps:
            if not fleet.eligible(d, day):
                continue
            here = {p: version(p[0], v) for p, v in fleet.running[d].items()}
            self.current[d] = here
            parents = self.parents[d] = defaultdict(dict)
            for p, v in here.items():
                for dep, bounds in fleet.needs[p, v].items():
                    parents[dep][p] = bounds
                if (p, v) not in self.options:
                    versions = self.available[p]
                    self.options[p, v] = versions[bisect_right(versions, v):]

    def cost(self, p, v):
        return int(p[0] == "plain" or (p, v) not in self.used)

    def add(self, d, moves):
        for p, v in moves.items():
            if p[0] != "plain":
                self.used.add((p, v))
            else:
                self.used.add((p, v, d))
            self.selected[d][p] = v

    def result(self):
        return [self.f.upgrade(d, p, v) for d, moves in self.selected.items()
                for p, v in moves.items()]

    def conflict(self, d, changed):
        # An edge not touching a changed endpoint is irrelevant. A broken
        # edge with one pinned endpoint forces the other endpoint to move.
        current = self.current[d]
        forced = None
        for p, v in changed.items():
            for dep, bounds in self.f.needs[p, v].items():
                value = changed.get(dep, current.get(dep))
                if not holds(p[0], value, bounds):
                    if dep in changed or value is None:
                        return False
                    forced = dep
            for parent, bounds in self.parents[d].get(p, {}).items():
                if parent not in changed and not holds(p[0], v, bounds):
                    forced = parent
        return forced

    def bundle(self, d, p, targets, *, single=False, minimum=False, newest=False):
        current = self.current[d]
        pinned = self.selected[d]
        if p in pinned:
            return None
        best = None
        limit = 1 if single else len(current) - len(pinned)

        def extend(extra, remaining):
            nonlocal best, limit
            problem = self.conflict(d, pinned | extra)
            if problem is None:
                best = extra
                limit = len(extra) - 1
                return
            if problem is False or len(extra) >= limit:
                return
            options = self.options[problem, current[problem]]
            for value in reversed(options) if newest else options:
                cost = self.cost(problem, value)
                if cost <= remaining:
                    extend(extra | {problem: value}, remaining - cost)
                    if (best and not minimum) or len(extra) >= limit:
                        break

        room = self.slots - len(self.used)
        for target in targets:
            cost = self.cost(p, target)
            if cost <= room:
                extend({p: target}, room-cost)
                if best and (not minimum or not limit):
                    break
        return best

    def baseline(self):
        ranked = []
        closers = {}
        for d, current in self.current.items():
            for aid, (_, due) in self.f.open[d].items():
                a = self.f.advisories[aid]
                p = package(a)
                v = current[p]
                if (aid, v) not in closers:
                    closers[aid, v] = [t for t in self.options[p, v] if not any(
                        holds(p[0], t, r) for r in a["ranges"])]
                targets = closers[aid, v]
                if targets:
                    risk = self.f.deps[d]["criticality"] * a["severity"]
                    risk *= 10 if a["exploited_day"] is not None else 1
                    risk *= 5 if self.day > due else 1
                    ranked.append((-risk, d, aid, p, targets))
        ranked.sort()
        while True:
            progress = False
            for _, d, _, p, targets in ranked:
                if p not in self.selected[d]:
                    extra = self.bundle(d, p, targets, single=True)
                    if extra:
                        self.add(d, extra)
                        progress = True
            if progress:
                continue
            for _, d, _, p, targets in ranked:
                if p not in self.selected[d]:
                    extra = self.bundle(d, p, targets, minimum=True)
                    if extra:
                        self.add(d, extra)
                        break
            else:
                return self.result()
