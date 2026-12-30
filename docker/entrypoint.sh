#!/bin/bash
# MyMusic Docker 轻量版 entrypoint：生成 MPD 配置 → 启动 mpd + server.py
set -e

export MYMUSIC_DOCKER=1
export MYMUSIC_DATA="${MYMUSIC_DATA:-/data}"
export MYMUSIC_CFG_DIR="${MYMUSIC_CFG_DIR:-/data/config}"
export MYMUSIC_MUSIC_DIR="${MYMUSIC_MUSIC_DIR:-/music}"

mkdir -p "$MYMUSIC_DATA/mpd/playlists" "$MYMUSIC_CFG_DIR"
mkdir -p "$MYMUSIC_MUSIC_DIR" 2>/dev/null || true
chown -R mpd:audio "$MYMUSIC_DATA/mpd" 2>/dev/null || true

cat > /etc/mpd.conf <<EOF
music_directory     "$MYMUSIC_MUSIC_DIR"
playlist_directory  "$MYMUSIC_DATA/mpd/playlists"
db_file             "$MYMUSIC_DATA/mpd/database"
state_file          "$MYMUSIC_DATA/mpd/state"
log_file            "$MYMUSIC_DATA/mpd/mpd.log"
user                "mpd"
group               "audio"
bind_to_address     "127.0.0.1"
port                "6600"
auto_update         "no"
restore_paused      "yes"

input {
    plugin "curl"
}

# Docker 轻量版默认唯一输出：网页播放（httpd 流，MP3 192k）
audio_output {
    type            "httpd"
    name            "web"
    port            "8890"
    bind_to_address "0.0.0.0"
    encoder         "lame"
    bitrate         "192"
    format          "48000:16:2"
    enabled         "yes"
}

audio_buffer_size   "2048"
max_connections     "20"
filesystem_charset  "UTF-8"
EOF

echo "[mymusic-docker] starting mpd (music=$MYMUSIC_MUSIC_DIR data=$MYMUSIC_DATA)"
runuser -u mpd -- /usr/bin/mpd --no-daemon /etc/mpd.conf &
MPD_PID=$!

echo "[mymusic-docker] starting mymusic server"
python3 /opt/mymusic/server.py &
SRV_PID=$!

trap 'kill $SRV_PID $MPD_PID 2>/dev/null || true; wait' TERM INT
wait -n $SRV_PID $MPD_PID
