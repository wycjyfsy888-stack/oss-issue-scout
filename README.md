# oss-issue-scout

[![CI](https://github.com/wycjyfsy888-stack/oss-issue-scout/actions/workflows/ci.yml/badge.svg)](https://github.com/wycjyfsy888-stack/oss-issue-scout/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Release-v1.0.0-1B365D?style=flat-square)](https://github.com/wycjyfsy888-stack/oss-issue-scout/releases)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-00A087?style=flat-square)](LICENSE)

Zero-dependency Python CLI tool that discovers **high-merge-probability, unclaimed open-source GitHub issues** across pure-Python scientific & ecosystem repositories.

零第三方运行时依赖的开源高价值 Issue 自动筛查工具：过滤已关联活跃 PR / 已分配的 Issue，按可复现度、标签信号、讨论热度与活跃度综合打分，并自动规避仅限 Collaborator 提交 PR 的受限仓库。

## Features

- **Zero runtime dependencies**: Pure Python standard library (`urllib`, `json`, `dataclasses`).
- **Active-PR competition filtering**: Inspects issue timelines (with low-quota open-PR cross-reference fallback) to skip issues that already have open PRs, while keeping issues whose old PRs were abandoned/closed.
- **Collaborator-only PR restriction detection** (`--skip-restricted`): Automatically detects repositories whose recent PRs are exclusively `MEMBER`/`COLLABORATOR` so contributors don't waste time on restricted repos.
- **Curated pure-Python watchlist** (`--watchlist pure-python`): Scans top scientific & core Python repos (`networkx`, `sympy`, `xarray`, `optuna`, `pytest`, `rich`, `typer`, `httpx`).
- **Seamless GitHub CLI auth** (`--use-gh-token`): Reads local `gh auth token` strictly in memory for 5,000 req/hr API quota without storing secrets.

## Quick Start

```bash
# Default watchlist (NetworkX & SymPy)
python scout.py --limit 5 --output shortlist.md

# Curated pure-Python high-prestige watchlist (authenticated via gh CLI)
python scout.py --watchlist pure-python --use-gh-token --unassigned-only --extended-signals --skip-restricted --limit 3 -o shortlist.md

# Custom repositories
python scout.py --repos pydata/xarray optuna/optuna --use-gh-token --unassigned-only -o shortlist.md
```

## Testing

```bash
pytest -v -k "not TestLiveSmoke"
```
