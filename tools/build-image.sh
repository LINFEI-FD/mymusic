#!/bin/bash
# MyMusic 整盘镜像生成（在设备上以 root 运行）
#   usage: sudo bash /opt/mymusic/tools/build-image.sh [OUT.img.zst]
# 输出：压缩后的整盘镜像（含分区表 + EFI + root + swap）+ .sha256
set -u
DEV=/dev/mmcblk0
OUT="${1:-/tmp/mymusic-wyse3040.img.zst}"

command -v zstd >/dev/null 2>&1 || { echo "zstd 未安装，退出"; exit 1; }
[ -b "$DEV" ] || { echo "$DEV 不存在"; exit 1; }

AVAIL=$(df --output=avail -B1 "$(dirname "$OUT")" | tail -1 | tr -d ' ')
NEED=$((3 * 1024 * 1024 * 1024))
if [ "${AVAIL:-0}" -lt "$NEED" ]; then
  echo "空间不足：$(dirname "$OUT") 可用 $((AVAIL/1048576))MB，需要 >=3GB"; exit 1
fi

# 防呆：输出路径在源盘 /dev/mmcblk0 上 → dd 会把正在写的输出文件也读进去（自包含）
SRCDEV=$(findmnt -no SOURCE --target "$(dirname "$OUT")" 2>/dev/null || true)
case "$SRCDEV" in
  /dev/mmcblk0*)
    if [ "${ALLOW_SELF:-0}" != 1 ]; then
      echo "输出 $OUT 在源盘 $SRCDEV 上：会自包含（镜像套镜像）。"
      echo "请用 ssh 流式导出到本机（dd | zstd）或输出到外部 USB；确需如此用 ALLOW_SELF=1 重跑。"
      exit 1
    fi ;;
esac

echo "== selfcheck gate =="
bash /opt/mymusic/tools/selfcheck.sh --out /tmp/mymusic-selfcheck.img.txt
RC=$?
if [ "$RC" -ge 2 ]; then echo "selfcheck FAIL -> 不出镜像"; exit 2; fi
echo "selfcheck rc=$RC (0=PASS 或 1=WARN，WARN 可接受)"

echo "== sync + drop caches =="
sync
echo 3 > /proc/sys/vm/drop_caches

echo "== dd $DEV | zstd -> $OUT =="
T0=$(date +%s)
dd if="$DEV" bs=4M status=none iflag=direct 2>/dev/null | zstd -T0 -3 -q -f -o "$OUT"
RC=$?
if [ $RC -ne 0 ]; then echo "dd/zstd 失败 rc=$RC"; exit $RC; fi

sync
T1=$(date +%s)
ls -lh "$OUT"
echo "elapsed: $((T1-T0))s"
sha256sum "$OUT" | tee "$OUT.sha256"
echo "== done =="
