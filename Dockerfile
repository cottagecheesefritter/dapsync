FROM denoland/deno:bin-2.9.7 AS deno

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    HOME=/config \
    XDG_CACHE_HOME=/config/cache \
    DENO_DIR=/config/cache/deno
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*
# yt-dlp's JavaScript runtime for YouTube's player challenges
COPY --from=deno /deno /usr/local/bin/deno
COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
COPY deploy/entrypoint.sh /entrypoint.sh
COPY app /app
WORKDIR /app
EXPOSE 8484
ENTRYPOINT ["/entrypoint.sh"]
