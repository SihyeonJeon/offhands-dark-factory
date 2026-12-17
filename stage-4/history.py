"""Day-indexed views of accepted mutations. Rebuilt from the durable journal."""
from bisect import bisect_right, insort
from collections import defaultdict
from validation import version


class History:
    def __init__(self):
        self.floor = 0
        self.needs = {}
        self.via = {}
        self.history = defaultdict(list)
        self.known_floor = 0
        self.sequence = 0
        self.revisions = defaultdict(list)
        self.feed = []
        self.local = defaultdict(list)
        self.archives = defaultdict(list)
        self.accepted = defaultdict(dict)
        self.discovered = {}
        self.flag_days = []
        self.cache = {}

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

    def at(self, d, day, known=None):
        log = self.history[d]
        if known is not None and known < self.day:
            versions = self.archives[d]
            i = bisect_right(versions, known, key=lambda item: item[0])
            if i < len(versions):
                log = versions[i][1]
        pos = bisect_right(log, day, key=lambda row: row[0])
        return log[pos-1][1:]

    def revision(self, aid, moment):
        log = self.revisions[aid]
        i = bisect_right(log, moment, key=lambda row: row[:2])
        return log[i-1][2] if i else None

    def edit(self, d, event):
        day, seq, kind, data = event
        if kind == "feed":
            aid, advisory = data
            self.reconcile(d, aid, day, advisory)
            return
        if kind == "changes":
            self.deps[d].update(data)
        else:
            new, via, packages = data
            old = self.running[d]
            self.running[d] = new
            self.via[d] = via
            self.deps[d].update(packages=packages, last_scan_day=day)
            for p in old.keys() | new.keys():
                if old.get(p) == new.get(p):
                    continue
                for aid in self.by_package[p]:
                    a = self.revision(aid, (day, seq))
                    if a:
                        self.reconcile(d, aid, day, a)
        self.record(d, day)

    def update_local(self, d, day, kind, data):
        event = (day, self.sequence, kind, data)
        insort(self.local[d], event)
        if day >= self.day:
            self.edit(d, event)
            return
        # No earlier knowledge prefix may see this correction. Multiple
        # late reports in one arrival day need only one pre-change copy.
        versions = self.archives[d]
        log = self.history[d]
        if not versions or versions[-1][0] != self.day:
            versions.append((self.day, log.copy()))
        dep, running, via, opened = self.at(d, day)
        self.deps[d] = dep.copy()
        self.running[d], self.via[d], self.open[d] = running, via, opened.copy()
        del log[bisect_right(log, day, key=lambda row: row[0]):]
        self.edit(d, event)
        # The inserted event follows all existing events of its day.
        tail = []
        for events in (self.local[d], self.feed):
            tail.extend(events[bisect_right(events, day, key=lambda row: row[0]):])
        for later in sorted(tail):
            self.edit(d, later)

    def until(self, d, aid, day):
        spans = self.accepted[d].get(aid)
        if spans:
            pos = bisect_right(spans, day, key=lambda row: row[0])
            if pos and spans[pos-1][1] >= day:
                return spans[pos-1][1]
        return None

    def flagged(self, aid, day, known):
        return (aid in self.discovered and self.discovered[aid] <= known
                and self.advisories[aid]["exploited_day"] <= day)

    def summary(self, day=None, known=None):
        if day is None:
            day = self.day
        if known is None:
            known = self.day
        total = late = flagged = risk = 0
        prefix = bisect_right(self.flag_days, known)
        for d in self.deps:
            dep, _, _, rows = self.at(d, day, known)
            total += len(rows)
            if not rows:
                continue
            # Changes to exposure maps invalidate the cache on write.
            # Reuse a subtotal until a deadline, flag or acceptance changes.
            key = d, id(rows), prefix
            cached = self.cache.get(key)
            if cached is None or not cached[0] <= day < cached[1]:
                lo, hi = 0, float("inf")
                n = flags = value = 0
                spans = self.accepted[d]
                for aid, (_, due, severity) in rows.items():
                    if due < day:
                        lo = max(lo, due+1)
                    else:
                        hi = min(hi, due+1)
                    active = False
                    if aid in self.discovered and self.discovered[aid] <= known:
                        since = self.advisories[aid]["exploited_day"]
                        if since <= day:
                            flags += 1
                            active = True
                            lo = max(lo, since)
                        else:
                            hi = min(hi, since)
                    if aid in spans:
                        for start, end in spans[aid]:
                            if start > day:
                                hi = min(hi, start)
                                break
                            lo = max(lo, start)
                            if end >= day:
                                hi = min(hi, end+1)
                            else:
                                lo = max(lo, end+1)
                        if self.until(d, aid, day) is not None:
                            continue
                    n += day > due
                    value += severity * (10 if active else 1) * (5 if day > due else 1)
                cached = self.cache[key] = lo, hi, n, flags, value
            late += cached[2]
            flagged += cached[3]
            risk += cached[4] * dep["criticality"]
        return dict(day=day, open_exposures=total, overdue=late,
                    exploited_open=flagged, risk=risk)
