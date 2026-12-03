"""The generated OONI check-coverage page stays in step with the code.

Offline: reads only files in this repository.
"""

import ast
import os
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "Bruin/scripts/check_coverage"))

from build_check_grid import (  # noqa: E402
    DIMENSIONS,
    LEVEL_RANK,
    LIVE_DEFAULT,
    LIVE_EXPENSIVE_ONLY,
    VERDICT_LAYER,
    build_grid,
)
from render_coverage import CSV_PATH, DOC, render_csv, render_markdown  # noqa: E402


@pytest.fixture(scope="module")
def rows():
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        return build_grid(".")
    finally:
        os.chdir(cwd)


def test_page_and_csv_are_up_to_date(rows):
    for path, expected in ((DOC, render_markdown(rows)), (CSV_PATH, render_csv(rows))):
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            assert f.read() == expected, (
                f"{path} is out of date: run python Bruin/scripts/check_coverage/render_coverage.py"
            )


def test_every_cell_has_a_known_level(rows):
    assert rows
    for row in rows:
        for dim in DIMENSIONS:
            assert row[dim] in LEVEL_RANK, (row["asset"], dim, row[dim])


def test_named_assets_exist(rows):
    names = {r["asset"] for r in rows}
    for name in VERDICT_LAYER | LIVE_DEFAULT | LIVE_EXPENSIVE_ONLY:
        assert name in names, name


def test_verdict_layer_matches_safe_materialize():
    path = os.path.join(ROOT, "Bruin/scripts/safe_run/safe_materialize.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "OONI_VERDICT_LAYER_ASSETS" for t in node.targets
        ):
            assert ast.literal_eval(node.value) == VERDICT_LAYER
            return
    pytest.fail("OONI_VERDICT_LAYER_ASSETS not found in safe_materialize.py")
