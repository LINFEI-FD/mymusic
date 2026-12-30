FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    MYMUSIC_DOCKER=1 \
    MYMUSIC_DATA=/data \
    MYMUSIC_CFG_DIR=/data/config \
    MYMUSIC_MUSIC_DIR=/music

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 mpd ca-certificates curl tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/mymusic
COPY server.py /opt/mymusic/
COPY www/ /opt/mymusic/www/
COPY tools/ /opt/mymusic/tools/
COPY licenses/ /opt/mymusic/licenses/
COPY licenses.json /opt/mymusic/
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && mkdir -p /data/config /data/mpd/playlists /music

EXPOSE 8088 8890
VOLUME ["/data", "/music"]
ENTRYPOINT ["/entrypoint.sh"]
