#!/bin/sh
# 启动 wsdd（Windows 网络发现）。
# 不指定 -i：让 wsdd 监听所有网卡 — 换网 / WiFi↔有线切换后仍能在新网卡上广播。
# （之前写死 -i <启动时网卡>：换网络环境后 wsdd 还绑在旧网卡 → Windows 看不到设备）
set -- --shortlog -4

if [ -f /opt/wsdd/wsdd.py ]; then
  exec /usr/bin/python3 /opt/wsdd/wsdd.py "$@"
elif command -v wsdd >/dev/null 2>&1; then
  exec wsdd "$@"
fi
echo "wsdd not found" >&2
exit 1