#!/bin/sh
# MyMusic tty1 console UI launcher (fbterm renders CJK glyphs on framebuffer)
export LANG=zh_CN.UTF-8
export TERM=fbterm
cd /opt/mymusic || exit 1
exec /usr/bin/fbterm -n "Droid Sans Fallback" -s 16 -e utf8 -- /usr/bin/python3 /opt/mymusic/console_ui.py
