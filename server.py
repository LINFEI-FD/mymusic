#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyMusic: a lightweight Chinese web console for MPD-based playback.

Web console on port 8088 for the 我的音乐 player.
Stdlib only. Talks to MPD over TCP 6600. Controls ALSA SoftMaster via amixer.
"""
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

DOCKER = os.environ.get('MYMUSIC_DOCKER') == '1'
HOST = os.environ.get('MYMUSIC_HOST') or '0.0.0.0'
PORT = int(os.environ.get('MYMUSIC_PORT') or 8088)
MPD_HOST = '127.0.0.1'
MPD_PORT = 6600
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'www')
LICENSES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'licenses.json')


def get_licenses():
    """licenses.json + 实际已安装版本（dpkg-query；不同机器版本可能不同）。"""
    try:
        with open(LICENSES_FILE, encoding='utf-8') as f:
            arr = json.load(f)
    except Exception:
        return []
    for it in arr:
        pkg = it.get('pkg')
        if not pkg:
            continue
        try:
            r = subprocess.run(['dpkg-query', '-W', '-f', '${Version}', pkg],
                               capture_output=True, text=True, timeout=5)
            v = (r.stdout or '').strip()
            it['installed'] = bool(v) and r.returncode == 0
            if v:
                it['version'] = v
        except Exception:
            pass
    return arr
# Shoutcast 电台搜索（可选）：API key 不随开源源码分发；需要时设置环境变量 MYMUSIC_SHOUTCAST_KEY
SHOUTCAST_KEY = os.environ.get('MYMUSIC_SHOUTCAST_KEY', '').strip()
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36'

DEFAULT_SETTINGS = {'theme': 'aurora', 'accent': '#8b5cf6', 'background': '', 'dim': 0.55, 'blur': 0,
                    'glass': 0, 'coverAnim': True, 'fx': True, 'fxColor': '#a78bfa', 'fxAlpha': 100,
                    'fxGrad': ['#68d8ff', '#7dd3fc', '#9cb0ff', '#d0b2ff', '#fcd6b4'],
                    'fxSize': 100, 'fxX': 50.0, 'fxY': 82.6}
THEME_IDS = ('aurora', 'deep', 'sunset', 'forest', 'night', 'mono', 'custom')

# --------------------------------------------------------------------------
# 可移植配置层：/etc/mymusic/config.json
#   audio: {card: 0, mixer: "Master"}      — 音量控制的 ALSA 卡号 + mixer 名
#   wifi:  {iface: "wlan0"}
#   bluetooth: {hci: "hci0"}
# 为 null 时自动探测并写回。
# --------------------------------------------------------------------------
CFG_DIR = os.environ.get('MYMUSIC_CFG_DIR') or '/etc/mymusic'
CFG_FILE = os.path.join(CFG_DIR, 'config.json')

WPA_CLI = '/sbin/wpa_cli' if os.path.exists('/sbin/wpa_cli') else 'wpa_cli'
IW_BIN = '/sbin/iw' if os.path.exists('/sbin/iw') else 'iw'


def wifi_hardware():
    """本机有没有无线网卡（有 wireless netdev，或 ieee80211 里真有设备）"""
    try:
        for n in os.listdir('/sys/class/net'):
            if os.path.isdir('/sys/class/net/%s/wireless' % n):
                return True
    except Exception:
        pass
    try:
        return bool(os.listdir('/sys/class/ieee80211'))
    except Exception:
        return False


def in_installer():
    """安装器环境（root 在 U 盘；测试可用 /tmp/force_installer）→ 不跑热点、避免抢无线网卡"""
    try:
        if os.path.exists('/tmp/force_installer'):
            return True
        src = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/media/root-ro' if os.path.isdir('/media/root-ro') else '/'], text=True, timeout=5).strip()
        if '[' in src:
            src = src.split('[')[0]
        pk = subprocess.check_output(['lsblk', '-no', 'PKNAME', src], text=True, timeout=5).strip().splitlines()
        if not pk:
            return False
        tran = subprocess.check_output(['lsblk', '-ndo', 'TRAN', '/dev/' + pk[0].strip()], text=True, timeout=5).strip()
        return tran.lower() == 'usb'
    except Exception:
        return False


def wifi_iface():
    w = (load_cfg().get('wifi') or {}).get('iface')
    try:
        names = os.listdir('/sys/class/net')
    except Exception:
        names = []
    if w and w in names and os.path.isdir('/sys/class/net/%s/wireless' % w):
        return w
    for n in names:
        if os.path.isdir('/sys/class/net/%s/wireless' % n):
            c = load_cfg(); c['wifi'] = {'iface': n}; save_cfg(c)
            return n
    return ''


def wired_interfaces():
    """有线/USB 网口状态（非 lo、非 wireless）"""
    arr = []
    try:
        names = os.listdir('/sys/class/net')
    except Exception:
        return arr
    for n in names:
        if n == 'lo' or os.path.isdir('/sys/class/net/%s/wireless' % n):
            continue
        base = '/sys/class/net/%s' % n
        state = _read_file(base + '/operstate').strip()
        carrier = _read_file(base + '/carrier').strip()
        speed = _read_file(base + '/speed').strip()
        ip = ''
        out = _run_out(['ip', '-4', '-o', 'addr', 'show', n])
        m = re.search(r'inet (\d+\.\d+\.\d+\.\d+)', out)
        if m:
            ip = m.group(1)
        arr.append({'name': n, 'state': state, 'carrier': carrier, 'speed': speed, 'ip': ip})
    return arr


def bt_hci():
    h = (load_cfg().get('bluetooth') or {}).get('hci')
    if h:
        return h
    try:
        for n in os.listdir('/sys/class/bluetooth'):
            if n.startswith('hci'):
                return n
    except Exception:
        pass
    return 'hci0'


def load_cfg():
    try:
        with open(CFG_FILE, encoding='utf-8') as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    c = {'audio': {'card': None, 'mixer': None},
         'wifi': {'iface': None},
         'bluetooth': {'hci': None},
         'paths': {'data': None, 'radio': None},
         'hotspot': {}}
    for k in c:
        if isinstance(d.get(k), dict):
            c[k].update(d[k])
    c['setup_done'] = bool(d.get('setup_done', False))
    c['web_auth'] = bool(d.get('web_auth', True))
    return c


def save_cfg(c):
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(CFG_FILE, 'w', encoding='utf-8') as f:
            json.dump(c, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


# --------------------------------------------------------------------------
# 可选访问密码：/etc/mymusic/auth.json（PBKDF2 哈希）+ 内存会话 token + Cookie
#   没设密码 → 一切照旧（enabled=False）
# --------------------------------------------------------------------------
AUTH_FILE = os.path.join(CFG_DIR, 'auth.json')
AUTH_SESS_FILE = os.path.join(CFG_DIR, 'auth_sessions.json')
AUTH_TTL = 30 * 24 * 3600
AUTH_TOKENS = {}


def _auth_load():
    try:
        with open(AUTH_FILE, encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _auth_tokens_load():
    try:
        with open(AUTH_SESS_FILE, encoding='utf-8') as f:
            d = json.load(f) or {}
        now = time.time()
        return {str(k): float(v) for k, v in d.items()
                if isinstance(v, (int, float)) and now - float(v) < AUTH_TTL}
    except Exception:
        return {}


def _auth_tokens_save():
    try:
        os.makedirs(CFG_DIR, exist_ok=True)
        with open(AUTH_SESS_FILE, 'w', encoding='utf-8') as f:
            json.dump(AUTH_TOKENS, f)
        os.chmod(AUTH_SESS_FILE, 0o600)
    except Exception:
        pass


AUTH_TOKENS.update(_auth_tokens_load())


def web_auth_on():
    try:
        return bool(load_cfg().get('web_auth', True))
    except Exception:
        return True


def auth_enabled():
    return bool(_auth_load().get('hash')) and web_auth_on()


def auth_username():
    try:
        return _auth_load().get('username') or 'admin'
    except Exception:
        return 'admin'


def _auth_hash(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(salt), 120000).hex()


# SMB 共享使用独立的凭据（不再与网页登录密码同步）
SMB_AUTH_FILE = os.path.join(CFG_DIR, 'smb_auth.json')
SMB_USER = 'mymusic'


def smb_password_set():
    return os.path.exists(SMB_AUTH_FILE)


def smb_set_password(pw):
    """设置 SMB 共享密码（独立于网页访问密码）。"""
    pw = str(pw or '')
    if len(pw) < 8:
        raise MPDError('SMB 密码至少 8 位')
    inp = pw + '\n' + pw + '\n'
    try:
        r = subprocess.run(['smbpasswd', '-s', '-a', SMB_USER], input=inp, text=True,
                           capture_output=True, timeout=20)
    except FileNotFoundError:
        raise MPDError('未安装 Samba（smbpasswd 不存在）')
    if r.returncode != 0:
        raise MPDError('设置 SMB 密码失败：' + ((r.stderr or r.stdout or '').strip()[:120]))
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(SMB_AUTH_FILE, 'w', encoding='utf-8') as f:
        json.dump({'username': SMB_USER, 'updated': int(time.time())}, f)
    try:
        os.chmod(SMB_AUTH_FILE, 0o600)
    except Exception:
        pass
    try:
        _smb_write_user_map()
        subprocess.run(['systemctl', 'try-restart', 'smbd'], capture_output=True, timeout=20)
    except Exception:
        pass
    return True


def smb_clear_password():
    """停用 SMB 共享账号（网页访问不受影响）。"""
    try:
        subprocess.run(['smbpasswd', '-d', SMB_USER], capture_output=True, timeout=20)
    except Exception:
        pass
    try:
        os.remove(SMB_AUTH_FILE)
    except Exception:
        pass
    return True


def _smb_auth_migrate():
    """升级迁移：旧版把网页密码同步给 Samba。
    拆分后若尚未单独设置过 SMB 密码，先停用 Samba 账号（避免旧网页密码继续可用），
    等用户在 设置→访问密码→SMB 共享 里设置独立密码。"""
    try:
        if not os.path.exists(SMB_AUTH_FILE):
            _smb_disable_user()
        _smb_write_user_map()
    except Exception:
        pass


def _smb_disable_user():
    try:
        subprocess.run(['smbpasswd', '-d', 'mymusic'], capture_output=True, timeout=20)
    except Exception:
        pass


def _smb_write_user_map():
    """SMB 登录名固定为 mymusic（独立凭据，不再跟随网页用户名）→ 清掉旧的用户名映射。"""
    try:
        with open('/etc/samba/user.map', 'w', encoding='utf-8') as f:
            f.write('# MyMusic: SMB 登录名固定为 mymusic（独立凭据，不与网页账号绑定）\n')
        return True
    except Exception:
        return False


def auth_set_password(pw, username=None):
    pw = str(pw or '')
    if len(pw) < 8:
        raise MPDError('密码至少 8 位')
    salt = secrets.token_hex(16)
    uname = (str(username).strip() if username is not None else '') or 'admin'
    with open(AUTH_FILE, 'w', encoding='utf-8') as f:
        json.dump({'salt': salt, 'hash': _auth_hash(pw, salt), 'iter': 120000, 'username': uname}, f)
    try:
        os.chmod(AUTH_FILE, 0o600)
    except Exception:
        pass
    AUTH_TOKENS.clear()
    _auth_tokens_save()
    return auth_new_token()


def auth_clear_password():
    try:
        os.remove(AUTH_FILE)
    except Exception:
        pass
    AUTH_TOKENS.clear()
    _auth_tokens_save()



def auth_new_token():
    t = secrets.token_urlsafe(24)
    AUTH_TOKENS[t] = time.time()
    _auth_tokens_save()
    return t


def auth_check(pw, username=None):
    a = _auth_load()
    salt = a.get('salt') or ''
    if username is not None and str(username).strip() != (a.get('username') or 'admin'):
        return False
    try:
        return bool(salt) and hmac.compare_digest(_auth_hash(str(pw or ''), salt), a.get('hash', ''))
    except Exception:
        return False


# --- 登录失败限速（按 IP，内存）：5 分钟内失败 5 次 → 锁 120 秒 ---
_LOGIN_FAILS = {}
_LOGIN_FAIL_WINDOW = 300
_LOGIN_FAIL_MAX = 5
_LOGIN_BLOCK_SECS = 120


def _login_block_left(ip):
    now = time.time()
    arr = [t for t in (_LOGIN_FAILS.get(ip) or []) if now - t < _LOGIN_FAIL_WINDOW]
    if len(arr) >= _LOGIN_FAIL_MAX:
        left = _LOGIN_BLOCK_SECS - (now - arr[-1])
        if left > 0:
            _LOGIN_FAILS[ip] = arr
            return int(left) + 1
        _LOGIN_FAILS[ip] = []
    else:
        _LOGIN_FAILS[ip] = arr
    return 0


def _login_fail_note(ip):
    arr = _LOGIN_FAILS.get(ip) or []
    arr.append(time.time())
    _LOGIN_FAILS[ip] = arr[-20:]


def _login_fail_clear(ip):
    _LOGIN_FAILS.pop(ip, None)


AUTH_COOKIE = 'vlcn_auth=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000'


# --------------------------------------------------------------------------
# 数据目录：config.paths 可覆盖
#   默认：/var/lib/mymusic（或 $MYMUSIC_DATA）
#   电台列表：paths.radio / $MYMUSIC_RADIO；否则 <DATA>/web-radio.json
# --------------------------------------------------------------------------
def _cfg_paths():
    return (load_cfg().get('paths') or {})


def _pick_data_dir():
    return _cfg_paths().get('data') or os.environ.get('MYMUSIC_DATA') or '/var/lib/mymusic'


DATA_DIR = _pick_data_dir()
SETTINGS_FILE = os.path.join(DATA_DIR, 'settings.json')
FAVORITES_FILE = os.path.join(DATA_DIR, 'favorites.json')
BT_STATE_FILE = os.path.join(DATA_DIR, 'bt_state.json')
FAV = (_cfg_paths().get('radio') or os.environ.get('MYMUSIC_RADIO')
       or os.path.join(DATA_DIR, 'web-radio.json'))
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    pass


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding='utf-8') as f:
            d = json.load(f) or {}
        s = dict(DEFAULT_SETTINGS)
        s.update(d)
        # 旧版：background='preset:xxx' 是「背景预设」→ 现在预设变成 UI 主题 theme；
        # background 只表示上传的图片/视频（'' = 用主题配套底色）
        if 'theme' not in d:
            bg0 = s.get('background') or ''
            if bg0.startswith('preset:'):
                s['theme'] = bg0.split(':', 1)[1]
                s['background'] = ''
            else:
                s['theme'] = DEFAULT_SETTINGS['theme']
        if s.get('theme') not in THEME_IDS:
            s['theme'] = DEFAULT_SETTINGS['theme']
        return s
    except Exception:
        return dict(DEFAULT_SETTINGS)


def save_settings(s):
    with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False)


def set_settings(b):
    s = load_settings()
    if isinstance(b.get('background'), str):
        s['background'] = b['background'].strip()      # '' = 回到主题配套底色
    if isinstance(b.get('theme'), str) and b['theme'] in THEME_IDS:
        s['theme'] = b['theme']
    if isinstance(b.get('accent'), str) and re.match(r'^#[0-9a-fA-F]{6}$', b['accent']):
        s['accent'] = b['accent']
    if isinstance(b.get('fxColor'), str) and re.match(r'^#[0-9a-fA-F]{6}$', b['fxColor']):
        s['fxColor'] = b['fxColor']
    if 'fxAlpha' in b:
        try:
            s['fxAlpha'] = max(0, min(100, int(float(b['fxAlpha']))))
        except Exception:
            pass
    if isinstance(b.get('fxGrad'), list):
        arr = []
        for x in b['fxGrad'][:8]:
            if isinstance(x, str) and re.match(r'^#[0-9a-fA-F]{6}$', x.strip()):
                arr.append(x.strip().lower())
        if len(arr) >= 2:
            s['fxGrad'] = arr
    if 'fxSize' in b:
        try:
            s['fxSize'] = max(30, min(160, int(float(b['fxSize']))))
        except Exception:
            pass
    if 'fxX' in b:
        try:
            s['fxX'] = max(0.0, min(100.0, float(b['fxX'])))
        except Exception:
            pass
    if 'fxY' in b:
        try:
            s['fxY'] = max(0.0, min(100.0, float(b['fxY'])))
        except Exception:
            pass
    if 'glass' in b:
        try:
            s['glass'] = max(0, min(100, int(float(b['glass']))))
        except Exception:
            pass
    if 'dim' in b:
        try:
            s['dim'] = max(0.0, min(0.95, float(b['dim'])))
        except Exception:
            pass
    if 'blur' in b:
        try:
            s['blur'] = max(0, min(24, int(float(b['blur']))))
        except Exception:
            pass
    if 'coverAnim' in b:
        s['coverAnim'] = bool(b['coverAnim'])
    if 'fx' in b:
        s['fx'] = bool(b['fx'])
    save_settings(s)
    return s


BG_DIR = os.path.join(WWW, 'backgrounds')


def _bg_safe_name(name):
    return bool(re.match(r'^[A-Za-z0-9_-]+\.(jpe?g|png|webp|mp4|webm)$', name or '', re.I))


def _bg_kind(fn):
    return 'video' if fn.lower().endswith(('.mp4', '.webm')) else 'image'


def list_backgrounds():
    arr = []
    try:
        for fn in os.listdir(BG_DIR):
            if not _bg_safe_name(fn):
                continue
            p = os.path.join(BG_DIR, fn)
            try:
                st = os.stat(p)
            except Exception:
                continue
            arr.append({'name': fn, 'url': '/backgrounds/' + fn,
                        'size': st.st_size, 'mtime': int(st.st_mtime), 'kind': _bg_kind(fn)})
    except Exception:
        pass
    arr.sort(key=lambda x: -x['mtime'])
    return arr


def _bg_migrate():
    """把旧版单文件 bg-upload.* 移进 backgrounds 图库，并修正 settings 引用"""
    try:
        os.makedirs(BG_DIR, exist_ok=True)
        for fn in os.listdir(WWW):
            if not fn.startswith('bg-upload.'):
                continue
            src = os.path.join(WWW, fn)
            dst = os.path.join(BG_DIR, fn)
            if not os.path.isfile(src):
                continue
            os.replace(src, dst)
            s = load_settings()
            if (s.get('background') or '').startswith('image:/' + fn):
                s['background'] = 'image:/backgrounds/%s?v=%d' % (fn, int(time.time()))
                save_settings(s)
    except Exception:
        pass


_bg_migrate()


def set_background_image(b):
    data = b.get('data') or ''
    m = re.match(r'^data:image/(jpeg|jpg|png|webp);base64,(.+)$', data, re.S)
    if not m:
        raise MPDError('不支持的图片格式（jpeg/png/webp）')
    ext = {'jpeg': 'jpg', 'jpg': 'jpg', 'png': 'png', 'webp': 'webp'}[m.group(1)]
    try:
        raw = base64.b64decode(m.group(2))
    except Exception:
        raise MPDError('图片数据无效')
    if len(raw) > 8 * 1024 * 1024:
        raise MPDError('图片太大（限 8MB）')
    os.makedirs(BG_DIR, exist_ok=True)
    name = 'bg-%d.%s' % (int(time.time() * 1000), ext)
    with open(os.path.join(BG_DIR, name), 'wb') as f:
        f.write(raw)
    s = load_settings()
    s['background'] = 'image:/backgrounds/%s?v=%d' % (name, int(time.time()))
    save_settings(s)
    return s


def delete_background(b):
    name = (b.get('name') or '').strip()
    if not _bg_safe_name(name):
        raise MPDError('无效的文件名')
    p = os.path.join(BG_DIR, name)
    if not os.path.isfile(p):
        raise MPDError('图片不存在')
    os.remove(p)
    s = load_settings()
    bg = s.get('background') or ''
    if bg.split('?')[0].endswith('/' + name):
        s['background'] = ''
        save_settings(s)
    return {'ok': True, 'settings': s, 'backgrounds': list_backgrounds()}


ASOUND = '/etc/asound.conf'
BT_PCM_FILE = '/etc/alsa/conf.d/49-wom-bluetooth.conf'
BT_PCM_TMPL = '''# Managed by mymusic: Bluetooth (BlueALSA) output PCM
pcm.womBluetooth {
  type plug
  slave.pcm {
    type bluealsa
    device "%s"
    profile "a2dp"
  }
}
'''


# --------------------------------------------------------------------------
# Output routing (local ALSA chain <-> Bluetooth BlueALSA PCM)
# --------------------------------------------------------------------------
def _bt_preferred_mac():
    try:
        with open(BT_STATE_FILE, encoding='utf-8') as f:
            return (json.load(f) or {}).get('mac', '') or ''
    except Exception:
        return ''


def _bt_set_preferred(mac, name=''):
    try:
        with open(BT_STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'mac': mac, 'name': name}, f, ensure_ascii=False)
    except Exception:
        pass


def bt_output_device():
    """动态选蓝牙输出设备：已连接的已配对设备 > 保存的首选(已配对) > 第一个已配对设备。"""
    try:
        devs = get_bluetooth()
    except Exception:
        devs = []
    paired = [d for d in devs if d.get('paired')]
    if not paired:
        return None
    pref = _bt_preferred_mac().lower()
    for d in paired:
        if d.get('connected') and d['mac'].lower() == pref:
            return d
    for d in paired:
        if d.get('connected'):
            return d
    for d in paired:
        if d['mac'].lower() == pref:
            return d
    return paired[0]


def bt_connected():
    d = bt_output_device()
    return bool(d and d.get('connected'))


def _bt_max_volume(mac):
    """BlueALSA transport has its own soft volume (default 64/127 ≈ 50%).
    Force it to 127 so only SoftMaster (the UI volume) attenuates the stream."""
    try:
        path = '/org/bluealsa/%s/dev_%s/a2dpsrc/sink' % (bt_hci(), mac.replace(':', '_').upper())
        subprocess.run(['bluealsa-cli', 'volume', path, '127'], capture_output=True, timeout=5)
    except Exception:
        pass


def _postvolume_target(txt):
    m = re.search(r'pcm\.postVolume\s*\{[^}]*slave\.pcm\s+"([^"]+)"', txt, re.S)
    return m.group(1) if m else None


# /etc/asound.conf 模板（原来写死 Wyse 的 card 1 / chtbswrt5672）
ASOUND_TMPL = '''pcm.!default {
    type             empty
    slave.pcm       "mymusic"
}

pcm.mymusic {
    type             empty
    slave.pcm       "{{MUSIC_IN}}"
}

# 不强制格式：plug 会自动协商到硬件支持的格式
#（Wyse 3040 在 Debian 6.1 内核下 rt5672 只支持 S16_LE，写死 S24_3LE 会 snd_pcm_hw_params Invalid argument）
pcm.softvolume {
    type            plug
    slave {
        pcm         "mymusicSoftVol"
    }
}

pcm.mymusicSoftVol {
    type            softvol
    slave {
        pcm         "postVolume"
    }
    control {
        name        "SoftMaster"
        card        {{CARD}}
        device      0
    }
max_dB 0.0
min_dB -50.0
resolution 100
}

pcm.postVolume {
    type             empty
    slave.pcm       "{{TARGET}}"
}


# There is always a plug before the hardware to be safe
pcm.mymusicOutput {
    type plug
    slave.pcm "mymusicHw"
}

pcm.mymusicHw {
    type hw
    card "{{CARD_ID}}"
    device {{DEVICE}}
}

# bit-perfect 直通：绕过 softvol / 音效 / plug，直接 hw（需文件格式 = 声卡支持）
pcm.mymusicDirect {
    type hw
    card "{{CARD_ID}}"
    device {{DEVICE}}
}

# ---------- 音效链（postVolume 的 slave 指向其中之一）----------
# 宽声场：M/S 中侧加宽（中间不变，两侧 ×1.9；L'=1.45L-0.45R, R'=1.45R-0.45L）
pcm.mymusicWide {
    type route
    slave.pcm "mymusicOutput"
    slave.channels 2
    ttable.0.0 1.45
    ttable.0.1 -0.45
    ttable.1.0 -0.45
    ttable.1.1 1.45
}

# 均衡器音效：alsaequal + CAPS Eq10 十段（31Hz…16kHz）
# 每套预设一个控件文件；amixer -D eqbass 等调节后会写回对应文件
pcm.mymusicEqBass {
    type plug
    slave.pcm "mymusicEqBassRaw"
}
pcm.mymusicEqBassRaw {
    type equal
    slave.pcm "mymusicOutput"
    controls "/etc/mymusic/eq_bass.bin"
    library "/usr/lib/ladspa/caps.so"
    module "Eq10"
    channels 2
}
pcm.mymusicEqVocal {
    type plug
    slave.pcm "mymusicEqVocalRaw"
}
pcm.mymusicEqVocalRaw {
    type equal
    slave.pcm "mymusicOutput"
    controls "/etc/mymusic/eq_vocal.bin"
    library "/usr/lib/ladspa/caps.so"
    module "Eq10"
    channels 2
}
pcm.mymusicEqBright {
    type plug
    slave.pcm "mymusicEqBrightRaw"
}
pcm.mymusicEqBrightRaw {
    type equal
    slave.pcm "mymusicOutput"
    controls "/etc/mymusic/eq_bright.bin"
    library "/usr/lib/ladspa/caps.so"
    module "Eq10"
    channels 2
}

ctl.eqbass {
    type equal
    controls "/etc/mymusic/eq_bass.bin"
}
ctl.eqvocal {
    type equal
    controls "/etc/mymusic/eq_vocal.bin"
}
ctl.eqbright {
    type equal
    controls "/etc/mymusic/eq_bright.bin"
}

'''


def get_bitperfect():
    a = load_cfg().get('audio') or {}
    return bool(a.get('bitperfect'))


def set_bitperfect(on):
    c = load_cfg(); c.setdefault('audio', {})['bitperfect'] = bool(on); save_cfg(c)
    r = apply_asound_conf()
    r['bitperfect'] = bool(on)
    return r


def get_audio_chain():
    if DOCKER:
        return 'Docker：MPD → httpd 网页播放（MP3 192k · 48kHz，有损）'
    if get_bitperfect():
        return 'bit-perfect 直通：MPD → hw（绕过 SoftMaster 与音效）'
    fxl = FX_LABEL.get(get_fx(), '原声') if 'FX_LABEL' in globals() else '原声'
    return 'SoftMaster 音量 → ' + fxl + ' → plug → hw（非 bit-perfect）'


def render_asound(card, target=None, device=0):
    """用配置的声卡渲染 asound.conf（softvol control 的 card + hw 卡 id）。"""
    cards = {c['index']: c for c in list_alsa_cards()}
    c = cards.get(card)
    if not c:
        raise MPDError('找不到声卡 %s' % card)
    if target is None:
        target = _postvolume_target(_read_file(ASOUND)) or 'mymusicOutput'
    if target == 'mymusicOutput':
        target = FX_TARGET.get(get_fx(), 'mymusicOutput')
    music_in = 'mymusicDirect' if get_bitperfect() else 'softvolume'
    return (ASOUND_TMPL.replace('{{CARD}}', str(card))
            .replace('{{CARD_ID}}', c['id'])
            .replace('{{DEVICE}}', str(int(device or 0)))
            .replace('{{TARGET}}', target)
            .replace('{{MUSIC_IN}}', music_in))


FX_ORDER = ['off', 'bass', 'vocal', 'bright', 'wide']
FX_LABEL = {'off': '原声', 'bass': '低音增强', 'vocal': '人声清晰', 'bright': '高音明亮', 'wide': '宽声场'}
FX_TARGET = {'off': 'mymusicOutput', 'bass': 'mymusicEqBass', 'vocal': 'mymusicEqVocal', 'bright': 'mymusicEqBright', 'wide': 'mymusicWide'}


def get_fx():
    a = load_cfg().get('audio') or {}
    fx = a.get('fx') or 'off'
    return fx if fx in FX_ORDER else 'off'


def _fx_set_postvolume(name):
    """把 /etc/asound.conf 的 postVolume 目标改到音效链（蓝牙路径不动）"""
    txt = _read_file(ASOUND)
    tgt = _postvolume_target(txt) or ''
    if tgt == 'womBluetooth':
        return False
    newt = FX_TARGET.get(name, 'mymusicOutput')
    new, n = re.subn(r'(pcm\.postVolume\s*\{[^}]*slave\.pcm\s+)"[^"]+"',
                     lambda m: m.group(1) + '"' + newt + '"', txt, count=1, flags=re.S)
    if n != 1:
        return False
    if new != txt:
        with open(ASOUND, 'w', encoding='utf-8') as f:
            f.write(new)
    return True


def _mpd_reopen_alsa():
    """让 MPD 重新打开 alsa 输出，使新的 asound.conf 生效"""
    try:
        for o in _mpd_outputs():
            if (o.get('name') or '').lower() == 'alsa':
                oid = str(o.get('id'))
                mpd('disableoutput', oid)
                time.sleep(0.25)
                mpd('enableoutput', oid)
                return True
    except Exception:
        pass
    return False


def set_fx(name):
    if name not in FX_ORDER:
        raise MPDError('未知音效：%s' % name)
    prev = ''
    try:
        prev = kv(mpd('status')).get('state', '')
    except Exception:
        pass
    c = load_cfg(); a = c.setdefault('audio', {}); a['fx'] = name; save_cfg(c)
    changed = _fx_set_postvolume(name)
    if changed:
        try:
            _mpd_reopen_alsa()
            if prev == 'play':          # disableoutput 会让 MPD 暂停 → 续播
                # 重新 disable/enable 输出后 MPD 偶发 "Failed to open audio output"（时序）→ 轮询确认并重试
                for _i in range(5):
                    try:
                        _st = kv(mpd('status'))
                        if _st.get('state') == 'play' and _st.get('audio'):
                            break
                        if _i >= 2:
                            try:
                                mpd('pause')
                            except Exception:
                                pass
                            time.sleep(0.25)
                        mpd('play')
                    except Exception:
                        pass
                    time.sleep(0.6)
        except Exception:
            pass
    return {'ok': True, 'fx': name, 'label': FX_LABEL[name], 'order': FX_ORDER}


def _mpd_wait_ready(tries=60):
    for _ in range(tries):
        try:
            kv(mpd('status'))
            return True
        except Exception:
            time.sleep(0.25)
    return False


def _resume_after_restart(prev_state, prev_song):
    """重启 mpd 后：直播流从 0 重新起流（restore_paused 会卡在旧时间点），原来在播就续播。"""
    try:
        f = (prev_song.get('file') or '')
        if f.startswith('http'):
            _pq_restart_stream(f, prev_state)
        elif prev_state == 'play':
            mpd('play')
    except Exception:
        pass


def apply_asound_conf(card=None, target=None, restart=True, device=None):
    """/etc/asound.conf 按 config 的 audio.card 重新生成（首次备份 .pre-portable）。"""
    a = load_cfg().get('audio') or {}
    if card is None:
        card = a.get('card')
    try:
        card = int(card)
    except Exception:
        raise MPDError('未配置声卡：请先 POST /api/audio {card,mixer}')
    if device is None:
        device = a.get('device', 0) if a.get('card') == card else 0
    try:
        device = int(device)
    except Exception:
        device = 0
    text = render_asound(card, target, device)
    mode_before = None
    prev_state, prev_song = '', {}
    try:
        mode_before = get_output().get('mode')
        prev_state = kv(mpd('status')).get('state', '')
        prev_song = kv(mpd('currentsong'))
    except Exception:
        pass
    try:
        if os.path.exists(ASOUND) and not os.path.exists(ASOUND + '.pre-portable'):
            import shutil
            shutil.copy2(ASOUND, ASOUND + '.pre-portable')
    except Exception:
        pass
    with open(ASOUND, 'w', encoding='utf-8') as f:
        f.write(text)
    # 模板里的 softvol 把 SoftMaster 挂在所选卡上（PCM 打开后才会出现在 amixer 里）
    c = load_cfg(); c.setdefault('audio', {}); c['audio']['card'] = card; c['audio']['mixer'] = 'SoftMaster'; c['audio']['device'] = device; save_cfg(c)
    nm = 'SoftMaster'
    if restart:
        subprocess.run(['systemctl', 'restart', 'mpd'], capture_output=True, timeout=40)
        _mpd_wait_ready()
        try:
            _apply_output_switches(mode_before == 'web')
        except Exception:
            pass
        _resume_after_restart(prev_state, prev_song)
    return {'ok': True, 'card': card, 'mixer': nm, 'device': device}


# 「网页端播放」= MPD 的 httpd 输出（/etc/mpd.conf 里 name "web"），浏览器用 <audio> 拉流
WEB_OUTPUT_NAME = 'web'
WEB_OUTPUT_PORT = 8890


def _mpd_outputs():
    out = []
    cur = None
    for line in mpd('outputs'):
        k, _, v = line.partition(': ')
        if k == 'outputid':
            cur = {'id': v.strip()}
            out.append(cur)
        elif cur is not None and k == 'outputname':
            cur['name'] = v.strip()
        elif cur is not None and k == 'outputenabled':
            cur['enabled'] = (v.strip() == '1')
    return out


def _web_output_on():
    try:
        return any((o.get('name') or '').lower() == WEB_OUTPUT_NAME and o.get('enabled')
                   for o in _mpd_outputs())
    except Exception:
        return False


def _apply_output_switches(web_mode):
    """web_mode=True → 开 web 输出、关 alsa；False → 反之。先开再关，避免瞬间无输出。"""
    outs = _mpd_outputs()
    plan = []
    for o in outs:
        nm = (o.get('name') or '').lower()
        if nm == WEB_OUTPUT_NAME:
            want = bool(web_mode)
        elif nm == 'alsa':
            want = not web_mode
        else:
            continue
        plan.append((o, want))
    for o, want in plan:
        if want and not o.get('enabled'):
            mpd('enableoutput', str(o.get('id') or o.get('name')))
    for o, want in plan:
        if (not want) and o.get('enabled'):
            mpd('disableoutput', str(o.get('id') or o.get('name')))


def get_output():
    if DOCKER:
        return {'mode': 'web', 'bt_connected': False, 'bt_name': '', 'bt_mac': '',
                'web_port': WEB_OUTPUT_PORT}
    try:
        with open(ASOUND, encoding='utf-8') as f:
            tgt = _postvolume_target(f.read())
        mode = 'bluetooth' if tgt == 'womBluetooth' else 'local'
    except Exception:
        mode = 'unknown'
    if _web_output_on():
        mode = 'web'
    dev = bt_output_device()
    return {'mode': mode, 'bt_connected': bool(dev and dev.get('connected')),
            'bt_name': dev['name'] if dev else '', 'bt_mac': dev['mac'] if dev else '',
            'web_port': WEB_OUTPUT_PORT}


def set_output(mode):
    if mode not in ('local', 'bluetooth', 'web'):
        raise MPDError('输出方式无效')
    if mode == 'web':
        # 不动 ALSA / 不重启 mpd：只切换 MPD 的输出开关，当前播放不中断
        try:
            _apply_output_switches(True)
        except Exception as e:
            raise MPDError('切换到网页输出失败：%s' % e)
        return get_output()
    if mode == 'bluetooth':
        dev = bt_output_device()
        if not dev:
            raise MPDError('没有已配对的蓝牙设备，请先到「设置 → 蓝牙」扫描并配对')
        mac = dev['mac']; name = dev['name']
        # 按当前目标设备重写 bluealsa PCM（原来写死旧设备地址，换设备后 ALSA 仍指旧 MAC）
        with open(BT_PCM_FILE, 'w', encoding='utf-8') as f:
            f.write(BT_PCM_TMPL % mac)
        if not dev.get('connected'):
            subprocess.run(['bluetoothctl', 'connect', mac],
                           capture_output=True, timeout=25)
        cur = bt_output_device() or dev
        if not cur.get('connected'):
            raise MPDError('蓝牙设备 %s 未连接，请打开设备后再试' % name)
        _bt_set_preferred(mac, name)
        _bt_max_volume(mac)
    target = 'womBluetooth' if mode == 'bluetooth' else FX_TARGET.get(get_fx(), 'mymusicOutput')
    with open(ASOUND, encoding='utf-8') as f:
        txt = f.read()
    new, n = re.subn(r'(pcm\.postVolume\s*\{[^}]*slave\.pcm\s+)"[^"]+"',
                     lambda m: m.group(1) + '"' + target + '"', txt, count=1, flags=re.S)
    if n != 1:
        raise MPDError('音频配置里找不到输出设置（请在 设置 → 播放 里重新选择输出方式）')
    with open(ASOUND, 'w', encoding='utf-8') as f:
        f.write(new)
    prev_state, prev_song = '', {}
    try:
        prev_state = kv(mpd('status')).get('state', '')
        prev_song = kv(mpd('currentsong'))
    except Exception:
        pass
    subprocess.run(['systemctl', 'restart', 'mpd'], capture_output=True, timeout=40)
    for _ in range(60):          # wait until MPD answers again
        try:
            kv(mpd('status'))
            break
        except Exception:
            time.sleep(0.25)
    try:
        _apply_output_switches(False)   # 从网页输出切回本机/蓝牙：开 alsa、关 web
    except Exception:
        pass
    # 直播流：restore_paused 会把流恢复到旧时间点，点播放=seek 直播流 → 卡死无声。
    # 重建队列让流从 0 开始；切换前在播则自动续播。
    try:
        f = (prev_song.get('file') or '')
        if f.startswith('http'):
            _pq_restart_stream(f, prev_state)
        elif prev_state == 'play':
            mpd('play')
    except Exception:
        pass
    return get_output()


# --------------------------------------------------------------------------
# 蓝牙总开关：停 bluetoothd + BlueALSA + 自动重连定时器（释放无线）
# 关闭时如果当前输出是蓝牙 → 先切回本机输出（set_output('local')）
# --------------------------------------------------------------------------
BT_POWER_UNITS = ['bluetooth.service', 'bluealsa.service', 'bluealsa-aplay.service',
                  'wom-bt-autoconnect.timer']


def bt_hw_present():
    try:
        for n in os.listdir('/sys/class/bluetooth'):
            if n.startswith('hci'):
                return True
    except Exception:
        pass
    return False


def bt_power_status():
    r = subprocess.run(['systemctl', 'is-enabled', 'bluetooth.service'], capture_output=True, text=True)
    return {'on': (r.stdout or '').strip() == 'enabled', 'hw': bt_hw_present()}


def bt_power(b):
    on = bool(b.get('on'))
    if on and not bt_hw_present():
        raise MPDError('未检测到蓝牙硬件（没有蓝牙适配器），无法开启蓝牙')
    switched = False
    if not on:
        try:
            if get_output().get('mode') == 'bluetooth':
                set_output('local')
                switched = True
        except Exception as e:
            raise MPDError('蓝牙正在作为输出，切换回本机失败：%s' % e)
    try:
        subprocess.run(['rfkill', 'unblock' if on else 'block', 'bluetooth'],
                       capture_output=True, timeout=10)
    except Exception:
        pass
    units = BT_POWER_UNITS if on else list(reversed(BT_POWER_UNITS))
    for u in units:
        try:
            subprocess.run(['systemctl', 'enable' if on else 'disable', '--now', u],
                           capture_output=True, timeout=30)
        except Exception:
            pass
    return {'on': on, 'switched': switched, 'output': get_output().get('mode')}


# --------------------------------------------------------------------------
# MPD (line protocol)
# --------------------------------------------------------------------------
class MPDError(Exception):
    pass


def _mpd_quote(arg):
    if arg == '' or re.search(r'[\s"\']', arg):
        return '"' + arg.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return arg


def mpd(*parts, timeout=6):
    """Send one MPD command, return list of response lines (without OK)."""
    with socket.create_connection((MPD_HOST, MPD_PORT), timeout=timeout) as s:
        s.settimeout(timeout)
        f = s.makefile('rwb', buffering=0)
        f.readline()  # greeting
        cmd = ' '.join(_mpd_quote(str(p)) for p in parts)
        f.write((cmd + '\n').encode('utf-8'))
        out = []
        while True:
            line = f.readline()
            if not line:
                break
            t = line.decode('utf-8', 'replace').rstrip('\n')
            if t == 'OK':
                break
            if t.startswith('ACK'):
                raise MPDError(t)
            out.append(t)
        return out


def kv(lines):
    d = {}
    for line in lines:
        if ': ' in line:
            k, v = line.split(': ', 1)
            d[k] = v
    return d


def _read_exact(f, n):
    buf = b''
    while len(buf) < n:
        chunk = f.read(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def mpd_binary(*parts, timeout=8):
    """Run a command that returns binary data (albumart/readpicture).
    Returns bytes or None."""
    with socket.create_connection((MPD_HOST, MPD_PORT), timeout=timeout) as s:
        s.settimeout(timeout)
        f = s.makefile('rwb', buffering=0)
        f.readline()
        f.write((' '.join(_mpd_quote(str(p)) for p in parts) + '\n').encode('utf-8'))
        while True:
            line = f.readline()
            if not line:
                return None
            t = line.decode('utf-8', 'replace').rstrip('\n')
            if t == 'OK':
                return None
            if t.startswith('ACK'):
                raise MPDError(t)
            if t.startswith('binary: '):
                n = int(t[8:])
                data = _read_exact(f, n)
                f.readline()  # newline after binary
                f.readline()  # OK
                return data


def items(lines):
    """Parse repeated file/directory blocks into a list."""
    res, cur = [], None
    for line in lines:
        if ': ' not in line:
            continue
        k, v = line.split(': ', 1)
        if k in ('file', 'directory'):
            if cur:
                res.append(cur)
            cur = {k: v}
        elif cur is not None:
            cur.setdefault(k, v)
    if cur:
        res.append(cur)
    return res


# --------------------------------------------------------------------------
# ALSA 音量（自动探测 card + mixer，可用 /etc/mymusic/config.json 覆盖）
# --------------------------------------------------------------------------
def list_alsa_cards():
    arr = []
    for line in _read_file('/proc/asound/cards').splitlines():
        m = re.match(r'\s*(\d+)\s+\[(.+?)\]\s*:\s*(.*?)\s*$', line)
        if m:
            arr.append({'index': int(m.group(1)), 'id': m.group(2).strip(), 'name': m.group(3).strip()})
    return arr


def list_mixers(card):
    out = _run_out(['amixer', '-c', str(card), 'scontrols'])
    names = []
    for line in out.splitlines():
        m = re.search(r"Simple mixer control '(.+?)'", line)
        if m:
            names.append(m.group(1))
    return names


def _mixer_score(name):
    """通用 x86 机器上常见的音量 control 名打分。"""
    n = (name or '').lower()
    if name == 'SoftMaster': return 100       # 本系统在 asound.conf 里定义的 softvol
    if n == 'master': return 80
    if n == 'pcm': return 70
    if 'master' in n: return 60
    if n in ('speaker', 'headphone', 'headphones', 'lineout'): return 50
    if 'headphone' in n or 'speaker' in n or 'pcm' in n: return 30
    if n in ('digital', 'dac', 'volume'): return 20
    return 0


def detect_audio():
    """返回 (card, mixer)；找不到则 (None, None)。"""
    best = None
    for c in list_alsa_cards():
        for nm in list_mixers(c['index']):
            sc = _mixer_score(nm)
            if sc > 0 and (best is None or sc > best[0]):
                best = (sc, c['index'], nm)
    if best:
        return best[1], best[2]
    return None, None


def audio_sel():
    a = (load_cfg().get('audio') or {})
    card, mixer = a.get('card'), a.get('mixer')
    if card is None or not mixer:
        card, mixer = detect_audio()
        if card is not None:
            c = load_cfg(); c['audio'] = {'card': card, 'mixer': mixer}; save_cfg(c)
    return card, mixer


def set_audio_sel(card, mixer):
    c = load_cfg(); a = c.get('audio') or {}
    a['card'] = card; a['mixer'] = mixer
    c['audio'] = a; save_cfg(c)


def audio_capabilities():
    if DOCKER:
        return {'cards': [], 'card': None, 'mixer': None}
    cards = []
    for c in list_alsa_cards():
        names = list_mixers(c['index'])
        cand = [n for n in names if _mixer_score(n) > 0]
        cand.sort(key=lambda n: -_mixer_score(n))
        cards.append({'index': c['index'], 'id': c['id'], 'name': c['name'],
                      'controls': cand[:20], 'control_count': len(names)})
    card, mixer = audio_sel()
    r = {'card': card, 'mixer': mixer, 'cards': cards}
    try:
        h = host_outputs()
        r['host_outputs'] = h['outputs']
        r['host_current'] = h['current']
    except Exception:
        pass
    r['bitperfect'] = get_bitperfect()
    return r


def set_audio(b):
    try:
        card = int(b.get('card'))
    except Exception:
        raise MPDError('声卡无效')
    mixer = str(b.get('mixer') or '').strip()
    if not mixer or mixer not in list_mixers(card):
        raise MPDError('找不到该 mixer（card %s: %s）' % (card, mixer))
    set_audio_sel(card, mixer)
    return audio_capabilities()


def _list_playback_devices():
    """ALSA 播放设备 [(card, device)]（读 /proc/asound/cardN/pcm*p/info）"""
    res = []
    try:
        import glob
        for p in sorted(glob.glob('/proc/asound/card*/pcm*p/info')):
            txt = _read_file(p) or ''
            m = re.search(r'^card:\s*(\d+)\s+device:\s*(\d+)', txt, re.M)
            if m and 'stream: PLAYBACK' in txt:
                res.append({'card': int(m.group(1)), 'device': int(m.group(2))})
    except Exception:
        pass
    return res


def _drm_connector_status():
    """DRM 连接器状态 [{'name': 'HDMI-A-1', 'status': 'connected'}]"""
    res = []
    try:
        import glob
        for p in sorted(glob.glob('/sys/class/drm/card*-*/status')):
            nm = re.sub(r'^card\d+-', '', p.split('/')[-2])
            res.append({'name': nm, 'status': (_read_file(p) or '').strip()})
    except Exception:
        pass
    return res


def host_outputs():
    """主机音频输出：3.5mm / HDMI 视频口 / USB 声卡（识别 + 当前使用）"""
    a = load_cfg().get('audio') or {}
    try: cur_card = int(a.get('card'))
    except Exception: cur_card = None
    try: cur_dev = int(a.get('device') or 0)
    except Exception: cur_dev = 0
    cards = list_alsa_cards()
    devs = _list_playback_devices()
    conns = _drm_connector_status()
    hconn = [c for c in conns if ('HDMI' in c['name'] or c['name'].startswith('DP')) and c['status'] == 'connected']
    hdmi_desc = ('已连接 · ' + hconn[0]['name']) if hconn else '未检测到显示器'
    analog = None; hdmi = None; usb = []
    for c in cards:
        idx = c['index']
        if not any(d['card'] == idx for d in devs):
            continue
        blob = ((c.get('id') or '') + ' ' + (c.get('name') or '')).lower()
        if 'rt5672' in blob or 'cht-bsw' in blob or 'chtbsw' in blob:
            analog = c
        elif 'hdmi' in blob:
            hdmi = c
        else:
            usb.append(c)
    outs = []
    if analog is not None:
        outs.append({'kind': 'analog', 'name': '3.5mm 模拟输出', 'desc': '板载声卡 · ' + (analog.get('id') or ''),
                     'card': analog['index'], 'device': 0, 'present': True})
    else:
        outs.append({'kind': 'analog', 'name': '3.5mm 模拟输出', 'desc': '未检测到板载声卡', 'present': False})
    if hdmi is not None:
        outs.append({'kind': 'hdmi', 'name': 'HDMI 视频口', 'desc': 'Intel HDMI/DP · ' + hdmi_desc,
                     'card': hdmi['index'], 'device': 0, 'present': True})
    else:
        outs.append({'kind': 'hdmi', 'name': 'HDMI 视频口', 'desc': '未检测到 HDMI 声卡', 'present': False})
    for u in usb:
        nm = u.get('name') or u.get('id') or 'USB 音频'
        outs.append({'kind': 'usb', 'name': 'USB 音频 · ' + nm, 'desc': 'USB 声卡 · card ' + str(u['index']),
                     'card': u['index'], 'device': 0, 'present': True})
    if not usb:
        outs.append({'kind': 'usb', 'name': 'USB 音频', 'desc': '未检测到 USB 声卡（插上后点「重新检测」）', 'present': False})
    for o in outs:
        if o.get('present'):
            o['active'] = (o.get('card') == cur_card and int(o.get('device') or 0) == cur_dev)
        else:
            o['active'] = False
    return {'current': {'card': cur_card, 'device': cur_dev}, 'outputs': outs}


def set_host_output(card, device=0):
    """切换主机输出：重写 asound.conf 的 hw 目标并重启 mpd 续播"""
    try: card = int(card)
    except Exception: raise MPDError('声卡无效')
    try: device = int(device or 0)
    except Exception: device = 0
    cards = {c['index']: c for c in list_alsa_cards()}
    if card not in cards:
        raise MPDError('找不到声卡 %s' % card)
    if not any(d['card'] == card and d['device'] == device for d in _list_playback_devices()):
        raise MPDError('该声卡没有这个播放设备')
    try: oldvol = get_volume()             # 新卡的 SoftMaster 是新控件，先记下当前音量
    except Exception: oldvol = None
    apply_asound_conf(card, target='mymusicOutput', device=device)
    try: _apply_output_switches(False)     # 主机输出只在「本机」模式下生效
    except Exception: pass
    if oldvol is not None:
        for _ in range(24):                # 等 PCM 打开、SoftMaster 出现后恢复音量
            try:
                if set_volume(oldvol) is not None:
                    break
            except Exception:
                pass
            time.sleep(0.25)
    r = {'ok': True}
    r.update(audio_capabilities())
    return r


def _amixer(*args, timeout=3):
    try:
        return subprocess.run(['amixer'] + [str(a) for a in args],
                              capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ''


def get_volume():
    card, mixer = audio_sel()
    if card is None:
        return None
    out = _amixer('-c', card, 'sget', mixer)
    m = re.search(r'\[(\d+)%\]', out)
    if m:
        return int(m.group(1))
    if mixer == 'SoftMaster':
        # softvol 控件要等 PCM 打开后才注册（首次启动还没播放时读不到）—— 不能换成别的 mixer
        return None
    # 同一张卡上 mixer 失效 → 只在这张卡里换候选；卡本身没了我才全局重探测
    cards = [c['index'] for c in list_alsa_cards()]
    if card not in cards:
        nc, nm = detect_audio()
        if nc is not None:
            set_audio_sel(nc, nm)
            out = _amixer('-c', nc, 'sget', nm)
            m = re.search(r'\[(\d+)%\]', out)
            return int(m.group(1)) if m else None
        return None
    best = None
    for nm in list_mixers(card):
        sc = _mixer_score(nm)
        if sc > 0 and (best is None or sc > best[0]):
            best = (sc, nm)
    if best and best[1] != mixer:
        set_audio_sel(card, best[1])
        out = _amixer('-c', card, 'sget', best[1])
        m = re.search(r'\[(\d+)%\]', out)
        if m:
            return int(m.group(1))
    return None


def set_volume(v):
    v = max(0, min(99, int(v)))
    card, mixer = audio_sel()
    if card is None:
        return None
    _amixer('-c', card, 'sset', mixer, '%d%%' % v)
    return get_volume()


_muted_volume = None


def toggle_mute():
    """SoftMaster has no mute switch, so emulate: remember -> 0 -> restore."""
    global _muted_volume
    v = get_volume()
    if v is None:
        return
    if v > 0:
        _muted_volume = v
        set_volume(0)
    else:
        set_volume(_muted_volume or 30)


# --------------------------------------------------------------------------
# Storage: USB (udev automount under /media) and SMB/NAS (under /mnt/NAS)
# --------------------------------------------------------------------------
CRED_DIR = '/etc/mymusic-cifs'
NAS_ROOT = '/mnt/NAS'
FSTAB = '/etc/fstab'


def _mount_lines():
    out = []
    try:
        with open('/proc/mounts') as f:
            for line in f:
                p = line.split()
                if len(p) >= 3:
                    out.append((p[0], p[1], p[2]))
    except Exception:
        pass
    return out


def _nas_fstab_entries():
    """fstab 里配置的 NAS 挂载（即使现在没挂上也还在）。"""
    out = []
    for l in _fstab_lines():
        t = l.strip()
        if not t or t.startswith('#'):
            continue
        q = t.split()
        if len(q) >= 3 and q[2] == 'cifs' and q[1].startswith('/mnt/NAS/'):
            out.append((q[0], q[1]))
    return out


def _nas_path_probe(target, timeout=2):
    """带超时 stat 一次挂载点：卡住/失败 = 挂载已经失效（stale）。"""
    try:
        r = subprocess.run(['timeout', str(timeout), 'stat', '-c', '%s', target],
                           capture_output=True, timeout=timeout + 2)
        return r.returncode == 0
    except Exception:
        return False


def _nas_tcp_ok(src, timeout=2):
    try:
        host = (src or '').lstrip('/').split('/')[0]
        if not host:
            return False
        so = socket.create_connection((host, 445), timeout=timeout)
        so.close()
        return True
    except Exception:
        return False


def list_mounts():
    usb, nas = [], []
    seen = set()
    for src, tgt, fst in _mount_lines():
        if tgt.startswith('/media/'):
            # overlayroot 的系统底层挂载不是 U 盘，不显示在“远程挂载”里
            if tgt in ('/media/root-ro', '/media/root-rw'):
                continue
            usb.append({'source': src, 'target': tgt, 'fs': fst, 'mounted': True})
        elif tgt.startswith('/mnt/NAS/'):
            nas.append({'source': src, 'target': tgt, 'fs': fst, 'mounted': True,
                        'online': _nas_path_probe(tgt) if fst == 'cifs' else True})
            seen.add(tgt)
    # fstab 里有、但现在没挂上的 NAS 也要列出来（失效状态），否则 UI 看不到也没法处理
    for src, tgt in _nas_fstab_entries():
        if tgt not in seen:
            nas.append({'source': src, 'target': tgt, 'fs': 'cifs', 'mounted': False, 'online': False})
    return {'usb': usb, 'nas': nas}


def _fstab_lines():
    try:
        with open(FSTAB) as f:
            return f.read().splitlines()
    except Exception:
        return []


def _set_fstab(lines):
    with open(FSTAB, 'w') as f:
        f.write('\n'.join(lines) + '\n')


MUSIC_DIR = os.environ.get('MYMUSIC_MUSIC_DIR') or '/var/lib/mpd/music'


def _music_link(kind, name, target=None):
    """把挂载点软链进 MPD 音乐目录（MPD 默认 follow_outside_symlinks=yes → 曲库能扫到）。
    target=None 表示删除链接。"""
    d = os.path.join(MUSIC_DIR, kind)
    link = os.path.join(d, name)
    try:
        if target is None:
            if os.path.islink(link):
                os.unlink(link)
            try:
                os.rmdir(d)      # 空的话把 NAS / USB 父目录也删掉（否则曲库还列一个空目录）
            except Exception:
                pass
            return
        os.makedirs(d, exist_ok=True)
        if os.path.islink(link):
            os.unlink(link)
        elif os.path.exists(link):
            return  # 已存在真实目录，不覆盖
        os.symlink(target, link)
    except Exception:
        pass


def mount_nas(b):
    host = (b.get('host') or '').strip()
    share = (b.get('share') or '').strip()
    user = (b.get('username') or '').strip()
    pwd = b.get('password') or ''
    name = (b.get('name') or '').strip() or share
    if not re.match(r'^[A-Za-z0-9_.-]{1,32}$', name):
        raise MPDError('本地名称只能用字母数字 . _ -')
    if not host or not share:
        raise MPDError('需要填写主机和共享名')
    os.makedirs(CRED_DIR, exist_ok=True)
    os.chmod(CRED_DIR, 0o700)
    cred = os.path.join(CRED_DIR, name + '.cred')
    with open(cred, 'w') as f:
        f.write('username=%s\npassword=%s\n' % (user, pwd))
    os.chmod(cred, 0o600)
    target = os.path.join(NAS_ROOT, name)
    os.makedirs(target, exist_ok=True)
    src = '//%s/%s' % (host.strip('/'), share.strip('/'))
    base = ('credentials=%s,iocharset=utf8,uid=1000,gid=1000,file_mode=0664,dir_mode=0775,'
            'nounix,ro,nofail' % cred)
    err = ''
    vers_used = ''
    for vers in ('3.0', '2.1', '1.0'):
        r = subprocess.run(['mount', '-t', 'cifs', src, target, '-o', base + ',vers=' + vers],
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            vers_used = vers
            break
        err = (r.stderr or r.stdout).strip().replace('\n', ' ')[:200]
    if not vers_used:
        try:
            os.remove(cred)
        except Exception:
            pass
        raise MPDError('挂载失败：' + (err or 'unknown'))
    lines = _fstab_lines()
    if not any(target in l for l in lines):
        lines.append('%s %s cifs %s,vers=%s 0 0' % (src, target, base, vers_used))
        _set_fstab(lines)
    _music_link('NAS', name, target)
    subprocess.run(['mpc', 'update'], capture_output=True, timeout=15)
    return list_mounts()


def _cleanup_mount_refs(prefix):
    """清理播放列表 / 收藏里指向已卸载挂载的失效引用（prefix 形如 'NAS/Music/'）。"""
    removed_pl = 0
    try:
        for p in list_playlists():
            nm = p['name']
            arr = items(mpd('listplaylistinfo', nm))
            for i in range(len(arr) - 1, -1, -1):
                if (arr[i].get('file') or '').startswith(prefix):
                    try:
                        mpd('playlistdelete', nm, str(i))
                        removed_pl += 1
                    except Exception:
                        pass
    except Exception:
        pass
    removed_fav = 0
    try:
        d = load_favorites()
        tr = d.get('tracks', [])
        keep = [t for t in tr if not (t.get('uri') or '').startswith(prefix)]
        removed_fav = len(tr) - len(keep)
        if removed_fav:
            d['tracks'] = keep
            save_favorites(d)
    except Exception:
        pass
    return {'playlists': removed_pl, 'favorites': removed_fav}


def _queue_drop_prefix(prefix):
    """把当前队列里 file 以 prefix 开头的条目删掉（否则 umount 会 target is busy）。"""
    removed = 0
    for _ in range(500):
        arr = items(mpd('playlistinfo'))
        pos = next((i for i, x in enumerate(arr) if (x.get('file') or '').startswith(prefix)), None)
        if pos is None:
            break
        mpd('delete', str(pos))
        removed += 1
    return removed


def unmount_nas(b):
    name = (b.get('name') or '').strip()
    if not re.match(r'^[A-Za-z0-9_.-]{1,32}$', name):
        raise MPDError('名称不合法')
    target = os.path.join(NAS_ROOT, name)
    prefix = 'NAS/' + name + '/'
    # 先移除队列里属于这个挂载的曲目（含正在播的那首），否则 umount 会 target is busy 失败
    try:
        _queue_drop_prefix(prefix)
        st = kv(mpd('status'))
        if st.get('state') in ('play', 'pause'):
            cur = kv(mpd('currentsong'))
            if (cur.get('file') or '').startswith(prefix):
                mpd('stop')
    except Exception:
        pass
    mounted = any(t == target and f == 'cifs' for _, t, f in _mount_lines())
    if mounted:
        try:
            r = subprocess.run(['umount', target], capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            r = subprocess.run(['umount', '-l', target], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            # 挂载失效（stale）时普通 umount 也可能卡住 → 用 lazy umount 兜底
            r2 = subprocess.run(['umount', '-l', target], capture_output=True, text=True, timeout=10)
            if r2.returncode != 0:
                err = (r.stderr or r.stdout or '').strip().replace('\n', ' ')
                raise MPDError('卸载失败：' + (err or 'unknown') + '（目录可能仍被占用，请停止播放后重试）')
    lines = [l for l in _fstab_lines() if target not in l]
    _set_fstab(lines)
    try:
        os.remove(os.path.join(CRED_DIR, name + '.cred'))
    except Exception:
        pass
    _music_link('NAS', name, None)
    try:
        subprocess.run(['mpc', 'update'], capture_output=True, timeout=15)
    except Exception:
        pass
    res = list_mounts()
    if b.get('cleanup'):
        res = {'ok': True, 'mounts': res, 'cleanup': _cleanup_mount_refs('NAS/' + name + '/')}
    return res


def retry_mount_nas(b):
    """重试挂载一个 fstab 里配置的 NAS：已挂载但失效 → 先 lazy 卸掉再重挂。"""
    name = (b.get('name') or '').strip()
    if not re.match(r'^[A-Za-z0-9_.-]{1,32}$', name):
        raise MPDError('名称不合法')
    target = os.path.join(NAS_ROOT, name)
    src = next((s for s, t in _nas_fstab_entries() if t == target), None)
    if not src:
        raise MPDError('没有找到这个远程挂载的配置')
    mounted = any(t == target and f == 'cifs' for _, t, f in _mount_lines())
    if mounted and _nas_path_probe(target):
        return list_mounts()
    if mounted:
        try:
            subprocess.run(['umount', '-l', target], capture_output=True, timeout=10)
        except Exception:
            pass
        try:
            _music_link('NAS', name, None)
        except Exception:
            pass
    try:
        r = subprocess.run(['mount', target], capture_output=True, text=True, timeout=25)
    except subprocess.TimeoutExpired:
        raise MPDError('挂载超时：请检查网络是否可达、NAS 是否已开机')
    if r.returncode != 0:
        print('nas retry fail:', (r.stderr or r.stdout or '')[:200], flush=True)
        raise MPDError('仍然挂载失败：请检查 NAS 是否开机、设备是否与 NAS 在同一网络')
    _music_link('NAS', name, target)
    try:
        mpd('update')
    except Exception:
        pass
    return list_mounts()


_nas_watch_prev = {}


def _nas_watchdog():
    """NAS 挂载失效的安全机制（后台每 20 秒）：
    - 挂载着但访问失效（换网后 cifs stale）→ lazy 卸载 + 拿掉曲库软链 + update
      → 曲库只显示本地曲目，MPD/电台不会被 stale 挂载拖死
    - 失效后不自动重试挂载（避免影响系统稳定）→ UI 显示「失效」，用户点「重新挂载」才重试
    """
    time.sleep(15)
    while True:
        try:
            for src, tgt in _nas_fstab_entries():
                name = os.path.basename(tgt.rstrip('/'))
                mounted = any(t == tgt and f == 'cifs' for _, t, f in _mount_lines())
                cur = 'offline'
                if mounted and _nas_path_probe(tgt, 2):
                    cur = 'ok'
                elif mounted:
                    cur = 'stale'
                    print('nas stale -> lazy umount', tgt, flush=True)
                    try:
                        subprocess.run(['umount', '-l', tgt], capture_output=True, timeout=10)
                    except Exception:
                        pass
                    try:
                        _music_link('NAS', name, None)
                    except Exception:
                        pass
                    cur = 'offline'
                prev = _nas_watch_prev.get(tgt)
                if cur != prev:
                    _nas_watch_prev[tgt] = cur
                    if cur in ('offline', 'stale') or prev:
                        try:
                            mpd('update', timeout=10)
                        except Exception:
                            pass
        except Exception:
            pass
        time.sleep(20)


# --------------------------------------------------------------------------
# System info / wifi / services / bluetooth / power
# --------------------------------------------------------------------------
APP_VERSION = '0.9.1'


def _read_file(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return ''


def _run_out(args, timeout=5):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ''


def wifi_info():
    if DOCKER:
        return {'ssid': '', 'signal': None, 'quality': None, 'freq': None,
                'present': False, 'iface': '', 'ip': ''}
    info = {'ssid': '', 'signal': None, 'quality': None, 'freq': None,
            'present': wifi_hardware(), 'iface': '', 'ip': ''}
    iface = wifi_iface()
    info['iface'] = iface or ''
    if not iface:
        return info
    out = _run_out([IW_BIN, 'dev', iface, 'link'])
    m = re.search(r'SSID:\s*(.+)', out)
    if m:
        info['ssid'] = m.group(1).strip()
    m = re.search(r'signal:\s*(-?\d+)', out)
    if m:
        info['signal'] = int(m.group(1))
    m = re.search(r'freq:\s*(\d+)', out)
    if m:
        info['freq'] = int(m.group(1))
    for line in _read_file('/proc/net/wireless').splitlines():
        if line.strip().startswith(iface + ':'):
            parts = line.split()
            try:
                info['quality'] = int(float(parts[2].rstrip('.')))
            except Exception:
                pass
            if info['signal'] is None:
                try:
                    info['signal'] = int(float(parts[3].rstrip('.')))
                except Exception:
                    pass
    m = re.search(r'inet (\d+\.\d+\.\d+\.\d+)',
                  _run_out(['ip', '-4', '-o', 'addr', 'show', iface]))
    if m:
        info['ip'] = m.group(1)
    return info


def _ssh_user():
    try:
        import pwd
        for _p in pwd.getpwall():
            if 1000 <= _p.pw_uid < 65000 and _p.pw_name != 'nobody':
                return _p.pw_name
    except Exception:
        pass
    return 'mymusic'


_cpu_prev = None
_cpu_cache = {'t': 0.0, 'v': None}


def cpu_usage_pct():
    """CPU 占用百分比：/proc/stat 两次采样之差（1 秒缓存）"""
    global _cpu_prev
    now = time.monotonic()
    if now - _cpu_cache['t'] < 1.0:
        return _cpu_cache['v']
    try:
        parts = _read_file('/proc/stat').splitlines()[0].split()
        vals = [int(x) for x in parts[1:9]]
        idle = vals[3] + vals[4]
        total = sum(vals)
    except Exception:
        return _cpu_cache['v']
    v = _cpu_cache['v']
    if _cpu_prev is not None:
        dt = total - _cpu_prev[0]
        di = idle - _cpu_prev[1]
        if dt > 0:
            v = max(0, min(100, round(100.0 * (dt - di) / dt)))
    _cpu_prev = (total, idle)
    _cpu_cache['t'] = now
    _cpu_cache['v'] = v
    return v


# --------------------------------------------------------------------------
# 磁盘空间：安装时选了自定义系统盘大小 -> 剩余未分配空间可在网页里手动分配
# --------------------------------------------------------------------------

def _root_disk_dev():
    try:
        src = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/media/root-ro' if os.path.isdir('/media/root-ro') else '/'], text=True, timeout=5).strip()
        if '[' in src:
            src = src.split('[')[0]
        pk = subprocess.check_output(['lsblk', '-no', 'PKNAME', src], text=True, timeout=5).strip().splitlines()
        return '/dev/' + pk[0].strip() if pk else ''
    except Exception:
        return ''


def _disk_layout():
    dev = _root_disk_dev()
    out = subprocess.check_output(['sfdisk', '-d', dev], text=True, timeout=10)
    last = 0
    sector = 512
    parts = []
    for l in out.splitlines():
        s = l.strip()
        if s.startswith('last-lba:'):
            last = int(s.split(':', 1)[1])
        elif s.startswith('sector-size:'):
            sector = int(s.split(':', 1)[1])
        else:
            m = re.match(r'^(\S+)\s*:\s*start=\s*(\d+),\s*size=\s*(\d+)', l)
            if m:
                parts.append({'dev': m.group(1), 'start': int(m.group(2)), 'size': int(m.group(3))})
    cur = 34
    gaps = []
    for p in sorted(parts, key=lambda x: x['start']):
        if p['start'] > cur:
            gaps.append((cur, p['start'] - 1))
        cur = max(cur, p['start'] + p['size'])
    if cur <= last:
        gaps.append((cur, last))
    gap = max(gaps, key=lambda g: g[1] - g[0] + 1) if gaps else None
    free = (gap[1] - gap[0] + 1) * sector if gap else 0
    return {'disk': dev, 'sector': sector, 'last_lba': last, 'parts': parts, 'gap': gap,
            'unallocated': free, 'unallocated_gb': round(free / 1e9, 1)}


def disk_info():
    try:
        d = _disk_layout()
        return {'ok': True, 'disk': d['disk'], 'unallocated': d['unallocated'],
                'unallocated_gb': d['unallocated_gb'],
                'parts': [{'dev': p['dev'], 'size_gb': round(p['size'] * d['sector'] / 1e9, 1)} for p in d['parts']]}
    except Exception as e:
        return {'ok': False, 'error': str(e)[:120], 'unallocated': 0, 'unallocated_gb': 0}


STORAGE_BASE = '/mnt/storage'
STORAGE_REG = os.path.join(DATA_DIR, 'storage_spaces.json')


def _blkid_uuid(dev):
    for exe in ('/usr/sbin/blkid', 'blkid'):
        try:
            out = subprocess.check_output([exe, '-s', 'UUID', '-o', 'value', dev], text=True, timeout=5).strip()
            if out:
                return out
        except Exception:
            pass
    return ''


def _dev_by_uuid(uuid):
    try:
        p = '/dev/disk/by-uuid/' + uuid
        if os.path.exists(p):
            return os.path.realpath(p)
    except Exception:
        pass
    for exe in ('/usr/sbin/blkid', 'blkid'):
        try:
            out = subprocess.check_output([exe, '-U', uuid], text=True, timeout=5).strip()
            if out:
                return out
        except Exception:
            pass
    return ''


def _parent_disk(dev):
    try:
        out = subprocess.check_output(['lsblk', '-no', 'PKNAME', dev], text=True, timeout=5).strip().splitlines()
        return '/dev/' + out[0].strip() if out and out[0].strip() else ''
    except Exception:
        return ''


def _storage_reg_load():
    try:
        with open(STORAGE_REG, encoding='utf-8') as f:
            d = json.load(f) or {}
        sp = d.get('spaces')
        if isinstance(sp, list):
            return sp
    except Exception:
        pass
    return []


def _storage_reg_save(spaces):
    try:
        tmp = STORAGE_REG + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'spaces': spaces}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STORAGE_REG)
    except Exception:
        pass


def _storage_spaces():
    """存储空间注册表。旧版单个存储（/mnt/MusicData，名=本地磁盘）只在**首次**（注册表文件不存在）时迁移。"""
    if os.path.exists(STORAGE_REG):
        return _storage_reg_load()
    spaces = []
    try:
        dev = ''
        try:
            dev = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/mnt/MusicData'], text=True, timeout=5).strip()
        except Exception:
            dev = ''
        if not dev:
            try:
                dev = subprocess.check_output(['/usr/sbin/blkid', '-L', 'MusicData'], text=True, timeout=5).strip()
            except Exception:
                dev = ''
        if dev and os.path.exists(dev):
            u = _blkid_uuid(dev)
            if u:
                spaces.append({'name': '本地磁盘', 'uuid': u, 'mount': '/mnt/MusicData',
                               'dev': dev, 'disk': _parent_disk(dev), 'legacy': True})
    except Exception:
        pass
    _storage_reg_save(spaces)
    return spaces


def _storage_list():
    """存储空间实时视图（含容量/已用/是否挂载）。"""
    out = []
    for sp in _storage_spaces():
        u = sp.get('uuid') or ''
        dev = _dev_by_uuid(u) if u else ''
        mp = sp.get('mount') or ''
        mounted = bool(mp) and os.path.ismount(mp)
        cap = used = free = 0
        if mounted:
            try:
                stv = os.statvfs(mp)
                cap = stv.f_blocks * stv.f_frsize
                free = stv.f_bavail * stv.f_frsize
                used = cap - stv.f_bfree * stv.f_frsize
            except Exception:
                pass
        out.append({'name': sp.get('name') or '', 'uuid': u, 'dev': dev, 'mount': mp,
                    'mounted': mounted,
                    'capacity_gb': round(cap / 1073741824.0, 1),
                    'used_gb': round(used / 1073741824.0, 1),
                    'free_gb': round(free / 1073741824.0, 1),
                    'legacy': bool(sp.get('legacy'))})
    return out


def storage_info():
    """聚合（保持旧接口形状）：exists / 合计容量已用 + spaces 列表。"""
    sp = _storage_list()
    if not sp:
        return {'exists': False, 'spaces': []}
    cap = sum(x.get('capacity_gb') or 0 for x in sp)
    used = sum(x.get('used_gb') or 0 for x in sp)
    return {'exists': True, 'spaces': sp, 'count': len(sp),
            'capacity_gb': round(cap, 1), 'used_gb': round(used, 1)}


def _valid_storage_name(name):
    nm = (name or '').strip()
    if not nm:
        raise MPDError('请输入存储空间名称')
    if len(nm) > 20:
        raise MPDError('名称最多 20 个字')
    if nm in ('.', '..') or not re.match(r'^[\w\u4e00-\u9fff·().\-]+$', nm):
        raise MPDError('名称只能用中文、字母、数字和 · ( ) . - _（不能有空格 / 等）')
    if nm.lower() in ('nas', 'usb'):
        raise MPDError('名称不能用 NAS / USB')
    return nm


def storage_candidates():
    """可用来建存储空间的盘：系统盘的未分配区 + 其它整盘。"""
    root = _root_disk_dev()
    spaces = _storage_spaces()
    used_disks = set()
    for sp in spaces:
        d0 = sp.get('disk') or ''
        if not d0:
            u = sp.get('uuid') or ''
            dv = _dev_by_uuid(u) if u else ''
            d0 = _parent_disk(dv) if dv else ''
        if d0:
            used_disks.add(d0)
    out = []
    devs = []
    try:
        js = subprocess.check_output(['lsblk', '-J', '-b', '-o', 'NAME,KNAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINT,MODEL'],
                                     text=True, timeout=10)
        devs = json.loads(js).get('blockdevices') or []
    except Exception:
        devs = []
    for d in devs:
        if d.get('type') != 'disk':
            continue
        k = (d.get('kname') or d.get('name') or '').split('/')[-1]
        if not k:
            continue
        dv = '/dev/' + k
        try:
            size = int(d.get('size') or 0)
        except Exception:
            size = 0
        if size < 1024 ** 3:
            continue
        kids = d.get('children') or []
        model = (d.get('model') or '').strip()
        if dv == root:
            try:
                lay = _disk_layout()
            except Exception:
                lay = {'unallocated': 0}
            free = lay.get('unallocated') or 0
            out.append({'dev': dv, 'kind': 'gap', 'size_gb': round(size / 1e9, 1),
                        'free_gb': round(free / 1e9, 1), 'model': model, 'system': True,
                        'has_data': bool(kids), 'eligible': free > 256 * 1024 * 1024,
                        'parts': [{'name': c.get('name'), 'size_gb': round(int(c.get('size') or 0) / 1e9, 1),
                                   'fstype': c.get('fstype') or '', 'mountpoint': c.get('mountpoint') or ''} for c in kids]})
            continue
        if dv in used_disks:
            continue
        out.append({'dev': dv, 'kind': 'whole', 'size_gb': round(size / 1e9, 1),
                    'free_gb': round(size / 1e9, 1), 'model': model, 'system': False,
                    'has_data': bool(kids), 'eligible': True,
                    'parts': [{'name': c.get('name'), 'size_gb': round(int(c.get('size') or 0) / 1e9, 1),
                               'fstype': c.get('fstype') or '', 'mountpoint': c.get('mountpoint') or ''} for c in kids]})
    return out


def _storage_link(name, mount):
    """曲库里的名字链接：MUSIC_DIR/<name> -> mount。"""
    try:
        link = os.path.join(MUSIC_DIR, name)
        if os.path.islink(link):
            if os.readlink(link) != mount:
                os.unlink(link)
                os.symlink(mount, link)
        elif not os.path.exists(link):
            os.symlink(mount, link)
    except Exception:
        pass


def _storage_chown(mount):
    """存储空间根目录默认 root:root 755（mkfs.ext4）→ mymusic 写不进去。挂载后 chown 给 mymusic。"""
    try:
        import pwd
        pw = pwd.getpwnam('mymusic')
        os.chown(mount, pw.pw_uid, pw.pw_gid)
        os.chmod(mount, 0o775)
    except Exception:
        pass


def _disk_alloc_whole(disk, name, spaces):
    """整盘创建存储空间：清空整盘 → GPT 单分区 → ext4 → 挂载到 /mnt/storage/<name>。"""
    if disk == _root_disk_dev():
        raise MPDError('不能用整个系统盘')
    try:
        t = subprocess.check_output(['lsblk', '-no', 'TYPE', disk], text=True, timeout=5).strip().splitlines()
        typ = t[0].strip() if t else ''
    except Exception:
        typ = ''
    if typ not in ('disk', 'loop'):
        raise MPDError('不是整块磁盘：' + disk)
    # 先卸载该盘上已挂载的分区
    try:
        js = subprocess.check_output(['lsblk', '-J', '-o', 'NAME,MOUNTPOINT', disk], text=True, timeout=5)
        dd = (json.loads(js).get('blockdevices') or [{}])[0]
        for c in (dd.get('children') or []):
            mp = c.get('mountpoint') or ''
            if mp:
                subprocess.run(['umount', '/dev/' + c.get('name', '')], capture_output=True, timeout=30)
                subprocess.run(['umount', mp], capture_output=True, timeout=30)
    except Exception:
        pass
    # 清掉旧分区表 / 文件系统签名
    for exe in ('wipefs', '/usr/sbin/wipefs', '/sbin/wipefs'):
        try:
            subprocess.run([exe, '-a', disk], capture_output=True, timeout=60)
            break
        except Exception:
            continue
    r = subprocess.run(['sfdisk', '--force', '--no-reread', disk], input='label: gpt\n, , L\n',
                       text=True, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise MPDError('整盘分区失败：' + ((r.stderr or r.stdout or '')[:120]))
    subprocess.run(['blockdev', '--rereadpt', disk], capture_output=True, timeout=15)
    subprocess.run(['partx', '-u', disk], capture_output=True, timeout=15)
    time.sleep(1.5)
    part = disk + ('p1' if disk[-1].isdigit() else '1')
    if not os.path.exists(part):
        for _ in range(10):
            time.sleep(0.5)
            if os.path.exists(part):
                break
    r = subprocess.run(['mkfs.ext4', '-F', '-L', 'MusicData', part], capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise MPDError('格式化失败：' + ((r.stderr or r.stdout or '')[:120]))
    uuid = _blkid_uuid(part)
    if not uuid:
        for _ in range(10):
            time.sleep(0.5)
            uuid = _blkid_uuid(part)
            if uuid:
                break
    if not uuid:
        raise MPDError('读取新分区 UUID 失败')
    mount = os.path.join(STORAGE_BASE, name)
    os.makedirs(mount, exist_ok=True)
    lines = _fstab_lines()
    if not any('/mnt/storage/' + name in x for x in lines):
        lines.append('UUID=%s %s ext4 defaults 0 2' % (uuid, mount))
        _set_fstab(lines)
    r = subprocess.run(['mount', mount], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise MPDError('挂载失败：' + ((r.stderr or r.stdout or '').strip()[:100]))
    _storage_link(name, mount)
    _storage_chown(mount)
    spaces.append({'name': name, 'uuid': uuid, 'mount': mount, 'dev': part, 'disk': disk})
    _storage_reg_save(spaces)
    try: _smb_sync_share()
    except Exception: pass
    try: mpd('update')
    except Exception: pass
    _LIB_SONGS_CACHE['t'] = 0
    _music_cache['t'] = 0
    return {'ok': True, 'name': name, 'dev': part, 'uuid': uuid, 'mount': mount, 'kind': 'whole'}


def disk_alloc(b):
    """创建存储空间：{name, disk}。disk=系统盘 → 用它未分配区；disk=其它整盘 → 整盘创建。"""
    name = _valid_storage_name(b.get('name'))
    spaces = _storage_spaces()
    if name in set((sp.get('name') or '') for sp in spaces):
        raise MPDError('已存在同名存储空间「' + name + '」，请换一个名字')
    if os.path.lexists(os.path.join(MUSIC_DIR, name)):
        raise MPDError('曲库里已有同名文件夹「' + name + '」，请换一个名字')
    root = _root_disk_dev()
    disk = (b.get('disk') or '').strip() or root
    if disk != root:
        return _disk_alloc_whole(disk, name, spaces)
    # ---- 系统盘的未分配区（原逻辑）----
    try:
        d = _disk_layout()
        if not d.get('gap'):
            raise MPDError('没有可分配的未分配空间')
        sector = d['sector']
        gs, ge = d['gap']
        gap_sec = ge - gs + 1
        maxn = 0
        for p in d['parts']:
            m = re.search(r'(\d+)$', p['dev'])
            if m:
                maxn = max(maxn, int(m.group(1)))
        newdev = d['disk'] + ('p%d' % (maxn + 1) if d['disk'][-1].isdigit() else '%d' % (maxn + 1))
        dump = subprocess.check_output(['sfdisk', '-d', d['disk']], text=True, timeout=10)
        line = '%s : start=%d, size=%d, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="data"' % (newdev, gs, gap_sec)
        newtxt = dump.rstrip('\n') + '\n' + line + '\n'
        r = subprocess.run(['sfdisk', '--force', '--no-reread', d['disk']], input=newtxt, text=True,
                           capture_output=True, timeout=60)
        if r.returncode != 0:
            raise MPDError('创建分区失败：' + ((r.stderr or r.stdout or '')[:120]))
        subprocess.run(['blockdev', '--rereadpt', d['disk']], capture_output=True, timeout=15)
        subprocess.run(['partx', '-u', d['disk']], capture_output=True, timeout=15)
        time.sleep(1.5)
        r = subprocess.run(['mkfs.ext4', '-F', '-L', 'MusicData', newdev], capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise MPDError('格式化失败：' + ((r.stderr or r.stdout or '')[:120]))
        uuid = ''
        for _try in range(12):
            uuid = _blkid_uuid(newdev)
            if uuid:
                break
            time.sleep(0.5)
        if not uuid:
            raise MPDError('读取新分区 UUID 失败')
        mount = os.path.join(STORAGE_BASE, name)
        os.makedirs(mount, exist_ok=True)
        lines = _fstab_lines()
        if not any(mount in x for x in lines):
            lines.append('UUID=%s %s ext4 defaults 0 2' % (uuid, mount))
            _set_fstab(lines)
        r = subprocess.run(['mount', mount], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise MPDError('挂载失败：' + ((r.stderr or r.stdout or '').strip()[:100]))
        _storage_link(name, mount)
        _storage_chown(mount)
        spaces.append({'name': name, 'uuid': uuid, 'mount': mount, 'dev': newdev, 'disk': d['disk']})
        _storage_reg_save(spaces)
        try: _smb_sync_share()
        except Exception: pass
        try: mpd('update')
        except Exception: pass
        _LIB_SONGS_CACHE['t'] = 0
        _music_cache['t'] = 0
        return {'ok': True, 'name': name, 'dev': newdev, 'uuid': uuid, 'mount': mount, 'kind': 'gap'}
    except MPDError:
        raise
    except Exception as e:
        raise MPDError(str(e)[:120])



def _storage_find(name):
    name = (name or '').strip()
    for sp in _storage_spaces():
        if (sp.get('name') or '') == name:
            return sp
    raise MPDError('未找到存储空间：' + name)


def _storage_unmount(b):
    """卸载（安全移除）一个存储空间：解 SMB bind → umount → 拿掉曲库软链。"""
    sp = _storage_find(b.get('name'))
    nm = sp.get('name') or ''
    mp = sp.get('mount') or ''
    try:
        bfp = os.path.join(SMB_SHARE_ROOT, nm)
        if os.path.ismount(bfp):
            subprocess.run(['umount', bfp], capture_output=True, timeout=30)
    except Exception:
        pass
    if mp and os.path.ismount(mp):
        r = subprocess.run(['umount', mp], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise MPDError('卸载失败：' + ((r.stderr or r.stdout or '').strip()[:100]))
    try:
        lk = os.path.join(MUSIC_DIR, nm)
        if os.path.islink(lk):
            os.unlink(lk)
    except Exception:
        pass
    try: _smb_sync_share()
    except Exception: pass
    try: mpd('update')
    except Exception: pass
    _LIB_SONGS_CACHE['t'] = 0
    _music_cache['t'] = 0
    return {'ok': True, 'name': nm, 'mounted': False}


def _storage_mount(b):
    """重新挂载一个存储空间（重新插回硬盘后）：mount → 恢复曲库软链 → SMB sync。"""
    sp = _storage_find(b.get('name'))
    nm = sp.get('name') or ''
    mp = sp.get('mount') or ''
    uuid = sp.get('uuid') or ''
    dev = _dev_by_uuid(uuid) if uuid else ''
    if not dev:
        raise MPDError('找不到存储设备（硬盘可能已移除）')
    if mp and not os.path.ismount(mp):
        os.makedirs(mp, exist_ok=True)
        r = subprocess.run(['mount', mp], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise MPDError('挂载失败：' + ((r.stderr or r.stdout or '').strip()[:100]))
    if mp and os.path.ismount(mp):
        _storage_link(nm, mp)
        _storage_chown(mp)
    try: _smb_sync_share()
    except Exception: pass
    try: mpd('update')
    except Exception: pass
    _LIB_SONGS_CACHE['t'] = 0
    _music_cache['t'] = 0
    return {'ok': True, 'name': nm, 'mounted': True}


def disk_delete(b=None):
    """删除一个存储空间（按 name；不传则删第一个）：卸载 → 移 fstab/软链 → 删分区。"""
    b = b or {}
    spaces = _storage_spaces()
    if not spaces:
        raise MPDError('没有可删除的存储空间')
    name = (b.get('name') or '').strip()
    sp = next((x for x in spaces if (x.get('name') or '') == name), None) if name else spaces[0]
    if not sp:
        raise MPDError('未找到存储空间：' + name)
    name = sp.get('name') or ''
    mount = sp.get('mount') or ''
    uuid = sp.get('uuid') or ''
    dev = _dev_by_uuid(uuid) if uuid else (sp.get('dev') or '')
    # 先解掉 SMB 共享目录里的 bind mount（否则分区还被占用，删不掉）
    try:
        bfp = os.path.join(SMB_SHARE_ROOT, name)
        if os.path.ismount(bfp):
            subprocess.run(['umount', bfp], capture_output=True, timeout=30)
    except Exception:
        pass
    if mount and os.path.ismount(mount):
        r = subprocess.run(['umount', mount], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise MPDError('卸载存储空间失败：' + (r.stderr or r.stdout or '').strip()[:100])
    # fstab
    try:
        lines = _fstab_lines()
        nl = [x for x in lines if not ((uuid and uuid in x) or (mount and mount in x))]
        if nl != lines:
            _set_fstab(nl)
    except Exception:
        pass
    # 曲库 symlink
    try:
        lk = os.path.join(MUSIC_DIR, name)
        if os.path.islink(lk):
            os.unlink(lk)
    except Exception:
        pass
    # 分区表
    disk = sp.get('disk') or _parent_disk(dev) or ''
    if dev and disk:
        m = re.search(r'(\d+)$', dev)
        nr = m.group(1) if m else ''
        try:
            if nr:
                rr = subprocess.run(['sfdisk', '--delete', disk, nr], capture_output=True, text=True, timeout=60)
                if rr.returncode != 0:
                    # 可能分区表里已经没有这条了（上次删到一半 / 内核残留节点）→ 检查表再决定
                    still = True
                    try:
                        pt = subprocess.check_output(['sfdisk', '-d', disk], text=True, timeout=10)
                        still = any(('=' in l and l.split(':')[0].strip().split('/')[-1] == dev.split('/')[-1]) for l in pt.splitlines())
                    except Exception:
                        still = True
                    if still:
                        raise MPDError('删除分区失败：' + ((rr.stderr or rr.stdout or '')[:120]))
        except MPDError:
            raise
        except Exception:
            pass
        try:
            subprocess.run(['blockdev', '--rereadpt', disk], capture_output=True, timeout=15)
        except Exception:
            pass
        try:
            if nr:
                subprocess.run(['partx', '-d', '--nr', nr, disk], capture_output=True, timeout=15)
            subprocess.run(['partx', '-u', disk], capture_output=True, timeout=15)
        except Exception:
            pass
        try:
            if disk.startswith('/dev/loop'):
                pass
        except Exception:
            pass
    try:
        os.rmdir(mount)
    except Exception:
        pass
    spaces = [x for x in spaces if x is not sp]
    _storage_reg_save(spaces)
    _music_cache['t'] = 0
    _LIB_SONGS_CACHE['t'] = 0
    try: _smb_sync_share()
    except Exception: pass
    try: mpd('update')
    except Exception: pass
    return {'ok': True, 'deleted': name, 'dev': dev}



_music_cache = {'t': 0.0, 'v': 0}


def _music_used_bytes():
    now = time.time()
    if now - _music_cache['t'] < 60:
        return _music_cache['v']
    total = 0
    paths = ['/var/lib/mpd/music']
    try:
        for _x in _storage_list():
            if _x.get('mounted') and _x.get('mount') and _x.get('mount') not in paths:
                paths.append(_x.get('mount'))
    except Exception:
        pass
    for p in paths:
        try:
            out = subprocess.check_output(['du', '-skx', p], text=True, timeout=20,
                                          stderr=subprocess.DEVNULL).strip()
            total += int(out.split()[0]) * 1024
        except Exception:
            pass
    _music_cache['t'] = now
    _music_cache['v'] = total
    return total


def _disk_unallocated_bytes():
    try:
        return disk_info().get('unallocated', 0)
    except Exception:
        return 0


SMB_CONF = '/etc/samba/smb.conf'
SMB_SHARE_ROOT = os.path.join(DATA_DIR, 'smb-share')
_SMB_MUSIC_SECTION = """[music]
   comment = 我的音乐
   path = {path}
   browseable = yes
   read only = no
   guest ok = no
   force user = mymusic
   valid users = mymusic
   create mask = 0664
   directory mask = 0775
   veto files = /lost+found/
"""


def _smb_sync_share():
    """SMB 的 [music] 共享跟随「存储空间」：
    只把**已挂载**的存储空间放出来（每个一个同名文件夹 bind mount）；没有已挂载的空间 → 没有 [music] 共享。"""
    try:
        spaces = _storage_list()
        vis = [x for x in spaces if x.get('mounted')]
        try:
            os.makedirs(SMB_SHARE_ROOT, exist_ok=True)
            names = set(x['name'] for x in vis if x.get('name'))
            for fn in os.listdir(SMB_SHARE_ROOT):
                fp = os.path.join(SMB_SHARE_ROOT, fn)
                if fn in names and os.path.isdir(fp) and not os.path.islink(fp):
                    continue
                try:
                    if os.path.ismount(fp):
                        subprocess.run(['umount', fp], capture_output=True, timeout=20)
                except Exception:
                    pass
                try:
                    if os.path.isdir(fp) and not os.path.islink(fp):
                        os.rmdir(fp)
                    else:
                        os.unlink(fp)
                except Exception:
                    pass
            for x in vis:
                nm = x.get('name') or ''
                tgt = x.get('mount') or ''
                if not nm or not tgt:
                    continue
                try:
                    _storage_chown(tgt)
                except Exception:
                    pass
                fp = os.path.join(SMB_SHARE_ROOT, nm)
                if os.path.islink(fp):
                    os.unlink(fp)
                if not os.path.exists(fp):
                    os.makedirs(fp, exist_ok=True)
                try:
                    if (not os.path.ismount(fp)) and os.path.isdir(tgt):
                        subprocess.run(['mount', '--bind', tgt, fp], capture_output=True, timeout=20)
                except Exception:
                    pass
        except Exception:
            pass
        with open(SMB_CONF, encoding='utf-8') as f:
            txt = f.read()
        out = []
        skip = False
        for ln in txt.splitlines():
            st = ln.strip()
            if st.startswith('[') and st.endswith(']'):
                skip = (st[1:-1].strip().lower() == 'music')
            if not skip:
                out.append(ln)
        new = '\n'.join(out).rstrip('\n') + '\n'
        if vis:
            new += '\n' + _SMB_MUSIC_SECTION.format(path=SMB_SHARE_ROOT)
        if new == txt:
            return False
        tmp = SMB_CONF + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(new)
        os.replace(tmp, SMB_CONF)
        try:
            subprocess.run(['systemctl', 'try-restart', 'smbd'], capture_output=True, timeout=20)
        except Exception:
            pass
        return True
    except Exception:
        return False


def _docker_system_info():
    """Docker 轻量版：只返回容器内可用的信息，不探测宿主硬件。"""
    import platform
    up = 0.0
    try:
        up = float(_read_file('/proc/uptime').split()[0])
    except Exception:
        pass
    st = os.statvfs('/data') if os.path.isdir('/data') else os.statvfs('/')
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = (st.f_blocks - st.f_bfree) * st.f_frsize
    mem = {}
    for line in _read_file('/proc/meminfo').splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            try:
                mem[k] = int(v.strip().split()[0])
            except Exception:
                pass
    mtotal = mem.get('MemTotal', 0)
    mavail = mem.get('MemAvailable', mem.get('MemFree', 0))
    ip = ''
    try:
        out = _run_out(['hostname', '-I']).strip()
        if out:
            ip = out.split()[0]
    except Exception:
        pass
    if not ip:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            pass
    try:
        timezone = _get_timezone()
    except Exception:
        timezone = ''
    return {
        'version': APP_VERSION,
        'docker': True,
        'hostname': os.environ.get('MYMUSIC_HOSTNAME') or socket.gethostname(),
        'ip': ip,
        'uptime': int(up),
        'disk_total': total, 'disk_free': free,
        'disk_total_gb': round(total / 1073741824.0, 1),
        'disk_free_gb': round(free / 1073741824.0, 1),
        'disk_free_pct': round(free / total * 100) if total else 0,
        'disk_used_gb': round(used / 1073741824.0, 1),
        'music_used_gb': 0.0,
        'unallocated_gb': 0.0, 'creatable_gb': 0.0,
        'storage': {'exists': False, 'spaces': []},
        'mem_total_kb': mtotal, 'mem_avail_kb': mavail,
        'mem_used_pct': round((1 - mavail / mtotal) * 100) if mtotal else 0,
        'kernel': platform.release(),
        'cores': os.cpu_count() or 1,
        'cpu': 'Docker',
        'cpu_used_pct': None,
        'temp': None,
        'wifi': {'present': False, 'ssid': '', 'signal': None, 'quality': None, 'freq': None, 'iface': '', 'ip': ''},
        'wired': [],
        'ssh_user': '',
        'timezone': timezone,
    }


def get_system():
    if DOCKER:
        return _docker_system_info()
    import platform
    up = 0.0
    try:
        up = float(_read_file('/proc/uptime').split()[0])
    except Exception:
        pass
    st = os.statvfs('/media/root-ro' if os.path.isdir('/media/root-ro') else '/')
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    mem = {}
    for line in _read_file('/proc/meminfo').splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            try:
                mem[k] = int(v.strip().split()[0])
            except Exception:
                pass
    mtotal = mem.get('MemTotal', 0)
    mavail = mem.get('MemAvailable', mem.get('MemFree', 0))
    ip = ''
    # 主 IP = 默认路由所走的接口地址（有线优先时就是有线 IP）
    out = _run_out(['ip', '-4', 'route', 'get', '1.1.1.1'])
    m = re.search(r'\bsrc (\d+\.\d+\.\d+\.\d+)', out)
    if m:
        ip = m.group(1)
    if not ip:
        iface = wifi_iface()
        out = _run_out(['ip', '-4', '-o', 'addr', 'show', iface]) if iface else ''
        m = re.search(r'inet (\d+\.\d+\.\d+\.\d+)', out)
        if not m:
            out = _run_out(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'])
            m = re.search(r'inet (\d+\.\d+\.\d+\.\d+)', out)
        if m:
            ip = m.group(1)
    cpu = ''
    for line in _read_file('/proc/cpuinfo').splitlines():
        if line.lower().startswith('model name'):
            cpu = line.split(':', 1)[1].strip()
            break
    temp = None
    try:
        t = _read_file('/sys/class/thermal/thermal_zone0/temp').strip()
        if t and int(t) > 0:
            temp = round(int(t) / 1000.0, 1)
    except Exception:
        pass
    return {
        'version': APP_VERSION,
        'hostname': socket.gethostname(),
        'ip': ip,
        'uptime': int(up),
        'disk_total': total,
        'disk_free': free,
        'disk_total_gb': round(total / 1073741824.0, 1),
        'disk_free_gb': round(free / 1073741824.0, 1),
        'disk_free_pct': round(free / total * 100) if total else 0,
        'disk_used_gb': round((st.f_blocks - st.f_bfree) * st.f_frsize / 1073741824.0, 1),
        'music_used_gb': round(_music_used_bytes() / 1073741824.0, 1),
        'unallocated_gb': round(_disk_unallocated_bytes() / 1073741824.0, 1),
        'creatable_gb': round(_disk_unallocated_bytes() / 1073741824.0, 1),
        'storage': storage_info(),
        'mem_total_kb': mtotal,
        'mem_avail_kb': mavail,
        'mem_used_pct': round((1 - mavail / mtotal) * 100) if mtotal else 0,
        'kernel': platform.release(),
        'cores': os.cpu_count() or 1,
        'cpu': cpu,
        'cpu_used_pct': cpu_usage_pct(),
        'temp': temp,
        'wifi': wifi_info(),
        'wired': wired_interfaces(),
        'ssh_user': _ssh_user(),
        'timezone': _get_timezone(),
        'docker': DOCKER,
    }


def _get_timezone():
    try:
        t = _run_out(['timedatectl', 'show', '-p', 'Timezone', '--value']).strip()
        if t:
            return t
    except Exception:
        pass
    return _read_file('/etc/timezone').strip()


def factory_reset():
    """恢复出厂：删用户数据（设置/收藏/蓝牙记忆/背景图/访问密码），setup_done=false。"""
    for f in (SETTINGS_FILE, FAVORITES_FILE, BT_STATE_FILE, AUTH_FILE):
        try:
            os.remove(f)
        except Exception:
            pass
    AUTH_TOKENS.clear()
    _auth_tokens_save()
    try:
        bg = os.path.join(WWW, 'backgrounds')
        for fn in os.listdir(bg):
            p = os.path.join(bg, fn)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
    except Exception:
        pass
    # 清 WiFi 已保存网络
    try:
        for n in wifi_saved():
            _wpa('remove_network', n['id'])
        _wpa('save_config')
    except Exception:
        pass
    # 关热点 + 重置 hotspot 配置(回默认随机密码)
    try:
        if hotspot_running():
            hotspot_stop()
    except Exception:
        pass
    c = load_cfg(); c.pop('hotspot', None); c['setup_done'] = False; save_cfg(c)
    return {'ok': True, 'setup_done': False}


def _sync_hostname_services(newh):
    """改 hostname 后同步显示名：shairport-sync name / upmpdcli friendlyname / 默认热点 ssid"""
    try:
        p = '/etc/shairport-sync.conf'
        t = _read_file(p)
        t2 = re.sub(r'(?m)^(\s*name\s*=\s*)"[^"]*"', lambda m: m.group(1) + '"' + newh + '"', t)
        if t2 != t:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(t2)
    except Exception:
        pass
    try:
        p = '/etc/upmpdcli.conf'
        t = _read_file(p)
        t2 = re.sub(r'(?m)^((?:friendlyname|ohproductroom|avfriendlyname)\s*=\s*)\S+',
                    lambda m: m.group(1) + newh, t)
        if t2 != t:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(t2)
    except Exception:
        pass
    try:
        c = load_cfg(); h = c.get('hotspot')
        if isinstance(h, dict) and str(h.get('ssid') or '').startswith('MyMusic-'):
            h['ssid'] = 'MyMusic-' + newh
            c['hotspot'] = h; save_cfg(c)
    except Exception:
        pass
    try:
        p = '/etc/hosts'
        lines = _read_file(p).splitlines()
        ch = False
        for i, l in enumerate(lines):
            if l.strip().startswith('127.0.1.1'):
                lines[i] = '127.0.1.1\t' + newh
                ch = True
        if ch:
            with open(p, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')
    except Exception:
        pass
    try:
        subprocess.run(['systemctl', 'try-restart', 'shairport-sync', 'upmpdcli', 'wsdd', 'smbd'],
                       capture_output=True, timeout=20)
    except Exception:
        pass


def set_identity(b):
    """首次配置用：设置 hostname / timezone（hostnamectl / timedatectl）。"""
    if 'hostname' in b:
        h = str(b.get('hostname') or '').strip()
        if not re.match(r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$', h):
            raise MPDError('主机名只能用字母/数字/连字符，1-63 个字符，不能以连字符开头结尾')
        r = subprocess.run(['hostnamectl', 'set-hostname', h],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise MPDError('设置主机名失败：' + (r.stderr or r.stdout or '').strip()[:120])
        try:
            # avahi 只在启动时读主机名 → 改完要重启，否则还在广播旧名字.local
            subprocess.run(['systemctl', 'restart', 'avahi-daemon'], capture_output=True, timeout=20)
        except Exception:
            pass
        try:
            _sync_hostname_services(h)
        except Exception:
            pass
    if 'timezone' in b:
        tz = str(b.get('timezone') or '').strip()
        if not tz or '..' in tz or tz.startswith('/') or not os.path.isfile('/usr/share/zoneinfo/' + tz):
            raise MPDError('未知的时区')
        r = subprocess.run(['timedatectl', 'set-timezone', tz],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise MPDError('设置时区失败：' + (r.stderr or r.stdout or '').strip()[:120])
    return get_system()


def list_timezones():
    out = []
    for line in _read_file('/usr/share/zoneinfo/zone.tab').splitlines():
        if not line or line.startswith('#'):
            continue
        p = line.split('\t')
        if len(p) >= 3 and p[2]:
            out.append(p[2])
    if 'UTC' not in out:
        out.insert(0, 'UTC')
    return out


SERVICES = [
    ('shairport-sync', 'AirPlay 接收', '接收来自 Apple 设备的音频'),
    ('upmpdcli', 'UPnP / DLNA 渲染器', '可被其他设备投送音乐'),
    ('smbd', 'SMB 文件共享', 'Windows / macOS 访问音乐目录'),
    ('wsdd', 'Windows 网络发现', '在 Windows「网络」里可见'),
    ('avahi-daemon', 'mDNS / Bonjour', '主机名.local 域名解析'),
    ('bluealsa', '蓝牙音频 (BlueALSA)', '蓝牙音箱输出'),
    ('ssh', 'SSH 登录', '允许用 SSH 客户端登录（默认用户 mymusic / 密码 mymusic）'),
]


# 需要连带 enable/disable 的伴随 unit（avahi 的 socket 会把服务重新拉起来）
SERVICE_EXTRA_UNITS = {'avahi-daemon': ['avahi-daemon.socket']}

# 不在「服务」页显示的项（开关在别处）：SSH 在 系统→SSH 登录 卡片；蓝牙在 蓝牙 页
SERVICE_HIDDEN = {'bluealsa', 'ssh'}


def get_services():
    out = []
    for name, label, desc in SERVICES:
        r = subprocess.run(['systemctl', 'is-active', name], capture_output=True, text=True)
        st = r.stdout.strip() or 'unknown'
        e = subprocess.run(['systemctl', 'is-enabled', name], capture_output=True, text=True).stdout.strip() or 'unknown'
        out.append({'name': name, 'label': label, 'desc': desc,
                    'active': st == 'active', 'state': st,
                    'enabled': e == 'enabled', 'enabled_state': e,
                    'hidden': name in SERVICE_HIDDEN})
    return out


def toggle_service(b):
    """开/关服务并保存到 systemd 的 enable 状态 → 重启后保持。"""
    name = b.get('name')
    if name not in [s[0] for s in SERVICES]:
        raise MPDError('未知的服务')
    enable = bool(b.get('enable'))
    units = [name] + SERVICE_EXTRA_UNITS.get(name, [])
    if enable:
        units = list(reversed(units))      # 先启 socket 再启服务
    errs = []
    for u in units:
        r = subprocess.run(['systemctl', 'enable' if enable else 'disable', '--now', u],
                           capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or '').strip().splitlines()
            errs.append((msg[-1] if msg else 'systemctl failed')[:200])
    if errs:
        msg = '；'.join(errs)
        if 'does not exist' in msg:
            msg = '该服务未安装（unit 不存在）：' + name
        raise MPDError(msg)
    return get_services()


def get_bluetooth():
    out = _run_out(['bluetoothctl', 'devices'])
    pref = _bt_preferred_mac().lower()
    devs = []
    seen = set()
    for line in out.splitlines():
        m = re.match(r'Device ([0-9A-Fa-f:]{17})\s+(.+)', line.strip())
        if m and m.group(1) not in seen:
            mac, name = m.group(1), m.group(2)
            seen.add(mac)
            info = _run_out(['bluetoothctl', 'info', mac])
            devs.append({'mac': mac, 'name': name,
                         'connected': 'Connected: yes' in info,
                         'paired': 'Paired: yes' in info,
                         'trusted': 'Trusted: yes' in info,
                         'preferred': mac.lower() == pref})
    return devs


def bt_scan():
    try:
        subprocess.run(['bluetoothctl', '--timeout', '8', 'scan', 'on'],
                       capture_output=True, timeout=25)
    except subprocess.TimeoutExpired:
        pass
    except Exception as e:
        print('bt scan error:', repr(e), flush=True)
        raise MPDError('扫描失败：蓝牙没有响应，请稍后再试')
    return get_bluetooth()


def _bt_valid_mac(mac):
    return bool(re.match(r'^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$', mac or ''))


def bt_pair(b):
    mac = (b.get('mac') or '').strip()
    if not _bt_valid_mac(mac):
        raise MPDError('蓝牙地址格式不正确')
    out = ''
    try:
        r = subprocess.run(['bluetoothctl', 'pair', mac], capture_output=True, text=True, timeout=30)
        out = (r.stdout or '') + '\n' + (r.stderr or '')
    except subprocess.TimeoutExpired:
        raise MPDError('配对失败：设备无响应（可能已关机、超出范围或信号弱）')
    except Exception as e:
        print('bt pair error:', repr(e), flush=True)
        raise MPDError('配对失败，请稍后再试')
    info = _run_out(['bluetoothctl', 'info', mac])
    if 'Paired: yes' not in info:
        low = (out or '').lower()
        if 'authenticationfailed' in low or 'authentication failed' in low:
            raise MPDError('配对失败：认证失败，请在设备上确认配对码后重试')
        if 'authenticationrejected' in low or 'rejected' in low:
            raise MPDError('配对失败：设备拒绝了配对请求')
        raise MPDError('配对失败（设备未响应，或需要在设备上确认）')
    try:
        subprocess.run(['bluetoothctl', 'trust', mac], capture_output=True, timeout=10)
    except Exception:
        pass
    try:
        subprocess.run(['bluetoothctl', 'connect', mac], capture_output=True, timeout=25)
    except Exception:
        pass
    info = _run_out(['bluetoothctl', 'info', mac])
    if 'Connected: yes' in info:
        m = re.search(r'Name:\s*(.+)', info)
        _bt_set_preferred(mac, m.group(1).strip() if m else '')
    return get_bluetooth()


def bt_forget(b):
    mac = (b.get('mac') or '').strip()
    if not _bt_valid_mac(mac):
        raise MPDError('蓝牙地址格式不正确')
    try:
        info = _run_out(['bluetoothctl', 'info', mac])
        if 'Connected: yes' in info:
            subprocess.run(['bluetoothctl', 'disconnect', mac], capture_output=True, timeout=15)
        r = subprocess.run(['bluetoothctl', 'remove', mac], capture_output=True, text=True, timeout=15)
        out = ((r.stdout or '') + '\n' + (r.stderr or '')).lower()
        if 'not available' in out or 'does not exist' in out:
            raise MPDError('找不到这个设备，可能已经不在列表里了')
    except MPDError:
        raise
    except subprocess.TimeoutExpired:
        raise MPDError('忘记设备超时：蓝牙没有响应，请稍后再试')
    except Exception as e:
        print('bt forget error:', repr(e), flush=True)
        raise MPDError('忘记设备失败，请稍后再试')
    if _bt_preferred_mac().lower() == mac.lower():
        try:
            os.remove(BT_STATE_FILE)
        except Exception:
            pass
    return get_bluetooth()


# --------------------------------------------------------------------------
# Wi-Fi (wpa_supplicant via wpa_cli)
# --------------------------------------------------------------------------
def _wpa(*args, timeout=10):
    iface = wifi_iface()
    if not iface:
        return ''
    try:
        r = subprocess.run([WPA_CLI, '-i', iface] + list(args),
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout or ''
    except Exception:
        return ''


def wifi_saved():
    out = _wpa('list_networks')
    arr = []
    for line in out.splitlines()[1:]:
        p = line.split('\t')
        if len(p) >= 4 and p[0].isdigit():
            arr.append({'id': p[0], 'ssid': p[1], 'current': 'CURRENT' in p[3]})
    return arr


def _wpa_restore_others(keep_nid):
    """select_network 会把其它网络置 disabled 并 save_config 写进 wpa_supplicant.conf
       → 重启后只剩最后这个网络能连（多个保存网络时如果它不在范围内就不会自连）。
       这里重新启用其它已保存网络并把它们优先级降到 1（当前连接的为 9）。"""
    try:
        for n in wifi_saved():
            if str(n['id']) != str(keep_nid):
                _wpa('set_network', n['id'], 'priority', '1')
                _wpa('enable_network', n['id'])
        _wpa('save_config')
    except Exception:
        pass


_hotspot_hold_until = 0.0


def wifi_scan():
    cur = wifi_info().get('ssid', '')
    if not wifi_hardware():
        return {'networks': [], 'current': cur, 'saved': [], 'present': False}
    stopped = False
    if hotspot_running():
        try:
            hotspot_stop()          # 热点和 STA 不能共用网卡 → 扫描前先停热点（ifup 回客户端）
            stopped = True
            time.sleep(1.5)
        except Exception:
            pass
    if stopped:
        global _hotspot_hold_until
        _hotspot_hold_until = time.time() + 180     # 扫描后先别让自动热点抢回网卡
    _wpa('scan')
    out = ''
    for _ in range(8):
        time.sleep(0.7)
        out = _wpa('scan_results')
        if len(out.splitlines()) > 1:
            break
    best = {}
    for line in out.splitlines()[1:]:
        p = line.split('\t')
        if len(p) < 5:
            continue
        ssid = '\t'.join(p[4:]).strip()
        if not ssid:
            continue
        flags = p[3]
        try:
            sig = int(float(p[2]))
        except Exception:
            sig = -100
        if ssid not in best or sig > best[ssid]['signal']:
            if 'SAE' in flags or 'WPA3' in flags:
                sec = 'WPA3'
            elif 'WPA2' in flags or 'RSN' in flags:
                sec = 'WPA2'
            elif 'WPA' in flags:
                sec = 'WPA'
            else:
                sec = '开放'
            try:
                freq = int(p[1])
            except Exception:
                freq = 0
            best[ssid] = {'ssid': ssid, 'signal': sig, 'security': sec,
                          'freq': freq, 'connected': ssid == cur}
    saved = {n['ssid'] for n in wifi_saved()}
    arr = list(best.values())
    for a in arr:
        a['saved'] = a['ssid'] in saved
    arr.sort(key=lambda x: -x['signal'])
    return {'networks': arr, 'current': cur, 'saved': sorted(saved), 'hotspot_stopped': stopped}


def wifi_connect(b):
    if not wifi_hardware():
        raise MPDError('未检测到无线网卡，无法连接 Wi-Fi')
    if hotspot_running():
        try: hotspot_stop()
        except Exception: pass
    ssid = (b.get('ssid') or '').strip()
    pwd = b.get('password') or ''
    if not ssid:
        raise MPDError('缺少 SSID')
    if len(ssid) > 64:
        raise MPDError('SSID 太长')
    saved = wifi_saved()
    cur = next((n for n in saved if n['current']), None)
    nid = next((n['id'] for n in saved if n['ssid'] == ssid), None)
    if nid is None:
        r = _wpa('add_network').strip().splitlines()
        nid = r[-1].strip() if r else ''
        if not nid.isdigit():
            raise MPDError('wpa_cli add_network 失败')
        _wpa('set_network', nid, 'ssid', '"' + ssid + '"')
        _wpa('set_network', nid, 'scan_ssid', '1')
        if pwd:
            if len(pwd) < 8 or len(pwd) > 63 or '"' in pwd or '\n' in pwd:
                raise MPDError('密码长度需 8–63 位')
            _wpa('set_network', nid, 'psk', '"' + pwd + '"')
        else:
            _wpa('set_network', nid, 'key_mgmt', 'NONE')
    elif pwd:
        if len(pwd) < 8 or len(pwd) > 63 or '"' in pwd or '\n' in pwd:
            raise MPDError('密码长度需 8–63 位')
        _wpa('set_network', nid, 'psk', '"' + pwd + '"')
    _wpa('set_network', nid, 'priority', '9')
    _wpa('enable_network', nid)
    _wpa('select_network', nid)
    _wpa('save_config')
    ok = False
    for _ in range(15):
        time.sleep(1.0)
        st = _wpa('status')
        if 'wpa_state=COMPLETED' in st and ('ssid=' + ssid) in st:
            ok = True
            break
    if not ok:
        if cur and cur['id'] != nid:
            _wpa('select_network', cur['id'])
            _wpa_restore_others(cur['id'])
            raise MPDError('连接失败（密码错误 / 信号弱），已切回 ' + cur['ssid'])
        raise MPDError('连接失败（密码错误 / 信号弱）')
    _wpa_restore_others(nid)     # 其它已保存网络重新 enable（优先級 1）→ 重启后可自动选网
    return {'ok': True, 'ssid': ssid}


def wifi_forget(b):
    ssid = (b.get('ssid') or '').strip()
    n = next((x for x in wifi_saved() if x['ssid'] == ssid), None)
    if not n:
        raise MPDError('没有保存这个网络')
    if n['current']:
        raise MPDError('不能忘记当前正在连接的网络')
    _wpa('remove_network', n['id'])
    _wpa('save_config')
    return {'ok': True}


def _bt_err_cn(out):
    low = (out or '').lower()
    if 'no default controller' in low or 'not ready' in low or 'notready' in low:
        return '蓝牙未开启或适配器没有准备好'
    if 'page timeout' in low or 'page timed out' in low or 'timed out' in low:
        return '设备无响应（可能已关机、超出范围或信号弱）'
    if 'authenticationfailed' in low or 'authentication failed' in low:
        return '认证失败，请在设备上确认或重新配对'
    if 'authenticationrejected' in low:
        return '设备拒绝了连接，请确认设备处于可连接状态'
    if 'inprogress' in low or 'already in progress' in low:
        return '设备正忙，请稍后重试'
    if 'not available' in low or 'does not exist' in low:
        return '找不到该设备（可能已关机或超出范围）'
    if 'connectionattemptfailed' in low:
        return '连接尝试失败（信号弱或设备拒绝）'
    return '设备无响应（可能已关机、超出范围或信号弱）'


def _bt_connect_device(mac):
    """连接蓝牙设备：失败自动重试 1 次，错误一律是中文。"""
    out = ''
    for attempt in range(2):
        try:
            r = subprocess.run(['bluetoothctl', 'connect', mac], capture_output=True, text=True, timeout=20)
            out = (r.stdout or '') + '\n' + (r.stderr or '')
        except subprocess.TimeoutExpired:
            out = 'page timeout'
        except Exception as e:
            print('bt connect error:', repr(e), flush=True)
            out = ''
        info = _run_out(['bluetoothctl', 'info', mac])
        if 'Connected: yes' in info:
            m = re.search(r'Name:\s*(.+)', info)
            _bt_set_preferred(mac, m.group(1).strip() if m else '')
            _bt_max_volume(mac)
            return get_bluetooth()
        if attempt == 0:
            time.sleep(1)
    raise MPDError('连接失败：' + _bt_err_cn(out) + '（已自动重试 1 次）')


def bt_action(b):
    mac = (b.get('mac') or '').strip()
    act = b.get('action')
    if not _bt_valid_mac(mac):
        raise MPDError('蓝牙地址格式不正确')
    if act not in ('connect', 'disconnect'):
        raise MPDError('不支持的蓝牙操作')
    if act == 'connect':
        return _bt_connect_device(mac)
    try:
        subprocess.run(['bluetoothctl', 'disconnect', mac], capture_output=True, timeout=25)
    except subprocess.TimeoutExpired:
        raise MPDError('断开失败：设备无响应，请稍后再试')
    except Exception as e:
        print('bt disconnect error:', repr(e), flush=True)
        raise MPDError('断开失败，请稍后再试')
    info = _run_out(['bluetoothctl', 'info', mac])
    if 'Connected: yes' in info:
        raise MPDError('断开失败：设备仍然连接着，请稍后再试')
    return get_bluetooth()


def power_action(b):
    act = b.get('action')
    if act not in ('reboot', 'shutdown'):
        raise MPDError('不支持的操作')
    cmd = 'sleep 1; /bin/systemctl ' + ('reboot' if act == 'reboot' else 'poweroff')
    subprocess.Popen(['/bin/sh', '-c', cmd])
    return {'ok': True}


# --------------------------------------------------------------------------
# Playlists (MPD stored playlists)
# --------------------------------------------------------------------------
def _playlists_strip_radio():
    """播放歌单只放本地歌曲：清掉旧数据里可能残留的电台（http）条目。"""
    removed = 0
    try:
        names = [l[10:].strip() for l in mpd('listplaylists') if l.startswith('playlist: ')]
        for name in names:
            for _ in range(300):
                arr = items(mpd('listplaylistinfo', name))
                idx = next((i for i, x in enumerate(arr) if re.match(r'^https?://', x.get('file') or '')), None)
                if idx is None:
                    break
                mpd('playlistdelete', name, str(idx))
                removed += 1
    except Exception:
        pass
    return removed


def list_playlists():
    out = []
    for l in mpd('listplaylists'):
        if l.startswith('playlist: '):
            out.append({'name': l[10:], 'count': 0})
    for p in out:
        try:
            lines = mpd('listplaylistinfo', p['name'])
            p['count'] = sum(1 for x in lines if x.startswith('file: ') and not x[6:].strip().startswith('http'))
        except Exception:
            pass
    return out


def _playlist_name(b):
    name = (b.get('name') or '').strip()
    if not name or len(name) > 60 or not re.match(r'^[\w\u4e00-\u9fff .\-()（）]+$', name):
        raise MPDError('歌单名不合法（最多 60 字，不能含 / 等符号）')
    return name


def save_playlist(b):
    """新建播放歌单：只保存当前队列里的本地歌曲（电台不进歌单）。"""
    name = _playlist_name(b)
    q = items(mpd('playlistinfo'))
    files = [x.get('file') for x in q if (x.get('file') or '') and not re.match(r'^https?://', x.get('file') or '')]
    if not files:
        raise MPDError('当前队列里没有本地歌曲，无法保存为播放歌单')
    try:
        mpd('rm', name)
    except MPDError:
        pass
    for u in files:
        mpd('playlistadd', name, u)
    return list_playlists()


def load_playlist(b):
    """播放播放列表：把列表曲目加入本地音乐队列（去重），播放指定曲目。"""
    name = _playlist_name(b)
    try:
        pos = int(b.get('pos') or 0)
    except Exception:
        pos = 0
    arr = items(mpd('listplaylistinfo', name))
    if not arr:
        raise MPDError('这个歌单是空的')
    d = _pq_load()
    loc = d['local']
    have = set(e.get('uri') for e in loc)
    skipped = 0
    for i, x in enumerate(arr):
        f = x.get('file') or ''
        if not f:
            continue
        if not _pq_local_ok({'uri': f}):
            skipped += 1
            continue
        if f in have:
            continue
        loc.append({'uri': f, 'Title': x.get('Title') or f.split('/')[-1], 'Artist': x.get('Artist') or '',
                    'Album': x.get('Album') or '', 'Time': x.get('Time') or ''})
        have.add(f)
    if pos < 0 or pos >= len(arr):
        pos = 0
    target_uri = (arr[pos].get('file') or '')
    d['active'] = 'local'
    _pq_save(d)
    idx = next((i for i, e in enumerate(loc) if e.get('uri') == target_uri), None)
    if idx is None:
        raise MPDError('曲目不可用：文件不存在或存储未挂载')
    _pq_play('local', idx)
    return {'ok': True, 'skipped': skipped}


def playlist_items(b):
    """播放列表里的曲目（给详情页用）。available=False → 那首歌已不在库里（挂载/文件被移除）。"""
    name = _playlist_name(b)
    arr = [x for x in items(mpd('listplaylistinfo', name)) if not re.match(r'^https?://', x.get('file') or '')]
    av = None
    for it in arr:
        f = it.get('file') or ''
        if re.match(r'^https?://', f):
            it['available'] = True
        else:
            if av is None:
                av = _available_files()
            it['available'] = f in av
    return arr


def playlist_move(b):
    """移动播放列表里的一首：pos + delta (±1)。"""
    name = _playlist_name(b)
    pos = int(b.get('pos', 0))
    delta = int(b.get('delta', 0))
    arr = items(mpd('listplaylistinfo', name))
    to = pos + delta
    if pos < 0 or pos >= len(arr) or to < 0 or to >= len(arr):
        raise MPDError('已经到边界了')
    mpd('playlistmove', name, str(pos), str(to))
    return {'ok': True}


def playlist_enqueue(b):
    """把整个播放列表的曲目加入「本地音乐」队列（去重，不打断当前播放）。"""
    name = _playlist_name(b)
    arr = items(mpd('listplaylistinfo', name))
    d = _pq_load()
    loc = d['local']
    have = set(e.get('uri') for e in loc)
    added = 0
    skipped = 0
    for x in arr:
        f = x.get('file') or ''
        if not f:
            continue
        if not _pq_local_ok({'uri': f}):
            skipped += 1
            continue
        if f in have:
            continue
        loc.append({'uri': f, 'Title': x.get('Title') or f.split('/')[-1], 'Artist': x.get('Artist') or '',
                    'Album': x.get('Album') or '', 'Time': x.get('Time') or ''})
        have.add(f)
        added += 1
    if added:
        _pq_save(d)
        if d.get('active') == 'local':
            _pq_sync_keep('local', d)
    if added <= 0:
        raise MPDError('没有可加入的曲目（可能都已在队列中或已失效）')
    return {'ok': True, 'added': added, 'skipped': skipped}


def playlist_item_remove(b):
    """从播放列表里删掉一首（不动当前队列）。"""
    name = _playlist_name(b)
    pos = int(b.get('pos', 0))
    mpd('playlistdelete', name, str(pos))
    return {'ok': True}


def delete_playlist(b):
    name = _playlist_name(b)
    mpd('rm', name)
    return list_playlists()


def add_to_playlist(b):
    """往播放列表加一首（列表不存在则 MPD 的 playlistadd 会自动创建）。"""
    name = _playlist_name(b)
    uri = (b.get('uri') or '').strip()
    if not uri:
        raise MPDError('缺少曲目地址')
    if re.match(r'^https?://', uri):
        raise MPDError('网络电台不能加入播放歌单（用「收藏」即可）')
    existed = ('playlist: ' + name) in mpd('listplaylists')
    mpd('playlistadd', name, uri)
    return {'ok': True, 'name': name, 'created': not existed, 'playlists': list_playlists()}


def create_playlist(b):
    """由曲库多选批量创建歌单：{name, uris:[...]}；同名已存在则报错，重复 uri 自动跳过。"""
    name = _playlist_name(b)
    uris = b.get('uris')
    if not isinstance(uris, list) or not uris:
        raise MPDError('没有选中的曲目')
    names = [l[10:].strip() for l in mpd('listplaylists') if l.startswith('playlist: ')]
    if name in names:
        raise MPDError('已存在同名歌单「' + name + '」，请换一个名字')
    added = 0
    failed = 0
    seen = set()
    for u in uris:
        u = (u or '').strip() if isinstance(u, str) else ''
        if not u or u in seen:
            continue
        seen.add(u)
        if re.match(r'^https?://', u):
            failed += 1
            continue
        try:
            mpd('playlistadd', name, u)
            added += 1
        except Exception:
            failed += 1
    if added == 0:
        try:
            mpd('rm', name)
        except Exception:
            pass
        raise MPDError('这些曲目都无法加入歌单')
    return {'ok': True, 'name': name, 'count': added, 'failed': failed}


# --------------------------------------------------------------------------
# 播放队列：本地音乐 / 网络电台 分开持久化（DATA_DIR/play_queues.json）
# --------------------------------------------------------------------------
PLAYQUEUE_FILE = os.path.join(DATA_DIR, 'play_queues.json')


def _pq_blank():
    return {'active': None, 'order': 'all', 'local': [], 'radio': []}


def _pq_save(d):
    try:
        tmp = PLAYQUEUE_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, PLAYQUEUE_FILE)
    except Exception:
        pass


def _pq_song_meta(uri):
    """本地曲目元数据快照（从 MPD 库 find file）。"""
    it = {'uri': uri}
    try:
        for line in mpd('find', 'file', uri):
            if ': ' in line:
                kk, v = line.split(': ', 1)
                if kk in ('Title', 'Artist', 'Album', 'Time'):
                    it[kk] = v
    except Exception:
        pass
    if not it.get('Title'):
        it['Title'] = (uri or '').split('/')[-1]
    return it


def _pq_load():
    if not os.path.exists(PLAYQUEUE_FILE):
        # 首次：把旧的 MPD 队列拆分迁移成两份（本地 / 电台）
        d = _pq_blank()
        try:
            for x in items(mpd('playlistinfo')):
                f = x.get('file') or ''
                if not f:
                    continue
                if re.match(r'^https?://', f):
                    if not any(e.get('uri') == f for e in d['radio']):
                        d['radio'].append({'uri': f, 'Title': x.get('Title') or f,
                                           'Artist': x.get('Artist') or '网络电台'})
                else:
                    if not any(e.get('uri') == f for e in d['local']):
                        d['local'].append({'uri': f, 'Title': x.get('Title') or f.split('/')[-1],
                                           'Artist': x.get('Artist') or '', 'Album': x.get('Album') or '',
                                           'Time': x.get('Time') or ''})
            cur = (kv(mpd('currentsong')).get('file') or '')
            if cur:
                d['active'] = 'radio' if re.match(r'^https?://', cur) else 'local'
        except Exception:
            pass
        _pq_save(d)
        return d
    try:
        with open(PLAYQUEUE_FILE, encoding='utf-8') as f:
            d = json.load(f) or {}
    except Exception:
        d = {}
    d.setdefault('active', None)
    d.setdefault('local', [])
    d.setdefault('radio', [])
    if 'order' not in d:
        # 旧数据没 order：从当前 MPD 的 random/single 推导，保证各处显示一致
        try:
            st0 = kv(mpd('status'))
            d['order'] = 'one' if st0.get('single') == '1' else ('rand' if st0.get('random') == '1' else 'all')
        except Exception:
            d['order'] = 'all'
        _pq_save(d)
    return d


def _pq_local_ok(e):
    u = (e.get('uri') or '')
    try:
        return bool(u) and os.path.isfile(os.path.join(MUSIC_DIR, u))
    except Exception:
        return False


_pq_av_cache = {'t': 0.0, 's': set()}


def _pq_available():
    """MPD 库里的文件全集（30 秒缓存）——用于按同名文件重定位失效队列项。"""
    now = time.time()
    if now - _pq_av_cache['t'] < 30:
        return _pq_av_cache['s']
    ss = _available_files()
    _pq_av_cache['t'] = now
    _pq_av_cache['s'] = ss
    return ss


def _pq_relink(d):
    """本地队列失效项：若整个库里 basename 唯一匹配到一处 → 视为存储位置变更，自动改指新 uri。"""
    loc = d.get('local') or []
    missing = [e for e in loc if not _pq_local_ok(e)]
    if not missing:
        return False
    from collections import defaultdict
    bybase = defaultdict(list)
    for f in _pq_available():
        bybase[f.split('/')[-1]].append(f)
    changed = False
    for e in missing:
        base = (e.get('uri') or '').split('/')[-1]
        cand = bybase.get(base) or []
        if len(cand) != 1:
            continue
        new = cand[0]
        if not os.path.isfile(os.path.join(MUSIC_DIR, new)):
            continue
        if any(x is not e and (x.get('uri') == new) for x in loc):
            try:
                loc.remove(e)
            except ValueError:
                pass
            changed = True
            continue
        e['uri'] = new
        changed = True
    return changed


def _pq_view():
    d = _pq_load()
    if _pq_relink(d):
        _pq_save(d)
    loc = []
    for e in d['local']:
        ok = _pq_local_ok(e)
        loc.append({'file': e['uri'], 'Title': e.get('Title') or e['uri'].split('/')[-1],
                    'Artist': e.get('Artist') or '', 'Time': e.get('Time') or '',
                    'missing': (not ok),
                    'reason': ('' if ok else '文件不存在或存储未挂载')})
    rad = []
    for e in d['radio']:
        rad.append({'file': e['uri'], 'Title': e.get('Title') or e['uri'],
                    'Artist': e.get('Artist') or '网络电台', 'missing': False})
    return {'active': d.get('active'), 'order': d.get('order') or 'all', 'local': loc, 'radio': rad}


def _pq_uris(kind, d):
    """可播 uri 列表（本地剔除缺失项）。"""
    if kind == 'radio':
        return [e['uri'] for e in d['radio'] if e.get('uri')]
    return [e['uri'] for e in d['local'] if _pq_local_ok(e)]


def _pq_load_mpd(kind, d):
    """把某类队列的可用项写进 MPD 队列；返回实际写入的 uri 列表（保持顺序）。"""
    built = []
    for u in _pq_uris(kind, d):
        try:
            mpd('add', u)
            built.append(u)
        except Exception:
            continue
    return built


def _pq_play(kind, idx):
    """播放某一类队列里第 idx 条（idx 是存盘数组下标，含缺失项）。"""
    d = _pq_load()
    arr = d.get(kind) or []
    if idx < 0 or idx >= len(arr):
        raise MPDError('队列位置无效')
    e = arr[idx]
    uri = e.get('uri') or ''
    if kind == 'local' and not _pq_local_ok(e):
        raise MPDError('曲目不可用：文件不存在或存储未挂载')
    d['active'] = kind
    _pq_save(d)
    mpd('clear')
    built = _pq_load_mpd(kind, d)
    if uri not in built:
        raise MPDError('曲目不可用（可能已从曲库移除）')
    mpd('play', str(built.index(uri)))
    if kind == 'local':
        _pq_apply_order(d)
    else:
        try:
            mpd('repeat', '1'); mpd('single', '0'); mpd('random', '0')
        except Exception:
            pass
    try:
        if kind == 'radio':
            _radio_link_start(uri, e.get('Title') or uri)
        else:
            _radio_link_reset()
    except Exception:
        pass
    return {'ok': True, 'type': kind, 'pos': idx}


def _pq_play_uri_local(uri):
    """点播本地曲目：加到本地队列（去重）后播放。"""
    d = _pq_load()
    loc = d['local']
    pos = next((i for i, e in enumerate(loc) if e.get('uri') == uri), None)
    appended = False
    if pos is None:
        meta = _pq_song_meta(uri)
        loc.append({'uri': uri, 'Title': meta.get('Title') or '', 'Artist': meta.get('Artist') or '',
                    'Album': meta.get('Album') or '', 'Time': meta.get('Time') or ''})
        pos = len(loc) - 1
        appended = True
    d['active'] = 'local'
    _pq_save(d)
    return {'ok': True, 'pos': pos, 'appended': appended}


def _pq_add_local(uri):
    """把本地曲目加入本地队列（不播放、去重）。"""
    if not uri:
        raise MPDError('缺少曲目地址')
    d = _pq_load()
    loc = d['local']
    exists = any(e.get('uri') == uri for e in loc)
    if not exists:
        meta = _pq_song_meta(uri)
        loc.append({'uri': uri, 'Title': meta.get('Title') or '', 'Artist': meta.get('Artist') or '',
                    'Album': meta.get('Album') or '', 'Time': meta.get('Time') or ''})
        _pq_save(d)
    if d.get('active') == 'local':
        _pq_sync_keep('local', d)
    return {'ok': True, 'added': (not exists)}


def _pq_add_radio(uri, title):
    d = _pq_load()
    rad = d['radio']
    pos = next((i for i, e in enumerate(rad) if e.get('uri') == uri), None)
    appended = False
    if pos is None:
        rad.append({'uri': uri, 'Title': title or uri, 'Artist': '网络电台'})
        pos = len(rad) - 1
        appended = True
    return d, pos, appended


def _pq_sync_keep(kind, d):
    """队列内容变化后重建 MPD 队列，但尽量保持当前播放不中断。"""
    if d.get('active') != kind:
        return
    try:
        st = kv(mpd('status'))
        cur = kv(mpd('currentsong'))
        curfile = cur.get('file') or ''
        state = st.get('state') or 'stop'
        elapsed = 0.0
        try:
            elapsed = float(st.get('elapsed') or 0)
        except Exception:
            pass
        mpd('clear')
        built = _pq_load_mpd(kind, d)
        if curfile and curfile in built:
            mpd('play', str(built.index(curfile)))
            if state == 'pause':
                mpd('pause', '1')
            elif kind == 'local' and elapsed > 1:
                try:
                    mpd('seekcur', str(elapsed))
                except Exception:
                    pass
        else:
            try:
                mpd('stop')
            except Exception:
                pass
    except Exception:
        pass


def _pq_remove(kind, pos):
    if kind not in ('local', 'radio'):
        raise MPDError('队列类型无效')
    d = _pq_load()
    arr = d.get(kind) or []
    if pos < 0 or pos >= len(arr):
        raise MPDError('队列位置无效')
    arr.pop(pos)
    _pq_save(d)
    if d.get('active') == kind:
        _pq_sync_keep(kind, d)
    return {'ok': True}


def _pq_clear(kind):
    d = _pq_load()
    kinds = ('local', 'radio') if kind == 'all' else (kind,)
    for kk in kinds:
        if kk not in ('local', 'radio'):
            raise MPDError('队列类型无效')
        d[kk] = []
    if d.get('active') in kinds:
        d['active'] = None
        try:
            mpd('clear')
            mpd('stop')
        except Exception:
            pass
    _pq_save(d)
    return {'ok': True}


def _pq_purge():
    """清掉本地队列里的缺失项。"""
    d = _pq_load()
    before = len(d['local'])
    d['local'] = [e for e in d['local'] if _pq_local_ok(e)]
    removed = before - len(d['local'])
    if removed:
        _pq_save(d)
        if d.get('active') == 'local':
            _pq_sync_keep('local', d)
    return {'ok': True, 'removed': removed}


_PQ_ORDER_LABELS = {'all': '顺序播放', 'rand': '随机播放', 'one': '单曲循环'}


def _pq_apply_order(d, start_if_stopped=False):
    """把本地音乐播放顺序（d['order']）应用到 MPD；电台不参与顺序控制。"""
    if d.get('active') != 'local':
        return
    order = d.get('order') or 'all'
    try:
        if order == 'one':
            mpd('repeat', '1'); mpd('single', '1'); mpd('random', '0')
        elif order == 'rand':
            mpd('repeat', '1'); mpd('single', '0'); mpd('random', '1')
        else:
            mpd('repeat', '1'); mpd('single', '0'); mpd('random', '0')
        if start_if_stopped:
            st = kv(mpd('status'))
            if st.get('state') == 'stop' and _pq_uris('local', d):
                mpd('play', '0')
    except Exception:
        pass


def _pq_set_order(order):
    if order not in _PQ_ORDER_LABELS:
        raise MPDError('播放顺序无效')
    d = _pq_load()
    d['order'] = order
    _pq_save(d)
    st = kv(mpd('status'))
    if d.get('active') == 'local':
        _pq_apply_order(d, start_if_stopped=True)
    elif st.get('state') == 'stop' and d.get('local'):
        # 本地队列有内容但当前没有在播（没有选中音乐）→ 选顺序后从第一条开始
        d['active'] = 'local'
        _pq_save(d)
        mpd('clear')
        _pq_load_mpd('local', d)
        _pq_apply_order(d, start_if_stopped=True)
    return {'ok': True, 'order': order, 'label': _PQ_ORDER_LABELS[order]}


def _pq_radio_play(uri, title=None):
    if not uri:
        raise MPDError('缺少曲目地址')
    d, pos, appended = _pq_add_radio(uri, title)
    d['active'] = 'radio'
    _pq_save(d)
    _pq_play('radio', pos)
    return {'ok': True, 'uri': uri, 'pos': pos, 'appended': appended}


def _pq_restart_stream(f, state='play'):
    """直播流重建队列（切换输出/恢复时用）：若 f 在电台队列里，重建整个电台队列并播它。"""
    try:
        d = _pq_load()
        uris = [e['uri'] for e in d.get('radio', [])]
        if f in uris and d.get('active') == 'radio':
            mpd('clear')
            built = _pq_load_mpd('radio', d)
            try:
                mpd('repeat', '1'); mpd('single', '0'); mpd('random', '0')
            except Exception:
                pass
            if f in built:
                if state == 'play':
                    mpd('play', str(built.index(f)))
                return
    except Exception:
        pass
    mpd('clear')
    mpd('add', f)
    if state == 'play':
        mpd('play')


def queue_play_uri(b):
    """点播本地曲目：加入本地队列（去重、持久保留）并播放。"""
    uri = (b.get('uri') or '').strip()
    if not uri:
        raise MPDError('缺少曲目地址')
    r = _pq_play_uri_local(uri)
    _pq_play('local', r['pos'])
    return r


# --------------------------------------------------------------------------
# Favorites (starred radios / tracks)
# --------------------------------------------------------------------------
def load_favorites():
    try:
        with open(FAVORITES_FILE, encoding='utf-8') as f:
            d = json.load(f)
        d.setdefault('radios', [])
        d.setdefault('tracks', [])
        return d
    except Exception:
        return {'radios': [], 'tracks': []}


def save_favorites(d):
    try:
        with open(FAVORITES_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def _available_files():
    """MPD 数据库里存在的本地曲目 file 集合（用来判断挂载被移除后哪些引用失效）。"""
    s = set()
    try:
        for l in mpd('listallinfo'):
            if l.startswith('file: '):
                s.add(l[6:].strip())
    except Exception:
        pass
    return s


def favorites_view(d=None):
    """favorites.json + tracks[].available（本地曲目是否还在 MPD 库里）。"""
    if d is None:
        d = load_favorites()
    av = _available_files()
    for t in d.get('tracks', []):
        u = t.get('uri') or ''
        t['available'] = bool(u) and (u.startswith('http') or u in av)
    return d


def toggle_favorite(b):
    kind = b.get('kind')
    if kind not in ('radios', 'tracks'):
        raise MPDError('收藏类型无效')
    uri = b.get('uri') or ''
    if not uri:
        raise MPDError('缺少曲目地址')
    d = load_favorites()
    lst = d[kind]
    idx = next((i for i, x in enumerate(lst) if x.get('uri') == uri), -1)
    if idx >= 0:
        lst.pop(idx)
    else:
        lst.append({'uri': uri, 'name': b.get('name') or uri})
    save_favorites(d)
    return favorites_view(d)


def add_radio(b):
    name = (b.get('name') or '').strip()
    url = (b.get('url') or '').strip()
    cat = (b.get('category') or '').strip() or '其它'
    if not re.match(r'^https?://', url):
        raise MPDError('请输入 http:// 或 https:// 开头的电台地址')
    if not name:
        name = url.split('/')[2]
    if '·' in name or '·' in cat:
        raise MPDError('名称和分类里不能包含 · 号')
    try:
        with open(FAV, encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = []
    for r in data:
        if r.get('uri') == url:
            raise MPDError('这个电台地址已经存在')
    fullname = (cat + ' · ' + name) if cat != '其它' else name
    data.append({'service': 'webradio', 'name': fullname, 'uri': url})
    with open(FAV, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return load_radios()


def remove_radio(b):
    uri = (b.get('uri') or '').strip()
    try:
        with open(FAV, encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = []
    hit = next((r for r in data if r.get('uri') == uri), None)
    if not hit:
        raise MPDError('未找到该电台')
    data = [r for r in data if r.get('uri') != uri]
    with open(FAV, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return load_radios()


def edit_radio(b):
    """改电台显示名 / 分类标签。存储沿用 '分类 · 名称' 约定（分类为空/其它则不加前缀）。"""
    uri = (b.get('uri') or '').strip()
    try:
        with open(FAV, encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = []
    hit = next((r for r in data if r.get('uri') == uri), None)
    if not hit:
        raise MPDError('未找到该电台')
    curcat, sep, curtitle = (hit.get('name') or '').partition(' · ')
    if not sep:
        curcat, curtitle = '其它', hit.get('name') or ''
    newtitle = (b['name'] if b.get('name') is not None else curtitle).strip()
    newcat = (b['category'] if b.get('category') is not None else curcat).strip() or '其它'
    if not newtitle:
        raise MPDError('名称不能为空')
    if len(newtitle) > 80 or len(newcat) > 30:
        raise MPDError('名称或分类太长')
    hit['name'] = (newcat + ' · ' + newtitle) if newcat != '其它' else newtitle
    with open(FAV, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return load_radios()


_LIB_SONGS_CACHE = {'t': 0.0, 'd': []}


def _library_all_songs():
    """listallinfo 解析成 [{file, Artist, Album, Genre, ...}]（30 秒缓存）。"""
    now = time.time()
    if now - _LIB_SONGS_CACHE['t'] < 30:
        return _LIB_SONGS_CACHE['d']
    out = []
    cur = None
    try:
        for l in mpd('listallinfo'):
            if l.startswith('file: '):
                cur = {'file': l[6:]}
                out.append(cur)
            elif cur is not None and ': ' in l:
                k, v = l.split(': ', 1)
                if k not in cur:
                    cur[k] = v
    except Exception:
        pass
    _LIB_SONGS_CACHE['t'] = now
    _LIB_SONGS_CACHE['d'] = out
    return out


def _lib_in_scope(uri, scope):
    is_remote = (uri or '').startswith('NAS/')
    if scope == 'remote':
        return is_remote
    if scope == 'local':
        return not is_remote
    return True


def _lib_hidden(x):
    p = (x.get('directory') or x.get('file') or '').rstrip('/')
    return p.split('/')[-1] == 'lost+found'


def library_facets(kind, scope=''):
    """艺术家/专辑/风格列表。scope: local 仅本地 / remote 仅远程挂载 / 空=全部。"""
    if kind not in ('artist', 'album', 'genre'):
        raise MPDError('分类类型无效')
    tag = {'artist': 'Artist', 'album': 'Album', 'genre': 'Genre'}[kind]
    sc = scope if scope in ('local', 'remote') else ''
    vals = set()
    for x in _library_all_songs():
        if not _lib_in_scope(x.get('file', ''), sc):
            continue
        v = (x.get(tag) or '').strip()
        if v:
            vals.add(v)
    return sorted(vals)


def library_play_dir(b):
    """播放文件夹：把该文件夹（含子目录）的所有曲目加入本地音乐队列（去重）并从第一首开始播放。"""
    path = (b.get('path') or '').strip().strip('/')
    if not path:
        raise MPDError('缺少文件夹路径')
    prefix = path + '/'
    songs = [x for x in _library_all_songs() if (x.get('file') or '').startswith(prefix)]
    uris = [x.get('file') for x in songs if x.get('file')]
    if not uris:
        raise MPDError('这个文件夹里没有可播放的音乐')
    d = _pq_load()
    loc = d['local']
    have = set(e.get('uri') for e in loc)
    added = 0
    for x in songs:
        u = x.get('file') or ''
        if not u or u in have:
            continue
        loc.append({'uri': u, 'Title': x.get('Title') or u.split('/')[-1], 'Artist': x.get('Artist') or '',
                    'Album': x.get('Album') or '', 'Time': x.get('Time') or ''})
        have.add(u)
        added += 1
    d['active'] = 'local'
    _pq_save(d)
    idx = next((i for i, e in enumerate(loc) if e.get('uri') == uris[0]), None)
    if idx is None:
        raise MPDError('播放失败')
    _pq_play('local', idx)
    return {'ok': True, 'added': added, 'total': len(uris), 'first': uris[0]}


# --------------------------------------------------------------------------
# Radio favourites (JSON list: [{service,name,uri}, ...])
# --------------------------------------------------------------------------
RADIO_STATUS_FILE = os.path.join(DATA_DIR, 'radio-status.json')


def load_radio_health():
    try:
        with open(RADIO_STATUS_FILE, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_radio_health(d):
    try:
        with open(RADIO_STATUS_FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def radio_probe(uri, timeout=8, depth=0):
    """探测流是否可用：读 2KB，看是否有数据（排除 HTML 页面）；m3u 自动跟一跳"""
    try:
        req = urllib.request.Request(uri, headers={'User-Agent': 'MPD/0.23.12', 'Icy-MetaData': '1'})
        r = urllib.request.urlopen(req, timeout=timeout)
        ct = (r.headers.get('Content-Type') or '').lower()
        head = r.read(2048)
        r.close()
        if not head:
            return False
        if 'text/html' in ct or head[:64].lstrip().lower().startswith(b'<html'):
            return False
        if (b'#EXTM3U' in head[:300]) and depth == 0:
            m = re.search(rb'(https?://[^\s]+)', head)
            if m:
                return radio_probe(m.group(1).decode('utf-8', 'ignore'), timeout, 1)
            return False
        return True
    except Exception:
        return False


def radio_health_now():
    import concurrent.futures as _cf
    radios = load_radios()
    uris = [x['uri'] for x in radios if x.get('uri')]
    res = {}
    def one(u):
        ok = radio_probe(u)
        if not ok:
            time.sleep(0.8)             # 超时多为抖动 → 重试一次（长超时）
            ok = radio_probe(u, timeout=12)
        return u, ok
    with _cf.ThreadPoolExecutor(max_workers=4) as ex:
        for u, ok in ex.map(one, uris):
            res[u] = ok
    now = int(time.time())
    st = load_radio_health()
    for u, ok in res.items():
        st[u] = {'ok': bool(ok), 'ts': now}
    save_radio_health(st)
    return {'ok': True, 'total': len(uris), 'good': sum(1 for v in res.values() if v)}


def _radio_health_worker():
    time.sleep(30)
    while True:
        try:
            radio_health_now()
        except Exception:
            pass
        time.sleep(600)


# --- 电台断流重连状态机 ---
_RADIO_LINK = {'state': 'idle', 'uri': '', 'title': '', 'attempt': 0,
               'next_ts': 0.0, 'error': '', 'since': 0.0}
_RADIO_LINK_LOCK = threading.Lock()
_RADIO_RETRY_DELAYS = [2, 4, 8, 15, 30]


def _radio_link_set(**kw):
    with _RADIO_LINK_LOCK:
        _RADIO_LINK.update(kw)


def _radio_cert_error(err):
    """从 MPD 的报错里识别 HTTPS 证书过期 / 无效。"""
    e = str(err or '').lower()
    keys = ('certificate has expired', 'certificate is not yet valid', 'certificate verify failed',
            'certificate verification failed', 'self-signed certificate', 'unable to get local issuer',
            'ssl peer certificate', 'tls', 'ssl', 'certificate')
    return ('电台 HTTPS 证书无效或已过期，无法建立安全连接' if any(k in e for k in keys) else '')


def get_radio_link():
    with _RADIO_LINK_LOCK:
        d = dict(_RADIO_LINK)
    d['cert_error'] = _radio_cert_error(d.get('error'))
    if d.get('state') == 'retrying' and d.get('next_ts'):
        d['retry_in'] = max(0, int(round(d['next_ts'] - time.time())))
    else:
        d['retry_in'] = 0
    return d


def _radio_link_reset():
    with _RADIO_LINK_LOCK:
        _RADIO_LINK.update(state='idle', uri='', title='', attempt=0,
                           next_ts=0.0, error='', since=0.0)


def _radio_link_start(uri, title=None):
    """用户点了某个电台：记录想播的 uri（已有同一 uri 的重试状态则不动）。"""
    if not uri:
        return
    with _RADIO_LINK_LOCK:
        if _RADIO_LINK.get('uri') == uri and _RADIO_LINK.get('state') in ('playing', 'retrying'):
            return
        _RADIO_LINK.update(state='playing', uri=uri, title=title or uri, attempt=0,
                           next_ts=0.0, error='', since=time.time())


def _radio_link_tick():
    st = kv(mpd('status'))
    cur = kv(mpd('currentsong'))
    cur_uri = str(cur.get('file') or '')
    err = str(st.get('error') or '').strip()
    state = str(st.get('state') or 'stop')
    now = time.time()
    with _RADIO_LINK_LOCK:
        d = dict(_RADIO_LINK)
    if not d.get('uri'):
        if cur_uri.lower().startswith(('http://', 'https://')) and state == 'play' and not err:
            _radio_link_start(cur_uri, str(cur.get('Title') or cur.get('Name') or cur_uri))
        return
    want = d['uri']
    if state == 'play' and cur_uri == want and not err:
        if d['state'] != 'playing':
            _radio_link_set(state='playing', attempt=0, next_ts=0.0, error='')
        return
    if state in ('stop', 'pause') and not err and cur_uri == want:
        # 用户主动暂停 / 停止（或因正常停止）：不自动重连
        if d['state'] != 'idle':
            _radio_link_set(state='idle', attempt=0, next_ts=0.0)
        return
    # 有 error，或 MPD 已经自动跳到别的电台 → 进入/继续重连
    if d['state'] != 'retrying':
        _radio_link_set(state='retrying', attempt=0,
                        next_ts=now + _RADIO_RETRY_DELAYS[0],
                        error=err or '播放中断（MPD 已自动跳到其它电台）')
        return
    if now < d.get('next_ts', 0):
        return
    attempt = int(d.get('attempt') or 0) + 1
    try:
        mpd('clearerror')
        _pq_radio_play(want, d.get('title') or want)
    except Exception:
        pass
    delay = _RADIO_RETRY_DELAYS[min(attempt - 1, len(_RADIO_RETRY_DELAYS) - 1)]
    _radio_link_set(state='retrying', attempt=attempt,
                    next_ts=time.time() + delay, error=err or d.get('error') or '')


def radio_link_retry_now():
    """手动立即重连当前电台。"""
    with _RADIO_LINK_LOCK:
        d = dict(_RADIO_LINK)
    uri = d.get('uri') or ''
    if not uri:
        try:
            cur = kv(mpd('currentsong'))
            uri = str(cur.get('file') or '')
        except Exception:
            uri = ''
    if not uri.lower().startswith(('http://', 'https://')):
        raise MPDError('当前没有可重连的电台')
    try:
        mpd('clearerror')
    except Exception:
        pass
    _pq_radio_play(uri, d.get('title') or uri)
    _radio_link_set(state='retrying', uri=uri, attempt=int(d.get('attempt') or 0),
                    next_ts=time.time() + 2, error=d.get('error') or '')
    return {'ok': True, 'uri': uri}


def _radio_link_worker():
    time.sleep(3)
    while True:
        try:
            _radio_link_tick()
        except Exception:
            pass
        time.sleep(2)


def load_radios():
    try:
        with open(FAV, encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        data = []
    health = load_radio_health()
    out = []
    for r in data:
        name = r.get('name', '')
        cat, sep, title = name.partition(' · ')
        if not sep:
            cat, title = '其它', name
        uri = r.get('uri', '')
        out.append({'name': title, 'category': cat, 'full': name, 'uri': uri,
                    'status': health.get(uri) or {}})
    return out


def shoutcast_search(q, limit=20):
    if not SHOUTCAST_KEY:
        raise MPDError('Shoutcast 搜索未配置：请设置环境变量 MYMUSIC_SHOUTCAST_KEY')
    url = ('http://api.shoutcast.com/legacy/stationsearch?k=%s&search=%s&limit=%d'
           % (SHOUTCAST_KEY, urllib.parse.quote(q), limit))
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        xml = r.read().decode('utf-8', 'ignore')
    res = []
    for m in re.finditer(r'<station\s+([^>]*?)/?>', xml):
        a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        if 'id' in a:
            res.append({
                'id': a.get('id'), 'name': a.get('name', '').strip(),
                'bitrate': a.get('br', ''), 'genre': a.get('genre', ''),
                'listeners': int(a.get('lc') or 0),
            })
    res.sort(key=lambda s: -s['listeners'])
    return res


def shoutcast_stream(sid):
    url = 'http://yp.shoutcast.com/sbin/tunein-station.pls?id=%s' % urllib.parse.quote(sid)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        body = r.read().decode('utf-8', 'ignore')
    for line in body.splitlines():
        if line.lower().startswith('file1='):
            return line.split('=', 1)[1].strip()
    raise MPDError('未找到该电台的播放地址')


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = 'MyMusic/0.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8', headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _cookie_token(self):
        c = self.headers.get('Cookie', '')
        for part in c.split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'vlcn_auth':
                return v
        return ''

    def _auth_cookie(self, t):
        c = AUTH_COOKIE % t
        try:
            if str(self.headers.get('X-Forwarded-Proto', '')).lower() == 'https':
                c += '; Secure'
        except Exception:
            pass
        return c

    def _is_authed(self):
        try:
            ip = (self.client_address or ('',))[0]
            if ip in ('127.0.0.1', '::1', '::ffff:127.0.0.1'):
                return True          # 本机（kiosk/console）不需要鉴权
        except Exception:
            pass
        if not auth_enabled():
            return True
        t = self._cookie_token()
        return bool(t) and t in AUTH_TOKENS

    def _json_body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode('utf-8'))
        except Exception:
            return {}

    def do_GET(self):
        try:
            u = urllib.parse.urlparse(self.path)
            path = u.path
            qs = urllib.parse.parse_qs(u.query)
            if path == '/' or path == '/index.html':
                with open(os.path.join(WWW, 'index.html'), 'rb') as f:
                    self._send(200, f.read(), 'text/html; charset=utf-8')
                return
            if not path.startswith('/api/'):
                # serve static assets (manifest, icons, sw.js, ...)
                full = os.path.normpath(os.path.join(WWW, path.lstrip('/')))
                if full.startswith(WWW) and os.path.isfile(full):
                    ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
                    if full.lower().endswith('.ico'):
                        ctype = 'image/x-icon'
                    if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json'):
                        ctype += '; charset=utf-8'
                    if full.lower().endswith(('.mp4', '.webm')):
                        size = os.path.getsize(full)
                        rng = self.headers.get('Range')
                        m = re.match(r'bytes=(\d*)-(\d*)', rng) if rng else None
                        if m and (m.group(1) or m.group(2)):
                            if m.group(1):
                                start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
                            else:
                                start = max(0, size - int(m.group(2))); end = size - 1
                            end = min(end, size - 1)
                            if start <= end < size:
                                with open(full, 'rb') as f:
                                    f.seek(start); chunk = f.read(end - start + 1)
                                self.send_response(206)
                                self.send_header('Content-Type', ctype)
                                self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
                                self.send_header('Accept-Ranges', 'bytes')
                                self.send_header('Content-Length', str(len(chunk)))
                                self.send_header('Cache-Control', 'no-store')
                                self.end_headers()
                                self.wfile.write(chunk)
                                return
                        with open(full, 'rb') as f:
                            data = f.read()
                        self._send(200, data, ctype, headers={'Accept-Ranges': 'bytes'})
                        return
                    with open(full, 'rb') as f:
                        self._send(200, f.read(), ctype)
                    return
            if path == '/api/auth/status':
                self._send(200, {'enabled': auth_enabled(), 'logged_in': self._is_authed(), 'username': auth_username(), 'web_auth': web_auth_on(), 'has_password': bool(_auth_load().get('hash'))})
                return
            if path == '/api/smb/auth':
                self._send(200, {'set': smb_password_set(), 'username': SMB_USER})
                return
            if path.startswith('/api/') and path != '/api/auth/status' and not self._is_authed():
                self._send(401, {'error': 'unauthorized'})
                return
            if path == '/api/state':
                st = kv(mpd('status'))
                cur = kv(mpd('currentsong'))
                if st.get('state') == 'stop':
                    cur = {}      # 停止后 MPD 仍会回上次的 currentsong（残留）→ 清掉
                vol = None if DOCKER else get_volume()
                self._send(200, {'status': st, 'song': cur, 'volume': vol, 'fx': get_fx(), 'fx_label': FX_LABEL[get_fx()], 'radio_link': get_radio_link(),
                                'bitperfect': get_bitperfect(), 'audio_chain': get_audio_chain()})
                return
            if path == '/api/fx':
                self._send(200, {'fx': get_fx(), 'label': FX_LABEL[get_fx()], 'order': FX_ORDER})
                return
            if path == '/api/output':
                self._send(200, get_output())
                return
            if path == '/api/mounts':
                self._send(200, list_mounts())
                return
            if path == '/api/disk':
                self._send(200, disk_info())
                return
            if path == '/api/storage/candidates':
                self._send(200, {'candidates': [] if DOCKER else storage_candidates()})
                return
            if path == '/api/storage/list':
                self._send(200, {'spaces': [] if DOCKER else _storage_list()})
                return
            if path == '/api/settings':
                self._send(200, load_settings())
                return
            if path == '/api/backgrounds':
                self._send(200, list_backgrounds())
                return
            if path == '/api/system':
                self._send(200, get_system())
                return
            if path == '/api/host/welcome':
                issue = ''
                try:
                    issue = _read_file('/etc/issue') or ''
                except Exception:
                    pass
                issue = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', issue)
                m = re.search(r'Web UI\s+(\S+)', issue)
                url = (m.group(1) if m else '') or ('http://%s:8088/' % (get_system().get('ip') or ''))
                cut = issue.find('Scan to open the Web UI')
                if cut >= 0:
                    issue = issue[:cut].rstrip()
                qr = ''
                try:
                    qr = subprocess.check_output(
                        ['qrencode', '-t', 'UTF8', '-l', 'M', '-m', '2', '-o', '-', url],
                        timeout=10).decode('utf-8', 'ignore')
                except Exception:
                    qr = ''
                self._send(200, {'issue': issue, 'qr': qr, 'url': url})
                return
            if path == '/api/system/timezones':
                self._send(200, list_timezones())
                return
            if path == '/api/setup':
                self._send(200, {'needed': not bool(load_cfg().get('setup_done'))})
                return
            if path == '/api/licenses':
                self._send(200, get_licenses())
                return
            if path == '/api/audio':
                self._send(200, audio_capabilities())
                return
            if path == '/api/services':
                self._send(200, get_services())
                return
            if path == '/api/bluetooth':
                self._send(200, get_bluetooth())
                return
            if path == '/api/bluetooth/power':
                self._send(200, bt_power_status())
                return
            if path == '/api/wifi/scan':
                self._send(200, wifi_scan())
                return
            if path == '/api/wifi':
                self._send(200, {'current': wifi_info().get('ssid', ''), 'saved': wifi_saved(), 'present': wifi_hardware()})
                return
            if path == '/api/hotspot':
                self._send(200, hotspot_status())
                return
            if path == '/api/playlists':
                self._send(200, list_playlists())
                return
            if path == '/api/playlists/items':
                self._send(200, playlist_items({'name': (qs.get('name') or [''])[0]}))
                return
            if path == '/api/favorites':
                self._send(200, favorites_view())
                return
            if path == '/api/library/facets':
                self._send(200, library_facets((qs.get('type') or ['artist'])[0], (qs.get('scope') or [''])[0]))
                return
            if path == '/api/art':
                try:
                    song = kv(mpd('currentsong'))
                    uri = song.get('file')
                    if uri and not uri.startswith('http'):
                        data = mpd_binary('albumart', uri, '0')
                        if data:
                            self._send(200, data, 'image/jpeg')
                            return
                except Exception:
                    pass
                self._send(404, {'error': 'no art'})
                return
            if path == '/api/radios':
                self._send(200, load_radios())
                return
            if path == '/api/radio/search':
                q = (qs.get('q') or [''])[0]
                self._send(200, shoutcast_search(q))
                return
            if path == '/api/library':
                p = (qs.get('path') or [''])[0]
                sc = (qs.get('scope') or [''])[0]
                if not p and sc == 'remote':
                    try:
                        lines = mpd('lsinfo', 'NAS')
                    except Exception:
                        lines = []
                else:
                    lines = mpd('lsinfo', p) if p else mpd('lsinfo')
                lst = items(lines)
                lst = [x for x in lst if not _lib_hidden(x)]
                if not p and sc == 'local':
                    lst = [x for x in lst if ((x.get('directory') or x.get('file') or '').split('/')[0] != 'NAS')]
                self._send(200, lst)
                return
            if path == '/api/library/search':
                q = (qs.get('q') or [''])[0]
                sc = (qs.get('scope') or [''])[0]
                lst = items(mpd('search', 'any', q))
                lst = [x for x in lst if not _lib_hidden(x)]
                if sc in ('local', 'remote'):
                    lst = [x for x in lst if _lib_in_scope(x.get('file', ''), sc)]
                self._send(200, lst)
                return
            if path == '/api/queue':
                self._send(200, _pq_view())
                return
            self._send(404, {'error': 'not found'})
        except Exception as e:
            self._send(500, {'error': str(e)})

    def _bg_upload_video(self):
        """接收原始二进制视频（Content-Type: video/mp4|video/webm）→ 存为背景。"""
        try:
            ct = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            ext = {'video/mp4': 'mp4', 'video/webm': 'webm'}.get(ct)
            if not ext:
                self._send(400, {'error': '只支持 mp4 / webm 视频'})
                return
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0:
                self._send(400, {'error': '空文件'})
                return
            if n > 100 * 1024 * 1024:
                self._send(400, {'error': '视频太大（限 100MB）'})
                return
            os.makedirs(BG_DIR, exist_ok=True)
            fn = 'bg-%d.%s' % (int(time.time() * 1000), ext)
            dst = os.path.join(BG_DIR, fn)
            left = n; head = b''
            with open(dst, 'wb') as f:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    if not head:
                        head = chunk[:64]
                    f.write(chunk); left -= len(chunk)
            if left > 0 or (ext == 'mp4' and b'ftyp' not in head) or (ext == 'webm' and not head.startswith(b'\x1a\x45\xdf\xa3')):
                try:
                    os.remove(dst)
                except Exception:
                    pass
                self._send(400, {'error': '不是有效的 %s 文件' % ext})
                return
            s = load_settings()
            s['background'] = 'video:/backgrounds/%s?v=%d' % (fn, int(time.time()))
            save_settings(s)
            self._send(200, s)
        except Exception as e:
            self._send(500, {'error': str(e)[:200]})

    def do_POST(self):
        try:
            u = urllib.parse.urlparse(self.path)
            path = u.path
            if path == '/api/settings/background/video':
                if not self._is_authed():
                    self._send(401, {'error': 'unauthorized'})
                    return
                self._bg_upload_video()
                return
            b = self._json_body()
            if path != '/api/auth/login' and not self._is_authed():
                self._send(401, {'error': 'unauthorized'})
                return
            if path == '/api/auth/login':
                if not auth_enabled():
                    self._send(200, {'ok': True})
                    return
                ip = (self.client_address or ('', ''))[0]
                left = _login_block_left(ip)
                if left > 0:
                    self._send(429, {'error': '登录尝试过于频繁，请 %d 秒后再试' % left})
                    return
                if not auth_check(b.get('password'), b.get('username')):
                    _login_fail_note(ip)
                    time.sleep(0.3)
                    self._send(403, {'error': '密码错误'})
                    return
                _login_fail_clear(ip)
                t = auth_new_token()
                self._send(200, {'ok': True}, headers={'Set-Cookie': self._auth_cookie(t)})
                return
            if path == '/api/auth/set':
                t = auth_set_password(b.get('password'), b.get('username'))
                self._send(200, {'ok': True, 'enabled': True}, headers={'Set-Cookie': self._auth_cookie(t)})
                return
            if path == '/api/auth/profile':
                uname = str(b.get('username') or '').strip()
                if not uname:
                    raise MPDError('用户名不能为空')
                pw = b.get('password') or ''
                a = _auth_load()
                if not a.get('hash'):
                    raise MPDError('尚未设置访问密码')
                if pw:
                    t2 = auth_set_password(pw, uname)
                    self._send(200, {'ok': True, 'username': uname, 'password_changed': True},
                               headers={'Set-Cookie': self._auth_cookie(t2)})
                else:
                    a['username'] = uname
                    with open(AUTH_FILE, 'w', encoding='utf-8') as f:
                        json.dump(a, f)
                    try:
                        os.chmod(AUTH_FILE, 0o600)
                    except Exception:
                        pass
                    try:
                        _smb_write_user_map()
                        subprocess.run(['systemctl', 'try-restart', 'smbd'], capture_output=True, timeout=20)
                    except Exception:
                        pass
                    self._send(200, {'ok': True, 'username': uname, 'password_changed': False})
                return
            if path == '/api/auth/toggle':
                if bool(b.get('enable', True)) and not _auth_load().get('hash'):
                    raise MPDError('请先设置登录密码')
                c = load_cfg(); c['web_auth'] = bool(b.get('enable', True)); save_cfg(c)
                self._send(200, {'ok': True, 'web_auth': web_auth_on(), 'enabled': auth_enabled()})
                return
            if path == '/api/auth/clear':
                auth_clear_password()
                self._send(200, {'ok': True, 'enabled': False})
                return
            if path == '/api/auth/logout':
                AUTH_TOKENS.pop(self._cookie_token(), None)
                _auth_tokens_save()
                self._send(200, {'ok': True})
                return
            if path == '/api/smb/auth/set':
                smb_set_password(b.get('password'))
                self._send(200, {'ok': True, 'set': True, 'username': SMB_USER})
                return
            if path == '/api/smb/auth/clear':
                smb_clear_password()
                self._send(200, {'ok': True, 'set': False, 'username': SMB_USER})
                return
            if path == '/api/action':
                a = b.get('action')
                _rl_stop = False
                if a == 'play':
                    mpd('play')
                elif a == 'pause':
                    mpd('pause', '1'); _rl_stop = True
                elif a == 'toggle':
                    st = kv(mpd('status'))
                    if st.get('state') == 'play':
                        mpd('pause', '1'); _rl_stop = True
                    else:
                        mpd('play')
                elif a == 'next':
                    mpd('next')
                elif a == 'prev':
                    mpd('previous')
                elif a == 'stop':
                    mpd('stop'); _rl_stop = True
                elif a == 'mute':
                    toggle_mute()
                elif a == 'shuffle':
                    cur = _pq_load().get('order') or 'all'
                    _pq_set_order('all' if cur == 'rand' else 'rand')
                elif a == 'single':
                    cur = _pq_load().get('order') or 'all'
                    _pq_set_order('all' if cur == 'one' else 'one')
                elif a == 'repeat':
                    # 新顺序模型：三种模式都保持队列循环，不再有独立 repeat 开关
                    pass
                elif a == 'playmode':
                    cur = _pq_load().get('order') or 'all'
                    nxt = {'all': 'one', 'one': 'rand', 'rand': 'all'}.get(cur, 'all')
                    r = _pq_set_order(nxt)
                    self._send(200, {'ok': True, 'mode': nxt, 'label': r['label']})
                    return
                else:
                    raise MPDError('不支持的操作')
                if _rl_stop:
                    try:
                        _radio_link_reset()
                        mpd('clearerror')
                    except Exception:
                        pass
                self._send(200, {'ok': True})
                return
            if path == '/api/seek':
                mpd('seekcur', str(max(0.0, float(b.get('pos', 0)))))
                self._send(200, {'ok': True})
                return
            if path == '/api/queue/play':
                self._send(200, _pq_play(b.get('type') or 'local', int(b.get('pos', 0))))
                return
            if path == '/api/queue/remove':
                self._send(200, _pq_remove(b.get('type') or 'local', int(b.get('pos', 0))))
                return
            if path == '/api/queue/clear':
                self._send(200, _pq_clear(b.get('type') or 'local'))
                return
            if path == '/api/queue/purge':
                self._send(200, _pq_purge())
                return
            if path == '/api/queue/order':
                self._send(200, _pq_set_order(b.get('order')))
                return
            if path == '/api/queue/play_uri':
                self._send(200, queue_play_uri(b))
                return
            if path == '/api/volume':
                self._send(200, {'volume': set_volume(b.get('value', 50))})
                return
            if path == '/api/output':
                self._send(200, set_output(b.get('mode')))
                return
            if path == '/api/library/update':
                mpd('update')
                _LIB_SONGS_CACHE['t'] = 0
                self._send(200, {'ok': True})
                return
            if path == '/api/library/play_dir':
                self._send(200, library_play_dir(b))
                return
            if path == '/api/settings':
                self._send(200, set_settings(b))
                return
            if path == '/api/settings/background':
                self._send(200, set_background_image(b))
                return
            if path == '/api/settings/background/delete':
                self._send(200, delete_background(b))
                return
            if path == '/api/fx':
                cur = get_fx()
                mode = b.get('mode')
                if not mode:
                    mode = FX_ORDER[(FX_ORDER.index(cur) + 1) % len(FX_ORDER)]
                self._send(200, set_fx(mode))
                return
            if path == '/api/audio':
                self._send(200, set_audio(b))
                return
            if path == '/api/audio/host':
                self._send(200, set_host_output(b.get('card'), b.get('device', 0)))
                return
            if path == '/api/audio/bitperfect':
                self._send(200, set_bitperfect(bool(b.get('on'))))
                return
            if path == '/api/audio/apply':
                if DOCKER:
                    self._send(200, {'ok': True, 'docker': True})
                    return
                r = apply_asound_conf(b.get('card'))
                r['audio'] = audio_capabilities()
                self._send(200, r)
                return
            if path == '/api/mount/nas':
                self._send(200, mount_nas(b))
                return
            if path == '/api/mount/nas/remove':
                self._send(200, unmount_nas(b))
                return
            if path == '/api/mount/nas/retry':
                self._send(200, retry_mount_nas(b))
                return
            if path == '/api/disk/alloc':
                self._send(200, disk_alloc(b))
                return
            if path == '/api/storage/unmount':
                self._send(200, _storage_unmount(b))
                return
            if path == '/api/storage/mount':
                self._send(200, _storage_mount(b))
                return
            if path == '/api/disk/delete':
                self._send(200, disk_delete(b))
                return
            if path == '/api/services/toggle':
                self._send(200, toggle_service(b))
                return
            if path == '/api/bluetooth':
                self._send(200, bt_action(b))
                return
            if path == '/api/bluetooth/power':
                self._send(200, bt_power(b))
                return
            if path == '/api/bluetooth/scan':
                self._send(200, bt_scan())
                return
            if path == '/api/bluetooth/pair':
                self._send(200, bt_pair(b))
                return
            if path == '/api/bluetooth/forget':
                self._send(200, bt_forget(b))
                return
            if path == '/api/wifi/connect':
                self._send(200, wifi_connect(b))
                return
            if path == '/api/hotspot':
                a = (b.get('action') or '').strip()
                if a == 'start':
                    _hotspot_apply_settings(b)
                    self._send(200, hotspot_start())
                elif a == 'stop':
                    _hotspot_apply_settings(b)
                    if 'auto' not in b:
                        c = load_cfg(); h = hotspot_cfg(); h['auto'] = False; c['hotspot'] = h; save_cfg(c)
                    self._send(200, hotspot_stop())
                else:
                    _hotspot_apply_settings(b)
                    self._send(200, hotspot_status())
                return
            if path == '/api/wifi/forget':
                self._send(200, wifi_forget(b))
                return
            if path == '/api/system/identity':
                if DOCKER:
                    self._send(200, {'ok': True, 'docker': True})
                    return
                self._send(200, set_identity(b))
                return
            if path == '/api/system/reset':
                self._send(200, factory_reset())
                return
            if path == '/api/setup/done':
                c = load_cfg(); c['setup_done'] = True; save_cfg(c)
                self._send(200, {'ok': True})
                return
            if path == '/api/system/power':
                self._send(200, power_action(b))
                return
            if path == '/api/host/screen':
                if (b.get('screen') or '') == 'console':
                    import threading as _thr
                    def _go_console():
                        try:
                            subprocess.Popen(['/usr/bin/systemctl', '--no-block', 'start', 'mymusic-console.service'])
                        except Exception:
                            pass
                    _thr.Timer(0.35, _go_console).start()
                self._send(200, {'ok': True})
                return
            if path == '/api/playlists/save':
                self._send(200, save_playlist(b))
                return
            if path == '/api/playlists/load':
                self._send(200, load_playlist(b))
                return
            if path == '/api/playlists/delete':
                self._send(200, delete_playlist(b))
                return
            if path == '/api/playlists/add':
                self._send(200, add_to_playlist(b))
                return
            if path == '/api/playlists/create':
                self._send(200, create_playlist(b))
                return
            if path == '/api/playlists/move':
                self._send(200, playlist_move(b))
                return
            if path == '/api/playlists/enqueue':
                self._send(200, playlist_enqueue(b))
                return
            if path == '/api/playlists/remove_item':
                self._send(200, playlist_item_remove(b))
                return
            if path == '/api/favorites/toggle':
                self._send(200, toggle_favorite(b))
                return
            if path == '/api/radio/health':
                self._send(200, radio_health_now())
                return
            if path == '/api/radio/add':
                self._send(200, add_radio(b))
                return
            if path == '/api/radio/remove':
                self._send(200, remove_radio(b))
                return
            if path == '/api/radio/edit':
                self._send(200, edit_radio(b))
                return
            if path == '/api/radio/play':
                uri = b.get('uri')
                if not uri:
                    raise MPDError('缺少曲目地址')
                self._send(200, _pq_radio_play(uri, b.get('name')))
                return
            if path == '/api/radio/play_id':
                uri = shoutcast_stream(b.get('id'))
                self._send(200, _pq_radio_play(uri, b.get('name')))
                return
            if path == '/api/radio/retry':
                self._send(200, radio_link_retry_now())
                return
            if path == '/api/queue/add':
                self._send(200, _pq_add_local((b.get('uri') or '').strip()))
                return
            self._send(404, {'error': 'not found'})
        except Exception as e:
            self._send(500, {'error': str(e)})



# ============ WiFi 热点（AP 模式，用于离线时手机/电脑连入设置）============
HOTSPOT_IP = '192.168.50.1'
HOTSPOT_DIR = '/run/mymusic-hotspot'
HOTSPOT_HOSTAPD_CONF = '/etc/mymusic/hostapd-hotspot.conf'
HOTSPOT_DNSMASQ_CONF = '/etc/mymusic/dnsmasq-hotspot.conf'
HOTSPOT_HOSTAPD_PID = HOTSPOT_DIR + '/hostapd.pid'
HOTSPOT_DNSMASQ_PID = HOTSPOT_DIR + '/dnsmasq.pid'


def _hotspot_pid_alive(pidfile):
    try:
        pid = int(_read_file(pidfile).strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def hotspot_cfg():
    c = load_cfg()
    h = c.get('hotspot')
    need = False
    if not isinstance(h, dict):
        h = {}; need = True
    if not h.get('ssid'):
        h['ssid'] = 'MyMusic-' + (re.sub(r'[^A-Za-z0-9_-]', '', socket.gethostname() or '') or 'box')
        need = True
    if not h.get('password'):
        # 随机默认密码（可在网页 网络→热点 查看/修改）
        import secrets, string
        h['password'] = ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
        need = True
    if 'auto' not in h:
        h['auto'] = hotspot_available(); need = True
    if not hotspot_available() and h.get('auto'):
        h['auto'] = False; need = True
    if need:
        c['hotspot'] = h; save_cfg(c)
    return h


def hotspot_running():
    return _hotspot_pid_alive(HOTSPOT_HOSTAPD_PID)


def hotspot_available():
    """本机有没有无线网卡（没有则热点功能不可用）；安装器环境禁用热点（避免和安装时的 WiFi 扫描冲突）"""
    return wifi_hardware() and not in_installer()


def hotspot_status():
    h = hotspot_cfg(); run = hotspot_running()
    avail = hotspot_available()
    clients = 0
    if run:
        try:
            clients = _run_out(['iw', 'dev', 'uap0', 'station', 'dump']).count('Station ')
        except Exception:
            pass
    return {'running': run, 'available': avail, 'ssid': h.get('ssid'), 'password': h.get('password'),
            'auto': bool(h.get('auto')), 'ip': HOTSPOT_IP if run else '', 'port': PORT,
            'iface': 'uap0', 'clients': clients}


def _hotspot_apply_settings(b):
    c = load_cfg(); h = hotspot_cfg(); c['hotspot'] = h
    if isinstance(b.get('ssid'), str) and b['ssid'].strip():
        nm = b['ssid'].strip()
        if '\n' in nm or len(nm.encode('utf-8')) > 32:
            raise MPDError('热点名称最长 32 字节，且不能有换行')
        h['ssid'] = nm
    if isinstance(b.get('password'), str) and b['password'] != '':
        pw = b['password']
        if len(pw) < 8 or len(pw) > 63 or '\n' in pw:
            raise MPDError('热点密码需 8–63 位')
        h['password'] = pw
    if 'auto' in b:
        if b['auto'] and not hotspot_available():
            raise MPDError('未检测到无线网卡，热点不可用')
        h['auto'] = bool(b['auto'])
    save_cfg(c)
    return h


def _hotspot_uplink():
    """是否有上行：WiFi 已连接 或 有线网卡 carrier=1（都没链接时 auto 才开热点）"""
    try:
        if wifi_info().get('ssid'):
            return True
    except Exception:
        pass
    try:
        for w in wired_interfaces():
            if str(w.get('carrier')) == '1' or w.get('state') == 'up':
                return True
    except Exception:
        pass
    return False


def hotspot_start():
    h = hotspot_cfg()
    if not hotspot_available():
        raise MPDError('本机没有无线网卡，热点功能不可用')
    if hotspot_running():
        return hotspot_status()
    os.makedirs(HOTSPOT_DIR, exist_ok=True)
    iface = wifi_iface() or 'mlan0'
    try:
        subprocess.run(['ifdown', iface], capture_output=True, timeout=30)
    except Exception:
        pass
    time.sleep(0.6)
    if not os.path.isdir('/sys/class/net/uap0'):
        subprocess.run(['iw', 'dev', iface, 'interface', 'add', 'uap0', 'type', '__ap'],
                       capture_output=True, timeout=10)
        time.sleep(0.5)
    with open(HOTSPOT_HOSTAPD_CONF, 'w', encoding='utf-8') as f:
        f.write('interface=uap0\ndriver=nl80211\nssid=%s\nhw_mode=g\nchannel=6\ncountry_code=CN\n'
                'wmm_enabled=1\nauth_algs=1\nwpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\n'
                'wpa_passphrase=%s\nctrl_interface=%s/hostapd\n'
                % (h['ssid'], h['password'], HOTSPOT_DIR))
    with open(HOTSPOT_DNSMASQ_CONF, 'w', encoding='utf-8') as f:
        f.write('interface=uap0\nbind-interfaces\n'
                'dhcp-range=192.168.50.50,192.168.50.200,24h\n'
                'dhcp-option=option:router,192.168.50.1\n'
                'dhcp-option=option:dns-server,192.168.50.1\n'
                'address=/mymusic.setup/192.168.50.1\n')
    subprocess.run(['ip', 'addr', 'flush', 'dev', 'uap0'], capture_output=True)
    subprocess.run(['ip', 'link', 'set', 'uap0', 'up'], capture_output=True)
    subprocess.run(['ip', 'addr', 'add', HOTSPOT_IP + '/24', 'dev', 'uap0'], capture_output=True)
    # 有线联网时把热点当 WiFi 用：转发 + NAT（客户机经主机上网）
    try:
        with open('/proc/sys/net/ipv4/ip_forward', 'w') as f:
            f.write('1\n')
    except Exception:
        pass
    try:
        chk = subprocess.run(['iptables', '-t', 'nat', '-C', 'POSTROUTING', '-s', '192.168.50.0/24',
                              '!', '-o', 'uap0', '-j', 'MASQUERADE'], capture_output=True)
        if chk.returncode != 0:
            subprocess.run(['iptables', '-t', 'nat', '-A', 'POSTROUTING', '-s', '192.168.50.0/24',
                            '!', '-o', 'uap0', '-j', 'MASQUERADE'], capture_output=True)
    except Exception:
        pass
    r = subprocess.run(['hostapd', '-B', '-P', HOTSPOT_HOSTAPD_PID, HOTSPOT_HOSTAPD_CONF],
                       capture_output=True, text=True, timeout=20)
    for _ in range(40):
        if _hotspot_pid_alive(HOTSPOT_HOSTAPD_PID):
            break
        time.sleep(0.25)
    if not _hotspot_pid_alive(HOTSPOT_HOSTAPD_PID):
        raise MPDError('热点启动失败 (hostapd): ' + (r.stderr or r.stdout or '').strip()[-200:])
    subprocess.run(['dnsmasq', '--conf-file=' + HOTSPOT_DNSMASQ_CONF,
                    '--pid-file=' + HOTSPOT_DNSMASQ_PID], capture_output=True, timeout=10)
    for _ in range(20):
        if _hotspot_pid_alive(HOTSPOT_DNSMASQ_PID):
            break
        time.sleep(0.2)
    if not _hotspot_pid_alive(HOTSPOT_DNSMASQ_PID):
        try:
            os.kill(int(_read_file(HOTSPOT_HOSTAPD_PID).strip()), 15)
        except Exception:
            pass
        raise MPDError('热点启动失败 (dnsmasq)')
    return hotspot_status()


def hotspot_stop():
    try:
        subprocess.run(['iptables', '-t', 'nat', '-D', 'POSTROUTING', '-s', '192.168.50.0/24',
                        '!', '-o', 'uap0', '-j', 'MASQUERADE'], capture_output=True)
    except Exception:
        pass
    for pf in (HOTSPOT_HOSTAPD_PID, HOTSPOT_DNSMASQ_PID):
        try:
            os.kill(int(_read_file(pf).strip()), 15)
        except Exception:
            pass
    time.sleep(0.9)
    try:
        subprocess.run(['ip', 'addr', 'flush', 'dev', 'uap0'], capture_output=True)
        subprocess.run(['ip', 'link', 'set', 'uap0', 'down'], capture_output=True)
    except Exception:
        pass
    iface = wifi_iface() or 'mlan0'
    try:
        subprocess.run(['ifup', iface], capture_output=True, timeout=45)
    except Exception:
        pass
    return hotspot_status()


def _wifi_startup_recover():
    """mymusic 重启会连带杀掉 cgroup 里的 wpa_supplicant/dhclient（之前启动恢复热点时），
       这里在启动后重新 ifup 一次 WiFi 客户端。"""
    time.sleep(4)
    try:
        if hotspot_running():
            return
        w = wifi_iface()
        if not w:
            return
        st = _read_file('/sys/class/net/%s/operstate' % w).strip()
        if st != 'up':
            subprocess.run(['ifdown', w], capture_output=True, timeout=30)   # 清 stale ifstate
            subprocess.run(['ifup', w], capture_output=True, timeout=45)
    except Exception:
        pass


def _hotspot_watchdog():
    """无网络时自动开热点（auto=True）"""
    # 开机先等 WiFi 自动连接（多个已保存网络时扫描/重试可能超过 15s）；
    # 若 wpa_supplicant 正在扫描/关联/握手，也先别抢网卡开热点。
    time.sleep(60)
    while True:
        try:
            if hotspot_available():
                h = hotspot_cfg()
                if h.get('auto') and not hotspot_running() and not _hotspot_uplink() and time.time() >= _hotspot_hold_until:
                    st = _wpa('status') if wifi_hardware() else ''
                    if any(x in st for x in ('wpa_state=SCANNING', 'wpa_state=ASSOCIATING',
                                             'wpa_state=ASSOCIATED', 'wpa_state=AUTHENTICATED',
                                             'wpa_state=4WAY_HANDSHAKE', 'wpa_state=GROUP_HANDSHAKE')):
                        time.sleep(20)
                        continue
                    hotspot_start()
        except Exception:
            pass
        time.sleep(20)


_net_sig_state = {'v': None}


def _net_sig_now():
    """当前 IPv4 地址 + 默认路由的签名（用于检测换网络/IP 变化）"""
    try:
        parts = []
        for l in _run_out(['ip', '-4', '-o', 'addr', 'show']).splitlines():
            p = l.split()
            if len(p) >= 4 and p[2] == 'inet':
                parts.append(p[1] + '=' + p[3])
        parts.append('route:' + _run_out(['ip', '-4', 'route', 'show', 'default']).strip())
        return '|'.join(parts)
    except Exception:
        return ''


def _restart_lan_services():
    """换网络后，让广播/发现类服务重新绑定新地址并重新广播"""
    for svc in ('avahi-daemon', 'wsdd', 'upmpdcli', 'shairport-sync', 'smbd', 'nmbd'):
        try:
            subprocess.run(['systemctl', 'try-restart', svc], capture_output=True, timeout=30)
        except Exception:
            pass


def _network_change_worker():
    """每 5 秒比对网络签名；变化 → 重启局域网发现/广播服务（UPnP 媒体设备、WSD 计算机、mDNS、SMB）"""
    last = None
    while True:
        try:
            sig = _net_sig_now()
            if last is None:
                last = sig
            elif sig != last and sig:
                last = sig
                _restart_lan_services()
            elif sig and not last:
                last = sig
        except Exception:
            pass
        time.sleep(5)


def main():
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print('mymusic listening on %s:%d' % (HOST, PORT), flush=True)
    if not DOCKER:
        try:
            _smb_sync_share()
        except Exception:
            pass
        try:
            _smb_auth_migrate()
        except Exception:
            pass
    try:
        _playlists_strip_radio()
    except Exception:
        pass
    try:
        import threading
        if not DOCKER:
            threading.Thread(target=_hotspot_watchdog, daemon=True).start()
            threading.Thread(target=_wifi_startup_recover, daemon=True).start()
            threading.Thread(target=_radio_health_worker, daemon=True).start()
            threading.Thread(target=_network_change_worker, daemon=True).start()
            threading.Thread(target=_nas_watchdog, daemon=True).start()
        threading.Thread(target=_radio_link_worker, daemon=True).start()
    except Exception:
        pass
    try:
        import atexit, signal
        def _hs_exit():
            try:
                if hotspot_running():
                    hotspot_stop()          # 退出时把 mlan0 还给 WiFi 客户端
            except Exception:
                pass
        atexit.register(_hs_exit)
        def _hs_sigterm(signum, frame):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM, _hs_sigterm)
    except Exception:
        pass
    srv.serve_forever()


if __name__ == '__main__':
    main()
