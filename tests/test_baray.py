"""The Baray parser, on the programs in data/raw/baray."""

import csv
from pathlib import Path

import pytest

from optdog.domain import VARIETY_GROUPS, Group, TimeOfDay
from optdog.ingest.baray import BarayParser, judge_key, readiness_order
from optdog.io.program_csv import read_program, write_program

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "baray"

JANESVILLE = "0IsweiQquNV4n5MuNiFsEKR8yAbJ31RpKPpm0jiV.pdf"
MT_BACHELOR = "4YJEhgiGYwDc6QnbhkxIq4CyIjMt1BWvdyPhom8a.pdf"
MEMORIAL = "dc8qgX0HRX373VJ6SGb7aBCzxpieGK9I8POcHF3N.pdf"
CLACKAMAS = "t0XbmdUPfPT4AAHS9zG16v8g8CzY6KGvy1aFBr9F.pdf"

# Mismatches traced to the programs themselves: their figures disagree with each other.
BREAKDOWNS = {
    # the breed's entry count (which the index repeats) is one more or less than its breakdown
    (JANESVILLE, "SATURDAY"): ["Retrievers (Labrador)", "American Hairless Terriers", "Spaniels (Welsh Springer)"],
    (JANESVILLE, "SUNDAY"): ["French Bulldogs"],
    (MEMORIAL, "FRIDAY"): ["Scottish Terriers"],
    (MEMORIAL, "SATURDAY"): ["Scottish Terriers"],
    (MEMORIAL, "SUNDAY"): ["Scottish Terriers"],
    (MEMORIAL, "MONDAY"): ["Scottish Terriers"],
    (CLACKAMAS, "FRIDAY"): ["Greyhounds", "Keeshonden", "Cane Corso"],
    (CLACKAMAS, "SATURDAY"): ["Keeshonden", "Cane Corso", "Bedlington Terriers"],
    (CLACKAMAS, "SUNDAY"): ["Bedlington Terriers", "Cane Corso", "Keeshonden"],
}
KNOWN_SOURCE_ERRORS = {(f, d, f"breakdown {b}") for (f, d), bs in BREAKDOWNS.items() for b in bs} | {
    # the Beginner Puppy listing's group counts add up to one more than the statement, every day
    *((MT_BACHELOR, d, w) for d in ("FRIDAY", "SATURDAY", "SUNDAY") for w in ("beginnerpuppy entries", "total entry")),
    # a revised program: the listings follow the judge changes, the index does not
    (MT_BACHELOR, "FRIDAY", "breed index rows (breeds) matching listings"),
    (MT_BACHELOR, "SATURDAY", "breed index rows (breeds) matching listings"),
    # the index counts one more Lagotto and one more Miniature Bull Terrier than the listings, every day
    *((CLACKAMAS, d, "breed index rows (breeds) matching listings") for d in ("FRIDAY", "SATURDAY", "SUNDAY")),
}


def _manifest():
    with open(RAW / "manifest.csv", newline="") as f:
        return [r for r in csv.DictReader(f) if r["include"] == "1"]


@pytest.fixture(scope="module")
def parsed():
    parser = BarayParser()
    return {(f, pd.report.day): pd for f in {r["file"] for r in _manifest()} for pd in parser.parse(RAW / f)}


def test_every_day_with_a_program_of_judging_is_parsed(parsed):
    # the Memorial Day cluster's Thursday is an NOHS regional and obedience only: no program of judging
    assert sorted(parsed) == sorted((r["file"], r["day"]) for r in _manifest())


@pytest.mark.parametrize("row", _manifest(), ids=lambda r: f"{r['file'][:6]}-{r['day']}")
def test_the_programs_own_figures_agree_with_the_parse(parsed, row):
    pd = parsed[(row["file"], row["day"])]
    bad = [c for c in pd.report.failed_checks if (row["file"], row["day"], c[0]) not in KNOWN_SOURCE_ERRORS]
    assert not bad, bad
    assert not pd.report.unknown_breeds and not pd.report.unparsed
    checks = {c[0] for c in pd.report.checks}
    assert {f"{j.name} total dogs" for j in pd.program.show.judges} <= checks
    assert {"total entry", "conformation entries", "breed index rows (breeds) matching listings"} <= checks


@pytest.mark.parametrize("row", _manifest(), ids=lambda r: f"{r['file'][:6]}-{r['day']}")
def test_the_day_is_complete(parsed, row):
    prog = parsed[(row["file"], row["day"])].program
    plan = prog.groups
    assert plan is not None and plan.bis_judge is not None and plan.start is not None
    assert sorted(g.value for g in plan.order) == sorted(g.value for g in VARIETY_GROUPS)
    assert len(plan.rings) == 2  # "in Rings 1 & 2": two group rings, which the model treats as one
    assert all(j in prog.show.judges for j in prog.show.group_judges.values())
    assert all(e.breed is not None for e in prog.show.events)
    assert prog.show.closing_time is not None and prog.show.closing_time > plan.start


def test_conformation_entries_are_the_breed_entries(parsed):
    for (file, day), conformation in {
        (JANESVILLE, "SATURDAY"): 745,
        (MEMORIAL, "SATURDAY"): 833,
        (CLACKAMAS, "SATURDAY"): 950,
    }.items():
        pd = parsed[(file, day)]
        assert sum(e.entries for e in pd.program.show.events) == conformation
        assert ("conformation entries", conformation, conformation) in pd.report.checks


def test_a_breakdown_wrapped_to_the_next_line_is_read(parsed):
    (welsh,) = [
        e for e in parsed[(JANESVILLE, "SATURDAY")].program.show.events if e.name == "Spaniels (Welsh Springer)"
    ]
    assert welsh.entries == 61 and welsh.counts is not None
    assert (welsh.counts.class_dogs, welsh.counts.class_bitches) == (12, 11)
    assert (welsh.counts.bob_dogs, welsh.counts.bob_bitches) == (14, 18)


def test_non_regular_classes_after_best_of_breed_count(parsed):
    # "12 Siberian Huskies ....2-3-3/3-1br": a brace is a non-regular class; the index counts its two dogs
    (huskies,) = [e for e in parsed[(MEMORIAL, "FRIDAY")].program.show.events if e.name == "Siberian Huskies"]
    assert huskies.entries == 12 and huskies.counts is not None and huskies.counts.nonregular == 1


def test_a_judge_printed_two_ways_is_one_judge(parsed):
    assert judge_key("JOE WALTON") == judge_key("MR. JOE C WALTON") == judge_key("Mr. Joe C Walton")
    show = parsed[(MT_BACHELOR, "SATURDAY")].program.show
    waltons = [j for j in show.judges if "Walton" in j.name]
    assert [j.name for j in waltons] == ["Mr. Joe C Walton"]  # as the judges list prints him
    assert show.judge_load(waltons[0]) == 127 - 6  # his day less the 6 juniors
    assert ("Mr. Joe C Walton total dogs", 127, 127) in parsed[(MT_BACHELOR, "SATURDAY")].report.checks


def test_other_competitions_and_specialty_rings_are_left_out(parsed):
    pd = parsed[(CLACKAMAS, "FRIDAY")]
    names = {e.name for e in pd.program.show.events}
    assert not any("Showmanship" in n or "Puppy" in n or "Utility" in n or "Rally" in n for n in names)
    assert any("ring 5: 1:00 PM – MINIATURE PINSCHER" in x for x in pd.report.not_kept)
    assert any("Beginner Puppy" in x for x in pd.report.not_kept)


def test_unpublished_group_order_is_the_order_groups_become_ready(parsed):
    prog = parsed[(JANESVILLE, "SATURDAY")].program
    assert prog.groups is not None and prog.groups.start == TimeOfDay.at(13, 45)
    assert readiness_order(prog) == prog.groups.order
    timeline = prog.group_timeline()
    assert timeline is not None
    ready = [s.ready for s in timeline.groups]
    assert ready == sorted(ready)
    assert any("group order" in n for n in parsed[(JANESVILLE, "SATURDAY")].report.notes)
    assert set(prog.groups.order) == set(VARIETY_GROUPS) - {Group.MISCELLANEOUS}


def test_show_hours_set_the_closing_time(parsed):
    assert parsed[(JANESVILLE, "SATURDAY")].program.show.closing_time == TimeOfDay.at(18)
    assert parsed[(MEMORIAL, "MONDAY")].program.show.closing_time == TimeOfDay.at(19)
    assert parsed[(CLACKAMAS, "SUNDAY")].program.show.closing_time == TimeOfDay.at(20)


def test_csv_round_trip(parsed, tmp_path):
    p0 = parsed[(MEMORIAL, "SUNDAY")].program
    write_program(p0, tmp_path)
    p1 = read_program(tmp_path)

    def sig(p):
        return sorted(
            (sb.ring.number, sb.judge.name, sb.start, tuple((e.name, e.entries, e.counts) for e in sb.block.events))
            for sb in p.blocks
        )

    assert sig(p0) == sig(p1)
    assert p1.groups is not None and p1.groups.order == p0.groups.order
