#!/bin/sh
# MyMusic 主机 kiosk: cage (Wayland 单窗口) + cog (WPE WebKit) 打开网页端 ?host=1
export LANG=zh_CN.UTF-8
export XDG_RUNTIME_DIR=/run/mymusic-kiosk
export XCURSOR_THEME=Adwaita
export XCURSOR_SIZE=28
export WLR_RENDERER_ALLOW_SOFTWARE=1
export WLR_DRM_NO_ATOMIC=1
export WLR_NO_HARDWARE_CURSORS=1
# 光标 workaround：wlroots 0.15 的 xcursor 主题在 new_output 才加载 → 开机时早到的鼠标
# （以及 console↔kiosk 切换后）cursor image 为 NULL，指针看不见（但能移动）。
# 周期性 uinput poke（新输入设备 → cage update_capabilities → set_cursor_image）：
# 前 ~1 分钟每 5s 一次，之后每 30s 一次。
(
  sleep 3
  n=0
  while true; do
    /usr/bin/python3 /usr/local/bin/mymusic-cursor-poke.py
    n=$((n+1))
    if [ "$n" -lt 12 ]; then sleep 5; else sleep 30; fi
  done
) &
exec /usr/bin/cage -s -- /usr/bin/cog -P wl --scale=1.2 -b '#101018' "http://127.0.0.1:8088/?host=1"