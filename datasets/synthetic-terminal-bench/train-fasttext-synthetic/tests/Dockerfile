FROM python:3.13-slim-bookworm

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential git ca-certificates \
    && git clone --depth 1 --branch v0.9.2 \
       https://github.com/facebookresearch/fastText.git /opt/fastText \
    && make -C /opt/fastText \
    && install -m 0755 /opt/fastText/fasttext /usr/local/bin/fasttext \
    && rm -rf /var/lib/apt/lists/*
