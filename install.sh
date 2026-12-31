#!/usr/bin/env bash
# ============================================================
# 我的音乐 / mymusic — Debian 12 (x86_64) 安装脚本
#   sudo ./install.sh [--prefix DIR] [--data DIR] [--skip-deps]
#                      [--no-start] [--no-mpd-conf] [--dry-run]
# ============================================================
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${MYMUSIC_INSTALL_DIR:-/opt/mymusic}"
DATA="${MYMUSIC_DATA_DIR:-/var/lib/mymusic}"
CFG_DIR=/etc/mymusic
UNIT="${MYMUSIC_UNIT:-/etc/systemd/system/mymusic.service}"
MPDCONF=/etc/mpd.conf

SKIP_DEPS=0 NO_START=0 DRY=0 NO_MPD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2;;
    --data) DATA="$2"; shift 2;;
    --skip-deps) SKIP_DEPS=1; shift;;
    --no-start) NO_START=1; shift;;
    --no-mpd-conf) NO_MPD=1; shift;;
    --dry-run) DRY=1; shift;;
    -h|--help) sed -n '2,8p' "$0"; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done

say()  { printf '\n== %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }
run()  { if [ "$DRY" = 1 ]; then printf '  [dry-run]'; printf ' %q' "$@"; echo; else "$@"; fi; }

if [ "$(id -u)" -ne 0 ] && [ "$DRY" != 1 ]; then
  echo "请用 sudo 运行（或 --dry-run 只看会做什么）" >&2; exit 1
fi

# ---------- 1. 系统检查 ----------
say "系统检查"
if [ -r /etc/os-release ]; then . /etc/os-release; echo "  ${PRETTY_NAME:-unknown}"; fi
if command -v python3 >/dev/null 2>&1; then echo "  python3: $(python3 --version 2>&1)"; else echo "  python3: 未安装（将在依赖步骤安装）"; fi
command -v systemctl >/dev/null || warn "没有 systemctl（非 systemd 系统）"
[ -f "$SRC/server.py" ] || { echo "找不到 $SRC/server.py" >&2; exit 1; }

# ---------- 2. 依赖 ----------
if [ "$SKIP_DEPS" = 0 ]; then
  say "安装依赖（apt）"
  export DEBIAN_FRONTEND=noninteractive
  run apt-get update -y
  run apt-get install -y --no-install-recommends python3 alsa-utils mpd mpc avahi-daemon curl
  for p in bluez bluez-alsa-utils shairport-sync upmpdcli samba wpasupplicant iw cifs-utils wsdd; do
    run apt-get install -y --no-install-recommends "$p" || warn "$p 安装失败（可选组件，跳过）"
  done
fi

command -v python3 >/dev/null 2>&1 || { echo "需要 python3（请安装 python3 后重跑）" >&2; exit 1; }

# ---------- 3. 拷贝程序 ----------
say "安装程序 → $PREFIX"
run install -d "$PREFIX/www"
run cp -a "$SRC/server.py" "$PREFIX/server.py"
run cp -a "$SRC/www/." "$PREFIX/www/"
run chmod 755 "$PREFIX/server.py"
run cp -a "$SRC/system/mpd.conf.portable" "$PREFIX/mpd.conf.portable"
run cp -a "$SRC/config.example.json" "$PREFIX/config.example.json"
run cp -a "$SRC/licenses.json" "$PREFIX/licenses.json"

# ---------- 4. 数据目录 / 配置 ----------
say "数据目录 $DATA"
run install -d "$DATA"
if [ -f "$SRC/web-radio.default.json" ] && [ ! -f "$DATA/web-radio.json" ] && [ ! -f /data/favourites/my-web-radio ]; then
  run cp "$SRC/web-radio.default.json" "$DATA/web-radio.json"
fi

say "配置 $CFG_DIR/config.json"
run install -d "$CFG_DIR"
if [ -f "$CFG_DIR/config.json" ]; then
  echo "  已存在，保留"
elif [ "$DRY" = 1 ]; then
  echo "  [dry-run] 写 config.json（paths.data=$DATA）"
else
  cat > "$CFG_DIR/config.json" <<EOF
{
  "audio": {"card": null, "mixer": null},
  "wifi": {"iface": null},
  "bluetooth": {"hci": null},
  "paths": {"data": "$DATA", "radio": null},
  "setup_done": false
}
EOF
fi

# ---------- 5. MPD 配置 ----------
if [ "$NO_MPD" = 0 ]; then
  say "MPD 配置 → $MPDCONF"
  if [ -f "$MPDCONF" ] && [ ! -f "$MPDCONF.pre-mymusic" ]; then
    run cp -a "$MPDCONF" "$MPDCONF.pre-mymusic"
  fi
  run cp "$SRC/system/mpd.conf.portable" "$MPDCONF"
fi

# ---------- 6. systemd ----------
say "systemd unit → $UNIT"
if [ "$DRY" = 1 ]; then
  echo "  [dry-run] 写 $UNIT"
else
  cat > "$UNIT" <<UNIT
[Unit]
Description=我的音乐 · 数播控制台 (mymusic)
After=network.target sound.target mpd.service
Wants=mpd.service

[Service]
Type=simple
Environment=MYMUSIC_DATA=$DATA
WorkingDirectory=$PREFIX
ExecStart=/usr/bin/python3 $PREFIX/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT
  chmod 644 "$UNIT"
fi

# ---------- 6a. upmpdcli 外部音量脚本 ----------
if [ -f "$SRC/system/upmpdcli-getvolume.sh" ]; then
  say "upmpdcli 音量脚本 → /usr/local/bin"
  run install -m 755 "$SRC/system/upmpdcli-getvolume.sh" /usr/local/bin/mymusic-getvolume
  run install -m 755 "$SRC/system/upmpdcli-setvolume.sh" /usr/local/bin/mymusic-setvolume
fi

# ---------- 6b. USB 音乐自动挂载 ----------
if [ -f "$SRC/system/90-usb-music.rules" ]; then
  say "USB 音乐自动挂载 (udev)"
  run install -m 755 "$SRC/system/usb-music-mount.sh" /usr/local/sbin/usb-music-mount.sh
  run install -m 755 "$SRC/system/usb-music-umount.sh" /usr/local/sbin/usb-music-umount.sh
  run install -m 644 "$SRC/system/90-usb-music.rules" /etc/udev/rules.d/90-usb-music.rules
  if command -v udevadm >/dev/null 2>&1; then run udevadm control --reload-rules || warn "udevadm reload 失败（可忽略）"; fi
fi

# ---------- 6c. 蓝牙自动重连 timer ----------
if [ -f "$SRC/system/wom-bt-autoconnect.sh" ]; then
  say "蓝牙自动重连 timer"
  run install -m 755 "$SRC/system/wom-bt-autoconnect.sh" /usr/local/bin/wom-bt-autoconnect.sh
  run install -m 644 "$SRC/system/wom-bt-autoconnect.service" /etc/systemd/system/wom-bt-autoconnect.service
  run install -m 644 "$SRC/system/wom-bt-autoconnect.timer" /etc/systemd/system/wom-bt-autoconnect.timer
fi

# ---------- 6d. wsdd（Windows 网络发现）wrapper + unit ----------
if [ -f "$SRC/system/wsdd-run.sh" ]; then
  say "wsdd 包装脚本 + unit"
  run install -m 755 "$SRC/system/wsdd-run.sh" /usr/local/bin/mymusic-wsdd
  run install -m 644 "$SRC/system/wsdd.service" /etc/systemd/system/wsdd.service
fi

# ---------- 6e. shairport-sync / upmpdcli 配置模板 ----------
HOSTSHORT="$(hostname -s 2>/dev/null || hostname 2>/dev/null || cat /etc/hostname 2>/dev/null || echo mymusic)"
HOSTSHORT="${HOSTSHORT%%.*}"
if [ -f "$SRC/system/shairport-sync.conf.portable" ]; then
  say "shairport-sync 配置 → /etc/shairport-sync.conf"
  if [ -f /etc/shairport-sync.conf ] && [ ! -f /etc/shairport-sync.conf.pre-mymusic ]; then
    run cp -a /etc/shairport-sync.conf /etc/shairport-sync.conf.pre-mymusic
  fi
  if [ "$DRY" = 1 ]; then echo "  [dry-run] 写 /etc/shairport-sync.conf (name=$HOSTSHORT)"
  else sed "s/{{HOSTNAME}}/$HOSTSHORT/g" "$SRC/system/shairport-sync.conf.portable" > /etc/shairport-sync.conf
  fi
fi
if [ -f "$SRC/system/upmpdcli.conf.portable" ]; then
  say "upmpdcli 配置 → /etc/upmpdcli.conf"
  if [ -f /etc/upmpdcli.conf ] && [ ! -f /etc/upmpdcli.conf.pre-mymusic ]; then
    run cp -a /etc/upmpdcli.conf /etc/upmpdcli.conf.pre-mymusic
  fi
  if [ "$DRY" = 1 ]; then echo "  [dry-run] 写 /etc/upmpdcli.conf (friendlyname=$HOSTSHORT)"
  else sed "s/{{HOSTNAME}}/$HOSTSHORT/g" "$SRC/system/upmpdcli.conf.portable" > /etc/upmpdcli.conf
  fi
fi

# ---------- 6f. 文档与许可 ----------
say "文档 / 许可 → /usr/share/doc/mymusic/"
run install -d /usr/share/doc/mymusic/licenses/copyright
run cp -a "$SRC/LICENSE" /usr/share/doc/mymusic/LICENSE
run cp -a "$SRC/docs/THIRD-PARTY-NOTICES.md" /usr/share/doc/mymusic/
run cp -a "$SRC/licenses/." /usr/share/doc/mymusic/licenses/
for p in mpd bluez-alsa-utils shairport-sync upmpdcli samba avahi-daemon python3; do
  if [ -f "/usr/share/doc/$p/copyright" ]; then
    run cp "/usr/share/doc/$p/copyright" "/usr/share/doc/mymusic/licenses/copyright/$p.txt" || true
  fi
done

# ---------- 7. 启动 + 声卡探测 ----------
if [ "$NO_START" = 0 ]; then
  say "启动服务"
  run systemctl daemon-reload
  run systemctl enable --now mymusic
  if [ -f /etc/systemd/system/wom-bt-autoconnect.timer ]; then
    run systemctl enable --now wom-bt-autoconnect.timer
  fi
  if command -v wsdd >/dev/null 2>&1 || [ -f /opt/wsdd/wsdd.py ]; then
    run systemctl enable --now wsdd || warn "wsdd 启动失败（可忽略）"
  fi
  if [ "$DRY" != 1 ]; then
    sleep 2
    say "探测声卡并生成 asound.conf"
    if curl -sf --max-time 20 http://127.0.0.1:8088/api/audio >/dev/null; then
      curl -sS --max-time 30 -X POST http://127.0.0.1:8088/api/audio/apply \
           -H 'Content-Type: application/json' -d '{}' | head -c 300; echo
    else
      warn "服务还没起来；稍后可手动: curl -X POST http://127.0.0.1:8088/api/audio/apply -d '{}'"
    fi
  fi
fi

say "完成"
cat <<EOF
  网页:  http://<本机IP>:8088/
  服务:  systemctl status mymusic
  配置:  $CFG_DIR/config.json
  数据:  $DATA
  查看候选声卡: curl -s http://127.0.0.1:8088/api/audio
EOF
