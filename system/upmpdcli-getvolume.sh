#!/bin/sh
# upmpdcli getexternalvolume — print current ALSA volume (0-99).
# Card / mixer come from /etc/mymusic/config.json (no hardcoded -c 1 SoftMaster).
CFG=/etc/mymusic/config.json
CARD=$(python3 -c "import json;a=json.load(open('$CFG')).get('audio') or {};print(a.get('card') if a.get('card') is not None else '')" 2>/dev/null)
MIX=$(python3 -c "import json;a=json.load(open('$CFG')).get('audio') or {};print(a.get('mixer') or 'SoftMaster')" 2>/dev/null)
[ -z "$CARD" ] && exit 1
amixer -c "$CARD" sget "$MIX" 2>/dev/null | sed -n 's/.*\[\([0-9][0-9]*\)%\].*/\1/p' | head -1
