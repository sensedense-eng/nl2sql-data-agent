# One image for the api, worker, streamlit and init services (docker-compose.yml).
# The build context is a whitelist (.dockerignore): no .env, no data/, no .git. The only data in the image is
# the synthetic fixture tests/fixtures/olist_mini. Credentials are generated at start-up onto a volume.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src PYTHONIOENCODING=utf-8 DATA_AGENT_ENV_FILE=/secrets/.env

WORKDIR /app
COPY requirements.txt ./
RUN pip install --require-hashes -r requirements.txt

COPY pyproject.toml .env.example ./
COPY src ./src
COPY db ./db
COPY semantic/olist_tables.yaml ./semantic/olist_tables.yaml
COPY semantic/glossary.yaml ./semantic/glossary.yaml
COPY config/llm_prices.yaml ./config/llm_prices.yaml
COPY scripts/setup_db.py scripts/make_api_tokens.py scripts/migrate_meta.py scripts/compose_smoke.py ./scripts/
COPY eval/security/injection_seed.sql ./eval/security/injection_seed.sql
COPY tests/fixtures/olist_mini ./tests/fixtures/olist_mini

RUN useradd --create-home --uid 10001 app && mkdir /secrets && chown app /secrets && chmod 700 /secrets
USER app
