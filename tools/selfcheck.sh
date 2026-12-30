#!/bin/bash
# MyMusic 镜像自查脚本  (selfcheck.sh)
# 用法:  sudo bash selfcheck.sh [--out /tmp/mymusic-selfcheck.txt]
# 退出码: 0 = 全 PASS/SKIP, 1 = 有 WARN, 2 = 有 FAIL
# 方案见 docs/SELFCHECK.md

OUT=/tmp/mymusic-selfcheck.txt
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    *) shift ;;
  esac
done
API=http://127.0.0.1:8088
PASS=0; WARN=0; FAIL=0; SKIP=0

mkdir -p "$(dirname "$OUT")" 2>/dev/null
exec > >(tee "$OUT") 2>&1

echo "================================================================"
echo " MyMusic 镜像自查   $(date '+%F %T')"
echo " host=$(hostname)  kernel=$(uname -r)  arch=$(uname -m)"
echo "================================================================"

p(){ PASS=$((PASS+1)); echo "PASS  $*"; }
w(){ WARN=$((WARN+1)); echo "WARN  $*"; }
f(){ FAIL=$((FAIL+1)); echo "FAIL  $*"; }
k(){ SKIP=$((SKIP+1)); echo "SKIP  $*"; }

# ---------------- A. 系统基础 ----------------
if . /etc/os-release 2>/dev/null && [ "${ID:-}" = debian ] && [ "${VERSION_ID:-}" = 12 ]; then
  p "A1 Debian 12 (${PRETTY_NAME:-})"
else
  w "A1 os-release = ${PRETTY_NAME:-unknown}"
fi
[ "$(uname -m)" = x86_64 ] && p "A1 arch x86_64" || f "A1 arch=$(uname -m)"

K=$(uname -r)
if [ -e "/boot/vmlinuz-$K" ] && [ -e "/boot/initrd.img-$K" ]; then
  p "A2 running kernel $K has vmlinuz+initrd"
else
  f "A2 /boot missing files for $K"
fi
NK=$(ls /boot/vmlinuz-* 2>/dev/null | wc -l)
if [ "$NK" -eq 1 ]; then
  p "A2 single kernel in /boot"
else
  w "A2 $NK kernels in /boot: $(ls /boot/vmlinuz-* 2>/dev/null | xargs -r -n1 basename | tr '\n' ' ')"
fi

U=$(df --output=pcent / 2>/dev/null | tail -1 | tr -dc '0-9'); U=${U:-100}
if [ "$U" -lt 80 ]; then p "A3 root used ${U}%"
elif [ "$U" -lt 90 ]; then w "A3 root used ${U}%"
else f "A3 root used ${U}%"; fi

MA=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo 2>/dev/null); MA=${MA:-0}
if [ "$MA" -ge 307200 ]; then p "A4 MemAvailable $((MA/1024)) MB"
elif [ "$MA" -ge 153600 ]; then w "A4 MemAvailable $((MA/1024)) MB"
else f "A4 MemAvailable $((MA/1024)) MB"; fi

if [ -n "$(swapon --show --noheadings 2>/dev/null)" ]; then
  p "A5 swap active ($(swapon --show --noheadings 2>/dev/null | awk '{print $1" "$3}' | tr '\n' ' '))"
else
  w "A5 no swap"
fi

NTPS=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || echo unknown)
if [ "$NTPS" = yes ]; then p "A6 time synced"; else w "A6 NTPSynchronized=$NTPS"; fi

NF=$(systemctl --failed --no-legend --plain 2>/dev/null | wc -l)
if [ "$NF" -eq 0 ]; then p "A7 failed units 0"
else
  f "A7 $NF failed units: $(systemctl --failed --no-legend --plain 2>/dev/null | awk '{print $1}' | tr '\n' ' ')"
fi

ERRS=$(journalctl -p 3 -b -q --no-pager 2>/dev/null \
  | grep -vE 'cherryview-pinctrl|gpiochip_lock_as_irq|CIFS: VFS|cifs_mount failed|mnt-NAS-Music\.mount|Failed to mount mnt-NAS-Music|Basic output test failed|watchdog did not stop|systemctl\[[0-9]+\]: Job failed|^--' \
  | sed '/^$/d')
EC=$(printf '%s' "$ERRS" | grep -c . )
if [ "$EC" -eq 0 ]; then p "A8 journal errors (filtered) 0"
else w "A8 journal errors $EC: $(printf '%s' "$ERRS" | tail -2 | cut -c1-160 | tr '\n' '|')"; fi

if command -v findmnt >/dev/null; then
  FM=$(findmnt --verify 2>&1); RC=$?
  if [ "$RC" -eq 0 ]; then p "A9 fstab verified by findmnt"; else w "A9 findmnt --verify rc=$RC: $(printf '%s' "$FM" | tail -1 | cut -c1-140)"; fi
fi

# ---------------- B. 功能与服务 ----------------
for s in mymusic mpd ssh; do
  if systemctl is-active --quiet "$s"; then p "B1 $s active"; else f "B1 $s inactive"; fi
done
for s in smbd nmbd wsdd avahi-daemon shairport-sync upmpdcli seatd; do
  systemctl is-active --quiet "$s" && p "B2 $s active" || w "B2 $s inactive"
done

for e in system state audio mounts radios setup; do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$API/api/$e" 2>/dev/null)
  [ "$C" = 200 ] && p "B3 /api/$e 200" || f "B3 /api/$e HTTP $C"
done

ST=$(curl -s --max-time 5 "$API/api/state" 2>/dev/null)
if [ -z "$ST" ]; then
  f "B4 /api/state empty"
else
  STATE=$(printf '%s' "$ST" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("status",{}).get("state",""))' 2>/dev/null)
  ERR=$(printf '%s' "$ST" | python3 -c 'import sys,json; print((json.load(sys.stdin).get("status",{}).get("error") or "").replace("\n"," ")[:200])' 2>/dev/null)
  if [ -n "$ERR" ]; then f "B4 mpd error: $ERR"
  elif echo " play pause stop " | grep -q " $STATE "; then p "B4 state=$STATE no error"
  else w "B4 state='$STATE'"; fi
fi

if aplay -l 2>/dev/null | grep -q 'cht-bsw-rt5672'; then p "B5 sound card cht-bsw-rt5672 present"
else f "B5 sound card cht-bsw-rt5672 not found"; fi
[ -f /etc/asound.conf ] && p "B5 /etc/asound.conf exists" || w "B5 /etc/asound.conf missing"

if curl -s --max-time 5 "$API/" 2>/dev/null | grep -q '我的音乐'; then p "B6 web / serves MyMusic page"; else f "B6 web / bad"; fi
C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$API/api/host/welcome" 2>/dev/null)
[ "$C" = 200 ] && p "B6 /api/host/welcome 200" || w "B6 /api/host/welcome HTTP $C"

CON=$(systemctl is-active mymusic-console 2>/dev/null)
KIO=$(systemctl is-active mymusic-kiosk 2>/dev/null)
if [ "$CON" = active ] && [ "$KIO" != active ]; then p "B7 console (TUI) active, kiosk inactive"
elif [ "$KIO" = active ] && [ "$CON" != active ]; then p "B7 kiosk active, console inactive"
else f "B7 console=$CON kiosk=$KIO (expect exactly one active)"; fi

if ss -ltn 2>/dev/null | grep -q ':22 '; then p "B8 ssh listening :22"; else f "B8 ssh not listening"; fi

E1=$(systemctl is-enabled mymusic-console 2>/dev/null); E2=$(systemctl is-enabled mymusic-kiosk 2>/dev/null)
if [ "$E1" = enabled ] && [ "$E2" = disabled ]; then p "B9 boot default = console TUI (kiosk disabled)"
else w "B9 enabled console=$E1 kiosk=$E2"; fi

[ -d /var/lib/mpd/music ] && p "B10 /var/lib/mpd/music exists" || w "B10 /var/lib/mpd/music missing"
curl -s --max-time 5 "$API/api/mounts" 2>/dev/null | grep -q '"nas"' && p "B10 /api/mounts JSON ok" || w "B10 /api/mounts odd"

for u in mymusic-console-info.timer mymusic-nas-mount.service mymusic-firstboot.service; do
  systemctl is-enabled --quiet "$u" 2>/dev/null && p "B11 $u enabled" || w "B11 $u not enabled"
done

# ---------------- C. 稳定性 ----------------
NR1=$(systemctl show -p NRestarts --value mymusic 2>/dev/null || echo 0); NR2=$(systemctl show -p NRestarts --value mpd 2>/dev/null || echo 0)
if [ "${NR1:-0}" = 0 ] && [ "${NR2:-0}" = 0 ]; then p "C1 NRestarts mymusic/mpd = 0"
else w "C1 NRestarts mymusic=$NR1 mpd=$NR2"; fi

if journalctl -b -q --no-pager 2>/dev/null | grep -qiE 'out of memory|oom-kill'; then
  w "C2 OOM record in journal"
else p "C2 no OOM"; fi

TC=0
for tf in /sys/class/thermal/thermal_zone*/temp; do
  [ -e "$tf" ] || continue
  V=$(cat "$tf" 2>/dev/null); [ "${V:-0}" -gt 0 ] 2>/dev/null && TC=$((V/1000))
done
if [ "$TC" -gt 0 ]; then
  [ "$TC" -lt 75 ] && p "C3 temperature ${TC}C" || w "C3 temperature ${TC}C"
else k "C3 no readable thermal sensor"; fi

LT=$(cat /sys/block/mmcblk0/device/life_time 2>/dev/null || echo '')
if [ -n "$LT" ]; then
  case "$LT" in
    *0x01*|*0x02*) p "C4 eMMC life_time '$LT' (low usage)" ;;
    *) w "C4 eMMC life_time '$LT'" ;;
  esac
else k "C4 eMMC life_time not available"; fi

IU=$(df --output=pcent / 2>/dev/null | sed -n 2p | tr -dc '0-9')
[ "${IU:-100}" -lt 80 ] && p "C5 inode used ${IU}%" || w "C5 inode used ${IU}%"

BT=$(systemd-analyze 2>/dev/null | head -1 | sed -n 's/.*= \([0-9.]*\)s.*/\1/p')
if [ -n "$BT" ]; then
  awk -v t="$BT" 'BEGIN{exit !(t<60)}' && p "C6 boot time ${BT}s" || w "C6 boot time ${BT}s"
else k "C6 systemd-analyze unavailable"; fi

TB=$(journalctl -b -q --no-pager 2>/dev/null | grep -c Traceback)
[ "${TB:-0}" -eq 0 ] && p "C7 no Python traceback in journal" || w "C7 traceback lines: $TB"

# ---------------- D. 兼容性 ----------------
grep -m1 -q 'sse4_2' /proc/cpuinfo && p "D1 cpu flags sse4_2" || w "D1 no sse4_2 flag"
grep -m1 -q ' avx ' /proc/cpuinfo || echo "INFO  D1 no AVX (Cherry Trail expected)"

[ -e /dev/dri/card0 ] && p "D2 /dev/dri/card0 present" || f "D2 no DRM card"
grep -q '^i915' /proc/modules 2>/dev/null && p "D2 i915 module loaded" || w "D2 i915 not loaded"

if ip -br link 2>/dev/null | grep -q '^enp1s0'; then
  grep -q '^enp1s0.*UP' <(ip -br link) && p "D3 enp1s0 UP (r8169)" || w "D3 enp1s0 down"
else w "D3 no enp1s0"; fi

if ip -br link 2>/dev/null | grep -q '^mlan0'; then
  WL=$(iw dev mlan0 link 2>/dev/null | sed -n 's/.*SSID: //p' | head -1)
  p "D4 mlan0 present${WL:+ (SSID $WL)}"
else k "D4 no mlan0 wifi"; fi

NB=$(ls /sys/class/bluetooth 2>/dev/null | wc -l)
BST=$(systemctl is-active bluetooth 2>/dev/null || true)
if [ "$NB" -eq 0 ]; then k "D5 no bluetooth hardware"
elif [ "$BST" = active ]; then p "D5 bluetooth hci($NB) present, bluetooth.service active"
else w "D5 bluetooth hci($NB) present but bluetooth.service=$BST ($(systemctl is-enabled bluetooth 2>/dev/null))"; fi

grep -q 'rt5672' /proc/asound/cards 2>/dev/null && p "D6 sound card rt5672" || w "D6 rt5672 card missing"

for fw in firmware-realtek firmware-libertas firmware-misc-nonfree intel-microcode; do
  dpkg-query -W -f='${Status}' "$fw" 2>/dev/null | grep -q 'install ok installed' && p "D7 $fw installed" || w "D7 $fw missing"
done

TA=$(cat /proc/sys/kernel/tainted 2>/dev/null || echo 0)
[ "${TA:-0}" = 0 ] && p "D8 kernel tainted=0" || w "D8 kernel tainted=$TA"

# ---------------- E. 性能 ----------------
read T1 I1 < <(awk 'NR==1{t=0; for(i=2;i<=9;i++)t+=$i; print t, $5+$6}' /proc/stat)
sleep 1
read T2 I2 < <(awk 'NR==1{t=0; for(i=2;i<=9;i++)t+=$i; print t, $5+$6}' /proc/stat)
CPU=$(awk -v a="$T1" -v b="$T2" -v c="$I1" -v d="$I2" 'BEGIN{dt=b-a; if(dt<=0)print 0; else printf "%d", 100*(dt-(d-c))/dt}')
if [ "$CPU" -lt 30 ]; then p "E1 cpu busy ${CPU}%"
elif [ "$CPU" -lt 50 ]; then w "E1 cpu busy ${CPU}%"
else f "E1 cpu busy ${CPU}%"; fi

p "E2 MemAvailable $((MA/1024)) MB / total $(awk '/^MemTotal:/{print int($2/1024)" MB"}' /proc/meminfo)"

echo "INFO  E3 top RSS:"
ps -eo rss,comm --sort=-rss 2>/dev/null | head -6 | sed 's/^/      /'

echo "INFO  E4 systemd-analyze: $(systemd-analyze 2>/dev/null | head -1)"
echo "INFO  E4 blame top:"
systemd-analyze blame 2>/dev/null | head -5 | sed 's/^/      /'

echo "INFO  E5 timers: $(systemctl list-timers --all --no-legend 2>/dev/null | wc -l) total"
systemd-analyze blame 2>/dev/null >/dev/null

MC=$(systemctl show -p MemoryCurrent --value mymusic-console 2>/dev/null); MK=$(systemctl show -p MemoryCurrent --value mymusic-kiosk 2>/dev/null); MM=$(systemctl show -p MemoryCurrent --value mymusic 2>/dev/null)
case "$MC" in ''|*[!0-9]*) MC=0;; esac
case "$MK" in ''|*[!0-9]*) MK=0;; esac
case "$MM" in ''|*[!0-9]*) MM=0;; esac
echo "INFO  E6 MemoryCurrent: mymusic-console=$((MC/1048576))MB  mymusic=$((MM/1048576))MB  mymusic-kiosk=$((MK/1048576))MB"
echo "INFO  E7 sizes: $(du -sh /var/cache/apt /var/log/journal /boot 2>/dev/null | tr '\n' ' ')"

echo "================================================================"
echo " SUMMARY: PASS=$PASS  WARN=$WARN  FAIL=$FAIL  SKIP=$SKIP"
echo " output: $OUT"
echo "================================================================"

if [ "$FAIL" -gt 0 ]; then exit 2; fi
if [ "$WARN" -gt 0 ]; then exit 1; fi
exit 0
