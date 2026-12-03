# Multi-stage PyTorch-free serving image for ModelShip inference runtime
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

COPY requirements-serve.txt pyproject.toml README.md ./
COPY src ./src

# Install serving dependencies only, then install modelship with --no-deps so
# torch/torchvision/mlflow/dvc from training dependencies never enter the serving image.
RUN pip install --upgrade pip \
    && pip install -r requirements-serve.txt \
    && pip install --no-deps .


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    MODELSHIP_SERVE_HOST=0.0.0.0 \
    MODELSHIP_SERVE_PORT=8000 \
    MODELSHIP_SERVE_PERSISTENCE_MODE=serve_unrecorded

WORKDIR /app

# Create non-root unprivileged runtime user
RUN groupadd --system --gid 10001 modelship \
    && useradd --system --uid 10001 --gid modelship --create-home --home-dir /home/modelship modelship

COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations

RUN mkdir -p /app/package /app/trust /app/keys \
    && chown -R modelship:modelship /app /home/modelship

USER modelship

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]

CMD ["uvicorn", "modelship.serve.app:app", "--host", "0.0.0.0", "--port", "8000"]
