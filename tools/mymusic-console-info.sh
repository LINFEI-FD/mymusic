#!/bin/bash
# 我的音乐 · tty1 开机信息页 (/etc/issue) + 登录欢迎 (/etc/motd) 生成器
set -u
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
HOST=$(hostname 2>/dev/null || echo mymusic)
IFACE=$(ip -4 -o addr show scope global 2>/dev/null | awk 'NR==1{split($2,a,"@"); print a[1]}')
IP=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1)
SSID=""
if [ -n "${IFACE:-}" ] && [ -d "/sys/class/net/$IFACE/wireless" ]; then
  SSID=$(iw dev "$IFACE" link 2>/dev/null | sed -n 's/^[[:space:]]*SSID: //p' | head -n1)
fi
MAC=$(cat "/sys/class/net/${IFACE:-mlan0}/address" 2>/dev/null || echo -)
FIRSTUSER=$(awk -F: '$3>=1000 && $3<65000 {print $1; exit}' /etc/passwd)
[ -z "${FIRSTUSER:-}" ] && FIRSTUSER=mymusic
DISKUSED=$(df -h / 2>/dev/null | awk 'NR==2{print $3" / "$2}')
DISKPCT=$(df -P / 2>/dev/null | awk 'NR==2{print $5}')
STORAGE_BLOCK=$(python3 - <<'PY'
import json, os, urllib.request
spaces = []
try:
    with urllib.request.urlopen('http://127.0.0.1:8088/api/storage/list', timeout=3) as r:
        spaces = json.loads(r.read().decode('utf-8')).get('spaces') or []
except Exception:
    try:
        with open('/var/lib/mymusic/storage_spaces.json', encoding='utf-8') as f:
            spaces = json.load(f).get('spaces') or []
        for sp in spaces:
            mp = sp.get('mount') or ''
            try:
                if not mp or not os.path.ismount(mp):
                    sp['mounted'] = False
                    continue
                st = os.statvfs(mp)
                cap = st.f_blocks * st.f_frsize / (1024.0 ** 3)
                free = st.f_bavail * st.f_frsize / (1024.0 ** 3)
                sp['capacity_gb'] = round(cap, 1)
                sp['used_gb'] = round(cap - free, 1)
                sp['mounted'] = True
            except Exception:
                sp['mounted'] = False
    except Exception:
        spaces = []
if not spaces:
    print('  其他空间   暂无存储空间')
else:
    print('  其他空间')
    for sp in spaces:
        nm = sp.get('name') or '?'
        if not sp.get('mounted'):
            print('    %s：未挂载' % nm)
            continue
        try:
            cap = float(sp.get('capacity_gb') or 0)
            used = float(sp.get('used_gb') or 0)
            pct = ('%d%%' % round(used * 100.0 / cap)) if cap > 0 else '-'
            print('    %s：%.1fG / %.1fG（%s 已用）' % (nm, used, cap, pct))
        except Exception:
            print('    %s：-' % nm)
PY
)
KERNEL=$(uname -r)
VER=$(grep -m1 -o "^APP_VERSION = '[^']*'" /opt/mymusic/server.py 2>/dev/null | cut -d"'" -f2)
[ -z "${VER:-}" ] && VER="0.9.1"
VENDOR=$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null)
MODEL=$(cat /sys/class/dmi/id/product_name 2>/dev/null)
SERIAL=$(cat /sys/class/dmi/id/product_serial 2>/dev/null)
SETUP=$(python3 -c "import json;print('1' if json.load(open('/etc/mymusic/config.json')).get('setup_done') else '0')" 2>/dev/null || echo 0)
WARN=""
[ "$SETUP" != "1" ] && WARN="  !! 尚未完成首次设置 — 请打开下方 Web UI 完成设置。"
if [ -n "${IP:-}" ]; then URL="http://$IP:8088/"; SSHLINE="ssh $FIRSTUSER@$IP"; else URL="（等待网络）"; SSHLINE="（等待网络）"; fi

QR=/tmp/mymusic-console-qr.txt
: > "$QR"
if [ -n "${IP:-}" ] && command -v qrencode >/dev/null 2>&1; then
  qrencode -t ANSI -l L -m 1 -o "$QR" "$URL" 2>/dev/null || true
fi

NEW=$(cat <<EOF
==============================================================
                   M Y   M U S I C   v$VER
                         网络音乐播放器
==============================================================
  主机名     $HOST
  IP 地址    ${IP:-（暂无网络）}
  Wi-Fi      ${SSID:--}   (MAC $MAC)
  系统盘占用 $DISKUSED  （$DISKPCT 已用）
$STORAGE_BLOCK

  型号       $VENDOR $MODEL
  序列号     $SERIAL
  内核       $KERNEL
  Web UI     $URL
  SSH        $SSHLINE
  用户       $FIRSTUSER   （密码于安装时设置）
$WARN
  扫码打开 Web UI：
EOF
)
if [ -s "$QR" ]; then NEW="$NEW"$'\n\n'"$(cat "$QR")"$'\n\n'; fi
NEW="$NEW"$'\n'"=============================================================="

CHANGED=0
if [ "$NEW" != "$(cat /etc/issue 2>/dev/null)" ]; then
  printf '%s\n' "$NEW" > /etc/issue
  CHANGED=1
fi

MOTD=$(cat <<EOF2
==============================================================
   欢迎使用 MY MUSIC   -   Web UI: $URL
   主机 $HOST  |  IP ${IP:--}  |  $SSHLINE
   mpc status  |  systemctl status mymusic  |  journalctl -u mymusic -n 50
==============================================================
EOF2
)
if [ "$MOTD" != "$(cat /etc/motd 2>/dev/null)" ]; then
  printf '%s\n' "$MOTD" > /etc/motd
fi

if [ "$CHANGED" = "1" ] && ! systemctl is-active --quiet mymusic-console.service 2>/dev/null && ! who 2>/dev/null | awk '{print $2}' | grep -qx 'tty1'; then
  printf '\033[2J\033[H' > /dev/tty1 2>/dev/null || true
  systemctl try-restart getty@tty1.service >/dev/null 2>&1 || true
fi