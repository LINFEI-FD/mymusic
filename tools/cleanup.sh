#!/bin/bash
# MyMusic 镜像清理脚本（可重复执行）
# 用法: sudo bash cleanup.sh
# 清理内容: apt 缓存/lists、旧内核、journal 到 15M、安装日志、遗留 .deb、fstrim
set -u
echo "==== before ===="
df -h / | tail -1
du -sh /var/cache/apt /var/lib/apt/lists /var/log/journal /boot 2>/dev/null

apt-get clean
apt-get autoremove --purge -y >/dev/null 2>&1 || true

K=$(uname -r)
for pk in $(dpkg-query -W -f='${Package}\n' 'linux-image-*' 2>/dev/null); do
  case "$pk" in
    "linux-image-$K"|linux-image-amd64|linux-image-*-unsigned) : ;;
    *) echo "purge old kernel: $pk"; DEBIAN_FRONTEND=noninteractive apt-get purge -y "$pk" 2>&1 | tail -1 ;;
  esac
done

rm -rf /var/lib/apt/lists/*
journalctl --vacuum-size=15M 2>&1 | tail -1
rm -rf /var/log/installer
rm -f /var/log/apt/term.log.* /var/log/apt/history.log.*
find /var/log -maxdepth 2 -type f -name '*.gz' -delete 2>/dev/null
rm -f /home/*/fonts-unifont_*.deb
rm -rf /tmp/mymusic-* /var/tmp/mymusic-* 2>/dev/null

sync
fstrim -av 2>/dev/null | tail -2

echo "==== after ===="
df -h / | tail -1
du -sh /var/cache/apt /var/lib/apt/lists /var/log/journal /boot 2>/dev/null
echo "kernel in use: $K"
ls /boot/vmlinuz-* 2>/dev/null
