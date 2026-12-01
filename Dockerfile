# Build: docker build --pull --build-arg PATCHED_AT=$(date +%s) --build-arg REVISION=$(git rev-parse HEAD) -t nightscout-agent .
# Run:   docker run -d --name nightscout-agent --restart unless-stopped \
#     --env-file agent.env \
#     -v nightscout-agent-data:/var/lib/nightscout-agent \
#     -p 8765:8765 \
#     nightscout-agent
#
# agent.env holds the settings in .env.example (the deploy workflow renders it from repo variables and secrets).

FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
ENV TZ=America/New_York

ARG DEBIAN_FRONTEND=noninteractive
ARG PATCHED_AT=unknown
RUN echo "Patching the base OS ($PATCHED_AT)" \
 && apt-get update \
 && apt-get -y full-upgrade \
 && apt-get install -y --no-install-recommends ca-certificates tzdata \
 && ln -snf "/usr/share/zoneinfo/$TZ" /etc/localtime && echo "$TZ" > /etc/timezone \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN groupadd --system nightscout-agent \
 && useradd --system --gid nightscout-agent --home-dir /var/lib/nightscout-agent --shell /usr/sbin/nologin nightscout-agent \
 && install -d -o nightscout-agent -g nightscout-agent /var/lib/nightscout-agent

WORKDIR /opt/nightscout-agent/app
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY nightscout_agent/ ./nightscout_agent/
ARG REVISION=unknown
RUN echo "$REVISION" > REVISION

USER nightscout-agent
VOLUME ["/var/lib/nightscout-agent"]
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=15s --start-period=2m --retries=5 \
  CMD ["python", "-m", "nightscout_agent.health"]
CMD ["python", "-m", "nightscout_agent"]
