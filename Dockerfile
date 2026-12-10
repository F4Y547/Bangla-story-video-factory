FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    BSVF_HOST=0.0.0.0 \
    BSVF_PORT=8080

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN mkdir -p projects storage

EXPOSE 8080
CMD ["python", "run.py"]
