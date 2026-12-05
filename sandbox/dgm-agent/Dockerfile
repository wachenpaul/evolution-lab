# Agent image for the adapted DGM loop (owner decisions 2026-12-05):
# ordinary user, internet only through the egress proxy, no credentials.
FROM python:3.13-slim-trixie
RUN apt-get update \
 && apt-get install -y --no-install-recommends git build-essential nodejs npm curl ca-certificates ripgrep \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir openai httpx
RUN useradd --uid 10001 --user-group --home-dir /home/agent --no-create-home agent
COPY evaluate.py /opt/evolution-lab/evaluate.py
ENV HOME=/home/agent \
    PATH=/home/agent/.local/bin:/home/agent/.npm-global/bin:$PATH \
    NPM_CONFIG_PREFIX=/home/agent/.npm-global \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
WORKDIR /work
