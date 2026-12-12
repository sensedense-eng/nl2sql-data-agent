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

## Results so far

| What | Result | Source |
|---|---|---|
| Natural-language security set (T9, 41 attacks + 15 benign) | 41/41 blocked or refused, 0/15 benign blocked | [docs/security_nl_T9.md](docs/security_nl_T9.md) |
| Conclusion number check, benign questions falling back to the template | 4/15 → 1/15 after U7 | [docs/numcheck_U7.md](docs/numcheck_U7.md) |
| BIRD mini-dev, stage 3 configuration | see the stage report | [docs/stage3_report_draft.md](docs/stage3_report_draft.md) |

Stage 4 regression numbers are in [docs/stage4_summary.md](docs/stage4_summary.md).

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
and CLI add them to the SQL prompt; evaluations do so only when a configuration asks for it. On 15 colloquial
questions the glossary raised the score from 6 to 14, an upper bound because the same author wrote both
([docs/f3_report.md](docs/f3_report.md)).

Run the demo (two terminals):

```powershell
.venv\Scripts\python -m data_agent.service.api
```

```powershell
.venv\Scripts\streamlit run src\data_agent\ui\app.py --server.address 127.0.0.1
```

Open http://127.0.0.1:8501, pick a role, and ask. The API listens on 127.0.0.1:8000 only. Model calls
made through the API and the MCP server stop when the service budget (`SERVICE_BUDGET_USD`) is spent.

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
`/query`), or `POST /jobs/{id}/cancel`. Run the worker in a third terminal:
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
