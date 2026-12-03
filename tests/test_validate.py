"""Validator rules on small hand-built programs."""

import pytest

from optdog.breeds import default_catalog
from optdog.domain import (
    Block,
    Break,
    Duration,
    Group,
    GroupsPlan,
    Judge,
    JudgingEvent,
    JudgingProgram,
    Ring,
    ScheduledBlock,
    Show,
    TimeOfDay,
)
from optdog.params import ShowParameters
from optdog.validate import validate

CAT = default_catalog()
P0 = ShowParameters(overlap_tolerance=Duration.ZERO)


def ev(breed, judge, n):
    return JudgingEvent(breed, judge, n, CAT[breed])


def program(blocks, judges, breaks=(), plan=None, group_judges=None, bis=None):
    events = [e for sb in blocks for e in sb.block.events]
    rings = sorted({sb.ring for sb in blocks}, key=lambda r: r.number)
    show = Show(
        "T",
        "2026-01-01",
        judges,
        events,
        rings,
        start=min(sb.start for sb in blocks),
        group_judges=group_judges or {},
        bis_judge=bis,
        group_rings=plan.rings if plan else (),
    )
    return JudgingProgram(show, blocks, list(breaks), plan)


def sb(judge, ring, start, *events):
    """A block starting ``start`` minutes after midnight."""
    return ScheduledBlock(Block(judge, tuple(events)), Ring(ring), TimeOfDay(start))


def brk(judge, ring, start, length):
    return Break(judge, Ring(ring), TimeOfDay(start), Duration(length))


def groups(rings, start, order, judges, bis):
    return GroupsPlan(tuple(Ring(r) for r in rings), TimeOfDay(start), order, judges, bis)


def codes(prog, params=P0):
    return sorted(v.code for v in validate(prog, params).violations)


A, B = Judge("Ms. A"), Judge("Mr. B")


def test_clean_program_has_no_violations():
    prog = program([sb(A, 1, 480, ev("Pug", A, 25)), sb(A, 1, 540, ev("Boxer", A, 10))], [A])
    assert codes(prog) == []


def test_h1_long_multibreed_block_but_single_big_breed_is_exempt():
    long_block = sb(A, 1, 480, ev("Pug", A, 20), ev("Maltese", A, 15))  # 35 dogs = 84 min
    big_single = sb(A, 1, 570, ev("Golden Retriever", A, 40))  # 96 min, exempt (> 30)
    tail = sb(A, 1, 670, ev("Boxer", A, 5))
    assert codes(program([long_block, big_single, tail], [A])) == ["H1"]


def test_final_segment_over_50_is_a_soft_cost_unless_single_breed():
    first = sb(A, 1, 480, ev("Pug", A, 10))
    final = sb(A, 1, 510, ev("Maltese", A, 30), ev("Papillon", A, 25))  # 55 dogs, final segment
    res = validate(program([first, final], [A]), P0)
    assert res.violations == []
    assert res.soft["S8_final_segment_excess_dogs"] == 5
    final_single = sb(A, 1, 510, ev("Golden Retriever", A, 60))
    assert validate(program([first, final_single], [A]), P0).soft["S8_final_segment_excess_dogs"] == 0


def test_h9_requires_every_group_ring_free():
    g = Judge("Dr. G")
    ring1 = sb(A, 1, 480, ev("Pug", A, 25))  # ends 9:00
    ring2 = sb(B, 2, 480, ev("Golden Retriever", B, 50))  # ends 10:00, after groups start
    plan = groups((1, 2), 9 * 60 + 30, (Group.TOY,), {Group.TOY: g}, g)
    prog = program([ring1, ring2], [A, B], plan=plan, group_judges={Group.TOY: g}, bis=g)
    assert "H9" in codes(prog)


def test_travel_margins_default_to_two_minutes():
    p = ShowParameters()
    assert p.judge_travel == Duration(2) and p.exhibitor_travel == Duration(2)


def test_h3_ring_overlap_and_tolerance():
    a = sb(A, 1, 480, ev("Pug", A, 25))  # ends 540
    b = sb(B, 1, 535, ev("Boxer", B, 5))
    prog = program([a, b], [A, B])
    assert codes(prog) == ["H3"]
    assert codes(prog, ShowParameters(overlap_tolerance=Duration(5))) == []


def test_h4_judge_travel_between_rings():
    a = sb(A, 1, 480, ev("Pug", A, 25))  # ends 540
    b = sb(A, 2, 540, ev("Boxer", A, 5))  # no time to walk to ring 2
    assert codes(program([a, b], [A]), ShowParameters(overlap_tolerance=Duration.ZERO, judge_travel=Duration(5))) == [
        "H4"
    ]
    b_ok = sb(A, 2, 545, ev("Boxer", A, 5))
    assert (
        codes(program([a, b_ok], [A]), ShowParameters(overlap_tolerance=Duration.ZERO, judge_travel=Duration(5))) == []
    )


def test_h6_lunch_required_after_five_hours():
    blocks = [
        sb(A, 1, 480 + 60 * i, ev(b, A, 25))
        for i, b in enumerate(["Pug", "Maltese", "Papillon", "Pomeranian", "Havanese", "Shih Tzu"])
    ]  # 6 h, no gap
    assert "H6" in codes(program(blocks, [A]))
    with_lunch = blocks[:4] + [
        sb(A, 1, 12 * 60 + 45 + 60 * i, ev(b, A, 25)) for i, b in enumerate(["Havanese", "Shih Tzu"])
    ]
    lunch = brk(A, 1, 12 * 60, 45)
    assert "H6" not in codes(program(with_lunch, [A], breaks=[lunch]))


def test_group_timeline_waits_and_h7_h9():
    g_judge = Judge("Dr. G")
    sporting = sb(A, 1, 480, ev("Golden Retriever", A, 50))  # ends 600
    hound = sb(B, 2, 480, ev("Whippet", B, 25))  # ends 540
    plan = groups((1,), 570, (Group.SPORTING, Group.HOUND), {Group.SPORTING: g_judge, Group.HOUND: g_judge}, g_judge)
    prog = program(
        [sporting, hound], [A, B], plan=plan, group_judges={Group.SPORTING: g_judge, Group.HOUND: g_judge}, bis=g_judge
    )
    found = codes(prog)
    assert "H7" in found  # Sporting published at 9:30 but Goldens finish at 10:00
    assert "H9" in found  # ring 1 (group ring) busy until 10:00
    tl = prog.group_timeline()
    assert tl.groups[0].start == TimeOfDay(600) and tl.groups[0].wait == Duration(30)
    assert tl.groups[1].start == tl.groups[0].end  # Hound breeds already done
    assert tl.bis_start == tl.groups[1].end


def test_v1_judge_daily_limit():
    blocks = [sb(A, 1, 480, ev("Golden Retriever", A, 100)), sb(A, 1, 730, ev("Labrador Retriever", A, 80))]
    assert "V1" in codes(program(blocks, [A]))


def test_group_judge_needs_travel_margin_from_another_ring():
    g = Judge("Dr. G")  # judges Pugs in ring 3, then the Toy Group in ring 1
    pugs = sb(g, 3, 480, ev("Pug", g, 25))  # ends 9:00
    plan = groups((1,), 9 * 60, (Group.TOY,), {Group.TOY: g}, g)
    prog = program([pugs], [g], plan=plan, group_judges={Group.TOY: g}, bis=g)
    tl = prog.group_timeline(judge_travel=Duration(2))
    assert tl.groups[0].ready == TimeOfDay(9 * 60 + 2) and tl.groups[0].start == TimeOfDay(9 * 60 + 2)
    assert "H8" in codes(prog, ShowParameters(overlap_tolerance=Duration.ZERO, judge_travel=Duration(2)))
    # judging in the group ring itself needs no walk
    pugs_in_group_ring = sb(g, 1, 480, ev("Pug", g, 25))
    prog2 = program([pugs_in_group_ring], [g], plan=plan, group_judges={Group.TOY: g}, bis=g)
    assert prog2.group_timeline(judge_travel=Duration(2)).groups[0].ready == TimeOfDay(9 * 60)


def test_h1_does_not_judge_pinned_blocks():
    # a published block of the instance (H11) is a commitment, not a decision: no H1 even when not last
    long_block = sb(A, 1, 480, ev("Pug", A, 20), ev("Maltese", A, 15))  # 84 min
    tail = sb(A, 1, 570, ev("Boxer", A, 5))
    prog = program([long_block, tail], [A])
    assert codes(prog) == ["H1"]
    prog.show.pinned = [long_block]
    assert codes(prog) == []


def test_s3_equipment_switch_is_free_across_a_lunch_only():
    # Pug (table) then Boxer (ground) in one ring: a switch when judged on
    on = program([sb(A, 1, 480, ev("Pug", A, 10)), sb(A, 1, 505, ev("Boxer", A, 10))], [A])
    assert validate(on, P0).soft["S3_equipment_switches"] == 1
    # a long idle gap is not a break: still a switch, and the gap is idle time (S5)
    gap = program([sb(A, 1, 480, ev("Pug", A, 10)), sb(A, 1, 550, ev("Boxer", A, 10))], [A])
    r = validate(gap, P0)
    assert r.soft["S3_equipment_switches"] == 1
    assert r.soft["S5_judge_idle_min"] == pytest.approx(550 - 480 - ev("Pug", A, 10).duration.minutes, abs=0.1)
    # free across the judge's lunch
    lunch = program(
        [sb(A, 1, 660, ev("Pug", A, 10)), sb(A, 1, 730, ev("Boxer", A, 10))], [A], breaks=[brk(A, 1, 685, 45)]
    )
    assert validate(lunch, P0).soft["S3_equipment_switches"] == 0
    # across judges: free when the leaving judge's lunch falls in the ring's idle time
    handover = program(
        [
            sb(A, 1, 660, ev("Boxer", A, 10)),
            sb(B, 1, 735, ev("Pug", B, 10)),
            sb(A, 2, 735, ev("Golden Retriever", A, 10)),
        ],
        [A, B],
        breaks=[brk(A, 1, 685, 45)],
    )
    assert validate(handover, P0).soft["S3_equipment_switches"] == 0
    # across judges too: B's table breed right after A's ground breed in the same ring
    both = program([sb(A, 1, 480, ev("Boxer", A, 10)), sb(B, 1, 505, ev("Pug", B, 10))], [A, B])
    assert validate(both, P0).soft["S3_equipment_switches"] == 1


def test_s5_a_lunch_counts_only_for_its_own_length():
    first, second = ev("Pug", A, 70), ev("Boxer", A, 70)  # 168 min each: over five hours, so lunch is due
    blocks = [sb(A, 1, 480, first), sb(A, 1, 480 + 168 + 90, second)]  # a 90-minute gap
    assert validate(program(blocks, [A]), P0).soft["S5_judge_idle_min"] == pytest.approx(90 - 45, abs=0.1)
    published = program(blocks, [A], breaks=[brk(A, 1, 480 + 168, 60)])  # a stated 60-minute break
    assert validate(published, P0).soft["S5_judge_idle_min"] == pytest.approx(90 - 60, abs=0.1)


def test_s9_counts_dogs_short_and_exempts_a_judge_too_small_to_avoid_it():
    prog = program(
        [sb(A, 1, 480, ev("Pug", A, 25)), sb(A, 1, 545, ev("Boxer", A, 10)), sb(B, 2, 480, ev("Maltese", B, 8))], [A, B]
    )  # B has only 8 dogs: exempt
    r = validate(prog, P0)
    assert (r.soft["S9_short_block_dogs"], r.soft["S9_short_blocks"]) == (15 - 10, 1)


def test_s10_lunch_between_two_breeds_of_one_group():
    def lunch_between(before, after):
        prog = program(
            [sb(A, 1, 660, ev(before, A, 10)), sb(A, 1, 730, ev(after, A, 10))], [A], breaks=[brk(A, 1, 685, 45)]
        )
        return validate(prog, P0).soft["S10_lunch_splits"]

    assert lunch_between("Pug", "Maltese") == 1  # both Toy
    assert lunch_between("Pug", "Boxer") == 0


def test_objective_counts_short_blocks_lunch_splits_and_blocks():
    g = Judge("Dr. G")
    plan = groups((2,), 800, (Group.TOY,), {Group.TOY: g}, g)
    prog = program(
        [sb(A, 1, 660, ev("Pug", A, 10)), sb(A, 1, 730, ev("Maltese", A, 10))],
        [A],
        breaks=[brk(A, 1, 685, 45)],
        plan=plan,
        group_judges={Group.TOY: g},
        bis=g,
    )
    plain = validate(prog, P0)
    w = P0.weights
    zero = ShowParameters(overlap_tolerance=Duration.ZERO, weights=type(w)(short_block=0, lunch_split=0, block_count=0))
    without = validate(prog, zero)
    assert plain.objective - without.objective == pytest.approx(
        w.short_block * 10 + w.lunch_split * 1 + w.block_count * 2
    )


def test_h12_judging_ends_by_the_closing_time():
    g = Judge("Dr. G")
    plan = groups((2,), 800, (Group.TOY,), {Group.TOY: g}, g)
    prog = program([sb(A, 1, 660, ev("Pug", A, 10))], [A], plan=plan, group_judges={Group.TOY: g}, bis=g)
    finish = validate(prog, P0).timeline.finish
    for closing, broken in ((finish, False), (finish - Duration(1), True)):
        prog.show.closing_time = closing
        assert ("H12" in codes(prog)) is broken


def test_h5_every_event_is_judged_once():
    pug, boxer = ev("Pug", A, 10), ev("Boxer", A, 10)
    prog = program([sb(A, 1, 480, pug), sb(A, 1, 540, boxer)], [A])
    assert codes(prog) == []
    prog.blocks = [sb(A, 1, 480, pug)]  # Boxers dropped
    assert codes(prog) == ["H5"]
    prog.blocks = [sb(A, 1, 480, pug), sb(A, 1, 540, boxer), sb(A, 1, 600, boxer)]  # Boxers twice
    assert codes(prog) == ["H5"]
    prog.blocks = [sb(A, 1, 480, pug), sb(A, 1, 540, boxer), sb(A, 1, 600, ev("Akita", A, 5))]  # not in the show
    assert codes(prog) == ["H5"]


def test_h5_blocks_start_on_the_grid_and_h12_not_before_judging_begins():
    prog = program([sb(A, 1, 480, ev("Pug", A, 10)), sb(A, 1, 542, ev("Boxer", A, 10))], [A])
    assert codes(prog) == ["H5"]  # 9:02 AM
    prog.blocks[1] = sb(A, 1, 540, prog.blocks[1].block.events[0])
    prog.show.start = TimeOfDay(500)
    assert codes(prog) == ["H12"]  # 8:00 AM, before 8:20


def test_h10_the_group_order_holds_each_entered_group_once_from_a_start_on_the_grid():
    g = Judge("Dr. G")
    judges = {Group.TOY: g, Group.WORKING: g}
    blocks = [sb(A, 1, 480, ev("Pug", A, 10), ev("Boxer", A, 10))]

    def check(rings, start, order):
        plan = groups(rings, start, order, judges, g)
        prog = program(blocks, [A], plan=plan, group_judges=judges, bis=g)
        prog.show.group_rings = (Ring(2),)
        return [c for c in codes(prog) if c == "H10"]

    assert check((2,), 600, (Group.TOY, Group.WORKING)) == []
    assert check((2,), 600, (Group.TOY,)) == ["H10"]  # Working is entered but never judged
    assert check((2,), 600, (Group.TOY, Group.WORKING, Group.TOY)) == ["H10"]
    assert check((2,), 600, (Group.TOY, Group.WORKING, Group.MISCELLANEOUS)) == ["H10"]
    assert check((2,), 603, (Group.TOY, Group.WORKING)) == ["H10"]
    assert check((3,), 600, (Group.TOY, Group.WORKING)) == ["H10"]  # not the show's group ring


def test_h11_a_pinned_block_keeps_its_ring_start_and_events():
    pug, boxer = ev("Pug", A, 10), ev("Boxer", A, 10)
    pin = sb(A, 1, 480, pug)
    prog = program([pin, sb(A, 1, 540, boxer)], [A])
    prog.show.pinned = [pin]
    assert codes(prog) == []
    for moved in (sb(A, 2, 480, pug), sb(A, 1, 485, pug)):
        prog.blocks = [moved, sb(A, 1, 540, boxer)]
        assert codes(prog) == ["H11"]
    prog.blocks = [sb(A, 1, 480, pug, boxer)]  # the pinned block absorbed another event
    assert codes(prog) == ["H11"]
