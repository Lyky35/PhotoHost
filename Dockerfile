FROM python:3.13-slim-trixie

# ffmpeg: video thumbnails (+ ffprobe for durations)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/phothost

COPY requirements.txt .
RUN pip install --no-cache-dir -U pip \
    && pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV PH_DATADIR=/data \
    PH_LIBRARY=/library \
    PH_PORT=8000 \
    PYTHONUNBUFFERED=1

RUN mkdir -p /data /library
VOLUME ["/data"]

EXPOSE 8000

CMD ["python", "-m", "app"]