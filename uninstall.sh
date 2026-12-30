#!/usr/bin/env bash
# 卸载 我的音乐 / mymusic
#   sudo ./uninstall.sh [--purge]
set -euo pipefail

PURGE=0
for a in "$@"; do [ "$a" = "--purge" ] && PURGE=1; done
if [ "$(id -u)" -ne 0 ]; then echo "请用 sudo 运行" >&2; exit 1; fi

echo "== 停用服务"
systemctl disable --now mymusic 2>/dev/null || true
systemctl disable --now wom-bt-autoconnect.timer 2>/dev/null || true
systemctl stop wom-bt-autoconnect.service 2>/dev/null || true

echo "== 删程序与配置"
rm -rf /opt/mymusic /etc/mymusic /usr/share/doc/mymusic
rm -f /etc/systemd/system/mymusic.service
rm -f /etc/systemd/system/wom-bt-autoconnect.service /etc/systemd/system/wom-bt-autoconnect.timer
rm -f /usr/local/bin/mymusic-getvolume /usr/local/bin/mymusic-setvolume /usr/local/bin/mymusic-wsdd
rm -f /usr/local/bin/wom-bt-autoconnect.sh
rm -f /usr/local/sbin/usb-music-mount.sh /usr/local/sbin/usb-music-umount.sh
rm -f /etc/udev/rules.d/90-usb-music.rules
systemctl daemon-reload 2>/dev/null || true
if command -v udevadm >/dev/null 2>&1; then udevadm control --reload-rules 2>/dev/null || true; fi

if [ "$PURGE" = 1 ]; then
  echo "== 删除用户数据 /var/lib/mymusic"
  rm -rf /var/lib/mymusic
fi

echo "完成。未动：/etc/mpd.conf（及其 .pre-mymusic 备份）、/etc/asound.conf、"
echo "      shairport-sync / upmpdcli 配置、mpd 等 apt 包 — 需要时手动恢复/卸载。"
