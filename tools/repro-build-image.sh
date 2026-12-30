#!/bin/bash
# MyMusic 可复现构建：从上一版 released .img.zst + 当前源码重打一个新镜像
#
# 用法（在 Linux x86_64 主机，需要 root + losetup + e2fsck + zstd）：
#   在 mymusic 源码根目录执行:
#     sudo bash tools/repro-build-image.sh <上一版.img.zst> <输出.img.zst>
#
# 说明：这是「同一输入 → 可重复得到同一流程结果」的脚本化构建（不是 bit-for-bit 可复现：
# 镜像内有时间戳 / ext4 UUID 等会变化）。它重现了开发时手工打的：解压→挂载 root 分区→
# 替换 server.py / www/index.html→fsck→zstd -3 的流程。
# 分区布局（MyMusic-X86_64-0.9.1）：root 偏移 537919488 字节，长度 3221225472 字节（3 GiB）。
set -euo pipefail

BASE="${1:?usage: repro-build-image.sh <base.img.zst> <out.img.zst>}"
OUT="${2:?usage: repro-build-image.sh <base.img.zst> <out.img.zst>}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$SRC/server.py" ] || { echo "找不到 $SRC/server.py"; exit 1; }
[ -f "$SRC/www/index.html" ] || { echo "找不到 $SRC/www/index.html"; exit 1; }
[ "$(id -u)" = 0 ] || { echo "请用 sudo 运行"; exit 1; }

IMG="$(mktemp /tmp/mymusic-repro-XXXXXX.img)"
MNT="$(mktemp -d /tmp/mymusic-repro-XXXXXX.mnt)"
LOOP=""
cleanup(){ set +e; [ -n "$LOOP" ] && umount "$MNT" >/dev/null 2>&1 && losetup -d "$LOOP" >/dev/null 2>&1; rm -rf "$MNT" "$IMG" 2>/dev/null; }
trap cleanup EXIT

echo "[1/5] zstd decompress $BASE"
zstd -d -q -f "$BASE" -o "$IMG"
echo "[2/5] mount root partition (offset 537919488, size 3221225472)"
LOOP="$(losetup -f --show --offset 537919488 --sizelimit 3221225472 "$IMG")"
mount "$LOOP" "$MNT"
echo "[3/5] install server.py + www/index.html"
install -m 644 "$SRC/server.py" "$MNT/opt/mymusic/server.py"
install -m 644 "$SRC/www/index.html" "$MNT/opt/mymusic/www/index.html"
rm -rf "$MNT/opt/mymusic/__pycache__"
echo "[4/5] fsck"
umount "$MNT"; e2fsck -f -y "$LOOP" >/dev/null 2>&1 || true
losetup -d "$LOOP"; LOOP=""
echo "[5/5] zstd -3 -> $OUT"
zstd -T0 -3 -q -f -o "$OUT" "$IMG"
chmod 644 "$OUT"
echo "== sha256 =="
sha256sum "$IMG" "$OUT"
echo "done: $OUT"
