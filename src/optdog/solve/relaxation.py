"""A stronger lower bound on show finish: a CP-SAT relaxation of the scheduling problem.

It keeps every constraint that couples timing across judges, rings and groups, and drops
the ones about how judging is packaged:

kept
    - each judge judges one event at a time (H4), with their lunch in the window and
      judging before and after it (H6); pinned blocks are fixed commitments (H11)
    - rings as a pool: at most |R| events at once; from the first group start on, the
      group rings are taken (H9), so at most |R| − |RG| (pinned blocks included)
    - groups as in the CP-SAT model: after their breeds (H7) and their judge's last event
      (H8), one at a time (H10), the first at the published start F on the time grid; F
      after the breeds of at least two groups (H13) and every lunch (H14); BIS last

dropped
    - blocks (H1, H5): events need not be contiguous or about an hour
    - the time grid for blocks and lunches, travel margins (H4), ring identity and size (H16)
    - running order, equipment and every soft cost

Durations are rounded *down* to tenths of a minute, so the bound is never above the
CP-SAT model's or the validator's finish. Any schedule that satisfies the hard constraints
satisfies the kept ones, so CP-SAT's proven bound on this model is a lower bound on the
finish of every valid schedule. It is reported together with the combinatorial bound of
``bounds.finish_lower_bound``, and the larger of the two is used.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ortools.sat.python import cp_model

from optdog.domain import VARIETY_GROUPS, Duration, Judge, Show, TimeOfDay
from optdog.params import ShowParameters
from optdog.solve.bounds import finish_lower_bound

SCALE = 10


def _f(t: Duration | TimeOfDay) -> int:
    """A length or time in tenths of a minute, rounded down (never longer than planned)."""
    return math.floor(t.minutes * SCALE + 1e-6)


@dataclass(frozen=True)
class RelaxedBound:
    value: TimeOfDay  # the lower bound on BIS end: max(relaxation's proven bound, combinatorial bound)
    relaxation: TimeOfDay  # CP-SAT's proven bound on the relaxation
    combinatorial: TimeOfDay  # bounds.finish_lower_bound(...).value
    relaxed_finish: TimeOfDay | None  # the relaxation's best schedule (≥ relaxation; equal if optimal)
    status: str
    seconds: float

    @property
    def optimal(self) -> bool:
        return self.status == "OPTIMAL"


def relaxed_lower_bound(
    show: Show,
    params: ShowParameters | None = None,
    time_limit: float = 60.0,
    workers: int = 8,
    seed: int = 0,
    deterministic: bool = False,
) -> RelaxedBound:
    """``seed`` and ``deterministic`` as in ``PlacementOptions``."""
    p = (params or ShowParameters()).for_show(show)
    md = cp_model.CpModel()
    t0 = show.start.units(SCALE)
    H = t0 + 18 * 60 * SCALE
    slot = p.slot.units(SCALE)
    rings = len(show.rings)
    group_rings = set(show.group_rings)
    pinned_ids = {id(e) for sb in show.pinned for e in sb.block.events}

    # events
    start: dict[int, cp_model.LinearExprT] = {}
    end: dict[int, cp_model.LinearExprT] = {}
    judge_iv: dict[Judge, list[cp_model.IntervalVar]] = {j: [] for j in show.judges}
    pool: list[cp_model.IntervalVar] = []
    demand: list[int] = []
    for e in show.events:
        if id(e) in pinned_ids:
            continue
        u, d = id(e), _f(e.duration)
        s = start[u] = md.new_int_var(t0, H - d, f"s_{u}")
        end[u] = s + d
        iv = md.new_fixed_size_interval_var(s, d, f"iv_{u}")
        judge_iv[e.judge].append(iv)
        pool.append(iv)
        demand.append(1)
    for sb in show.pinned:
        s0 = sb.start.units(SCALE)
        for e, off in sb.block.offsets():
            start[id(e)] = _f(sb.start + off)
            end[id(e)] = _f(sb.start + off) + _f(e.duration)
        iv = md.new_fixed_size_interval_var(s0, _f(sb.block.duration), f"pin_{id(sb)}")
        judge_iv[sb.judge].append(iv)
        if sb.ring in show.rings:  # an obedience commitment's ring is not one of the pool's
            pool.append(iv)
            demand.append(1)

    # first group start F, on the grid
    fk = md.new_int_var(t0 // slot, H // slot, "first_k")
    first = md.new_int_var(t0, H, "first")
    md.add(first == slot * fk)

    # H9: from F on, the group rings are not available for breed judging
    if group_rings:
        taken = md.new_interval_var(first, md.new_int_var(0, H - t0, "taken_len"), H, "group_rings")
        pool.append(taken)
        demand.append(len(group_rings))
    md.add_cumulative(pool, demand, rings)
    for sb in show.pinned:
        if sb.ring in group_rings:
            md.add(first >= _f(sb.end))

    # H6: lunch in the window, judging before and after it; H14: every lunch over by F
    l0, l1 = (t.units(SCALE) for t in p.lunch_window)
    lunch_len = p.lunch_min.units(SCALE)
    for j in show.judges:
        events = show.events_for(j)
        if Duration.total(e.duration for e in events) <= p.lunch_required_after:
            continue
        ls = md.new_int_var(l0, l1, f"ls_{j.name}")
        judge_iv[j].append(md.new_fixed_size_interval_var(ls, lunch_len, f"lunch_{j.name}"))
        if p.groups_after_all_lunches:
            md.add(first >= ls + lunch_len)
        free = [e for e in events if id(e) not in pinned_ids]
        pins = [sb for sb in show.pinned if sb.judge == j]
        bef = []
        for e in free:
            b = md.new_bool_var(f"before_{id(e)}")
            md.add(end[id(e)] <= ls).only_enforce_if(b)
            md.add(start[id(e)] >= ls + lunch_len).only_enforce_if(b.negated())
            bef.append(b)
        if not any(sb.end <= p.lunch_window[0] for sb in pins):
            md.add_bool_or(bef or [md.new_constant(0)])
        if not any(sb.start >= p.lunch_window[1] + p.lunch_min for sb in pins):
            md.add_bool_or([b.negated() for b in bef] or [md.new_constant(0)])
    for ivs in judge_iv.values():
        md.add_no_overlap(ivs)

    # groups: H7, H8, H10; F = earliest group start; BIS after every group
    def judge_done(j) -> list:
        return [end[id(e)] for e in show.events_for(j)]

    groups = [g for g in VARIETY_GROUPS if show.group_duration(g) > Duration.ZERO]
    tau, group_iv = {}, []
    for g in groups:
        d = _f(show.group_duration(g))
        t = tau[g] = md.new_int_var(t0, H, f"tau_{g.name}")
        group_iv.append(md.new_fixed_size_interval_var(t, d, f"gv_{g.name}"))
        for e in show.feeding(g):
            md.add(t >= end[id(e)])
        gj = show.group_judges.get(g)
        if gj is not None:
            for x in judge_done(gj):
                md.add(t >= x)
    md.add_no_overlap(group_iv)
    if groups:
        md.add_min_equality(first, [tau[g] for g in groups])
    bis = md.new_int_var(t0, H, "bis")
    md.add(bis >= first)
    for g in groups:
        md.add(bis >= tau[g] + _f(show.group_duration(g)))
    if show.bis_judge is not None:
        for x in judge_done(show.bis_judge):
            md.add(bis >= x)

    # H13: the breeds of at least `need` groups are done by F
    entered = [g for g in VARIETY_GROUPS if show.group_entrants(g) > 0]
    need = min(p.groups_complete_before_start, len(entered))
    if need:
        done = []
        for g in entered:
            dg = md.new_bool_var(f"done_{g.name}")
            for e in show.feeding(g):
                md.add(end[id(e)] <= first).only_enforce_if(dg)
            done.append(dg)
        md.add(sum(done) >= need)

    finish = bis + _f(show.bis_duration())
    combinatorial = finish_lower_bound(show, p).value
    md.add(finish >= _f(combinatorial))  # a valid cut: helps the search prove
    md.minimize(finish)

    solver = cp_model.CpSolver()
    solver.parameters.num_workers = workers
    solver.parameters.random_seed = seed
    solver.parameters.interleave_search = deterministic
    if deterministic:
        solver.parameters.max_deterministic_time = time_limit
    else:
        solver.parameters.max_time_in_seconds = time_limit
    began = time.perf_counter()
    status = solver.solve(md)
    secs = time.perf_counter() - began
    good = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    relax = (
        TimeOfDay.from_units(solver.best_objective_bound, SCALE)
        if good or status == cp_model.UNKNOWN
        else combinatorial
    )
    return RelaxedBound(
        max(relax, combinatorial),
        relax,
        combinatorial,
        TimeOfDay.from_units(solver.objective_value, SCALE) if good else None,
        solver.status_name(status),
        secs,
    )
