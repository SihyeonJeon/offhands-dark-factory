# Exposure Stage 3

Carry forward b0f0b12. Stage 3 takes precedence over prior ledgers. I consulted
world_3.py (tops, broken, closing, past and bundle waves), Stage 3 Plans and
Reading the past, and the CPython graphlib and bisect implementations.

Compute reachability per scan with visited sets. A topological sort alone
would lose reachable cycles. Keep the SQLite journal and old response bytes.
Mark legacy imports with their lower bound in the journal. Store per-deployment
end-of-day changes and fleet-wide risk deltas, including scheduled overdue days.
Replaying all requests on every historical read would make latency grow with
the number of scans rather than the number of days.

Try the §14 walk first. For a joint upgrade start at a closer and follow
unsatisfied constraints on either end of the changed packages, searching
only additional moves forced by a conflict. Iterate limits to minimize moves
in the baseline. Searching independent upgrades only misses the example in
Stage 3. Prefer shared targets and collective risk reduction in the default
planner, then check for remaining legal sets while capacity remains.
