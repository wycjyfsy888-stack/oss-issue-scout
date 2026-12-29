"""Unit tests for the live HTML board renderer."""

from __future__ import annotations

from datetime import UTC, datetime

from generate_board import render_board_html
from scout import ScoredIssue


def test_render_board_html_escapes_and_renders_cards() -> None:
    issues = [
        ScoredIssue(
            repo="pydata/xarray",
            number=9869,
            title="DOC: add <assignment> warning",
            url="https://github.com/pydata/xarray/issues/9869",
            labels=("documentation", "good first issue"),
            score=75,
            comments=4,
            has_code_block=True,
            reasons=("good first issue (+30)", "code block (+20)"),
            summary="Clarify sel/isel assignment semantics.",
            updated_at="2026-12-29T00:00:00Z",
            updated_timestamp=1798502400.0,
        )
    ]
    doc = render_board_html(
        issues,
        repos=["pydata/xarray", "networkx/networkx"],
        generated_at=datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
    )
    assert "oss-issue-scout" in doc
    assert "pydata/xarray#9869" in doc
    assert "DOC: add &lt;assignment&gt; warning" in doc
    assert "Score 75" in doc
    assert "2026-12-29 12:00 UTC" in doc
