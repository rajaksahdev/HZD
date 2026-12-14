"""Stage 43: the final report's score tables are the scoreboard's, not typed by hand."""

import copy

import pytest

from scripts import report_tables as rt


def test_the_report_holds_the_tables_made_from_the_scoreboard():
    report = rt.REPORT.read_text(encoding="utf-8")
    assert rt.block_in(report) == rt.tables(
        rt.load()
    ), "docs/report_plan2.md is out of date: python -m scripts.report_tables --write"


def test_every_pooled_number_is_in_the_table():
    board = rt.load()
    table = rt.tables(board)
    for methods in board["pooled"].values():
        for d in methods.values():
            assert f"{d['hits']} of {d['scored']} | {rt.pct(d['pod'])}" in table


def test_a_changed_score_changes_the_table():
    board = rt.load()
    changed = copy.deepcopy(board)
    changed["pooled"]["flood"]["flood_v2"]["hits"] -= 1
    assert rt.tables(changed) != rt.tables(board)


def test_a_report_without_markers_is_refused(tmp_path):
    path = tmp_path / "r.md"
    path.write_text("# no tables here\n", encoding="utf-8")
    with pytest.raises(ValueError, match="markers"):
        rt.write(path)
    path.write_text(f"# r\n\n{rt.START}\nold\n{rt.END}\n\nafter\n", encoding="utf-8")
    rt.write(path)
    text = path.read_text(encoding="utf-8")
    assert "old" not in text and "after" in text and rt.block_in(text) == rt.tables(rt.load())
