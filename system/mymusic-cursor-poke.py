#!/usr/bin/python3
# 触发 cage 重新 update_capabilities → wlr_xcursor_manager_set_cursor_image 才会生效
import time
from evdev import UInput, ecodes as e

try:
    ui = UInput({e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT], e.EV_REL: [e.REL_X, e.REL_Y]}, name='mymusic-cursor-poke')
    time.sleep(1.5)
    ui.close()
except Exception:
    pass