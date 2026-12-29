<div align="center">

# oss-issue-scout

**Give your coding agent (and yourself) a sniper scope for unclaimed, high-merge-probability OSS issues.**  
Zero-dependency Python CLI &amp; daily live board filtering out competing PRs and collaborator-restricted repos across top scientific &amp; core Python libraries.

<p>
  <a href="https://wycjyfsy888-stack.github.io/oss-issue-scout/"><img src="https://img.shields.io/badge/Live%20Board-GitHub%20Pages-0EA5E9?style=flat-square&logo=githubpages&logoColor=white" alt="Live Board"></a>
  <a href="https://github.com/wycjyfsy888-stack/oss-issue-scout/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/wycjyfsy888-stack/oss-issue-scout/ci.yml?branch=main&style=flat-square&label=CI" alt="CI"></a>
  <a href="https://github.com/wycjyfsy888-stack/oss-issue-scout/releases"><img src="https://img.shields.io/badge/Release-v1.1.0-1B365D?style=flat-square" alt="Release"></a>
  <img src="https://img.shields.io/badge/dependencies-0%20stdlib%20only-059669?style=flat-square" alt="Zero Deps">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT"></a>
</p>

</div>

---

## Live Daily PyData / Pure-Python Issue Board

Browse today's auto-updated radar of unclaimed, zero-competing-PR issues (refreshed daily via GitHub Actions):  
👉 **https://wycjyfsy888-stack.github.io/oss-issue-scout/**

> **Battle-tested in production**: Used daily to source and land real upstream contributions across **NetworkX** ([`#9086` Merged](https://github.com/networkx/networkx/pull/9086)), **SymPy**, **Xarray**, and **Optuna**.

---

## 10-Second Zero-Install Quickstart (`uvx`)

Zero third-party runtime dependencies — pure Python standard library (`urllib`, `json`, `dataclasses`):

```bash
uvx --from git+https://github.com/wycjyfsy888-stack/oss-issue-scout.git oss-issue-scout \
  --watchlist pure-python --use-gh-token --unassigned-only --extended-signals --skip-restricted --limit 3 -o shortlist.md
```

---

## Why `oss-issue-scout`?

- **Active-PR competition filter**: Inspects issue timelines (with low-quota open-PR cross-reference fallback) to skip issues that already have active competing PRs, while keeping issues whose stale PRs were closed/abandoned.
- **Collaborator-restricted repo detector (`--skip-restricted`)**: Detects repositories whose recent PRs are exclusively `MEMBER`/`COLLABORATOR` (e.g., restricted-PR repos) before you spend hours writing a patch.
- **Curated pure-Python watchlist (`--watchlist pure-python`)**: Covers `networkx`, `sympy`, `xarray`, `optuna`, `pytest`, `rich`, `typer`, and `httpx` — or pass any custom `--repos owner/repo`.
- **In-memory `gh` CLI auth (`--use-gh-token`)**: Reads `gh auth token` strictly in memory for 5,000 req/hr quota with zero token files written to disk.
- **Agent Skill ready**: Includes root [`SKILL.md`](./SKILL.md) for Claude Code, Cursor, Antigravity & Codex.

---

## Local Development & Testing

```bash
pytest -v -k "not TestLiveSmoke"
python generate_board.py --use-gh-token --output docs/index.html
```

---

## Companion Open-Source Tools

- [**`figgate`**](https://github.com/wycjyfsy888-stack/figgate) — Zero-execution PDF/SVG/PNG publication figure quality gate & MCP server for Nature, Science, IEEE & NeurIPS.
- [**`OptiVis-Toolkit`**](https://github.com/wycjyfsy888-stack/OptiVis-Toolkit) — Deterministic scientific modeling, multi-objective optimization & publication plotting in Python.
