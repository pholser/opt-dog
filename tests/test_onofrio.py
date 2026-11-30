"""The Onofrio parser, on the programs in data/raw/onofrio."""

import csv
from pathlib import Path

import pytest

from optdog.domain import VARIETY_GROUPS, TimeOfDay
from optdog.ingest.onofrio import OnofrioParser, _closing_times
from optdog.io.program_csv import read_program, write_program

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "onofrio"


def _manifest():
    with open(RAW / "manifest.csv", newline="") as f:
        return [r for r in csv.DictReader(f) if r["include"] == "1"]


@pytest.fixture(scope="module")
def parsed():
    parser = OnofrioParser()
    return {(f, pd.report.day): pd for f in {r["file"] for r in _manifest()} for pd in parser.parse(RAW / f)}


def _day(parsed, file, day):
    return parsed[(file, day)]


def test_each_all_breed_day_in_a_file_is_parsed_and_nothing_else(parsed):
    # Friday at Conroe has only specialties and group shows, and Friday at Council Bluffs only a
    # Boxer specialty: neither is an all-breed show
    assert sorted(parsed) == sorted((r["file"], r["day"]) for r in _manifest())


@pytest.mark.parametrize("row", _manifest(), ids=lambda r: f"{r['file']}-{r['day']}")
def test_the_programs_own_figures_agree_with_the_parse(parsed, row):
    pd = _day(parsed, row["file"], row["day"])
    assert not pd.report.failed_checks, pd.report.failed_checks
    assert not pd.report.unknown_breeds and not pd.report.index_mismatches and not pd.report.unparsed
    checks = {c[0] for c in pd.report.checks}
    assert {f"{j.name} total dogs" for j in pd.program.show.judges} <= checks
    assert {"entries (all but rally)", "breed index rows matching listings (by ring and time)"} <= checks


@pytest.mark.parametrize("row", _manifest(), ids=lambda r: f"{r['file']}-{r['day']}")
def test_the_day_is_complete(parsed, row):
    prog = _day(parsed, row["file"], row["day"]).program
    plan = prog.groups
    assert plan is not None and plan.bis_judge is not None and plan.start is not None
    assert sorted(g.value for g in plan.order) == sorted(g.value for g in VARIETY_GROUPS)
    assert len(plan.rings) == 1
    assert all(j in prog.show.judges for j in prog.show.group_judges.values())
    assert all(e.breed is not None for e in prog.show.events)
    assert all(e.counts is not None and e.counts.total == e.entries for e in prog.show.events)
    assert prog.show.closing_time is not None and prog.show.closing_time > plan.start


def test_the_total_entry_is_everything_listed_but_rally(parsed):
    # Council Bluffs: breeds and juniors. Conroe: breeds, juniors, obedience and the
    # Leonberger specialty's sweepstakes; rally's entries are stated apart
    for (file, day), (breeds, total) in {("xcob126jp.pdf", "SATURDAY"): (672, 698),
                                         ("xcnr126jp.pdf", "SATURDAY"): (1139, 1280)}.items():
        pd = _day(parsed, file, day)
        assert sum(e.entries for e in pd.program.show.events) == breeds
        assert ("entries (all but rally)", total, total) in pd.report.checks
    assert ("rally entries", 90, 90) in _day(parsed, "xcnr126jp.pdf", "SATURDAY").report.checks


def test_concurrent_specialties_are_other_shows(parsed):
    pd = _day(parsed, "xcob126jp.pdf", "SATURDAY")
    events = pd.program.show.events
    assert [e.entries for e in events if e.name == "Afghan Hounds"] == [21]  # not the specialty's 22
    assert [e.entries for e in events if e.name == "Boxers"] == [28]
    hyer = [sb for sb in pd.program.blocks if sb.judge.name == "Mr Fred Hyer"]
    assert max(sb.start for sb in hyer) == TimeOfDay.at(10, 40)  # he judges the Afghan specialty after lunch
    assert any("AFGHAN HOUND CLUB OF OMAHA" in x and "ring 7 from 12:40 PM" in x and "Mr Fred Hyer" in x
               for x in pd.report.not_kept)


def test_a_designated_specialty_is_kept_as_the_breed_judging(parsed):
    pd = _day(parsed, "xcnr126jp.pdf", "SATURDAY")
    leos = [e for e in pd.program.show.events if e.name == "Leonbergers"]
    assert [e.entries for e in leos] == [9]  # the sweepstakes' 3 are not kept
    assert any("Leonberger Club of Texas" in n for n in pd.report.notes)


def test_a_judges_count_covers_their_juniors_and_is_per_competition(parsed):
    checks = _day(parsed, "xcob126jp.pdf", "SATURDAY").report.checks
    assert ("Mrs Nancy J Eilks total dogs", 121, 121) in checks  # 26 juniors in ring 6, then breeds in rings 6 and 2
    assert ("Ms Bridget Brown total dogs", 13, 13) in checks
    assert ("Ms Bridget Brown total dogs (4-6 Month Beginner Puppy)", 30, 30) in checks


def test_the_breakdown_leaves_out_non_regular_classes(parsed):
    (labs,) = [e for e in _day(parsed, "xcnr126jp.pdf", "SATURDAY").program.show.events
               if e.name == "Retrievers (Labrador)"]
    assert labs.entries == 31 and labs.counts is not None
    assert (labs.counts.class_dogs, labs.counts.class_bitches, labs.counts.nonregular) == (12, 11, 1)


def test_a_lunch_without_a_time_is_left_to_imputation(parsed):
    pd = _day(parsed, "xcob126jp.pdf", "SATURDAY")
    assert not pd.program.breaks  # every lunch is "MR X GOES TO LUNCH"
    assert any("lunch stated without a time" in n for n in pd.report.notes)
    sunday = _day(parsed, "xcnr126jp.pdf", "SUNDAY").program
    assert sunday.breaks and all(b.length is not None for b in sunday.breaks)


def test_show_hours_on_the_cover_set_each_days_closing_time():
    hours = _closing_times(["FRIDAY SHOW HOURS: 6:00 am to 9:00 pm",
                            "SATURDAY - MONDAY SHOW HOURS: 6:00 am - 8:00 pm"])
    assert hours["FRIDAY"] == TimeOfDay.at(21)
    assert hours["SATURDAY"] == hours["SUNDAY"] == hours["MONDAY"] == TimeOfDay.at(20)
    assert "TUESDAY" not in hours
    assert _closing_times(["SHOW HOURS - 6:00 am to 6:00 pm"])["SUNDAY"] == TimeOfDay.at(18)


def test_judges_are_named_as_the_judges_list_prints_them(parsed):
    names = {j.name for j in _day(parsed, "xcnr126jp.pdf", "SATURDAY").program.show.judges}
    assert {"Dana P Cline", "Mrs Pamela B Peat", "Ms Pamela S Lambie"} <= names


def test_csv_round_trip(parsed, tmp_path):
    p0 = _day(parsed, "xcob126jp.pdf", "SUNDAY").program
    write_program(p0, tmp_path)
    p1 = read_program(tmp_path)

    def sig(p):
        return sorted((sb.ring.number, sb.judge.name, sb.start, tuple((e.name, e.entries, e.counts) for e in sb.block.events))
                      for sb in p.blocks)

    assert sig(p0) == sig(p1)
    assert p1.show.closing_time == TimeOfDay.at(18)
