#!/usr/bin/env python3
"""oss-issue-scout: Lightweight CLI tool to discover high-merge-probability GitHub issues."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_REPOS: tuple[str, ...] = ("networkx/networkx", "sympy/sympy")
CURATED_PURE_PYTHON_REPOS: tuple[str, ...] = (
    "networkx/networkx",
    "sympy/sympy",
    "pydata/xarray",
    "optuna/optuna",
    "pytest-dev/pytest",
    "Textualize/rich",
    "fastapi/typer",
    "encode/httpx",
)
GITHUB_API_BASE = "https://api.github.com"

# Scoring weights
SCORE_GOOD_FIRST_ISSUE = 30
SCORE_EASY_TO_FIX = 25
SCORE_BUG_LABEL = 20
SCORE_DOCS_LABEL = 15
SCORE_HELP_WANTED = 15
SCORE_COMMENT_SWEET_SPOT = 15  # 2 <= comments <= 15
SCORE_CODE_BLOCK = 20
PENALTY_META_ISSUE = -35
PENALTY_ENV_SPECIFIC = -20

META_ISSUE_TITLE_PATTERNS: tuple[str, ...] = (
    r"\broadmap\b",
    r"\btracking issue\b",
    r"\brelease checklist\b",
    r"(?:^|\s)\[?meta\]?(?::|\s|$)",
)
ENV_SPECIFIC_TITLE_PATTERNS: tuple[str, ...] = (
    r"\bwsl2?\b",
    r"\bwin(?:dows)?\s*1[01]\b",
    r"\bmacos\b",
    r"\bconda\s+env\b",
    r"\bdocker\b",
)
ENV_SPECIFIC_LABELS: frozenset[str] = frozenset(
    {"platform windows", "platform macos", "os windows", "os macos", "wsl"}
)

RECENCY_TIERS: tuple[tuple[float, int, str], ...] = (
    (7.0, 20, "近 7 天内活跃更新"),
    (30.0, 15, "近 30 天内有更新"),
    (90.0, 10, "近 90 天内有更新"),
    (180.0, 5, "近半年内有更新"),
)

BOILERPLATE_HEADERS: frozenset[str] = frozenset(
    {
        "describe the bug",
        "bug description",
        "description",
        "summary",
        "problem description",
        "steps to reproduce",
        "to reproduce",
        "reproduction",
        "code to reproduce",
        "minimal reproducible example",
        "expected behavior",
        "expected behaviour",
        "actual behavior",
        "actual behaviour",
        "current behavior",
        "environment",
        "system information",
        "version information",
        "additional context",
        "title",
        "bug report",
        "issue description",
    }
)


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub REST API call fails."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"GitHub API HTTP {status_code}: {message}")
        self.status_code = status_code


class RateLimitError(GitHubAPIError):
    """Raised when GitHub API rate limit is exceeded."""


@dataclass(frozen=True)
class ScoredIssue:
    """Evaluated open GitHub issue ready for ranking and Markdown export."""

    repo: str
    number: int
    title: str
    url: str
    labels: list[str]
    comments: int
    has_code_block: bool
    updated_at: str
    updated_timestamp: float
    score: int
    reasons: list[str]
    summary: str


def parse_github_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp returned by GitHub REST API into UTC datetime."""
    if not value or not value.strip():
        return None
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def extract_label_names(raw_labels: Sequence[object] | None) -> list[str]:
    """Extract clean label names from GitHub API label dicts or plain strings."""
    if not raw_labels:
        return []
    names: list[str] = []
    for item in raw_labels:
        if isinstance(item, dict):
            name = str(item.get("name", "")).strip()
        elif isinstance(item, str):
            name = item.strip()
        else:
            name = ""
        if name:
            names.append(name)
    return names


def normalize_label(label: str) -> str:
    """Normalize a label for case- and separator-insensitive matching."""
    lowered = re.sub(r"[-_/]+", " ", label.strip().lower())
    return re.sub(r"\s+", " ", lowered)


def detect_code_block(body: str | None) -> bool:
    """Return True if the Markdown body contains a reproduction code block."""
    if not body or not body.strip():
        return False

    # Fenced code blocks with ``` or ~~~ containing non-whitespace code
    for match in re.finditer(r"```(?:[^\n]*)\n([\s\S]*?)```|~~~(?:[^\n]*)\n([\s\S]*?)~~~", body):
        content = match.group(1) if match.group(1) is not None else match.group(2)
        if content and content.strip():
            return True

    # Single-line fenced block fallback such as ```x = 1```
    for match in re.finditer(r"```([^`\n]+)```|~~~([^~\n]+)~~~", body):
        content = match.group(1) if match.group(1) is not None else match.group(2)
        if content and content.strip():
            return True

    # Python interactive doctest / REPL snippet
    if re.search(r"(?:^|\n)\s*>>>\s+\S+", body):
        return True

    # 4-space or tab indented code block preceded by start-of-body or blank line (excluding nested lists)
    return bool(re.search(r"(?:^|\n\s*\n)(?: {4}|\t)(?![-*+]\s|\d+\.\s)\S+", body))


def extract_one_line_summary(title: str, body: str | None, max_len: int = 110) -> str:
    """Extract a concise one-line human-readable summary from issue body or title."""
    clean_title = re.sub(r"\s+", " ", (title or "").strip())

    if body and body.strip():
        text = re.sub(r"<!--[\s\S]*?-->", " ", body)
        text = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~", " ", text)

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if re.match(r"^#{1,6}\s+", line) or re.match(r"^[-*_]{3,}\s*$", line):
                continue
            if re.match(r"^!\[.*?\]\(.*?\)", line):
                continue
            if re.match(r"^[-*+]\s*\[[ xX]\]", line):
                continue
            if re.match(r"^(?:>>>|\.\.\.|Traceback \(most recent call last\)|File \")", line):
                continue
            if line.startswith("|") and line.endswith("|"):
                continue

            line = re.sub(r"^(?:>\s*|[-*+]\s+|\d+\.\s+)+", "", line).strip()
            line = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", line)
            line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
            line = re.sub(r"<[^>]+>", "", line)
            line = re.sub(r"\s+", " ", line).strip()

            stripped_emph = re.sub(r"^[`*_~]+|[`*_~]+$", "", line).strip()
            normalized_header = stripped_emph.lower().rstrip(":： ")
            if not stripped_emph or normalized_header in BOILERPLATE_HEADERS:
                continue
            if re.match(r"^https?://\S+$", stripped_emph, flags=re.IGNORECASE):
                continue
            if re.match(
                r"^(?:pytest|python|os|platform|pip|numpy|scipy|xarray|sympy|networkx|optuna)\s+version\s*[:：]\s*\S+$",
                stripped_emph,
                flags=re.IGNORECASE,
            ):
                continue
            if len(stripped_emph) < 8:
                continue

            return _truncate_one_line(line, max_len=max_len)

    if clean_title:
        return _truncate_one_line(clean_title, max_len=max_len)
    return "暂无摘要描述，请点击链接查看原 Issue。"


def _truncate_one_line(text: str, max_len: int = 110) -> str:
    """Truncate a single-line string cleanly at sentence boundary or max_len."""
    single = re.sub(r"\s+", " ", text).strip()
    if len(single) <= max_len:
        return single

    # Prefer cutting at an early sentence boundary if reasonably informative
    sentence_end = re.search(r"^(.{20," + str(max_len) + r"}?[。！？.!?])(?:\s|$)", single)
    if sentence_end:
        return sentence_end.group(1).strip()

    result = single[: max_len - 3].rstrip() + "..."
    if result.count("`") % 2 == 1:
        result += "`"
    return result


def is_open_non_pr_issue(issue: dict) -> bool:
    """Return True only if the item is an open GitHub Issue (not closed and not a PR)."""
    if str(issue.get("state", "")).lower() != "open":
        return False
    return not issue.get("pull_request")


def has_active_pr_in_timeline(timeline_events: Iterable[dict] | None) -> bool:
    """Inspect GitHub issue timeline events to see if any open Pull Request is linked."""
    if not timeline_events:
        return False

    for event in timeline_events:
        if not isinstance(event, dict):
            continue
        event_name = str(event.get("event", "")).lower()
        if event_name in {"cross-referenced", "connected"}:
            source = event.get("source") or {}
            src_issue = (source.get("issue") if isinstance(source, dict) else None) or {}
            if isinstance(src_issue, dict):
                is_pr = bool(src_issue.get("pull_request"))
                is_open = str(src_issue.get("state", "")).lower() == "open"
                if is_pr and is_open:
                    return True

            direct_pr = event.get("pull_request")
            if isinstance(direct_pr, dict) and str(direct_pr.get("state", "")).lower() == "open":
                return True

    return False


def has_inline_active_pr(issue: dict) -> bool:
    """Support pre-annotated mock fields (e.g. linked_prs / timeline_events / has_active_pr)."""
    if issue.get("has_active_pr") is True:
        return True

    linked_prs = issue.get("linked_prs")
    if isinstance(linked_prs, list):
        for pr in linked_prs:
            if isinstance(pr, dict) and str(pr.get("state", "")).lower() == "open":
                return True

    inline_timeline = issue.get("timeline_events")
    return isinstance(inline_timeline, list) and has_active_pr_in_timeline(inline_timeline)


def extract_referenced_issues_from_open_prs(open_prs: Iterable[dict], repo: str) -> set[int]:
    """Extract issue numbers referenced by open PR titles/bodies as a low-quota fallback."""
    referenced: set[int] = set()
    escaped_repo = re.escape(repo.strip())
    same_repo_hash_re = re.compile(r"(?<![A-Za-z0-9_/-])#(\d+)\b")
    qualified_hash_re = re.compile(rf"(?i)\b{escaped_repo}#(\d+)\b")
    issue_url_re = re.compile(rf"(?i)github\.com/{escaped_repo}/issues/(\d+)\b")
    gh_shorthand_re = re.compile(r"(?i)\bgh-(\d+)\b")

    for pr in open_prs:
        if not isinstance(pr, dict):
            continue
        if str(pr.get("state", "open")).lower() != "open":
            continue
        text = f"{pr.get('title') or ''}\n{pr.get('body') or ''}"
        for pattern in (same_repo_hash_re, qualified_hash_re, issue_url_re, gh_shorthand_re):
            for match in pattern.finditer(text):
                referenced.add(int(match.group(1)))

    return referenced


def is_assigned(issue: dict) -> bool:
    """Return True if the issue already has one or more assignees."""
    if issue.get("assignee"):
        return True
    assignees = issue.get("assignees")
    return isinstance(assignees, list) and len(assignees) > 0


def resolve_gh_cli_token() -> str:
    """Best-effort lookup of the local GitHub CLI token (in memory only)."""
    import shutil
    import subprocess

    gh = shutil.which("gh")
    if not gh:
        local_gh = Path(os.environ.get("LOCALAPPDATA", ""), "Programs", "gh", "bin", "gh.exe")
        if local_gh.is_file():
            gh = str(local_gh)
    if not gh:
        return ""
    try:
        res = subprocess.run(
            [gh, "auth", "token"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    return ""


def score_issue(
    issue: dict,
    repo: str = "",
    reference_time: datetime | None = None,
    *,
    extended_signals: bool = False,
) -> ScoredIssue:
    """Calculate recommendation score, human-readable reasons, and summary for an issue."""
    ref_time = reference_time or datetime.now(UTC)
    if ref_time.tzinfo is None:
        ref_time = ref_time.replace(tzinfo=UTC)

    labels = extract_label_names(issue.get("labels"))
    norm_labels = [normalize_label(lbl) for lbl in labels]

    score = 0
    reasons: list[str] = []

    if any("good first issue" in nl for nl in norm_labels):
        score += SCORE_GOOD_FIRST_ISSUE
        reasons.append(f"含 Good First Issue 标签 (+{SCORE_GOOD_FIRST_ISSUE})")

    if any("easy to fix" in nl or nl in {"easy", "easy fix"} for nl in norm_labels):
        score += SCORE_EASY_TO_FIX
        reasons.append(f"含 Easy to Fix 标签 (+{SCORE_EASY_TO_FIX})")

    if any(re.search(r"\bbug\b", nl) for nl in norm_labels):
        score += SCORE_BUG_LABEL
        reasons.append(f"含 bug 标签 (+{SCORE_BUG_LABEL})")

    if extended_signals:
        if any(
            nl in {"docs", "documentation"}
            or "documentation" in nl
            or "docstring" in nl
            for nl in norm_labels
        ):
            score += SCORE_DOCS_LABEL
            reasons.append(f"含文档/示例标签 (+{SCORE_DOCS_LABEL})")
        if any("help wanted" in nl for nl in norm_labels):
            score += SCORE_HELP_WANTED
            reasons.append(f"含 Help Wanted 标签 (+{SCORE_HELP_WANTED})")

        title_lower = str(issue.get("title") or "").lower()
        if any(re.search(pat, title_lower) for pat in META_ISSUE_TITLE_PATTERNS) or any(
            nl in {"roadmap", "meta", "tracking"} for nl in norm_labels
        ):
            score += PENALTY_META_ISSUE
            reasons.append(f"疑似 Roadmap/Meta 追踪贴 ({PENALTY_META_ISSUE})")
        elif any(re.search(pat, title_lower) for pat in ENV_SPECIFIC_TITLE_PATTERNS) or any(
            nl in ENV_SPECIFIC_LABELS for nl in norm_labels
        ):
            score += PENALTY_ENV_SPECIFIC
            reasons.append(f"含特定平台/环境耦合 ({PENALTY_ENV_SPECIFIC})")

    comments = int(issue.get("comments", 0) or 0)
    if 2 <= comments <= 15:
        score += SCORE_COMMENT_SWEET_SPOT
        reasons.append(f"评论数适中（{comments} 条，+{SCORE_COMMENT_SWEET_SPOT}）")

    body = issue.get("body")
    code_present = detect_code_block(body if isinstance(body, str) else None)
    if code_present:
        score += SCORE_CODE_BLOCK
        reasons.append(f"含代码块/复现示例 (+{SCORE_CODE_BLOCK})")

    updated_raw = str(issue.get("updated_at") or issue.get("created_at") or "")
    updated_dt = parse_github_datetime(updated_raw)
    if updated_dt is not None:
        days_ago = max(0.0, (ref_time - updated_dt).total_seconds() / 86400.0)
        updated_ts = updated_dt.timestamp()
        for max_days, pts, desc in RECENCY_TIERS:
            if days_ago <= max_days:
                score += pts
                reasons.append(f"{desc} (+{pts})")
                break
    else:
        updated_ts = 0.0

    score = max(0, score)
    if not reasons:
        reasons.append("Open 且无活跃 PR 竞争（基础候选）")

    resolved_repo = repo or _infer_repo_from_issue(issue)
    number = int(issue.get("number", 0) or 0)
    title = str(issue.get("title") or "").strip()
    url = str(
        issue.get("html_url")
        or (f"https://github.com/{resolved_repo}/issues/{number}" if resolved_repo and number else "")
    )
    summary = extract_one_line_summary(title=title, body=body if isinstance(body, str) else None)

    return ScoredIssue(
        repo=resolved_repo,
        number=number,
        title=title,
        url=url,
        labels=labels,
        comments=comments,
        has_code_block=code_present,
        updated_at=updated_raw,
        updated_timestamp=updated_ts,
        score=score,
        reasons=reasons,
        summary=summary,
    )


def _infer_repo_from_issue(issue: dict) -> str:
    """Infer owner/repo from repository_url or html_url if not explicitly supplied."""
    repo_url = str(issue.get("repository_url") or "")
    match = re.search(r"/repos/([^/]+/[^/]+)$", repo_url)
    if match:
        return match.group(1)

    html_url = str(issue.get("html_url") or "")
    match = re.search(r"github\.com/([^/]+/[^/]+)/issues/\d+", html_url)
    if match:
        return match.group(1)
    return ""


def filter_and_rank_issues(
    issues: Iterable[dict],
    repo: str = "",
    reference_time: datetime | None = None,
    has_active_pr_fn: Callable[[dict], bool] | None = None,
    limit: int | None = None,
    *,
    exclude_assigned: bool = False,
    extended_signals: bool = False,
    exclude_numbers: set[int] | None = None,
) -> list[ScoredIssue]:
    """Filter to open issues without active PRs, score them, and sort descending."""
    if limit is not None and limit <= 0:
        return []

    preliminary: list[tuple[ScoredIssue, dict]] = []
    for raw in issues:
        if not isinstance(raw, dict):
            continue
        if not is_open_non_pr_issue(raw):
            continue
        if exclude_assigned and is_assigned(raw):
            continue
        num = int(raw.get("number", 0) or 0)
        if exclude_numbers and num in exclude_numbers:
            continue
        if has_inline_active_pr(raw):
            continue
        scored = score_issue(
            raw,
            repo=repo,
            reference_time=reference_time,
            extended_signals=extended_signals,
        )
        preliminary.append((scored, raw))

    # Sort descending by (score, updated_timestamp, number) before calling external timeline checks
    preliminary.sort(
        key=lambda pair: (pair[0].score, pair[0].updated_timestamp, pair[0].number),
        reverse=True,
    )

    selected: list[ScoredIssue] = []
    for scored, raw in preliminary:
        if has_active_pr_fn is not None and has_active_pr_fn(raw):
            continue
        selected.append(scored)
        if limit is not None and len(selected) >= limit:
            break

    return selected


class GitHubClient:
    """Minimal zero-dependency GitHub REST API client supporting token & anonymous modes."""

    def __init__(
        self,
        token: str | None = None,
        base_url: str = GITHUB_API_BASE,
        timeout: float = 15.0,
        *,
        use_gh_cli: bool = False,
    ) -> None:
        env_token = os.environ.get("GITHUB_TOKEN", "").strip()
        resolved = token.strip() if token is not None else env_token
        if not resolved and use_gh_cli:
            resolved = resolve_gh_cli_token()
        self.token = resolved
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.rate_limit_remaining: int | None = None

    def build_headers(self, include_auth: bool = True) -> dict[str, str]:
        """Build standard GitHub REST API v3 request headers."""
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "oss-issue-scout/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if include_auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def get_json(self, path: str, params: dict[str, object] | None = None) -> object:
        """Perform an HTTP GET request to GitHub REST API and decode JSON response."""
        url = path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{query}"

        return self._send_request(url, include_auth=True)

    def _send_request(self, url: str, include_auth: bool = True) -> object:
        req = urllib.request.Request(url, headers=self.build_headers(include_auth=include_auth))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                rem = resp.headers.get("X-RateLimit-Remaining")
                if rem is not None and rem.isdigit():
                    self.rate_limit_remaining = int(rem)
                payload = resp.read().decode("utf-8")
                return json.loads(payload)
        except urllib.error.HTTPError as exc:
            rem = exc.headers.get("X-RateLimit-Remaining") if exc.headers else None
            if rem is not None and rem.isdigit():
                self.rate_limit_remaining = int(rem)

            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except (OSError, http.client.HTTPException):
                err_body = str(exc.reason)

            # If provided token is invalid/expired, fall back gracefully to anonymous request once
            if exc.code == 401 and include_auth and self.token:
                print(
                    "[warn] GITHUB_TOKEN authentication failed (401); falling back to anonymous API mode.",
                    file=sys.stderr,
                )
                self.token = ""
                return self._send_request(url, include_auth=False)

            if exc.code in {403, 429} and (
                self.rate_limit_remaining == 0 or "rate limit" in err_body.lower()
            ):
                raise RateLimitError(
                    exc.code,
                    "GitHub API rate limit reached. Set GITHUB_TOKEN for 5,000 req/hr quota.",
                ) from exc

            raise GitHubAPIError(exc.code, err_body[:240] or str(exc.reason)) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Network error contacting GitHub API: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise RuntimeError(f"Network error contacting GitHub API: {exc}") from exc

    def fetch_open_issues(self, repo: str, per_page: int = 40, page: int = 1) -> list[dict]:
        """Fetch a page of open issues (and PR entries) from /repos/{owner}/{repo}/issues."""
        data = self.get_json(
            f"/repos/{repo}/issues",
            params={
                "state": "open",
                "sort": "updated",
                "direction": "desc",
                "per_page": min(100, max(1, per_page)),
                "page": page,
            },
        )
        return data if isinstance(data, list) else []

    def fetch_issue_timeline(self, repo: str, issue_number: int) -> list[dict]:
        """Fetch timeline events for a single issue to detect cross-referenced open PRs."""
        data = self.get_json(
            f"/repos/{repo}/issues/{issue_number}/timeline",
            params={"per_page": 100},
        )
        return data if isinstance(data, list) else []

    def fetch_open_pulls(self, repo: str, per_page: int = 100) -> list[dict]:
        """Fetch open PRs for low-quota fallback active-PR detection."""
        data = self.get_json(
            f"/repos/{repo}/pulls",
            params={
                "state": "open",
                "sort": "updated",
                "direction": "desc",
                "per_page": min(100, max(1, per_page)),
            },
        )
        return data if isinstance(data, list) else []


    def fetch_recent_pulls_all(self, repo: str, per_page: int = 12) -> list[dict]:
        """Fetch recent PRs (any state) to inspect external-contributor openness."""
        data = self.get_json(
            f"/repos/{repo}/pulls",
            params={
                "state": "all",
                "sort": "created",
                "direction": "desc",
                "per_page": min(100, max(1, per_page)),
            },
        )
        return data if isinstance(data, list) else []


def repo_accepts_external_prs(recent_pulls: Iterable[dict]) -> bool:
    """Heuristic check: return False if recent PRs are exclusively MEMBER/COLLABORATOR/OWNER."""
    associations: list[str] = []
    for pr in recent_pulls:
        if not isinstance(pr, dict):
            continue
        assoc = str(pr.get("author_association") or "").upper()
        user_login = str(((pr.get("user") or {}).get("login")) or "").lower()
        if user_login.endswith("[bot]") or "bot" in user_login:
            continue
        if assoc:
            associations.append(assoc)
    if len(associations) < 5:
        return True
    external = {"CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE"}
    return any(a in external for a in associations)


def scout_repository(
    client: GitHubClient,
    repo: str,
    limit: int = 10,
    reference_time: datetime | None = None,
    *,
    exclude_assigned: bool = False,
    extended_signals: bool = False,
    exclude_numbers: set[int] | None = None,
) -> list[ScoredIssue]:
    """Fetch, filter, and rank up to `limit` high-potential open issues for one repository."""
    if limit <= 0:
        return []

    per_page = min(100, max(50, limit * 6))
    raw_items = client.fetch_open_issues(repo, per_page=per_page, page=1)

    # Fetch page 2 only if page 1 was full of PRs and yielded fewer open issues than limit
    open_non_pr_count = sum(1 for item in raw_items if isinstance(item, dict) and is_open_non_pr_issue(item))
    if (
        open_non_pr_count < limit
        and len(raw_items) == per_page
        and (client.token or client.rate_limit_remaining is None or client.rate_limit_remaining > limit + 5)
    ):
        raw_items.extend(client.fetch_open_issues(repo, per_page=per_page, page=2))

    fallback_linked_issues: set[int] | None = None
    rate_limit_exhausted = False

    def check_remote_active_pr(issue: dict) -> bool:
        nonlocal fallback_linked_issues, rate_limit_exhausted
        number = int(issue.get("number", 0) or 0)
        if number <= 0 or rate_limit_exhausted:
            return False

        # Preserve anonymous quota if remaining requests are critically low
        use_timeline = bool(client.token) or (
            client.rate_limit_remaining is None or client.rate_limit_remaining > 4
        )
        if use_timeline:
            try:
                events = client.fetch_issue_timeline(repo, number)
                return has_active_pr_in_timeline(events)
            except RateLimitError:
                rate_limit_exhausted = True
                print(
                    f"[warn] Rate limit hit while checking timeline for {repo}#{number}; "
                    "continuing with available issue metadata.",
                    file=sys.stderr,
                )
                return False
            except GitHubAPIError:
                pass

        # Low-quota fallback: fetch 100 open PRs once for this repo
        if fallback_linked_issues is None:
            try:
                open_prs = client.fetch_open_pulls(repo, per_page=100)
                fallback_linked_issues = extract_referenced_issues_from_open_prs(open_prs, repo=repo)
            except GitHubAPIError:
                fallback_linked_issues = set()

        return number in fallback_linked_issues

    return filter_and_rank_issues(
        raw_items,
        repo=repo,
        reference_time=reference_time,
        has_active_pr_fn=check_remote_active_pr,
        limit=limit,
        exclude_assigned=exclude_assigned,
        extended_signals=extended_signals,
        exclude_numbers=exclude_numbers,
    )


def scout_repositories(
    repos: Sequence[str] = DEFAULT_REPOS,
    per_repo_limit: int = 10,
    token: str | None = None,
    client: GitHubClient | None = None,
    reference_time: datetime | None = None,
    *,
    exclude_assigned: bool = False,
    extended_signals: bool = False,
    skip_restricted_repos: bool = False,
    exclude_by_repo: dict[str, set[int]] | None = None,
    continue_on_error: bool = False,
) -> list[ScoredIssue]:
    """Scout multiple GitHub repositories and return globally sorted ScoredIssue results."""
    gh = client or GitHubClient(token=token)
    all_results: list[ScoredIssue] = []
    last_error: Exception | None = None
    attempted = 0
    succeeded = 0

    normalized_excludes: dict[str, set[int]] = {}
    for raw_key, nums in (exclude_by_repo or {}).items():
        norm_key = raw_key.strip().strip("/").lower()
        if norm_key and nums:
            normalized_excludes.setdefault(norm_key, set()).update(nums)

    for raw_repo in repos:
        repo = raw_repo.strip().strip("/")
        if not repo:
            continue
        attempted += 1
        if skip_restricted_repos:
            try:
                recent_prs = gh.fetch_recent_pulls_all(repo, per_page=10)
                if not repo_accepts_external_prs(recent_prs):
                    print(
                        f"[skip] {repo}: recent PRs are collaborator/member-only (possible external PR restriction).",
                        file=sys.stderr,
                    )
                    succeeded += 1
                    continue
            except (GitHubAPIError, RuntimeError):
                pass
        try:
            repo_issues = scout_repository(
                client=gh,
                repo=repo,
                limit=per_repo_limit,
                reference_time=reference_time,
                exclude_assigned=exclude_assigned,
                extended_signals=extended_signals,
                exclude_numbers=normalized_excludes.get(repo.lower()),
            )
        except (GitHubAPIError, RuntimeError) as exc:
            if not continue_on_error:
                raise
            last_error = exc
            print(f"[warn] Skipping {repo} after error: {exc}", file=sys.stderr)
            continue
        succeeded += 1
        all_results.extend(repo_issues)

    if continue_on_error and attempted > 0 and succeeded == 0 and last_error is not None:
        raise last_error

    all_results.sort(
        key=lambda item: (item.score, item.updated_timestamp, item.number),
        reverse=True,
    )
    return all_results


def render_shortlist_markdown(
    issues: Sequence[ScoredIssue],
    repos: Sequence[str] | None = None,
    generated_at: datetime | None = None,
) -> str:
    """Render ranked ScoredIssue items into a clean `shortlist.md` document."""
    ts = (generated_at or datetime.now(UTC)).astimezone(UTC)
    repo_list_str = ", ".join(f"`{r}`" for r in repos) if repos else "默认仓库列表"

    lines: list[str] = [
        "# OSS Issue Scout 推荐清单 (Shortlist)",
        "",
        f"- **目标仓库**：{repo_list_str}",
        f"- **候选总数**：{len(issues)} 条（仅保留 Open 且未关联活跃 PR 的 Issue）",
        f"- **生成时间**：{ts.strftime('%Y-%m-%d %H:%M:%S UTC')}",
        "",
    ]

    if not issues:
        lines.append("> 当前筛选条件下未找到符合要求的开源 Issue。")
        lines.append("")
        return "\n".join(lines)

    for idx, item in enumerate(issues, start=1):
        label_str = "、".join(f"`{lbl}`" for lbl in item.labels) if item.labels else "`无标签`"
        reason_str = "；".join(item.reasons)
        prefix = f"[{item.repo}#{item.number}] " if item.repo else f"[#{item.number}] "

        lines.extend(
            [
                f"## {idx}. {prefix}{item.title}（推荐分：{item.score}）",
                "",
                f"- **Issue 链接**：[{item.url}]({item.url})",
                f"- **标题**：{item.title}",
                f"- **标签**：{label_str}",
                f"- **推荐理由**：推荐分 **{item.score}** —— {reason_str}（更新于 `{item.updated_at or '未知'}`）",
                f"- **一句话摘要**：{item.summary}",
                "",
            ]
        )

    return "\n".join(lines)


def export_shortlist(
    issues: Sequence[ScoredIssue],
    output_path: str | Path = "shortlist.md",
    repos: Sequence[str] | None = None,
    generated_at: datetime | None = None,
) -> Path:
    """Write rendered shortlist Markdown to `output_path` and return the Path."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    markdown = render_shortlist_markdown(issues, repos=repos, generated_at=generated_at)
    out.write_text(markdown, encoding="utf-8")
    return out


def parse_repo_args(raw_repos: Sequence[str] | None) -> list[str]:
    """Normalize space- or comma-separated owner/repo arguments."""
    if not raw_repos:
        return list(DEFAULT_REPOS)
    parsed: list[str] = []
    for entry in raw_repos:
        for part in entry.split(","):
            cleaned = part.strip().strip("/")
            if cleaned and cleaned not in parsed:
                parsed.append(cleaned)
    return parsed or list(DEFAULT_REPOS)


def build_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for `scout.py`."""
    parser = argparse.ArgumentParser(
        prog="scout.py",
        description="自动筛选 GitHub 仓库中高合并率、适合动手的开源 Issue 并导出 shortlist.md。",
    )
    parser.add_argument(
        "-r",
        "--repos",
        nargs="+",
        default=None,
        help="目标 GitHub 仓库列表（格式 owner/repo，默认：networkx/networkx sympy/sympy）",
    )
    parser.add_argument(
        "-n",
        "--limit",
        type=int,
        default=10,
        help="每个仓库最多保留的候选 Issue 数量（默认：10）",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="shortlist.md",
        help="导出的 Markdown 清单路径（默认：shortlist.md）",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="可选 GitHub Token（默认优先读取环境变量 GITHUB_TOKEN，未设置则使用匿名请求）",
    )
    parser.add_argument(
        "--watchlist",
        choices=("default", "pure-python"),
        default="default",
        help="内置目标仓库预设（default 或 pure-python 精选纯 Python 顶流库）",
    )
    parser.add_argument(
        "--use-gh-token",
        action="store_true",
        help="自动调用本地 `gh auth token` 获取 5,000 req/hr 配额（仅驻留内存，不落盘）",
    )
    parser.add_argument(
        "--unassigned-only",
        action="store_true",
        help="仅保留尚未分配给任何人的 Issue（assignees 为空）",
    )
    parser.add_argument(
        "--extended-signals",
        action="store_true",
        help="启用文档/示例与 help wanted 扩展加分维度",
    )
    parser.add_argument(
        "--skip-restricted",
        action="store_true",
        help="自动跳过近期仅限 Collaborator/Member 提交 PR 的受限仓库",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.repos:
        repos = parse_repo_args(args.repos)
    elif args.watchlist == "pure-python":
        repos = list(CURATED_PURE_PYTHON_REPOS)
    else:
        repos = list(DEFAULT_REPOS)

    client = GitHubClient(token=args.token, use_gh_cli=args.use_gh_token)

    if client.token:
        print("[info] Using authenticated GitHub API mode (5,000 req/hr).", file=sys.stderr)
    else:
        print(
            "[info] GITHUB_TOKEN not set; running in anonymous rate-limited mode (60 req/hr).",
            file=sys.stderr,
        )

    try:
        issues = scout_repositories(
            repos=repos,
            per_repo_limit=args.limit,
            client=client,
            exclude_assigned=args.unassigned_only,
            extended_signals=args.extended_signals,
            skip_restricted_repos=args.skip_restricted,
            continue_on_error=len(repos) > 1,
        )
    except GitHubAPIError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    output_file = export_shortlist(issues, output_path=args.output, repos=repos)
    rem_note = (
        f" (API remaining: {client.rate_limit_remaining})"
        if client.rate_limit_remaining is not None
        else ""
    )
    print(f"[ok] Selected {len(issues)} issues across {len(repos)} repos -> {output_file}{rem_note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
