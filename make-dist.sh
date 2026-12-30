#!/usr/bin/env bash
# 打发布包 → dist/
#   bash make-dist.sh
# 产物：
#   dist/mymusic-<ver>.tar.gz   安装包（= 完整源码：Python/HTML 无需编译）
#   dist/SHA256SUMS
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SRC"

VER=$(python3 - <<'PY'
import re
m = re.search(r"^APP_VERSION\s*=\s*'([^']+)'", open('server.py', encoding='utf-8').read(), re.M)
print(m.group(1) if m else '0.0.0')
PY
)

FILES=(
  install.sh uninstall.sh INSTALL.md RELEASE-NOTES.md server.py licenses.json LICENSE THIRD-PARTY-NOTICES.md SOURCE-OFFER.md
  README-v2.md PORTABILITY.md config.example.json mpd.conf.portable
  shairport-sync.conf.portable upmpdcli.conf.portable
  upmpdcli-getvolume.sh upmpdcli-setvolume.sh
  wom-bt-autoconnect.sh wom-bt-autoconnect.service wom-bt-autoconnect.timer
  wsdd-run.sh wsdd.service 90-usb-music.rules usb-music-mount.sh usb-music-umount.sh
  web-radio.default.json
)

OUT="$SRC/dist"
STAGE="$OUT/_stage/mymusic-$VER"
rm -rf "$OUT/_stage"
mkdir -p "$STAGE"

for f in "${FILES[@]}"; do
  if [ ! -f "$SRC/$f" ]; then echo "缺少文件: $f" >&2; exit 1; fi
  cp -a "$SRC/$f" "$STAGE/$f"
done

cp -a "$SRC/www" "$STAGE/www"
cp -a "$SRC/licenses" "$STAGE/licenses"
# 用户上传的背景图（个人图片）不随发行包分发；保留空目录
rm -rf "$STAGE/www/backgrounds"
mkdir -p "$STAGE/www/backgrounds"
find "$STAGE" -type d -name '__pycache__' -prune -exec rm -rf {} +

# 执行位（scp 上传可能丢权限位）
chmod 755 "$STAGE/install.sh" "$STAGE/uninstall.sh" "$STAGE"/*.sh "$STAGE/server.py"

# 必带项自检
for f in server.py www/index.html install.sh LICENSE licenses/GPL-3.txt licenses.json; do
  [ -e "$STAGE/$f" ] || { echo "stage 缺少 $f" >&2; exit 1; }
done

tar -C "$OUT/_stage" -czf "$OUT/mymusic-$VER.tar.gz" "mymusic-$VER"
( cd "$OUT" && sha256sum "mymusic-$VER.tar.gz" > SHA256SUMS )

rm -rf "$OUT/_stage"
echo "OK: $OUT/mymusic-$VER.tar.gz"
echo "files: $(tar -tzf "$OUT/mymusic-$VER.tar.gz" | wc -l)"
