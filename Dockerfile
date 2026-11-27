# =============================================================================
# Multi-stage Dockerfile for the SHC Patient Ingestion Pipeline
# =============================================================================
#
# Stage 1 (builder): installs Python dependencies into an isolated virtual
#   environment.  This stage is discarded after the build — dev tools and
#   pip are never present in the final image.
#
# Stage 2 (runtime): copies only the venv and application code; runs as a
#   dedicated non-root user (appuser) for defence-in-depth.
#
# Build:
#   docker build -t shc-pipeline .
#
# Run:
#   docker run --rm \
#     -e API_TOKEN=your-token \
#     -v "$(pwd)/data:/app/data" \
#     -v "$(pwd)/output:/app/output" \
#     shc-pipeline
#
# Or with an env file:
#   docker run --rm --env-file .env \
#     -v "$(pwd)/data:/app/data" \
#     -v "$(pwd)/output:/app/output" \
#     shc-pipeline
# =============================================================================

# ── Stage 1: Builder ──────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder

# Prevents Python from buffering stdout/stderr (important for log streaming)
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    # Create venv inside the image — easy to copy to the next stage
    VENV_PATH=/opt/venv

RUN python -m venv $VENV_PATH

# Activate the venv for subsequent RUN commands
ENV PATH="$VENV_PATH/bin:$PATH"

# Copy and install only the dependency manifest first to maximise layer caching.
# requirements.txt changes rarely; source code changes often.
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# ── Stage 2: Runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VENV_PATH=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    # Default values — override at `docker run` time via -e or --env-file
    CSV_PATH=data/patients.csv \
    FAILED_RECORDS_PATH=output/failed_records.json \
    BATCH_SIZE=100 \
    MAX_RPS=5 \
    MAX_RETRIES=5 \
    BASE_BACKOFF_S=1.0 \
    MAX_BACKOFF_S=60.0 \
    LOG_LEVEL=INFO \
    DRY_RUN=0

# Create a dedicated non-root user and group
RUN groupadd --gid 1001 appgroup \
    && useradd --uid 1001 --gid appgroup --shell /bin/bash --create-home appuser

WORKDIR /app

# Copy the pre-built venv from the builder stage (no pip in final image)
COPY --from=builder /opt/venv /opt/venv

# Copy application source
COPY --chown=appuser:appgroup etl/   ./etl/
COPY --chown=appuser:appgroup main.py .

# Create runtime directories and set ownership
RUN mkdir -p data output \
    && chown -R appuser:appgroup /app

# Switch to non-root user
USER appuser

# Health-check: verify Python can import the pipeline modules
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "from etl.extractor import extract; from etl.loader import load; print('OK')"

ENTRYPOINT ["python", "main.py"]
