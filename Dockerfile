FROM python:3.11-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY commands/ ./commands/
COPY jobs/ ./jobs/
COPY handlers/ ./handlers/
COPY helpers/ ./helpers/

ENV DATA_DIR=/data
ENV RUNTIME_DATA_DIR=/runtime-data
VOLUME /data
VOLUME /runtime-data

HEALTHCHECK --interval=90s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import os,time; f=os.path.join(os.environ.get('RUNTIME_DATA_DIR','/runtime-data'),'heartbeat'); exit(0 if os.path.exists(f) and time.time()-os.path.getmtime(f)<180 else 1)"

CMD ["python", "-u", "bot.py"]
