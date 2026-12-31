#!/bin/bash
# Unmount a USB music partition previously mounted under /media/.
K="$1"; DEV="/dev/$K"
[ -b "$DEV" ] || exit 0
while read -r src tgt fst rest; do
  case "$tgt" in
    /media/*)
      if [ "$src" = "$DEV" ]; then
        umount "$tgt" && logger -t usb-music "unmounted $tgt"
        rm -f "/var/lib/mpd/music/USB/${tgt##*/}" 2>/dev/null
        rmdir "$tgt" 2>/dev/null
      fi ;;
  esac
done < /proc/mounts
/usr/bin/mpc update >/dev/null 2>&1
exit 0
