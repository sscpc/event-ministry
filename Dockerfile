FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
# Data (database, signing key, uploads, backups) lives in /data. Mount a persistent disk there.
ENV EM_DB_PATH=/data/em.db EM_INSTANCE_DIR=/data/instance EM_STORAGE_DIR=/data/storage EM_TRUST_PROXY=1
EXPOSE 8000
CMD ["sh", "-c", "gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 'server:create_app()'"]
