"""The figures report and the baseline, from the saved results: complete, and true to the data."""

import html
import re

import pytest

from optdog.analysis import baseline, figures
from optdog.domain import Duration
from optdog.io.csv_dataset import CsvDataset
from optdog.params import ShowParameters
from optdog.sources import solved_day
from optdog.validate import validate

DATA = CsvDataset()


def test_figures_page_covers_every_day_and_states_the_data():
    p = ShowParameters()
    page = figures.render(p)
    days = figures.collect(p)
    assert page.startswith("<!doctype html>") and "http" not in page  # one file, works offline
    assert len(days) == len(DATA.program_keys())
    assert all(html.escape(d.label, quote=True) in page for d in days)  # e.g. "Coeur d&#x27;Alene"
    short = sum(x < p.short_block_dogs for d in days for x in d.solver.sizes)
    assert "Short blocks: " in page and f"{short} of {sum(len(d.solver.sizes) for d in days)} in 3c" in page
    assert all(page.count(f"var(--s-{k})") >= len(days) for k in ("published", "greedy", "solver"))


def test_saved_schedules_are_valid_and_never_beat_the_bound():
    p = ShowParameters()
    for key in DATA.program_keys():
        d = solved_day(DATA, DATA, DATA, key)
        for res in d.results.values():
            v = validate(res.program, p)
            assert {x.code for x in v.violations} <= {"V1"}, [str(x) for x in v.violations]
            assert v.timeline.finish.minutes == pytest.approx(res.finish.minutes, abs=0.1)
            assert res.finish >= d.bound.value - Duration(1e-6)


def test_every_published_program_is_well_formed():
    # H5, H10, H11 and H12's start check the program's structure, not a judgment call: every parser
    # and every superintendent's program should pass them
    p = ShowParameters()
    for key in DATA.program_keys():
        d = solved_day(DATA, DATA, DATA, key)
        found = validate(d.human, p).violations
        bad = [v for v in found if v.code in {"H5", "H10", "H11"} or "before judging" in v.message]
        assert not bad, (str(key), [str(v) for v in bad])


def test_baseline_reports_every_day_from_saved_results():
    text = baseline.render()
    assert len(re.findall(r"^\| 20", text, flags=re.M)) == len(DATA.program_keys())
