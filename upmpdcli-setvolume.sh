#!/bin/sh
# upmpdcli onvolumechange — $1 = 0..100.
# Card / mixer come from /etc/mymusic/config.json.
[ -n "$1" ] || exit 0
CFG=/etc/mymusic/config.json
CARD=$(python3 -c "import json;a=json.load(open('$CFG')).get('audio') or {};print(a.get('card') if a.get('card') is not None else '')" 2>/dev/null)
MIX=$(python3 -c "import json;a=json.load(open('$CFG')).get('audio') or {};print(a.get('mixer') or 'SoftMaster')" 2>/dev/null)
[ -z "$CARD" ] && exit 0
amixer -c "$CARD" sset "$MIX" "$1%" >/dev/null 2>&1
exit 0
