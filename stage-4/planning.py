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
            # Keep the reverse index current so the next extension only
            # needs to validate edges incident to its additional moves.
            for dep in self.f.needs[p, self.current[d][p]]:
                del self.parents[d][dep][p]
            for dep, bounds in self.f.needs[p, v].items():
                self.parents[d][dep][p] = bounds
            self.selected[d][p] = v

    def result(self):
        return [self.f.upgrade(d, p, v) for d, moves in self.selected.items()
                for p, v in moves.items()]

    def conflict(self, d, changed):
        pinned = self.selected[d]
        # An edge not touching a changed endpoint is irrelevant. A broken
        # edge with one pinned endpoint forces the other endpoint to move.
        current = self.current[d]
        forced = None
        for p, v in changed.items():
            for dep, bounds in self.f.needs[p, v].items():
                value = changed.get(dep, pinned.get(dep, current.get(dep)))
                if not holds(p[0], value, bounds):
                    if dep in changed or dep in pinned or value is None:
                        return False
                    forced = dep
            for parent, bounds in self.parents[d].get(p, {}).items():
                if parent not in changed and not holds(p[0], v, bounds):
                    if parent in pinned:
                        return False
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
            problem = self.conflict(d, extra)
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
        # Release the recursive closure immediately, including this plan's indexes.
        del extend
        return best

    def baseline(self):
        ranked = []
        closers = {}
        for d, current in self.current.items():
            for aid, (_, due, _) in self.f.open[d].items():
                if self.f.until(d, aid, self.day) is not None:
                    continue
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
        full = False
        while True:
            # Once all slots are taken, only shared slots already purchased
            # can ever be used. Preserve the order of both walks and targets.
            if not full and len(self.used) == self.slots:
                full = True
                ranked = [(risk, d, aid, p, reusable)
                          for risk, d, aid, p, targets in ranked
                          if p not in self.selected[d] and p[0] != "plain"
                          and (reusable := [v for v in targets if (p, v) in self.used])]
            progress = False
            for _, d, _, p, targets in ranked:
                if p in self.selected[d]:
                    continue
                for target in targets:
                    if not full and len(self.used) == self.slots and self.cost(p, target):
                        continue
                    move = {p: target}
                    if self.conflict(d, move) is None:
                        self.add(d, move)
                        progress = True
                        break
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

    def optimize(self, candidates, choices):
        # Every closable deployment/package contributes a nomination,
        # even if the preferred target is not jointly installable.
        groups = defaultdict(list)
        alternatives = {}

        def targets(p, current, preferred):
            key = p, current, preferred
            if key not in alternatives:
                masks = choices[p][1]
                alternatives[key] = [preferred] + [
                    v for v in reversed(self.options[p, current])
                    if v != preferred and masks[current] & ~masks[v]]
            return alternatives[key]

        for cost, d, p, preferred in candidates:
            groups[p, preferred, d if p[0] == "plain" else ""].append((cost, d))
        ranked = sorted((sum(c for c, _ in rows), slot) for slot, rows in groups.items())
        for _, (p, preferred, owner) in ranked:
            if owner and len(self.used) == self.slots:
                continue
            for _, d in sorted(groups[p, preferred, owner]):
                if p in self.selected[d]:
                    continue
                current = self.current[d][p]
                options = targets(p, current, preferred)
                # Prefer an affordable standalone fix for non-shared slots.
                extra = None
                if owner:
                    extra = self.bundle(d, p, options, single=True)
                if not extra:
                    extra = self.bundle(d, p, options, newest=True)
                if extra:
                    self.add(d, extra)

        # A failed nomination cannot become feasible later: a later plan
        # plus a closing extension would also have been a valid extension
        # when that nomination was examined (same deployment, no more slots).
        # Add further safe single moves only on slots already purchased.
        for slot in sorted(self.used):
            if len(slot) != 2:
                continue
            p, target = slot
            if p not in choices:
                choices[p] = self.f.choices(p)
            if choices[p][1][target]:
                continue
            for d, current in self.current.items():
                if p in current and p not in self.selected[d] and current[p] < target:
                    if self.conflict(d, {p: target}) is None:
                        self.add(d, {p: target})
        return self.result()
