FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -u 1000 -m app && mkdir -p /data && chown -R app /data
USER app
ENV SERVER_HOST=0.0.0.0 SERVER_PORT=8000 DB_PATH=/data/fc27_clubs.db BACKUP_DIR=/data/backups
EXPOSE 8000
CMD ["python", "__main__.py", "both"]
