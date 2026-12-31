#!/bin/bash
# Auto-mount a USB music partition under /media/<label-or-dev>.
# Called from udev: %k (kernel name), %E{ID_FS_LABEL}, %E{ID_FS_TYPE}
K="$1"; LABEL="${2:-}"; TYPE="${3:-auto}"
DEV="/dev/$K"
[ -b "$DEV" ] || exit 0

sanitize() { printf '%s' "$1" | tr ' /\\:*?"<>|' '_________' | sed 's/[^[:alnum:]_.-]/_/g'; }

NAME="$(sanitize "$LABEL")"
[ -n "$NAME" ] || NAME="$K"
MP="/media/$NAME"
mkdir -p "$MP" 2>/dev/null

# already mounted?
if mountpoint -q "$MP"; then exit 0; fi

OPT="ro,noatime,iocharset=utf8,uid=1000,gid=1000"
ok=0
case "$TYPE" in
  vfat)   mount -t vfat -o "$OPT,umask=022" "$DEV" "$MP" && ok=1 ;;
  exfat)  { mount -t exfat -o "$OPT" "$DEV" "$MP" || mount.exfat-fuse -o "$OPT" "$DEV" "$MP"; } && ok=1 ;;
  ntfs|ntfs3) { mount -t ntfs3 -o "$OPT" "$DEV" "$MP" || ntfs-3g -o "$OPT" "$DEV" "$MP"; } && ok=1 ;;
  ext2|ext3|ext4) mount -t "$TYPE" -o ro,noatime "$DEV" "$MP" && ok=1 ;;
  *)      mount -o ro,noatime "$DEV" "$MP" && ok=1 ;;
esac
if [ "$ok" = "1" ]; then
  logger -t usb-music "mounted $DEV -> $MP"
  # 链进 MPD 音乐目录 → 曲库能扫到（MPD 默认 follow_outside_symlinks=yes）
  mkdir -p /var/lib/mpd/music/USB 2>/dev/null
  ln -sfn "$MP" "/var/lib/mpd/music/USB/$NAME" 2>/dev/null
  /usr/bin/mpc update >/dev/null 2>&1
else
  logger -t usb-music "failed to mount $DEV ($TYPE)"
fi
exit 0
