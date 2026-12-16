# Exposure Stage 1

The Stage 1 specification §§1–14 defines the data model and ordering. I consulted the
published CPython 3.12 standard library (http/server.py for HTTP/1.1 and threaded
dispatch, sqlite3/dbapi2.py and dump.py for parameter binding and transaction
boundaries). These are general infrastructure references. No domain product
sources or schemas were used.

One lock serializes state access. Read the wire body before taking it and write
the response after releasing it. A SQLite WAL transaction appends the request
and its original answer before acknowledgement. Rebuild in-memory indexes by
replaying committed mutations, retaining refused answers too. A full snapshot on
every write would repeatedly copy the entire scan history. Export the journal
with an integrity check, using a fresh projection before swapping on import.

Index advisories by package and track the opening day per deployment and
advisory. Reconcile scans and publications only, preserving continuous exposure
across version changes. Begin with §14 exactly. The supplied world_1.py
(advisory, exploit_day, step) and held.py (quarter_score) suggest evaluating
combined risk closed, time to the next window and likelihood, favoring recent
safe targets. A single highest-weight advisory can miss multiple simultaneous
fixes. Use only information already reported through the API.

## Default policy

For each affected package, turn the half-open ranges into sorted release-index
intervals with binary search. Merge overlaps per advisory before toggling
membership bits at interval boundaries. Retain the newest target per distinct
set of advisories. This leaves a legal closer whenever one existed, because a
newer version with equal coverage closes exactly the same exposures.

For each eligible deployment and package, score closed exposures minus new
ones over the gap to the next window plus three days for possible contention.
Use criticality, severity and exact overdue days over that horizon. Exploited
advisories get the full tenfold factor. For others use a heuristic multiplier
of (1000 + 2 × likelihood) / 1000, keeping integer numerators throughout.
Take the highest gain per pair and fill slots in descending gain order even
when the next required closer has zero or negative gain. This is a scheduling
heuristic, with no guarantee of beating §14 on every possible input.
