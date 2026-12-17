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
        self.cache = {}
        self.last_summary = None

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
        log.append((day, self.deps[d].copy(), self.running[d], self.via.get(d, {}), self.open[d]))

    def writable(self, d, day):
        log = self.history[d]
        if log[-1][0] < day:
            self.record(d, day)
        # Metadata and scans that leave exposures unchanged can share the
        # previous map and its subtotal. Detach before the first row edit,
        # including an edit after a metadata change on the same day.
        if len(log) > 1 and self.open[d] is log[-2][4]:
            self.open[d] = self.open[d].copy()
            log[-1] = (*log[-1][:4], self.open[d])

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

    def totals(self, d, rows):
        # For fixed open rows, criticality scales the entire subtotal.
        # Store steps where the lateness multiplier or exploitation changes.
        changes = defaultdict(lambda: [0, 0, 0])
        initial = changes[0]
        corrections = []
        spans = self.accepted[d]
        for aid, (_, due, severity) in rows.items():
            since = self.advisories[aid]["exploited_day"]
            if aid in spans or (since is not None and since < self.discovered[aid]):
                corrections.append((aid, due, severity))
                continue
            initial[2] += severity
            later = changes[due+1]
            later[0] += 1
            later[2] += severity * 4
            if since is not None:
                changes[since][1] += 1
                changes[since][2] += severity * 9
                changes[max(since, due+1)][2] += severity * 36
        steps = []
        late = flags = value = 0
        for start, (n, f, v) in sorted(changes.items()):
            late += n
            flags += f
            value += v
            steps.append((start, late, flags, value))
        return steps, corrections

    def summary(self, day=None, known=None):
        if day is None:
            day = self.day
        if known is None:
            known = self.day
        # Reuse repeated reads only within one mutation sequence. Even a
        # backdated scan advances the sequence before changing history.
        query = self.sequence, day, known
        if self.last_summary is not None and self.last_summary[0] == query:
            return self.last_summary[1]
        total = late = flagged = risk = 0
        for d in self.deps:
            dep, _, _, rows = self.at(d, day, known)
            total += len(rows)
            if not rows:
                continue
            key = d, id(rows)
            if key not in self.cache:
                self.cache[key] = self.totals(d, rows)
            steps, corrections = self.cache[key]
            _, n, flags, value = steps[bisect_right(steps, day, key=lambda item: item[0])-1]
            for aid, due, severity in corrections:
                active = self.flagged(aid, day, known)
                flags += active
                if self.until(d, aid, day) is None:
                    n += day > due
                    value += severity * (10 if active else 1) * (5 if day > due else 1)
            late += n
            flagged += flags
            risk += value * dep["criticality"]
        result = dict(day=day, open_exposures=total, overdue=late,
                      exploited_open=flagged, risk=risk)
        self.last_summary = query, result
        return result
