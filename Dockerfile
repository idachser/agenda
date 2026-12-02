# Built on the machine that runs it, so the image matches the host's architecture.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.8.11 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY manage.py ./
COPY config ./config
COPY backlog ./backlog
COPY static ./static
COPY templates ./templates

# The named volume takes this directory's owner when it is first created.
RUN useradd --system --uid 10001 --user-group --home-dir /app app \
    && mkdir /data && chown app:app /data
USER app
VOLUME /data

EXPOSE 8000
CMD ["python", "manage.py", "serve"]
