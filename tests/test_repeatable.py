"""A deterministic solve repeats exactly: the same inputs, seed and limits give the same schedule."""

import os
import subprocess
import sys

# Solves one published day, stopped well short of proving anything, and prints its schedule. A search
# cut off early is where any dependence on Python's string hashing or on machine load would show.
SCRIPT = """
import hashlib
from optdog.io.csv_dataset import CsvDataset
from optdog.solve.cpsat import PlacementOptions, solve_packing
from optdog.sources import ShowKey, published_day

data = CsvDataset()
_, show = published_day(data, data, ShowKey("bradshaw", "2022-04-30-del-sur-kennel-club"))
res = solve_packing(show, None, PlacementOptions(time_limit={limit}, seed={seed}, deterministic=True))
blocks = sorted((sb.ring.number, sb.start.minutes, [e.name for e in sb.block.events]) for sb in res.program.blocks)
print(hashlib.sha1(repr((blocks, res.program.groups.order)).encode()).hexdigest())
"""


def _solve(hash_seed: int, seed: int = 0, limit: float = 1.0) -> subprocess.Popen:
    env = os.environ | {"PYTHONHASHSEED": str(hash_seed)}
    code = SCRIPT.format(limit=limit, seed=seed)
    return subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True)


def test_a_deterministic_solve_does_not_depend_on_hashing_or_load():
    # three at once: each competes with the others for the CPU, and each hashes strings differently
    runs = [_solve(h) for h in (0, 1, 2)]
    out = [p.communicate(timeout=600)[0].strip() for p in runs]
    assert all(p.returncode == 0 for p in runs)
    assert len(set(out)) == 1, out
