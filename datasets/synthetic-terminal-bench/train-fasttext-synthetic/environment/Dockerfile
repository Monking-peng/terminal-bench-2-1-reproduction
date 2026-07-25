FROM python:3.13-slim-bookworm

WORKDIR /app

RUN mkdir -p /app/data

COPY make_training_data.py /tmp/make_training_data.py
RUN python /tmp/make_training_data.py /app/data/train.csv \
    && rm /tmp/make_training_data.py
