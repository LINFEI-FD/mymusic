#!/bin/bash
# Reconnect the preferred paired Bluetooth device when disconnected.
# Data dir comes from /etc/mymusic/config.json (paths.data) or the default.
CFG=/etc/mymusic/config.json
DATA=""
if [ -r "$CFG" ] && command -v python3 >/dev/null 2>&1; then
  DATA=$(python3 - "$CFG" <<'PY' 2>/dev/null
import json, sys
try:
    print((json.load(open(sys.argv[1])).get('paths') or {}).get('data') or '')
except Exception:
    pass
PY
)
fi
if [ -z "$DATA" ]; then
  if [ -d /data/mymusic ]; then DATA=/data/mymusic; else DATA=/var/lib/mymusic; fi
fi
STATE="$DATA/bt_state.json"
PREF=""
[ -f "$STATE" ] && PREF=$(python3 -c "import json;print((json.load(open('$STATE')) or {}).get('mac',''))" 2>/dev/null)
devs=$(bluetoothctl devices 2>/dev/null | sed -n 's/^Device \([0-9A-Fa-f:]\{17\}\) .*/\1/p')
[ -z "$devs" ] && exit 0
TARGET=""; FIRST=""
for m in $devs; do
  info=$(bluetoothctl info "$m" 2>/dev/null)
  case "$info" in *"Connected: yes"*) exit 0 ;; esac
  case "$info" in
    *"Paired: yes"*)
      [ -z "$FIRST" ] && FIRST="$m"
      [ "$m" = "$PREF" ] && TARGET="$m"
      ;;
  esac
done
[ -z "$TARGET" ] && TARGET="$FIRST"
[ -z "$TARGET" ] && exit 0
timeout 25 bluetoothctl connect "$TARGET" >/dev/null 2>&1
exit 0
