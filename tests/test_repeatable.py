"""A deterministic solve repeats exactly: the same inputs, seed and limits give the same schedule."""

import os
import subprocess
import sys

import pytest

# Solves one published day, stopped short of proving everything, and prints its schedule. A search cut
# off early is where any dependence on Python's string hashing, on machine load or on the timing of
# CP-SAT's workers would show.
SCRIPT = """
import hashlib
from optdog.io.csv_dataset import CsvDataset
from optdog.solve.cpsat import PlacementOptions, solve_packing
from optdog.sources import ShowKey, published_day

data = CsvDataset()
_, show = published_day(data, data, ShowKey({src!r}, {day!r}))
o = PlacementOptions(time_limit={limit}, idle_time_limit={tail}, conflict_time_limit={tail}, deterministic=True)
res = solve_packing(show, None, o)
blocks = sorted((sb.ring.number, sb.start.minutes, [e.name for e in sb.block.events]) for sb in res.program.blocks)
print(hashlib.sha1(repr((blocks, res.program.groups.order)).encode()).hexdigest())
"""


def _at_once(src: str, day: str, limit: float, tail: float | None, n: int = 3) -> list[str]:
    # each competes with the others for the CPU, and each hashes strings differently
    code = SCRIPT.format(src=src, day=day, limit=limit, tail=tail)
    runs = [
        subprocess.Popen(
            [sys.executable, "-c", code],
            env=os.environ | {"PYTHONHASHSEED": str(h)},
            stdout=subprocess.PIPE,
            text=True,
        )
        for h in range(n)
    ]
    out = [p.communicate(timeout=3600)[0].strip() for p in runs]
    assert all(p.returncode == 0 for p in runs)
    return out


def test_a_deterministic_solve_does_not_depend_on_hashing_or_load():
    # fails without the fixed constraint order in cpsat.py
    out = _at_once("bradshaw", "2022-04-30-del-sur-kennel-club", 1.0, None)
    assert len(set(out)) == 1, out


@pytest.mark.skipif(not os.environ.get("OPTDOG_SLOW"), reason="about 15 minutes; set OPTDOG_SLOW=1")
def test_a_deterministic_solve_does_not_depend_on_worker_timing():
    # with CP-SAT's clause sharing on, the structure phase stops on its limit at an objective it reaches with
    # more than one solution, and which one it returns depends on the workers' timing: four runs at once gave
    # four different results, twice; with sharing off, all eight matched. (Three at once agreed once, so a
    # single pass of this test proves little.)
    out = _at_once("baray", "2025-08-23-mt-bachelor-kennel-club", 60.0, 2.0, n=4)
    assert len(set(out)) == 1, out
