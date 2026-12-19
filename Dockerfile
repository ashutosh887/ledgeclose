# LedgeClose controller UI. Serves a synthetic stand-in practice set generated at build time;
# no real data is ever copied into the image (see .dockerignore).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv
# Lambda Web Adapter: lets the same image serve a Lambda function URL; inert under App Runner/docker run
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# dependencies first, for layer caching
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# application code
COPY ledgeclose/ ledgeclose/
COPY policies/ policies/
COPY scripts/ scripts/
COPY eval/ eval/
COPY web/dist/ web/dist/
COPY docs/ docs/
RUN uv sync --frozen --no-dev

# synthetic stand-in set (ours), deterministic for the default seed
RUN python scripts/make_practice.py --out /app/data/standin
# synthetic India set (ours, seed 11): GSTR-2B gaps and MSME due dates, selectable on the Run screen
RUN python scripts/make_india_set.py --out /app/data/india

# a code-only run made at build time, served at once on a cold start; a live run replaces it in the background
RUN LEDGECLOSE_OFFLINE=1 LEDGECLOSE_DATA=/app/data/standin LEDGECLOSE_OUT=/app/seed/ui LEDGECLOSE_TRACES=/app/seed/traces \
    python -c "from ledgeclose import app; app.ensure_run()"

# cash close output, if the deploy staged one (cash_snapshot/ is empty in git); writable so explanations can be saved
COPY --chown=10001:10001 cash_snapshot/ /app/cash/

RUN useradd --create-home --uid 10001 app \
 && mkdir -p /app/out /app/traces \
 && chown -R app:app /app/out /app/traces
USER app

ENV LEDGECLOSE_DATA=/app/data/standin \
    LEDGECLOSE_OUT=/app/out/ui \
    LEDGECLOSE_TRACES=/app/traces \
    LEDGECLOSE_SEED=/app/seed \
    LEDGECLOSE_CASH_OUT=/app/cash \
    LEDGECLOSE_BUDGET_USD=1 \
    AWS_REGION=us-east-1 \
    AWS_DEFAULT_REGION=us-east-1 \
    PORT=8080 \
    AWS_LWA_READINESS_CHECK_PATH=/ \
    AWS_LWA_ASYNC_INIT=true

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "ledgeclose.app:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
