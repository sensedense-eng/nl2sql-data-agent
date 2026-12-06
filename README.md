# nl2sql-data-agent

Enterprise data-analysis agent: Chinese natural-language questions → schema retrieval → SQL →
three-layer safety (sqlglot AST guard, read-only accounts with timeouts, PostgreSQL row-level
security) → table, chart and written conclusion. Evaluated with execution accuracy on BIRD
mini-dev and a dedicated security test set.

**Status: stage 0 (environment, data load, roles, RLS) done.** See [docs/design.md](docs/design.md)
for the architecture, safety design, evaluation plan and stage plan. Every reported metric is
produced by scripts in this repo and traceable to a stored evaluation run; none are hand-written.

## Reproduce stage 0 (Windows)

Prerequisites: Python 3.11, PostgreSQL 16 ([docs/setup_windows.md](docs/setup_windows.md)), and the
[Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) (CC BY-NC-SA 4.0,
not included in this repo) unpacked into `data/raw/`.

```powershell
D:\Python311\python.exe -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1   # prompts for the superuser password
.venv\Scripts\python -m pytest
.venv\Scripts\python scripts\rls_smoke.py
```

`setup_db.ps1` never stores the superuser password; it generates passwords for the
low-privilege accounts into the git-ignored `.env`.

## Before your first commit: install the pre-commit hook

```powershell
.venv\Scripts\python scripts\install_hooks.py
```

This sets `core.hooksPath` to the versioned [scripts/hooks](scripts/hooks). From then on every
`git commit` runs [scripts/scan_secrets.py](scripts/scan_secrets.py) on the staged files (API keys,
passwords, connection strings, SCRAM verifiers, `.env`, raw Olist / BIRD data) and **refuses the
commit** on any finding. The hook fails closed: no Python or no scanner also means no commit. Do not
bypass it with `--no-verify`. CI scans the whole tree again (`scan_secrets.py --tree HEAD`).

## License

- **Code**: MIT, see [LICENSE](LICENSE).
- **Data**: the Olist Brazilian E-Commerce dataset is **not included** in this repository.
  It is published on Kaggle under **CC BY-NC-SA 4.0** (non-commercial, share-alike); download
  it yourself and follow that license. The same applies to BIRD mini-dev (CC BY-SA 4.0),
  which will be used for evaluation and is also not redistributed here.

## Data notes

Known traps in the Olist data (duplicate review ids, non-unique zip prefixes in geolocation,
untranslated categories) and the metric definitions chosen for them are in
[docs/data_notes.md](docs/data_notes.md).
