---
name: oss-issue-scout
description: Scout unclaimed, high-merge-probability open-source GitHub issues across pure-Python scientific libraries (NetworkX, SymPy, Xarray, Optuna, Pytest, Rich, Typer, HTTPX) while filtering active competing PRs and collaborator-restricted repos.
---

# oss-issue-scout Skill

Use `oss-issue-scout` whenever a developer or coding agent wants to find clean, unclaimed, pure-Python open-source issues worth contributing to — without wasting time on issues that already have open PRs or repos restricted to maintainers.

## Quick Commands
```bash
# Zero-install run across curated pure-Python watchlist using local gh CLI auth
uvx --from git+https://github.com/wycjyfsy888-stack/oss-issue-scout.git oss-issue-scout \
  --watchlist pure-python --use-gh-token --unassigned-only --extended-signals --skip-restricted --limit 3 -o shortlist.md
```

## Live Daily Board
Browse the auto-updated daily PyData / pure-Python unclaimed issue board at:
https://wycjyfsy888-stack.github.io/oss-issue-scout/
