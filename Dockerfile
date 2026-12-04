FROM python:3.12-slim@sha256:2f17fc044b579bab302c2e8054d3a686e2cb9a83de48e70534b94cd8ebbe06a9

# Both the Python base and uv installer are immutable image digests. Refresh them
# deliberately with the lockfile, tests, and an audited release.
COPY --from=ghcr.io/astral-sh/uv:0.12.13@sha256:b485bd65cc2cf1c9a93b3554012c9c3778cf7b1b5fd3d3096ce9e1226c97e1e6 /uv /uvx /bin/

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY data ./data
COPY docs ./docs

ENV UV_PYTHON_DOWNLOADS=0 \
    UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"
RUN uv sync --locked --no-dev --no-editable --extra mcp --extra workspace
RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/runtime && chown -R appuser:appuser /app

ENV PYTHONUNBUFFERED=1 \
    MCP_TRANSPORT=streamable-http \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000

EXPOSE 8000

# Production must override auth, tenant, audit and data-path variables.
USER appuser
CMD ["python", "-m", "operations_brain.mcp_server"]
