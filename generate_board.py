"""Generate a clean static HTML live board (`docs/index.html`) from `scout.scout_repositories`."""

from __future__ import annotations

import argparse
import html
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from scout import CURATED_PURE_PYTHON_REPOS, GitHubClient, ScoredIssue, scout_repositories


def render_board_html(
    issues: Sequence[ScoredIssue],
    repos: Sequence[str],
    generated_at: datetime | None = None,
) -> str:
    ts = (generated_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    cards_html: list[str] = []
    for idx, item in enumerate(issues, start=1):
        labels_html = " ".join(
            f'<span class="tag">{html.escape(lbl)}</span>' for lbl in item.labels[:4]
        )
        reasons_html = html.escape(" · ".join(item.reasons[:3]))
        repo_esc = html.escape(item.repo)
        title_esc = html.escape(item.title)
        url_esc = html.escape(item.url)
        summary_esc = html.escape(item.summary[:190])
        cards_html.append(
            f"""      <article class="card">
        <div class="card-top">
          <span class="rank">#{idx}</span>
          <span class="repo">{repo_esc}#{item.number}</span>
          <span class="score">Score {item.score}</span>
        </div>
        <h3><a href="{url_esc}" target="_blank" rel="noopener">{title_esc}</a></h3>
        <p class="summary">{summary_esc}</p>
        <div class="tags">{labels_html}</div>
        <p class="reasons">{reasons_html} · Updated {html.escape(item.updated_at[:10] if item.updated_at else 'n/a')}</p>
      </article>"""
        )

    if not cards_html:
        cards_html.append(
            '<div class="empty">No unclaimed zero-competition issues matched this run — check back after the next daily scan!</div>'
        )

    repo_pills = " ".join(f'<span class="repo-pill">{html.escape(r)}</span>' for r in repos)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>oss-issue-scout — Live Unclaimed Pure-Python OSS Issue Board</title>
  <style>
    :root {{ --bg: #0f172a; --card: #1e293b; --border: #334155; --fg: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; --green: #10b981; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--fg); line-height: 1.55; }}
    header {{ max-width: 1080px; margin: 0 auto; padding: 38px 20px 18px; }}
    h1 {{ margin: 0 0 8px; font-size: 2rem; letter-spacing: -0.02em; }}
    .sub {{ color: var(--muted); margin: 0 0 14px; font-size: 1.02rem; }}
    .meta {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 14px; font-size: 0.9rem; color: var(--muted); }}
    .badge {{ background: #0c4a6e; color: #bae6fd; padding: 4px 10px; border-radius: 999px; font-weight: 600; font-size: 0.82rem; }}
    .repos {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 16px; }}
    .repo-pill {{ background: #1e293b; border: 1px solid var(--border); color: #cbd5e1; padding: 2px 9px; border-radius: 6px; font-size: 0.8rem; font-family: ui-monospace, monospace; }}
    .cmd {{ background: #020617; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; font-family: ui-monospace, monospace; font-size: 0.85rem; color: #7dd3fc; overflow-x: auto; }}
    main {{ max-width: 1080px; margin: 0 auto; padding: 10px 20px 56px; display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; display: flex; flex-direction: column; gap: 10px; transition: border-color 0.15s ease; }}
    .card:hover {{ border-color: var(--accent); }}
    .card-top {{ display: flex; align-items: center; gap: 8px; font-size: 0.84rem; }}
    .rank {{ color: var(--accent); font-weight: 700; }}
    .repo {{ font-family: ui-monospace, monospace; color: #cbd5e1; }}
    .score {{ margin-left: auto; background: rgba(16, 185, 129, 0.16); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.35); padding: 2px 8px; border-radius: 999px; font-weight: 700; }}
    h3 {{ margin: 0; font-size: 1.03rem; line-height: 1.35; }}
    h3 a {{ color: var(--fg); text-decoration: none; }}
    h3 a:hover {{ color: var(--accent); text-decoration: underline; }}
    .summary {{ margin: 0; color: #cbd5e1; font-size: 0.88rem; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 6px; }}
    .tag {{ background: #334155; color: #e2e8f0; padding: 2px 7px; border-radius: 5px; font-size: 0.76rem; }}
    .reasons {{ margin: auto 0 0; padding-top: 8px; border-top: 1px solid rgba(148, 163, 184, 0.15); color: var(--muted); font-size: 0.8rem; }}
    .empty {{ grid-column: 1 / -1; background: var(--card); border: 1px dashed var(--border); padding: 28px; border-radius: 12px; color: var(--muted); text-align: center; }}
    footer {{ max-width: 1080px; margin: 0 auto; padding: 0 20px 40px; color: var(--muted); font-size: 0.85rem; }}
    footer a {{ color: var(--accent); text-decoration: none; }}
  </style>
</head>
<body>
  <header>
    <h1>oss-issue-scout · Live Pure-Python OSS Board</h1>
    <p class="sub">Auto-updated daily radar of unclaimed, zero-competing-PR issues across high-prestige Python scientific &amp; core repositories.</p>
    <div class="meta">
      <span class="badge">Updated {html.escape(ts)}</span>
      <span>{len(issues)} verified candidate(s)</span>
      <span>Zero runtime dependencies</span>
    </div>
    <div class="repos">{repo_pills}</div>
    <div class="cmd">$ uvx --from git+https://github.com/wycjyfsy888-stack/oss-issue-scout.git oss-issue-scout --watchlist pure-python --use-gh-token --unassigned-only --extended-signals --skip-restricted --limit 3</div>
  </header>
  <main>
{chr(10).join(cards_html)}
  </main>
  <footer>
    Powered by <a href="https://github.com/wycjyfsy888-stack/oss-issue-scout">oss-issue-scout</a> (MIT) · Companion tools:
    <a href="https://github.com/wycjyfsy888-stack/figgate">figgate</a> &amp;
    <a href="https://github.com/wycjyfsy888-stack/OptiVis-Toolkit">OptiVis-Toolkit</a>.
  </footer>
</body>
</html>
"""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate live HTML board in docs/index.html")
    parser.add_argument("--output", default="docs/index.html")
    parser.add_argument("--per-repo", type=int, default=3)
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--use-gh-token", action="store_true")
    args = parser.parse_args(argv)

    client = GitHubClient(token=os.environ.get("GITHUB_TOKEN"), use_gh_cli=args.use_gh_token)
    repos = list(CURATED_PURE_PYTHON_REPOS)
    issues = scout_repositories(
        repos=repos,
        per_repo_limit=args.per_repo,
        client=client,
        exclude_assigned=True,
        extended_signals=True,
        skip_restricted_repos=True,
        continue_on_error=True,
    )[: args.top]

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_board_html(issues, repos), encoding="utf-8", newline="\n")
    print(f"[ok] Rendered {len(issues)} issue(s) -> {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
