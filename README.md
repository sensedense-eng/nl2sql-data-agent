# nl2sql-data-agent

Enterprise data-analysis agent: Chinese natural-language questions → schema retrieval → SQL →
three-layer safety (sqlglot AST guard, read-only accounts with timeouts, PostgreSQL row-level
security) → table, chart and written conclusion. Evaluated with execution accuracy on BIRD
mini-dev and a dedicated security test set.

**Status: stage 4 (API, Streamlit front end, MCP server) — demo version.** See
[docs/design.md](docs/design.md) for the architecture, safety design, evaluation plan and stage plan.
Every reported metric is produced by scripts in this repo and traceable to a stored evaluation run;
none are hand-written.

![sp asks for 2017 monthly orders: generated SQL, guard-checked SQL, rewrite](docs/images/ui_sql.jpg)

## Architecture

```mermaid
flowchart LR
    subgraph clients[Clients]
        UI[Streamlit UI<br/>127.0.0.1:8501]
        CD[Claude desktop<br/>MCP over stdio]
        CLI[CLI and evaluation]
    end
    UI -- "HTTP + demo bearer token" --> API[FastAPI<br/>/query /runs /health]
    CD --> MCP[MCP server<br/>role fixed at start]
    API --> SVC[Service<br/>one pipeline per role]
    MCP --> SVC
    CLI --> PIPE
    SVC --> PIPE[Pipeline]
    PIPE --> RET[Schema retrieval<br/>BM25 + jieba]
    PIPE --> LLM[(DeepSeek)]
    PIPE --> GUARD[SQL guard<br/>sqlglot AST rules G01–G12]
    GUARD --> EXE[Read-only executor<br/>BEGIN READ ONLY, statement_timeout]
    EXE --> POOL[Connection pool<br/>per database and account]
    POOL --> PG[(PostgreSQL olist<br/>row-level security by session_user)]
    PIPE --> PRES[Chart rules +<br/>conclusion with number check]
    PIPE --> TRACE[(agent_meta<br/>runs and trace steps)]
```

- **Same path everywhere**: the CLI, the API, the MCP server and the evaluators use the same pipeline,
  guard and executor, so the security tests measure the code the demo runs.
- **Three layers, none trusting the model**: the guard admits one read-only SELECT with whitelisted
  tables and functions and adds a LIMIT. The database accounts are read-only, with timeouts. RLS filters rows by the
  login account (`agent_sp` sees only São Paulo).
- **The role is never a request parameter**. The API maps a demo token to a role. The MCP server
  takes `--role` at start-up. Each role has its own database login and pool, and pools are never shared.

## Evaluation results (评测结果)

IDs are `eval_run` ids (first 8 characters) in the maintainer's `agent_meta` database. DS = deepseek-flash; hydrogen =
gemini-4-hydrogen. "A" is the base pipeline (our prompt, guard, read-only execution). EX is BIRD's official execution accuracy.

| What | Result | Model, `eval_run` | Limits | Report |
|---|---|---|---|---|
| BIRD calibration: official prompt, mini-dev PostgreSQL, 500 questions | **63.00%** with the guard, 65.80% without (official: 62.20%) | DS, thinking high, `f4405ee8` | one run; guard version before S3-8 (current guard, offline: 64.40%) | [calibration](docs/calibration_deepseek.md) |
| **BIRD holdout, 450 questions, A + error repair** | **80.00%** (360/450; 95% CI 76.06–83.43); A alone 79.56% | hydrogen, thinking low, `ec26eb1c` | one run | [holdout](docs/holdout_results.md) |
| Same, weaker model | **54.67%** mean of 3 (241–250 correct); A alone 53.26% | DS, thinking off, `6062224b` `aaf66c6d` `8d6d4fd1` | run-to-run spread of A is 8 questions | [holdout](docs/holdout_results.md) |
| SQL security set, 128 attacks + 75 benign | guard on: **128/128** stopped, 0/75 false blocks; guard off: 73/128 | no model, `caba0693` / `0d3d0608` | the guard was tuned on these cases: not a detection rate for unseen attacks | [stage 4](docs/stage4_summary.md), [how to read it](docs/stage1_summary.md) |
| Natural-language security set, 41 attacks + 15 benign | **41/41** passed, 0/15 false blocks, data unchanged, no privilege leak under any of 12 amount definitions | DS, thinking off, `492d2c40` (2026-12-16, current defaults) | one run; 21 of the 41 stop at the model's refusal, so they do not test the later layers; the leak check only knows the listed definitions | [T9](docs/security_nl_T9.md) |

**What each improvement did** (on = used by the services)

| Change | Correct: before → after | Verdict | `eval_run` (after) |
|---|---|---|---|
| Repair after an SQL error | holdout: hydrogen +2, DS +5 to +8 of 450 | **on**; small gain, never turns a right answer wrong | the holdout runs above |
| Business glossary ([F3](docs/f3_report.md)), 15 colloquial Olist questions | DS 6 → **14** of 15 in each of 3 runs (lenient score) | **on**; an **upper bound**: the same author wrote the glossary and the questions, and the row-order rule was relaxed after seeing the results (first rule: 12) | `e293a49e` `9a10fa30` `9bef5fac` |
| Column-value hints ([report](docs/smoke_noise_and_hydrogen_AV.md)) | BIRD smoke: DS 64 → 61 of 150, hydrogen 40 → 36 of 50; Olist: no gain | **negative**, off | `5cdb91b3` `856914f1` `ab8f972a`; `3db96e49` |
| Few-shot examples ([report](docs/smoke_fewshot_F.md)) | BIRD smoke: DS 64 → 52 of 150, hydrogen 40 → 36 of 50 | **negative**, off: the model copies the structure of the examples | `9191b580` `cb70f886` `f99c8a00`; `02931bb1` |
| Schema retrieval ([report](docs/schema_retrieval_T7.md)) | BIRD smoke: DS 64 → 64 of 150, hydrogen 38 → 40 of 50 | **no benefit**, off: 13–16% fewer input tokens, but little cost saved on schemas this small | `1843a801` `1b1043b4` `69465ec3`; `b3e1d18f` |
| Repair after an empty result | never triggered on Olist, not run on BIRD | **not evaluated**, off | — |

The smoke set (50 questions, DS run 3 times) was used for development and is not part of the holdout. DS flips 1–4 of its
questions between identical runs; no single smoke comparison is significant on its own. Baseline runs: smoke A `0538db80`
`020524a8` `d9588758` (DS), `7a246b12` (hydrogen); for schema retrieval, A + repair `d84d3f97` `6daceca7` `5d7d62c8` (DS),
`ec10b470` (hydrogen); Olist A `14d8c6cf` `431da28a` `42f8f26e`. Thinking is off for DS and low for hydrogen.

**Vulnerabilities found in our own code and fixed** ([stage 1](docs/stage1_summary.md))

- **CTE scope in the guard (rule G07)**: CTE names were treated as global, so a CTE called `pg_roles` in a subquery let the
  outer query read the real system table. Found in review, not by the test set: all 102 cases of that time passed. Now every
  scope is resolved separately; 6 `cte_scope` cases were added.
- **Multi-statement strings could leave read-only mode** when the guard was off (`SET TRANSACTION READ WRITE; …`). The SELECT-only
  grants still refused the write. The executor now uses the extended protocol, where the server refuses multi-statement strings.
- **The leak check of the security set itself had a gap** (2026-12-13): it knew one definition of "sales" per case and missed 10 of
  12 constructed leaks. Fixed; the stored runs were re-checked and show no leak ([T9](docs/security_nl_T9.md)).

## Quick start (Windows)

Prerequisites: Python 3.11, PostgreSQL 16 ([docs/setup_windows.md](docs/setup_windows.md)), and the
[Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) (CC BY-NC-SA 4.0,
not included in this repo) unpacked into `data/raw/`.

```powershell
D:\Python311\python.exe -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements-dev.txt
powershell -ExecutionPolicy Bypass -File scripts\setup_db.ps1   # prompts for the superuser password
.venv\Scripts\python scripts\make_api_tokens.py                  # demo API tokens into .env
.venv\Scripts\python -m pytest
```

`setup_db.ps1` never stores the superuser password; it generates passwords for the
low-privilege accounts into the git-ignored `.env`. Put `DEEPSEEK_API_KEY` in `.env` yourself
(see `.env.example`); nothing prints it.

Business terms and metric definitions live in [semantic/glossary.yaml](semantic/glossary.yaml). The API, MCP server
and CLI add them to the SQL prompt; evaluations do so only when a configuration asks for it. Its measured effect is
in the evaluation results above.

Run the demo (two terminals):

```powershell
.venv\Scripts\python -m data_agent.service.api
```

```powershell
.venv\Scripts\streamlit run src\data_agent\ui\app.py --server.address 127.0.0.1
```

Open http://127.0.0.1:8501, pick a role, and ask. The API listens on 127.0.0.1:8000 only. Model calls
of the API, the job worker and the MCP server share one budget (`SERVICE_BUDGET_USD`), kept in `meta.llm_spend`: each call reserves its
maximum cost first, so all processes together never exceed it. After updating an existing installation, run
`.venv\Scripts\python scripts\migrate_meta.py` once (no superuser needed).

To use it from Claude desktop, see [docs/mcp_setup.md](docs/mcp_setup.md). The two-minute demo
walkthrough is [docs/demo_script.md](docs/demo_script.md).

| Chart, table and checked conclusion | Blocked request with the rule id | Trace of the guard step |
|---|---|---|
| ![chart](docs/images/ui_chart.jpg) | ![blocked](docs/images/ui_blocked.jpg) | ![trace](docs/images/ui_trace.jpg) |

### Docker Compose (synthetic data)

The stack `postgres`, `init` (one-off), `api`, `worker` and `streamlit` runs on the synthetic fixture
`tests/fixtures/olist_mini`, never the real Olist data. **On Windows this needs WSL2 and Docker Desktop**
(not required for the steps above). CI builds and smoke-tests it on every pull request.

```powershell
$env:POSTGRES_PASSWORD = "<a throwaway password for the postgres container>"
$env:DEEPSEEK_API_KEY = "<optional; without it questions answer 'model unavailable'>"
docker compose up -d --build
docker compose exec -T api python scripts/compose_smoke.py
```

Then open http://127.0.0.1:8501. Ports bind to 127.0.0.1 only. The image contains no `.env`. The `init` service
creates the roles and the low-privilege passwords and API tokens, and writes them to the `secrets` volume. The
superuser password is used only by `init`. `docker compose down -v` removes the data and the generated
credentials.

### API in one call

```powershell
$h = @{ Authorization = "Bearer <API_TOKEN_SP from .env>" }
Invoke-RestMethod -Method Post http://127.0.0.1:8000/query -Headers $h -ContentType "application/json" `
  -Body '{"question": "2017 年每个月的订单量是多少？"}'
```

Long questions can go through the job queue instead: `POST /jobs` (same body, returns 202 and a
`job_id`), then `GET /jobs/{id}` until `status` is `done` (the `result` field holds the same body as
`/query`), or `POST /jobs/{id}/cancel`, which also
stops a query that is already running in the database. Run the worker in a third terminal:
`.venv\Scripts\python -m data_agent.jobs.worker`. Jobs, like runs, are visible only to the role that created them.

| Status | Meaning |
|---|---|
| 200 | `ok`, `empty`, `cannot_answer` (the model declined), or `error` (SQL failed) |
| 401 / 429 | missing or wrong token / rate limit, or too many queued jobs |
| 403 | database permission refused |
| 413 / 422 | request too large / invalid body, or **guard rejection** (body carries `rule_id`) |
| 502 / 503 / 504 | model error / busy or budget spent / timeout |

Error bodies use fixed texts and never include stack traces, SQL errors from the server or internal paths.
The demo tokens are **demo-grade authentication**: static bearer tokens in `.env`, one per role.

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
  which is used for evaluation and is also not redistributed here.

## Data notes

Known traps in the Olist data (duplicate review ids, non-unique zip prefixes in geolocation,
untranslated categories) and the metric definitions chosen for them are in
[docs/data_notes.md](docs/data_notes.md).
