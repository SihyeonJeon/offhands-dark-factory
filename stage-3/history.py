"""Day-indexed views of accepted mutations. Rebuilt from the durable journal."""
from bisect import bisect_right
from collections import defaultdict
from validation import version


class History:
    def __init__(self):
        self.floor = 0
        self.needs = {}
        self.via = {}
        self.history = defaultdict(list)
        self.deltas = defaultdict(lambda: [0, 0, 0, 0])

    def roots(self, running):
        edges = {p: self.needs[p, version(p[0], text)].keys() & running.keys()
                 for p, text in running.items()}
        tops = set(running)
        for children in edges.values():
            tops.difference_update(children)
        paths = {p: [] for p in running}
        for top in sorted(tops):
            stack = [top]
            seen = set()
            while stack:
                node = stack.pop()
                if node not in seen:
                    seen.add(node)
                    paths[node].append(top[1])
                    stack.extend(edges[node])
        return paths

    def record(self, d, day):
        # A deployment has at most one end state per day. Scans replace
        # the package and root maps, so older records can share those.
        log = self.history[d]
        if log and log[-1][0] == day:
            log.pop()
        if log and self.open[d] is log[-1][4]:
            self.open[d] = self.open[d].copy()
        log.append((day, self.deps[d].copy(), self.running[d], self.via.get(d, {}), self.open[d]))

    def writable(self, d, day):
        if self.history[d][-1][0] < day:
            self.record(d, day)

    def at(self, d, day):
        log = self.history[d]
        pos = bisect_right(log, day, key=lambda row: row[0])
        return log[pos - 1][1:]

    def account(self, day, due, count, flagged, risk):
        # Add signed contributions. A closure cancels the scheduled
        # overdue increment if the exposure is still within its deadline.
        now = self.deltas[day]
        now[0] += count
        now[2] += flagged
        if day > due:
            now[1] += count
            now[3] += risk * 5
        else:
            now[3] += risk
            later = self.deltas[due + 1]
            later[1] += count
            later[3] += 4 * risk

    def summary(self, day=None):
        if day is None:
            day = self.day
        total = late = flagged = risk = 0
        for since, delta in self.deltas.items():
            if since <= day:
                total += delta[0]
                late += delta[1]
                flagged += delta[2]
                risk += delta[3]
        return dict(day=day, open_exposures=total, overdue=late,
                    exploited_open=flagged, risk=risk)
