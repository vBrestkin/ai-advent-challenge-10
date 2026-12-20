FROM python:3.12-slim
WORKDIR /app
COPY apps/api/pyproject.toml ./apps/api/
COPY apps/api/src ./apps/api/src
COPY apps/observer/src /opt/observer
RUN pip install --no-cache-dir ./apps/api \
    && useradd --system --create-home career \
    && mkdir -p /data/logs /data/observer \
    && chown career /data/logs /data/observer
LABEL io.github.brestkin.career.monitoring="1"
ENV AI_RUNTIME_ENABLED=1 AI_RUNTIME_REQUEST_LIMIT=6 AI_RUNTIME_USE_EDGE_IDENTITY=1 AI_DAY34_CANARY_ENABLED=1
USER career
EXPOSE 8000
CMD ["uvicorn", "career_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
