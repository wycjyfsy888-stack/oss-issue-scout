"""Unit tests (using local mock JSON data) and live repository smoke test for scout.py."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import scout

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "mock_issues.json"


@pytest.fixture
def mock_dataset() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def ref_time(mock_dataset: dict) -> datetime:
    dt = scout.parse_github_datetime(mock_dataset["reference_time"])
    assert dt is not None
    return dt


class TestFilteringLogic:
    """Verify filtering rules: only Open issues without active PRs are kept."""

    def test_excludes_closed_prs_and_active_linked_prs(
        self, mock_dataset: dict, ref_time: datetime
    ) -> None:
        timelines: dict[str, list[dict]] = mock_dataset["timelines"]

        def mock_has_active_pr(issue: dict) -> bool:
            events = timelines.get(str(issue["number"]), [])
            return scout.has_active_pr_in_timeline(events)

        ranked = scout.filter_and_rank_issues(
            mock_dataset["issues"],
            repo=mock_dataset["repo"],
            reference_time=ref_time,
            has_active_pr_fn=mock_has_active_pr,
        )
        kept_numbers = [item.number for item in ranked]

        # 201 is closed, 202 is a PR itself, 203 is linked to an open PR (#999)
        assert 201 not in kept_numbers
        assert 202 not in kept_numbers
        assert 203 not in kept_numbers

        # 106 had a closed/abandoned PR (#888), so it MUST still be kept
        assert 106 in kept_numbers
        assert set(kept_numbers) == {101, 102, 103, 104, 105, 106}

    def test_open_pr_body_fallback_reference_extraction(self) -> None:
        open_prs = [
            {"state": "open", "title": "Fix bug #310", "body": "Closes gh-311 and other/repo#999"},
            {
                "state": "open",
                "title": "Update docs",
                "body": "Resolves https://github.com/networkx/networkx/issues/312",
            },
            {"state": "closed", "title": "Old PR #313", "body": "Fixes #313"},
        ]
        refs = scout.extract_referenced_issues_from_open_prs(open_prs, repo="networkx/networkx")
        assert refs == {310, 311, 312}
        assert 999 not in refs  # belongs to other/repo
        assert 313 not in refs  # closed PR


class TestScoringAndRanking:
    """Verify every scoring dimension and overall descending sort order."""

    def test_exact_scores_and_ranking_on_mock_json(
        self, mock_dataset: dict, ref_time: datetime
    ) -> None:
        timelines: dict[str, list[dict]] = mock_dataset["timelines"]

        ranked = scout.filter_and_rank_issues(
            mock_dataset["issues"],
            repo=mock_dataset["repo"],
            reference_time=ref_time,
            has_active_pr_fn=lambda issue: scout.has_active_pr_in_timeline(
                timelines.get(str(issue["number"]), [])
            ),
        )
        scores_by_num = {item.number: item.score for item in ranked}

        # #101: Good First Issue (30) + bug (20) + 5 comments (15) + code block (20) + <=7d (20) = 105
        assert scores_by_num[101] == 105

        # #102: Easy to Fix (25) + 15 comments boundary (15) + REPL code block (20) + <=30d (15) = 75
        assert scores_by_num[102] == 75

        # #106: Good First Issue (30) + 4 comments (15) + no code (0) + <=180d (5) = 50
        assert scores_by_num[106] == 50

        # #103: 'type: Bug fix' (20) + 2 comments boundary (15) + inline backtick only (0) + <=90d (10) = 45
        assert scores_by_num[103] == 45

        # #105: bug (20) + 28 comments (>15 -> 0) + no code (0) + <=180d (5) = 25
        assert scores_by_num[105] == 25

        # #104: enhancement (0) + 1 comment (<2 -> 0) + no code (0) + >180d (0) = 0
        assert scores_by_num[104] == 0

        # Verify strict descending rank order
        assert [item.number for item in ranked] == [101, 102, 106, 103, 105, 104]

    @pytest.mark.parametrize(
        ("comment_count", "expected_bonus"),
        [
            (0, 0),
            (1, 0),
            (2, scout.SCORE_COMMENT_SWEET_SPOT),
            (8, scout.SCORE_COMMENT_SWEET_SPOT),
            (15, scout.SCORE_COMMENT_SWEET_SPOT),
            (16, 0),
            (50, 0),
        ],
    )
    def test_comment_count_boundaries(self, comment_count: int, expected_bonus: int) -> None:
        base_issue = {
            "number": 1,
            "title": "Sample issue",
            "state": "open",
            "labels": [],
            "comments": comment_count,
            "updated_at": "2020-01-01T00:00:00Z",
            "body": "Plain text without code blocks.",
        }
        ref = datetime(2026, 12, 12, tzinfo=UTC)
        scored = scout.score_issue(base_issue, repo="sympy/sympy", reference_time=ref)
        assert scored.score == expected_bonus

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("```python\nimport sympy\n```", True),
            ("~~~\nx = 1\n~~~", True),
            ("Steps:\n>>> from networkx import Graph", True),
            ("Intro paragraph\n\n    G = nx.Graph()\n    G.add_edge(1, 2)", True),
            ("Only inline `nx.Graph()` code span.", False),
            ("- Top bullet\n    - Nested bullet list should not count as code", False),
            ("", False),
        ],
    )
    def test_code_block_detection(self, body: str, expected: bool) -> None:
        assert scout.detect_code_block(body) is expected


class TestAuthAndMarkdownExport:
    """Verify GITHUB_TOKEN priority, anonymous fallback headers, and shortlist.md export."""

    def test_github_token_env_and_anonymous_headers(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_test_secret_token")
        authed_client = scout.GitHubClient()
        assert authed_client.build_headers()["Authorization"] == "Bearer ghp_test_secret_token"

        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        anon_client = scout.GitHubClient()
        assert "Authorization" not in anon_client.build_headers()

    def test_export_shortlist_markdown_contains_all_required_fields(
        self, mock_dataset: dict, ref_time: datetime, tmp_path: Path
    ) -> None:
        ranked = scout.filter_and_rank_issues(
            mock_dataset["issues"][:2],
            repo="networkx/networkx",
            reference_time=ref_time,
        )
        out_path = tmp_path / "shortlist.md"
        scout.export_shortlist(
            ranked,
            output_path=out_path,
            repos=["networkx/networkx", "sympy/sympy"],
            generated_at=ref_time,
        )

        content = out_path.read_text(encoding="utf-8")
        assert out_path.exists()
        assert "https://github.com/networkx/networkx/issues/101" in content
        assert "nx.shortest_path raises KeyError on empty weighted MultiDiGraph" in content
        assert "`Good First Issue`" in content
        assert "`bug`" in content
        assert "**推荐理由**" in content
        assert "**一句话摘要**" in content
        # Template comment and header should be stripped from the one-line summary
        assert "Issue template comment" not in content
        assert "Calling `nx.shortest_path` on an empty weighted MultiDiGraph" in content

    def test_cli_main_default_and_custom_repos(
        self, mock_dataset: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        called_repos: list[str] = []

        def fake_fetch_open_issues(self: scout.GitHubClient, repo: str, per_page: int = 50, page: int = 1) -> list[dict]:
            called_repos.append(repo)
            return mock_dataset["issues"]

        def fake_fetch_timeline(self: scout.GitHubClient, repo: str, issue_number: int) -> list[dict]:
            return mock_dataset["timelines"].get(str(issue_number), [])

        monkeypatch.setattr(scout.GitHubClient, "fetch_open_issues", fake_fetch_open_issues)
        monkeypatch.setattr(scout.GitHubClient, "fetch_issue_timeline", fake_fetch_timeline)

        out_file = tmp_path / "cli_shortlist.md"
        exit_code = scout.main(["--limit", "3", "--output", str(out_file)])
        assert exit_code == 0
        assert called_repos == ["networkx/networkx", "sympy/sympy"]
        assert out_file.exists()


class TestEnhancedScreeningFeatures:
    """Verify opt-in enhancements: assignee exclusion, extended labels, and restricted-repo filter."""

    def test_exclude_assigned_and_exclude_numbers(self, ref_time: datetime) -> None:
        items = [
            {
                "number": 10,
                "title": "Unassigned bug",
                "state": "open",
                "assignees": [],
                "labels": [{"name": "bug"}],
                "comments": 3,
                "updated_at": "2026-12-10T00:00:00Z",
                "body": "```python\nx = 1\n```",
            },
            {
                "number": 11,
                "title": "Already assigned bug",
                "state": "open",
                "assignees": [{"login": "someone"}],
                "labels": [{"name": "bug"}],
                "comments": 3,
                "updated_at": "2026-12-11T00:00:00Z",
                "body": "```python\nx = 1\n```",
            },
            {
                "number": 12,
                "title": "Already excluded issue",
                "state": "open",
                "assignees": [],
                "labels": [{"name": "good first issue"}],
                "comments": 4,
                "updated_at": "2026-12-11T00:00:00Z",
                "body": "```python\nx = 1\n```",
            },
        ]
        ranked = scout.filter_and_rank_issues(
            items,
            repo="pydata/xarray",
            reference_time=ref_time,
            exclude_assigned=True,
            exclude_numbers={12},
        )
        assert [i.number for i in ranked] == [10]

    def test_extended_signals_score_docs_and_help_wanted(self, ref_time: datetime) -> None:
        issue = {
            "number": 42,
            "title": "Add docstring example",
            "state": "open",
            "labels": [{"name": "topic-documentation"}, {"name": "contrib-help-wanted"}],
            "comments": 0,
            "updated_at": "2020-01-01T00:00:00Z",
            "body": "Plain text.",
        }
        legacy = scout.score_issue(issue, repo="pydata/xarray", reference_time=ref_time)
        enhanced = scout.score_issue(
            issue,
            repo="pydata/xarray",
            reference_time=ref_time,
            extended_signals=True,
        )
        assert legacy.score == 0
        assert enhanced.score == scout.SCORE_DOCS_LABEL + scout.SCORE_HELP_WANTED

    def test_repo_accepts_external_prs_heuristic(self) -> None:
        restricted = [
            {"author_association": "MEMBER", "user": {"login": "m1"}},
            {"author_association": "COLLABORATOR", "user": {"login": "c1"}},
            {"author_association": "MEMBER", "user": {"login": "m2"}},
            {"author_association": "COLLABORATOR", "user": {"login": "c2"}},
            {"author_association": "MEMBER", "user": {"login": "m3"}},
        ]
        open_repo = [
            {"author_association": "MEMBER", "user": {"login": "m1"}},
            {"author_association": "CONTRIBUTOR", "user": {"login": "ext1"}},
            {"author_association": "MEMBER", "user": {"login": "m2"}},
            {"author_association": "MEMBER", "user": {"login": "m3"}},
            {"author_association": "MEMBER", "user": {"login": "m4"}},
        ]
        too_few = [{"author_association": "MEMBER", "user": {"login": "m1"}}]
        assert scout.repo_accepts_external_prs(restricted) is False
        assert scout.repo_accepts_external_prs(open_repo) is True
        assert scout.repo_accepts_external_prs(too_few) is True

    def test_extended_signals_penalize_meta_and_env_noise(self, ref_time: datetime) -> None:
        roadmap = {
            "number": 678,
            "title": "🚀 Roadmap",
            "state": "open",
            "labels": [],
            "comments": 5,
            "updated_at": "2026-12-10T00:00:00Z",
            "body": "Tracking roadmap items.",
        }
        wsl_bug = {
            "number": 6678,
            "title": "Matplotlib crash in Win10 WSL environment",
            "state": "open",
            "labels": [{"name": "type: bug"}, {"name": "platform: windows"}],
            "comments": 3,
            "updated_at": "2026-12-10T00:00:00Z",
            "body": "```python\nimport matplotlib\n```",
        }
        core_bug = {
            "number": 7034,
            "title": "Edge-case rounding bug in numerical transform",
            "state": "open",
            "labels": [{"name": "bug"}],
            "comments": 3,
            "updated_at": "2026-12-10T00:00:00Z",
            "body": "```python\nx = 1\n```",
        }
        # Legacy mode unchanged
        assert scout.score_issue(roadmap, reference_time=ref_time).score == 35
        # Extended mode demotes roadmap and WSL/Windows noise below clean core bug
        s_road = scout.score_issue(roadmap, reference_time=ref_time, extended_signals=True)
        s_wsl = scout.score_issue(wsl_bug, reference_time=ref_time, extended_signals=True)
        s_core = scout.score_issue(core_bug, reference_time=ref_time, extended_signals=True)
        assert s_road.score == 0
        assert s_core.score > s_wsl.score

    def test_summary_skips_bare_urls_bold_boilerplate_and_version_lines(self) -> None:
        body = (
            "**Title**\n\n"
            "https://github.com/numpy/numpy/issues/15520\n\n"
            "pytest version: 7.0.0\n\n"
            "Actual concise description of the regression in collection."
        )
        summary = scout.extract_one_line_summary("Fallback title", body)
        assert summary == "Actual concise description of the regression in collection."

    def test_scout_repositories_continue_on_error_isolates_single_repo_failure(
        self, ref_time: datetime
    ) -> None:
        class FlakyClient(scout.GitHubClient):
            def fetch_open_issues(self, repo: str, per_page: int = 40, page: int = 1) -> list[dict]:
                if repo == "broken/repo":
                    raise RuntimeError("Network error contacting GitHub API: timed out")
                return [
                    {
                        "number": 7,
                        "title": "Clean issue",
                        "state": "open",
                        "labels": [{"name": "bug"}],
                        "comments": 2,
                        "updated_at": "2026-12-10T00:00:00Z",
                        "body": "```python\nassert True\n```",
                    }
                ]

            def fetch_issue_timeline(self, repo: str, issue_number: int) -> list[dict]:
                return []

        results = scout.scout_repositories(
            repos=["broken/repo", "good/repo"],
            per_repo_limit=2,
            client=FlakyClient(token="dummy"),
            reference_time=ref_time,
            continue_on_error=True,
        )
        assert len(results) == 1
        assert results[0].repo == "good/repo"

        with pytest.raises(RuntimeError):
            scout.scout_repositories(
                repos=["broken/repo"],
                per_repo_limit=2,
                client=FlakyClient(token="dummy"),
                reference_time=ref_time,
                continue_on_error=True,
            )

    def test_scout_repositories_exclude_by_repo_is_case_insensitive(
        self, ref_time: datetime
    ) -> None:
        class MixedCaseClient(scout.GitHubClient):
            def fetch_open_issues(self, repo: str, per_page: int = 40, page: int = 1) -> list[dict]:
                return [
                    {
                        "number": 101,
                        "title": "Muted issue",
                        "state": "open",
                        "labels": [{"name": "bug"}],
                        "comments": 3,
                        "updated_at": "2026-12-10T00:00:00Z",
                        "body": "```python\nx = 1\n```",
                    },
                    {
                        "number": 102,
                        "title": "Kept issue",
                        "state": "open",
                        "labels": [{"name": "bug"}],
                        "comments": 3,
                        "updated_at": "2026-12-10T00:00:00Z",
                        "body": "```python\nx = 2\n```",
                    },
                ]

            def fetch_issue_timeline(self, repo: str, issue_number: int) -> list[dict]:
                return []

        results = scout.scout_repositories(
            repos=["Textualize/rich"],
            per_repo_limit=5,
            client=MixedCaseClient(token="dummy"),
            reference_time=ref_time,
            exclude_by_repo={"textualize/rich": {101}},
        )
        assert [item.number for item in results] == [102]


class TestLiveSmoke:
    """Lightweight live smoke test against default GitHub repositories (top 5 per repo)."""

    def test_live_smoke_default_repos_top_5(self, tmp_path: Path) -> None:
        client = scout.GitHubClient()
        per_repo_results: dict[str, list[scout.ScoredIssue]] = {}

        for repo in scout.DEFAULT_REPOS:
            items = scout.scout_repository(client=client, repo=repo, limit=5)
            assert len(items) <= 5
            assert len(items) >= 1, f"Expected at least 1 open issue from {repo}"
            for issue in items:
                assert issue.repo == repo
                assert issue.url.startswith(f"https://github.com/{repo}/issues/")
                assert issue.title
                assert issue.reasons
                assert issue.summary
            per_repo_results[repo] = items

        combined = [item for group in per_repo_results.values() for item in group]
        combined.sort(key=lambda x: (x.score, x.updated_timestamp, x.number), reverse=True)

        out_md = tmp_path / "shortlist.md"
        scout.export_shortlist(combined, output_path=out_md, repos=scout.DEFAULT_REPOS)
        rendered = out_md.read_text(encoding="utf-8")
        assert "**Issue 链接**" in rendered
        assert "**一句话摘要**" in rendered
