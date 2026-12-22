# Worker image: used by both `worker` (python -m worker.main) and `rq-worker` (rq worker recognition).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
    OPENCV_FFMPEG_CAPTURE_OPTIONS="rtsp_transport;tcp|timeout;10000000"

# ffmpeg CLI is not required by OpenCV (its wheel bundles FFmpeg libs) but is handy for
# debugging streams (`ffprobe rtsp://...`). procps provides pgrep for the rq-worker healthcheck.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg procps ca-certificates libglib2.0-0 \
 && apt-get clean && find /var/lib/apt/lists -type f -delete

WORKDIR /app
COPY pyproject.toml ./
COPY worker ./worker
RUN pip install .

RUN useradd --system --uid 10001 --home /app worker && mkdir -p /models && chown worker /models
USER worker

# Models are mounted read-only at /models by compose (scripts/ops/fetch_models.sh).
ENV MODELS_DIR=/models WORKER_ALIVE_FILE=/tmp/worker.alive WORKER_METRICS_PORT=9100
CMD ["python", "-m", "worker.main"]
