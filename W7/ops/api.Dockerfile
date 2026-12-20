FROM python:3.12-slim
WORKDIR /app
COPY apps/api/pyproject.toml ./apps/api/
COPY apps/api/src ./apps/api/src
RUN pip install --no-cache-dir ./apps/api \
    && useradd --system --create-home career \
    && mkdir -p /data/logs \
    && chown career /data/logs
USER career
EXPOSE 8000
CMD ["uvicorn", "career_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
