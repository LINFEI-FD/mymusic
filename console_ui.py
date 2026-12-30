#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MyMusic 主机控制台 (tty1) —— 纯标准库文本 UI。
由 mymusic-console.service 通过 fbterm 启动（fbterm 负责中文渲染）。
所有操作走本机 HTTP API (127.0.0.1:8088)。"""
import json
import os
import re
import select
import subprocess
import sys
import termios
import time
import tty
import unicodedata
import uuid
import urllib.request

BASE = 'http://127.0.0.1:8088'
ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[a-zA-Z]')
BOLD = '\x1b[1m'
DIM = '\x1b[2m'
REV = '\x1b[7m'
YEL = '\x1b[1;33m'
CYAN = '\x1b[36m'
RESET = '\x1b[0m'
SWAP_OPTS = [('不设置 swap', 0), ('512 MB（默认）', 512), ('1 GB', 1024), ('2 GB', 2048), ('4 GB', 4096)]


def partname(dev, n):
    """整盘设备名 + 分区号: /dev/mmcblk0 -> /dev/mmcblk0p2; /dev/sda -> /dev/sda2"""
    return dev + ('p%d' % n if dev and dev[-1].isdigit() else str(n))


def api(path, data=None, timeout=4.0):
    try:
        if data is None:
            req = urllib.request.Request(BASE + path)
        else:
            req = urllib.request.Request(BASE + path,
                                         data=json.dumps(data).encode('utf-8'),
                                         headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8'))
    except Exception:
        return None


def dw(s):
    """显示宽度（CJK 宽字符算 2）"""
    s = ANSI_RE.sub('', s)
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
    return w


def pad(s, width):
    return s + ' ' * max(0, width - dw(s))


def clip(s, width):
    """按显示宽度截断（去掉 ANSI 的场景不用）"""
    out = ''
    w = 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
        if w + cw > width:
            break
        out += ch
        w += cw
    return out


def fmt_time(sec):
    try:
        sec = int(float(sec))
    except Exception:
        return '--:--'
    if sec < 0:
        sec = 0
    return '%d:%02d' % (sec // 60, sec % 60)


def fmt_uptime(s):
    try:
        s = int(float(s))
    except Exception:
        return '-'
    d = s // 86400
    h = (s % 86400) // 3600
    m = (s % 3600) // 60
    if d:
        return '%d 天 %d 小时' % (d, h)
    if h:
        return '%d 小时 %d 分' % (h, m)
    return '%d 分' % m


def bar(ratio, w=36):
    try:
        ratio = max(0.0, min(1.0, float(ratio)))
    except Exception:
        ratio = 0.0
    f = int(round(ratio * w))
    return '█' * f + '░' * (w - f)


def state_label(st):
    return {'play': '播放中', 'pause': '已暂停', 'stop': '未播放'}.get(
        (st.get('status') or {}).get('state', 'stop'), '未播放')


def playmode(st):
    s = (st or {}).get('status') or {}
    if s.get('single') == '1':
        return 'one'
    if s.get('random') == '1':
        return 'rand'
    return 'all'


MODE_LABEL = {'all': '顺序循环', 'one': '单曲循环', 'rand': '随机播放'}
FX_LABEL = {'off': '原声', 'wide': '立体声', 'surround': '环绕'}


class App:
    def __init__(self):
        self.cols, self.rows = self.get_size()
        self.screen = 'welcome'
        self.sel = 0
        self.welcome_sel = 1
        self.installer = self.detect_installer()
        self.welcome_sel = 0 if self.installer else 1
        if self.installer:
            try:
                self.clean_efi_usb()
            except Exception:
                pass
        self.install_err = ''
        self.inst_disk = ''
        self.inst_swap = 512
        self.inst_size_gb = 0.0
        self.inst_progress = 0.0
        self.inst_stage = ''
        self.inst_mb_done = 0
        self.inst_mb_total = 0
        self.inst_msg = ''
        self.inst_wifi = []
        self.inst_ssid = ''
        self.input_buf = ''
        self.st = None
        self.sys = None
        self.audio = None
        self.sub_kind = ''
        self.info_kind = ''
        self.confirm_kind = ''
        self.msg = ''
        self._last_sys = 0.0
        self._last_draw = ''

    # ---------- helpers ----------
    @staticmethod
    def get_size():
        try:
            sz = os.get_terminal_size(sys.stdout.fileno())
            return sz.columns, sz.lines
        except Exception:
            return 240, 67

    def C(self, line):
        padn = max(0, (self.cols - dw(line)) // 2)
        return ' ' * padn + line

    def refresh_state(self):
        st = api('/api/state')
        if st is not None:
            self.st = st
        if time.time() - self._last_sys > 5:
            self._last_sys = time.time()
            sy = api('/api/system')
            if sy is not None:
                self.sys = sy
            au = api('/api/audio')
            if au is not None:
                self.audio = au

    def refresh_sys_now(self):
        sy = api('/api/system')
        if sy is not None:
            self.sys = sy

    def refresh_audio_now(self):
        au = api('/api/audio')
        if au is not None:
            self.audio = au

    def host_out_name(self):
        a = self.audio or {}
        for o in a.get('host_outputs') or []:
            if o.get('active'):
                return o.get('name') or ''
        return '—'

    def vol(self):
        v = (self.st or {}).get('volume')
        return '--' if v is None else str(v)

    # ---------- screens ----------
    def detect_installer(self):
        """root 所在盘的 transport 是 usb → 安装器模式（U盘启动）"""
        try:
            src = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/'], text=True, timeout=5).strip()
            if '[' in src:
                src = src.split('[')[0]
            pk = subprocess.check_output(['lsblk', '-no', 'PKNAME', src], text=True, timeout=5).strip().splitlines()
            if not pk:
                return False
            tran = subprocess.check_output(['lsblk', '-ndo', 'TRAN', '/dev/' + pk[0].strip()], text=True, timeout=5).strip()
            return tran.lower() == 'usb'
        except Exception:
            return False

    def clean_efi_usb(self):
        """清掉固件为 U 盘启动重复添加的 UEFI 启动项，BootOrder 保留非 USB 项。"""
        try:
            out = subprocess.check_output(['efibootmgr', '-v'], text=True, timeout=10)
        except Exception:
            return
        order = []
        usb = []
        for l in out.splitlines():
            if l.startswith('BootOrder:'):
                order = [x.strip() for x in l.split(':', 1)[1].split(',') if x.strip()]
                continue
            m = re.match(r'^Boot([0-9A-Fa-f]{4})\*?\s+(.*)$', l)
            if m:
                num, rest = m.group(1).upper(), m.group(2)
                if '/USB(' in rest or 'VendorCoProductCode' in rest:
                    usb.append(num)
        for num in usb:
            try:
                subprocess.run(['efibootmgr', '-b', num, '-B'], capture_output=True, timeout=10)
            except Exception:
                pass
        if usb:
            keep = [n for n in order if n not in usb]
            if keep:
                try:
                    subprocess.run(['efibootmgr', '-o', ','.join(keep)], capture_output=True, timeout=10)
                except Exception:
                    pass

    def root_disk(self):
        try:
            src = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/'], text=True, timeout=5).strip()
            if '[' in src:
                src = src.split('[')[0]
            pk = subprocess.check_output(['lsblk', '-no', 'PKNAME', src], text=True, timeout=5).strip().splitlines()
            if not pk:
                return ''
            return '/dev/' + pk[0].strip()
        except Exception:
            return ''

    def welcome_items(self):
        return ('安装我的音乐', '关机') if self.installer else ('SSH 入口', '开启桌面')

    def screen_welcome(self):
        try:
            with open('/etc/issue', 'r', encoding='utf-8', errors='ignore') as f:
                txt = f.read().rstrip('\n')
        except Exception:
            txt = ''
        lines = txt.split('\n')
        for i, it in enumerate(self.welcome_items()):
            lines.append('  ' + self.item(it, i == self.welcome_sel, 48))
        if self.installer:
            lines.append('  ' + DIM + '↑↓ 选择 · Enter 确认 · 安装到内置 eMMC（会清空它）' + RESET)
        else:
            lines.append('  ' + DIM + '↑↓ 选择 · Enter 确认 · 选「开启桌面」才启动图形界面' + RESET)
        return lines

    def get_disks(self):
        try:
            out = subprocess.check_output(['lsblk', '-J', '-b', '-o', 'NAME,SIZE,TYPE,MODEL,TRAN'], text=True, timeout=5)
            data = json.loads(out)
            src = self.root_disk()
            res = []
            for d in data.get('blockdevices', []):
                if d.get('type') != 'disk':
                    continue
                nm = d.get('name') or ''
                if nm.startswith(('loop', 'zram', 'sr', 'ram')) or 'boot' in nm or nm.endswith('rpmb'):
                    continue
                dev = '/dev/' + nm
                if dev == src:
                    continue
                try:
                    sz = int(d.get('size') or 0)
                except Exception:
                    sz = 0
                res.append({'dev': dev, 'size': sz, 'model': (d.get('model') or '').strip()})
            return res
        except Exception:
            return []

    def screen_idisk(self):
        ds = self.get_disks()
        lines = ['', self.C(BOLD + '安装我的音乐 · 选择磁盘' + RESET), '']
        if not ds:
            lines.append(self.C(YEL + '没有找到可以安装的磁盘' + RESET))
        for i, d in enumerate(ds):
            gb = ('%.1f GB' % (d['size'] / 1e9)) if d.get('size') else '?'
            t = '%s   %s   %s' % (d['dev'], gb, d.get('model') or '')
            lines.append(self.C(self.item(t, i == self.sel, 62)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 下一步 · Esc 返回' + RESET),
                  self.C(YEL + '⚠ 所选磁盘的全部数据会被清空' + RESET)]
        return lines

    def size_options(self):
        sz = 0
        for d in self.get_disks():
            if d.get('dev') == self.inst_disk:
                sz = d.get('size') or 0
                break
        gb = sz / 1000000000.0 if sz else 0
        opts = [('整盘（自动扩展到整盘）', 0.0)]
        for v in (4.5, 6.0, 8.0, 12.0, 16.0, 32.0, 64.0):
            if gb and v < gb - 1.0:
                opts.append(('%g GB（剩余空间之后可在网页分配）' % v, v))
        opts.append(('自定义大小…', -1.0))
        return opts

    def screen_isize(self):
        lines = ['', self.C(BOLD + '安装我的音乐 · 系统分区大小' + RESET), '']
        for i, it in enumerate(self.size_options()):
            lines.append(self.C(self.item(it[0], i == self.sel, 56)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 下一步 · Esc 返回' + RESET)]
        if self.inst_msg:
            lines.append(self.C(YEL + self.inst_msg + RESET))
        return lines

    def screen_isizeinput(self):
        lines = ['', self.C(BOLD + '安装我的音乐 · 自定义系统分区大小' + RESET), '',
                 self.C('输入系统分区大小（GB）: ' + self.input_buf + '_'), '',
                 self.C(DIM + '数字输入 · Enter 确认 · Esc 返回' + RESET)]
        if self.inst_msg:
            lines.append(self.C(YEL + self.inst_msg + RESET))
        return lines

    def screen_iswap(self):
        lines = ['', self.C(BOLD + '安装我的音乐 · 设置 swap' + RESET), '']
        for i, it in enumerate(SWAP_OPTS):
            lines.append(self.C(self.item(it[0], i == self.sel, 40)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 下一步 · Esc 返回' + RESET)]
        return lines

    def net_lines(self):
        """(有线描述, 无线描述)；没有该类网卡时对应为空字符串"""
        wired = ''
        wifi = ''
        addrs = {}
        try:
            out = subprocess.check_output(['ip', '-4', '-o', 'addr', 'show'], text=True, timeout=5)
            for ln in out.splitlines():
                p = ln.split()
                if len(p) >= 4 and p[2] == 'inet':
                    addrs.setdefault(p[1], p[3].split('/')[0])
        except Exception:
            pass
        try:
            names = sorted(os.listdir('/sys/class/net'))
        except Exception:
            names = []
        for n in names:
            if n == 'lo':
                continue
            base = '/sys/class/net/%s' % n
            isw = os.path.isdir(base + '/wireless')
            try:
                st = open(base + '/operstate').read().strip()
            except Exception:
                st = ''
            ip = addrs.get(n, '')
            if isw:
                if wifi:
                    continue
                wifi = (n + ' · 已连接 ' + ip) if ip else (n + (' · 已连接（未获取 IP）' if st == 'up' else ' · 未连接'))
            else:
                if wired:
                    continue
                wired = (n + ' · 已连接 ' + ip) if ip else (n + (' · 已连接（未获取 IP）' if st == 'up' else ' · 未连接'))
        return wired, wifi

    def net_menu(self):
        items = ['下一步（继续）']
        if self.net_lines()[1]:
            items.append('扫描 Wi-Fi 连接')
        items.append('跳过（稍后在网页设置）')
        return items

    def screen_inet(self):
        wired, wifi = self.net_lines()
        lines = ['', self.C(BOLD + '安装我的音乐 · 网络连接' + RESET), '']
        if not wired and not wifi:
            lines.append(self.C('未发现网卡'))
        else:
            if wired:
                lines.append(self.C('有线网卡  ' + wired))
            if wifi:
                lines.append(self.C('无线网卡  ' + wifi))
        lines.append('')
        if self.inst_msg:
            lines.append(self.C(YEL + self.inst_msg + RESET))
        for i, it in enumerate(self.net_menu()):
            lines.append(self.C(self.item(it, i == self.sel, 46)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 确认 · Esc 返回' + RESET)]
        return lines

    def screen_iwifi(self):
        lines = ['', self.C(BOLD + '选择 Wi-Fi' + RESET), '']
        if not self.inst_wifi:
            lines.append(self.C(DIM + '（没有扫描到网络，Esc 返回）' + RESET))
        for i, w in enumerate(self.inst_wifi):
            t = ('%s%s   %s dBm   %s' % ('● ' if w.get('connected') else '', w.get('ssid') or '', w.get('signal') or '', w.get('security') or ''))
            lines.append(self.C(self.item(t, i == self.sel, 58)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 连接 · Esc 返回' + RESET)]
        return lines

    def screen_iwifipw(self):
        masked = '*' * len(self.input_buf)
        lines = ['', self.C(BOLD + '连接 Wi-Fi：' + self.inst_ssid + RESET), '',
                 self.C('密码：' + masked + '_'), '',
                 self.C(DIM + '输入密码 · Enter 连接 · Esc 返回' + RESET)]
        return lines

    def screen_isum(self):
        d = None
        for x in self.get_disks():
            if x.get('dev') == self.inst_disk:
                d = x
                break
        size = ('%.1f GB' % (d['size'] / 1e9)) if d and d.get('size') else ''
        sw = '不设置' if int(self.inst_swap) == 0 else ('%d MB' % self.inst_swap)
        wired, wifi = self.net_lines()
        net = wired or wifi or '未连接'
        lines = ['', self.C(BOLD + '确认安装 MyMusic' + RESET), '',
                 self.C('磁盘：%s  %s' % (self.inst_disk, size)),
                 self.C('        ⚠ 将清空该磁盘的全部数据'),
                 self.C('swap：' + sw),
                 self.C('系统分区：' + ('整盘（自动扩展）' if not self.inst_size_gb else ('%g GB' % self.inst_size_gb))),
                 self.C('网络：' + net), '',
                 self.C('Enter 开始安装　　Esc 返回修改')]
        return lines

    def screen_installing(self):
        pct = int(self.inst_progress * 100)
        bar = '#' * (pct // 5) + '.' * (20 - pct // 5)
        lines = ['', self.C(BOLD + '正在安装我的音乐…' + RESET), '']
        if self.inst_stage:
            lines.append(self.C(self.inst_stage))
        lines.append(self.C('[' + bar + '] ' + str(pct) + '%'))
        if self.inst_mb_total:
            lines.append(self.C('%d / %d MB' % (self.inst_mb_done, self.inst_mb_total)))
        lines.append('')
        lines.append(self.C('请勿断电 / 不要拔出 U 盘'))
        return lines

    def screen_installed(self):
        return ['', self.C(BOLD + '安装完成' + RESET), '',
                self.C('请拔出 U 盘，然后按 Enter 重启'),
                 self.C(DIM + '（无反应时可按回车重试，或长按电源键关机）' + RESET)]

    def screen_installfail(self):
        return ['', self.C(YEL + '安装失败：' + RESET + (self.install_err or '未知错误')),
                '', self.C('按 Enter / Esc 返回')]

    def _wifi_connect(self, pw):
        try:
            api('/api/wifi/connect', {'ssid': self.inst_ssid, 'password': pw})
            self.inst_msg = '已连接：' + self.inst_ssid
        except Exception as e:
            self.inst_msg = '连接失败：' + str(e)[:60]
        self.screen = 'inet'
        self.sel = 0

    def apply_swap(self, dev):
        mb = int(self.inst_swap or 0)
        if mb == 512:
            return (True, '')
        try:
            dump = subprocess.check_output(['sfdisk', '-d', dev], text=True, timeout=10)
            try:
                sz = int(subprocess.check_output(['blockdev', '--getsz', dev], text=True, timeout=5).strip())
            except Exception:
                sz = 0
            dlast = max(0, sz - 34) if sz else 0
            sector = 512
            for l in dump.splitlines():
                if l.startswith('sector-size:'):
                    sector = int(l.split(':', 1)[1].strip())
            if not dlast:
                return (False, '无法读取磁盘大小')
            outl = []
            for l in dump.splitlines():
                if l.startswith('last-lba:') and dlast:
                    l = 'last-lba: %d' % dlast
                if l.startswith(partname(dev, 3)):
                    if mb == 0:
                        continue
                    ns = (mb * 1024 * 1024) // sector
                    st = dlast - ns + 1
                    l = re.sub(r'start=\s*\d+', 'start=%d' % st, l, count=1)
                    l = re.sub(r'size=\s*\d+', 'size=%d' % ns, l, count=1)
                elif l.startswith(partname(dev, 2)) and mb == 0:
                    m = re.search(r'start=\s*(\d+)', l)
                    if m:
                        s2 = int(m.group(1))
                        l = re.sub(r'size=\s*\d+', 'size=%d' % (dlast - s2 + 1), l, count=1)
                outl.append(l)
            newtxt = '\n'.join(outl) + '\n'
            r = subprocess.run(['sfdisk', '--force', '--no-reread', dev], input=newtxt,
                               text=True, capture_output=True, timeout=60)
            if r.returncode != 0:
                return (False, (r.stderr or r.stdout or 'sfdisk 失败')[:120])
            subprocess.run(['blockdev', '--rereadpt', dev], capture_output=True, timeout=15)
            if mb == 0:
                subprocess.run(['resize2fs', partname(dev, 2)], capture_output=True, timeout=600)
                os.makedirs('/mnt/mymusic-target', exist_ok=True)
                subprocess.run(['mount', partname(dev, 2), '/mnt/mymusic-target'], capture_output=True, timeout=20)
                try:
                    fp = '/mnt/mymusic-target/etc/fstab'
                    with open(fp) as f:
                        tx = f.read()
                    tx2 = '\n'.join(x for x in tx.splitlines() if ' swap ' not in x and '\tswap\t' not in x)
                    with open(fp, 'w') as f:
                        f.write(tx2 + '\n')
                finally:
                    subprocess.run(['umount', '/mnt/mymusic-target'], capture_output=True, timeout=20)
            else:
                subprocess.run(['mkswap', '-U', '35b4473f-27a0-41fe-abba-a421ce9f1714', partname(dev, 3)],
                               capture_output=True, timeout=30)
            subprocess.run(['sync'], timeout=60)
            return (True, '')
        except Exception as e:
            return (False, str(e)[:120])

    def randomize_target(self, tgt):
        """安装完后给目标 root fs 换新 UUID（不和 U 盘镜像相同，下次还能正常从 U 盘启动）"""
        try:
            old = ''
            for _try in range(8):
                try:
                    old = subprocess.check_output(['blkid', '-s', 'UUID', '-o', 'value', partname(tgt, 2)],
                                                  text=True, timeout=10).strip()
                    if old:
                        break
                except Exception:
                    pass
                time.sleep(0.7)
            if not old:
                try:
                    old = subprocess.check_output(['lsblk', '-no', 'UUID', partname(tgt, 2)],
                                                  text=True, timeout=10).strip().splitlines()[0]
                except Exception:
                    old = ''
            if not old:
                return (False, '取不到目标 root UUID')
            new = str(uuid.uuid4())
            subprocess.run(['e2fsck', '-f', '-y', partname(tgt, 2)], capture_output=True, timeout=120)
            r = subprocess.run(['tune2fs', '-U', new, partname(tgt, 2)], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                return (False, (r.stderr or r.stdout or 'tune2fs 失败')[:100])
            os.makedirs('/mnt/mymusic-target', exist_ok=True)
            m = subprocess.run(['mount', partname(tgt, 2), '/mnt/mymusic-target'], capture_output=True, timeout=30)
            if m.returncode != 0:
                return (False, '挂载目标 root 失败')
            try:
                for rid in ('/mnt/mymusic-target/etc/fstab', '/mnt/mymusic-target/boot/grub/grub.cfg',
                            '/mnt/mymusic-target/boot/grub/x86_64-efi/load.cfg'):
                    try:
                        tx = open(rid, encoding='utf-8', errors='ignore').read()
                        if old in tx:
                            open(rid, 'w', encoding='utf-8').write(tx.replace(old, new))
                    except Exception:
                        pass
                for bp in ('/mnt/mymusic-target/boot/grub/x86_64-efi/grub.efi',
                           '/mnt/mymusic-target/boot/grub/x86_64-efi/core.efi'):
                    try:
                        bb = open(bp, 'rb').read()
                        if old.encode() in bb:
                            open(bp, 'wb').write(bb.replace(old.encode(), new.encode()))
                    except Exception:
                        pass
            finally:
                subprocess.run(['umount', '/mnt/mymusic-target'], capture_output=True, timeout=30)
            os.makedirs('/mnt/mymusic-efi', exist_ok=True)
            if subprocess.run(['mount', partname(tgt, 1), '/mnt/mymusic-efi'], capture_output=True, timeout=30).returncode == 0:
                try:
                    ep = '/mnt/mymusic-efi/EFI/debian/grub.cfg'
                    try:
                        tx = open(ep, encoding='utf-8', errors='ignore').read()
                        if old in tx:
                            open(ep, 'w', encoding='utf-8').write(tx.replace(old, new))
                    except Exception:
                        pass
                finally:
                    subprocess.run(['umount', '/mnt/mymusic-efi'], capture_output=True, timeout=30)
            subprocess.run(['sync'], timeout=60)
            return (True, '')
        except Exception as e:
            return (False, str(e)[:100])

    def _root_part_gb_now(self):
        try:
            out = subprocess.check_output(['sfdisk', '-d', self.inst_disk], text=True, timeout=8)
            p2 = partname(self.inst_disk, 2)
            for l in out.splitlines():
                if l.startswith(p2 + ' '):
                    m = re.search(r'size=\s*(\d+)', l)
                    if m:
                        return int(m.group(1)) * 512 / (1024.0 ** 3)
        except Exception:
            pass
        return 0.0

    def uniquify_target(self, tgt):
        """安装后：给目标系统生成唯一 machine-id + 重新生成 SSH host key（克隆镜像不共享身份）"""
        try:
            os.makedirs('/mnt/mymusic-target', exist_ok=True)
            if subprocess.run(['mount', partname(tgt, 2), '/mnt/mymusic-target'], capture_output=True,
                              timeout=30).returncode != 0:
                return (False, '挂载目标 root 失败')
            root = '/mnt/mymusic-target'
            try:
                newid = uuid.uuid4().hex
                try:
                    with open(root + '/etc/machine-id', 'w') as f:
                        f.write(newid + '\n')
                    mp = root + '/var/lib/dbus/machine-id'
                    if os.path.islink(mp):
                        os.remove(mp)
                    os.makedirs(os.path.dirname(mp), exist_ok=True)
                    with open(mp, 'w') as f:
                        f.write(newid + '\n')
                except Exception:
                    pass
                sshdir = root + '/etc/ssh'
                try:
                    for fn in os.listdir(sshdir):
                        if fn.startswith('ssh_host_'):
                            try:
                                os.remove(os.path.join(sshdir, fn))
                            except Exception:
                                pass
                    for kt, extra in (('ed25519', []), ('ecdsa', ['-b', '256']), ('rsa', ['-b', '2048'])):
                        path = sshdir + '/ssh_host_%s_key' % kt
                        rr = subprocess.run(['ssh-keygen', '-q', '-t', kt] + extra + ['-N', '', '-f', path],
                                            capture_output=True, timeout=60)
                        if rr.returncode != 0:
                            return (False, 'ssh-keygen %s 失败' % kt)
                        os.chmod(path, 0o600)
                        if os.path.exists(path + '.pub'):
                            os.chmod(path + '.pub', 0o644)
                except Exception as e:
                    return (False, str(e)[:80])
            finally:
                subprocess.run(['umount', '/mnt/mymusic-target'], capture_output=True, timeout=30)
            return (True, '')
        except Exception as e:
            return (False, str(e)[:100])

    def apply_size(self, tgt):
        """按安装时的选择调整分区: inst_size_gb=0 → 扩到整盘; >0 → 指定 GB; swap 放盘尾"""
        try:
            dump = subprocess.check_output(['sfdisk', '-d', tgt], text=True, timeout=10)
            sz = int(subprocess.check_output(['blockdev', '--getsz', tgt], text=True, timeout=5).strip())
            sector = 512
            for l in dump.splitlines():
                if l.startswith('sector-size:'):
                    sector = int(l.split(':', 1)[1].strip())
            dlast = sz - 34
            p2 = partname(tgt, 2)
            p3 = partname(tgt, 3)
            st2 = 0
            old_sz2 = 0
            for l in dump.splitlines():
                if l.startswith(p2):
                    m = re.search(r'start=\s*(\d+)', l)
                    st2 = int(m.group(1)) if m else 0
                    m = re.search(r'size=\s*(\d+)', l)
                    old_sz2 = int(m.group(1)) if m else 0
            if not st2:
                return (False, '无法读取 root 分区起点')
            mb = int(self.inst_swap or 0)
            sw_sec = (mb * 1024 * 1024) // sector if mb else 0
            full_root = dlast - sw_sec - st2 + 1
            want = float(self.inst_size_gb or 0)
            if want > 0:
                root_sec = int(want * (1024 ** 3) // sector)
                if root_sec > full_root:
                    root_sec = full_root
                if old_sz2 and root_sec < old_sz2:
                    return (False, '系统分区不能小于当前 %.1f GB' % (old_sz2 * sector / 1024.0 ** 3))
            else:
                root_sec = full_root
            out = []
            for l in dump.splitlines():
                if l.startswith('last-lba:'):
                    out.append('last-lba: %d' % dlast)
                elif l.startswith(p2 + ' '):
                    out.append(re.sub(r'size=\s*\d+', 'size=%d' % root_sec, l, count=1))
                elif l.startswith(p3 + ' '):
                    if sw_sec:
                        l = re.sub(r'start=\s*\d+', 'start=%d' % (dlast - sw_sec + 1), l, count=1)
                        l = re.sub(r'size=\s*\d+', 'size=%d' % sw_sec, l, count=1)
                        out.append(l)
                else:
                    out.append(l)
            newtxt = '\n'.join(out) + '\n'
            r = subprocess.run(['sfdisk', '--force', '--no-reread', tgt], input=newtxt, text=True,
                               capture_output=True, timeout=60)
            if r.returncode != 0:
                return (False, (r.stderr or r.stdout or 'sfdisk 失败')[:120])
            subprocess.run(['blockdev', '--rereadpt', tgt], capture_output=True, timeout=15)
            subprocess.run(['partx', '-u', tgt], capture_output=True, timeout=15)
            time.sleep(1)
            # p2/p3 换随机 PARTUUID（p1 ESP 不动：UEFI 启动项引用它的 PARTUUID）
            for pn in (2, 3):
                try:
                    subprocess.run(['sfdisk', '--part-uuid', tgt, str(pn), str(uuid.uuid4())],
                                   capture_output=True, timeout=20)
                except Exception:
                    pass
            if sw_sec:
                subprocess.run(['mkswap', '-U', '35b4473f-27a0-41fe-abba-a421ce9f1714', p3],
                               capture_output=True, timeout=30)
            else:
                os.makedirs('/mnt/mymusic-target', exist_ok=True)
                if subprocess.run(['mount', p2, '/mnt/mymusic-target'], capture_output=True, timeout=20).returncode == 0:
                    try:
                        fp = '/mnt/mymusic-target/etc/fstab'
                        with open(fp) as f:
                            tx = f.read()
                        tx2 = '\n'.join(x for x in tx.splitlines() if ' swap ' not in x and '\tswap\t' not in x)
                        with open(fp, 'w') as f:
                            f.write(tx2 + '\n')
                    finally:
                        subprocess.run(['umount', '/mnt/mymusic-target'], capture_output=True, timeout=20)
            subprocess.run(['e2fsck', '-f', '-y', p2], capture_output=True, timeout=120)
            subprocess.run(['resize2fs', p2], capture_output=True, timeout=600)
            subprocess.run(['sync'], timeout=60)
            return (True, '')
        except Exception as e:
            return (False, str(e)[:120])

    def _copy_used(self, src, tgt):
        """只复制已用数据: GPT头 + partclone.vfat(EFI) + e2image(ext4) + mkswap(swap)"""
        try:
            p1s, p2s, p3s = partname(src, 1), partname(src, 2), partname(src, 3)
            p1t, p2t, p3t = partname(tgt, 1), partname(tgt, 2), partname(tgt, 3)
            self.inst_stage = '正在写分区表…'
            self.inst_mb_total = 0
            self.inst_mb_done = 0
            self.draw(force=True)
            r = subprocess.run(['dd', 'if=' + src, 'of=' + tgt, 'bs=512', 'count=34', 'conv=fsync', 'status=none'],
                               capture_output=True, timeout=60)
            if r.returncode != 0:
                return (False, '写分区表失败')
            subprocess.run(['blockdev', '--rereadpt', tgt], capture_output=True, timeout=15)
            subprocess.run(['partx', '-u', tgt], capture_output=True, timeout=15)
            time.sleep(1.2)

            self.inst_stage = '正在复制引导分区…'
            self.draw(force=True)
            r = subprocess.run(['partclone.vfat', '-b', '-C', '-s', p1s, '-o', p1t],
                               capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                rr = subprocess.run(['dd', 'if=' + p1s, 'of=' + p1t, 'bs=1M', 'status=none'],
                                    capture_output=True, timeout=600)
                if rr.returncode != 0:
                    return (False, 'EFI 复制失败：' + ((r.stderr or r.stdout or '')[:100]))

            self.inst_stage = '正在复制系统数据…'
            self.inst_progress = 0.0
            self.draw(force=True)
            proc = subprocess.Popen(['e2image', '-f', '-ra', '-p', p2s, p2t],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            tail = ''
            last_draw = 0.0
            while True:
                chunk = proc.stdout.read1(4096)
                if not chunk:
                    break
                text = chunk.decode('utf-8', 'ignore')
                tail = (tail + text)[-4000:]
                mm = re.findall(r'(\d+) / (\d+) blocks \((\d+)%\)', tail)
                if mm:
                    bn, bt, pc = mm[-1]
                    self.inst_mb_total = max(1, int(bt) // 256)
                    self.inst_mb_done = int(bn) // 256
                    try:
                        self.inst_progress = min(0.999, int(pc) / 100.0)
                    except Exception:
                        pass
                    now = time.time()
                    if now - last_draw >= 0.4:
                        self.draw()
                        last_draw = now
            rc = proc.wait()
            if rc != 0:
                return (False, 'e2image 失败 rc=%d' % rc)
            self.inst_progress = 1.0
            self.draw(force=True)

            try:
                swu = subprocess.check_output(['blkid', '-s', 'UUID', '-o', 'value', p3s],
                                              text=True, timeout=10).strip()
            except Exception:
                swu = ''
            if swu:
                subprocess.run(['mkswap', '-U', swu, p3t], capture_output=True, timeout=30)
            return (True, '')
        except Exception as e:
            return (False, '复制失败：' + str(e)[:110])

    def kernel_reboot(self):
        """拔掉 U 盘后 root 已不在，systemctl 也执行不了 → 直接用内核接口立即重启"""
        try:
            with open('/proc/sysrq-trigger', 'w') as f:
                f.write('b')
        except Exception:
            pass
        try:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            libc.reboot(0xfee1dead, 672274793, 0x01234567)
        except Exception:
            pass
        try:
            subprocess.Popen(['/usr/bin/systemctl', '--no-block', 'reboot'])
        except Exception:
            pass

    def do_install(self, tgt=None):
        """把当前 USB 整盘 dd 到目标磁盘。返回 (ok, err)"""
        try:
            src_dev = subprocess.check_output(['findmnt', '-no', 'SOURCE', '/'], text=True, timeout=5).strip()
            if '[' in src_dev:
                src_dev = src_dev.split('[')[0]
            pk = subprocess.check_output(['lsblk', '-no', 'PKNAME', src_dev], text=True, timeout=5).strip().splitlines()
            src = '/dev/' + pk[0].strip()
            tgt = tgt or self.inst_disk or '/dev/mmcblk0'
            if src == tgt:
                return (False, '源盘与目标盘相同')
            if not os.path.exists(tgt):
                return (False, '找不到目标磁盘 ' + tgt)
            for pn in subprocess.check_output(['lsblk', '-nr', '-o', 'NAME', tgt], text=True, timeout=5).split()[1:]:
                subprocess.run(['umount', '/dev/' + pn], capture_output=True, timeout=15)
            subprocess.run(['swapoff', partname(tgt, 3)], capture_output=True, timeout=15)
            okc, cerr = self._copy_used(src, tgt)
            if not okc:
                return (False, cerr)
            self.inst_progress = 1.0
            self.inst_mb_done = self.inst_mb_total
            self.draw(force=True)
            subprocess.run(['sync'], timeout=120)
            self.inst_stage = '正在更新系统 ID…'
            self.draw(force=True)
            okr, rerr = self.randomize_target(tgt)
            if not okr:
                return (False, 'UUID 更新失败：' + str(rerr)[:80])
            self.inst_stage = '正在生成唯一标识…'
            self.draw(force=True)
            oku, uerr = self.uniquify_target(tgt)
            if not oku:
                return (False, '生成唯一标识失败：' + str(uerr)[:80])
            self.inst_stage = '正在调整磁盘分区…'
            self.draw(force=True)
            oks, berr = self.apply_size(tgt)
            if not oks:
                return (False, '分区调整失败：' + str(berr)[:100])
            try:
                self.clean_efi_usb()
            except Exception:
                pass
            try:
                os.sync()
            except Exception:
                pass
            return (True, '')
        except Exception as e:
            return (False, str(e)[:120])

    def ssh_command(self):
        sy = self.sys or {}
        ip = sy.get('ip') or ''
        user = sy.get('ssh_user') or 'mymusic'
        if not ip:
            try:
                with open('/etc/issue', 'r', encoding='utf-8', errors='ignore') as f:
                    import re as _re
                    m = _re.search(r'SSH\s+ssh\s+(\S+)', f.read())
                    if m:
                        return 'ssh ' + m.group(1)
            except Exception:
                pass
            return 'ssh %s@<IP>' % user
        return 'ssh %s@%s' % (user, ip)

    def screen_sshinfo(self):
        sy = self.sys or {}
        user = sy.get('ssh_user') or 'mymusic'
        lines = ['',
                 self.C(BOLD + 'SSH 登录入口' + RESET),
                 '',
                 self.C('在同一局域网的电脑终端里运行：'),
                 '',
                 self.C(YEL + BOLD + self.ssh_command() + RESET),
                 '',
                 self.C(DIM + '用户 %s · 密码为安装时设置的用户密码' % user + RESET),
                 '',
                 self.C('按 Enter / Esc 返回')]
        return lines

    def menu_items(self):
        return ['播放界面', '设置', '返回欢迎页']

    def screen_menu(self):
        st = self.st or {}
        s = st.get('status') or {}
        song = st.get('song') or {}
        title = song.get('Title') or song.get('Name') or song.get('file') or '未在播放'
        if s.get('state') == 'stop':
            title = '未在播放'
        lines = ['',
                 self.C(BOLD + '我的音乐 · 主机控制' + RESET),
                 '',
                 self.C(BOLD + '♪ ' + clip(title, 58) + RESET),
                 self.C('%s · 音量 %s · 音效 %s · %s' % (
                     state_label(st), self.vol(), st.get('fx_label') or FX_LABEL.get(st.get('fx'), '原声'),
                     MODE_LABEL.get(playmode(st), '顺序循环'))),
                 '',
                 '']
        items = self.menu_items()
        for i, it in enumerate(items):
            lines.append(self.C(self.item(it, i == self.sel, 54)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 确认 · Esc 返回欢迎页' + RESET)]
        if self.msg:
            lines += ['', self.C(YEL + self.msg + RESET)]
        return lines

    def item(self, text, sel, width=54):
        plain = (' ▶ ' if sel else '   ') + text
        plain = pad(plain, width)
        if sel:
            return REV + plain + RESET
        return plain

    def screen_play(self):
        st = self.st or {}
        s = st.get('status') or {}
        song = st.get('song') or {}
        state = s.get('state', 'stop')
        title = song.get('Title') or song.get('Name') or song.get('file') or '未在播放'
        if state == 'stop':
            title = '未在播放'
        sub = song.get('file') or ''
        try:
            ratio = float(s.get('elapsed', 0)) / float(s.get('duration', 0)) if float(s.get('duration', 0)) > 0 else 0
        except Exception:
            ratio = 0
        lines = ['', self.C(BOLD + '播放界面' + RESET), '',
                 self.C(BOLD + clip(title, 70) + RESET)]
        if sub and sub != title:
            lines.append(self.C(DIM + clip(sub, 70) + RESET))
        if state != 'stop' and ratio:
            lines.append(self.C('%s  %s  %s' % (fmt_time(s.get('elapsed')), bar(ratio, 36),
                                               fmt_time(s.get('duration')))))
        lines.append(self.C('%s   音量 %s   音效 %s   顺序 %s' % (
            state_label(st), self.vol(), st.get('fx_label') or FX_LABEL.get(st.get('fx'), '原声'),
            MODE_LABEL.get(playmode(st), '顺序循环'))))
        lines.append('')
        items = ['播放 / 暂停', '上一首', '下一首', '音量 − 5', '音量 + 5',
                 '切换音效：' + (st.get('fx_label') or FX_LABEL.get(st.get('fx'), '原声')),
                 '切换播放顺序：' + MODE_LABEL.get(playmode(st), '顺序循环'),
                 '返回']
        for i, it in enumerate(items):
            lines.append(self.C(self.item(it, i == self.sel, 54)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 确认 · Esc 返回' + RESET)]
        if self.msg:
            lines += ['', self.C(YEL + self.msg + RESET)]
        return lines

    def screen_settings(self):
        st = self.st or {}
        rows = [('音效', st.get('fx_label') or FX_LABEL.get(st.get('fx'), '原声')),
                ('播放顺序', MODE_LABEL.get(playmode(st), '顺序循环')),
                ('主机输出', self.host_out_name()),
                ('音量', self.vol()),
                ('网络信息', ''), ('系统信息', ''),
                ('重启设备', ''), ('关机', ''), ('返回', '')]
        lines = ['', self.C(BOLD + '设置' + RESET), '']
        for i, (k, v) in enumerate(rows):
            text = pad(k, 14) + v if v else k
            lines.append(self.C(self.item(text, i == self.sel, 54)))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 确认 · Esc 返回' + RESET)]
        if self.msg:
            lines += ['', self.C(YEL + self.msg + RESET)]
        return lines

    def sub_items(self):
        if self.sub_kind == 'fx':
            cur = (self.st or {}).get('fx', 'off')
            return [{'key': 'off', 'label': '原声', 'desc': '直通 · 不处理', 'cur': cur == 'off'},
                    {'key': 'wide', 'label': '立体声', 'desc': 'M/S 加宽 · 声场更开阔', 'cur': cur == 'wide'},
                    {'key': 'surround', 'label': '环绕', 'desc': '虚拟环绕 · 空间感更强', 'cur': cur == 'surround'}]
        if self.sub_kind == 'mode':
            cur = playmode(self.st)
            return [{'key': 'all', 'label': '顺序循环', 'desc': '按列表顺序，播完回到开头', 'cur': cur == 'all'},
                    {'key': 'one', 'label': '单曲循环', 'desc': '重复播放当前曲目', 'cur': cur == 'one'},
                    {'key': 'rand', 'label': '随机播放', 'desc': '随机顺序播放', 'cur': cur == 'rand'}]
        if self.sub_kind == 'out':
            arr = []
            for o in (self.audio or {}).get('host_outputs') or []:
                if not o.get('present'):
                    continue
                arr.append({'key': o, 'label': o.get('name') or '输出',
                            'desc': o.get('desc') or '', 'cur': bool(o.get('active'))})
            return arr
        return []

    def screen_sub(self):
        title = {'fx': '音效', 'mode': '播放顺序', 'out': '主机输出'}.get(self.sub_kind, '')
        lines = ['', self.C(BOLD + title + RESET), '']
        items = self.sub_items()
        for i, o in enumerate(items):
            mark = '● ' if o.get('cur') else '○ '
            text = mark + pad(o.get('label', ''), 26) + DIM + o.get('desc', '') + RESET
            lines.append(self.C(self.item(text, i == self.sel, 62)))
        if not items:
            lines.append(self.C('（没有可用的选项）'))
        lines += ['', self.C(DIM + '↑↓ 选择 · Enter 应用 · Esc 返回' + RESET)]
        if self.msg:
            lines += ['', self.C(YEL + self.msg + RESET)]
        return lines

    def screen_info(self):
        sy = self.sys or {}
        lines = ['', self.C(BOLD + ('网络信息' if self.info_kind == 'net' else '系统信息') + RESET), '']
        if self.info_kind == 'net':
            lines.append(self.C('主机名      ' + str(sy.get('hostname') or '-')))
            lines.append(self.C('IP 地址     ' + str(sy.get('ip') or '-')))
            for w in sy.get('wired') or []:
                onoff = '已连接' if str(w.get('carrier')) == '1' else '未连接'
                lines.append(self.C('有线 %s  %s Mb/s  %s  · %s' % (
                    w.get('name', ''), w.get('speed', '-'), w.get('ip') or '-', onoff)))
            wi = sy.get('wifi') or {}
            if wi.get('ssid'):
                lines.append(self.C('WiFi  %s  %s dBm  %s MHz' % (
                    wi.get('ssid'), wi.get('signal', '-'), wi.get('freq', '-'))))
            else:
                lines.append(self.C('WiFi  未连接'))
            lines += ['', self.C('Web UI   http://%s:8088/' % (sy.get('ip') or '...'))]
        else:
            lines.append(self.C('版本       ' + str(sy.get('version') or '-')))
            lines.append(self.C('主机名     ' + str(sy.get('hostname') or '-')))
            lines.append(self.C('内核       ' + str(sy.get('kernel') or '-')))
            lines.append(self.C('运行时间   ' + fmt_uptime(sy.get('uptime'))))
            lines.append(self.C('存储       %s GB 可用 / %s GB（剩余 %s%%）' % (
                sy.get('disk_free_gb', '-'), sy.get('disk_total_gb', '-'), sy.get('disk_free_pct', '-'))))
            lines.append(self.C('内存       已用 %s%%' % sy.get('mem_used_pct', '-')))
            _t = sy.get('temp')
            lines.append(self.C('温度       %s' % (('%s°C' % _t) if _t is not None else '—')))
            lines.append(self.C('处理器     ' + str(sy.get('cpu') or '-')))
        lines += ['', self.C(DIM + 'Esc 返回' + RESET)]
        return lines

    def screen_confirm(self):
        t = '重启设备' if self.confirm_kind == 'reboot' else '关机'
        lines = ['', self.C(BOLD + '确认' + t + '？' + RESET), '',
                 self.C('按 Enter 确认 · Esc 取消'), '']
        return lines

    def screen_powerdone(self):
        t = '正在重启设备…' if self.confirm_kind == 'reboot' else '正在关机…'
        return ['', '', self.C(BOLD + t + RESET), '']

    def screen_volume(self):
        v = (self.st or {}).get('volume')
        vv = 0 if v is None else int(v)
        lines = ['', self.C(BOLD + '音量' + RESET), '',
                 self.C('当前音量  %d / 99' % vv),
                 '',
                 self.C(bar(vv / 99.0, 36)),
                 '',
                 self.C('↑ / + 增大 5    ↓ / − 减小 5'),
                 '', self.C(DIM + 'Esc 返回' + RESET)]
        return lines

    # ---------- drawing ----------
    def build(self):
        m = {'welcome': self.screen_welcome, 'sshinfo': self.screen_sshinfo,
             'idisk': self.screen_idisk, 'isize': self.screen_isize, 'isizeinput': self.screen_isizeinput,
             'iswap': self.screen_iswap, 'inet': self.screen_inet,
             'iwifi': self.screen_iwifi, 'iwifipw': self.screen_iwifipw, 'isum': self.screen_isum,
             'installing': self.screen_installing,
             'installed': self.screen_installed, 'installfail': self.screen_installfail,
             'menu': self.screen_menu,
             'play': self.screen_play, 'settings': self.screen_settings,
             'sub': self.screen_sub, 'info': self.screen_info,
             'confirm': self.screen_confirm, 'powerdone': self.screen_powerdone,
             'volume': self.screen_volume}
        try:
            return m.get(self.screen, self.screen_welcome)()
        except Exception as e:
            return ['', 'UI error: %s' % e]

    def draw(self, force=False):
        lines = self.build()
        body = '\n'.join(lines)
        if not force and body == self._last_draw:
            return
        self._last_draw = body
        out = ['\x1b[0m\x1b[H']
        for l in lines[:self.rows]:
            out.append(l + '\x1b[0m\x1b[K\r\n')
        out.append('\x1b[0m\x1b[J')
        sys.stdout.write(''.join(out))
        sys.stdout.flush()

    # ---------- actions ----------
    def set_volume(self, d):
        v = (self.st or {}).get('volume')
        if v is None:
            return
        nv = max(0, min(99, int(v) + d))
        r = api('/api/volume', {'value': nv})
        if r and r.get('volume') is not None:
            self.st['volume'] = r['volume']

    def set_playmode(self, target):
        for _ in range(4):
            if playmode(self.st) == target:
                return True
            r = api('/api/action', {'action': 'playmode'})
            if not r or r.get('error'):
                return False
            self.refresh_state()
        return playmode(self.st) == target

    def handle(self, k):
        if not k:
            return
        self.msg = ''
        sc = self.screen

        if sc == 'welcome':
            n = len(self.welcome_items())
            if k == 'up':
                self.welcome_sel = (self.welcome_sel - 1) % n
            elif k == 'down':
                self.welcome_sel = (self.welcome_sel + 1) % n
            elif k == 'enter':
                if self.installer:
                    if self.welcome_sel == 0:
                        self.inst_msg = ''
                        self.screen = 'idisk'
                        self.sel = 0
                    else:
                        subprocess.Popen(['/usr/bin/systemctl', '--no-block', 'poweroff'])
                elif self.welcome_sel == 0:
                    self.refresh_sys_now()
                    self.screen = 'sshinfo'
                else:
                    try:
                        subprocess.Popen(['/usr/bin/systemctl', '--no-block', 'start', 'mymusic-kiosk.service'])
                    except Exception:
                        pass

        elif sc == 'idisk':
            ds = self.get_disks()
            if ds and k == 'up':
                self.sel = (self.sel - 1) % len(ds)
            elif ds and k == 'down':
                self.sel = (self.sel + 1) % len(ds)
            elif ds and k == 'enter':
                self.inst_disk = ds[self.sel % len(ds)]['dev']
                self.inst_size_gb = 0.0
                self.inst_msg = ''
                self.screen = 'isize'
                self.sel = 0
            elif k == 'esc':
                self.screen = 'welcome'

        elif sc == 'isize':
            n = len(self.size_options())
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'enter':
                opts = self.size_options()
                v = opts[self.sel % n][1]
                self.inst_msg = ''
                if v < 0:
                    self.input_buf = ''
                    self.screen = 'isizeinput'
                else:
                    self.inst_size_gb = v
                    self.screen = 'iswap'
                    self.sel = 1
            elif k == 'esc':
                self.screen = 'idisk'

        elif sc == 'isizeinput':
            if k == 'enter':
                try:
                    v = float(self.input_buf)
                except Exception:
                    v = -1
                if v >= 1.0:
                    cur = self._root_part_gb_now()
                    if cur and v < cur - 0.05:
                        self.inst_msg = '不能小于当前系统分区（约 %.1f GB）' % cur
                    else:
                        self.inst_size_gb = v
                        self.inst_msg = ''
                        self.input_buf = ''
                        self.screen = 'iswap'
                        self.sel = 1
                else:
                    self.inst_msg = '请输入数字（GB），不能小于当前系统分区'
            elif k == 'esc':
                self.input_buf = ''
                self.inst_msg = ''
                self.screen = 'isize'
            elif k == 'backspace':
                self.input_buf = self.input_buf[:-1]
            elif len(k) == 1 and (k.isdigit() or k == '.'):
                if len(self.input_buf) < 8:
                    self.input_buf += k

        elif sc == 'iswap':
            if k == 'up':
                self.sel = (self.sel - 1) % len(SWAP_OPTS)
            elif k == 'down':
                self.sel = (self.sel + 1) % len(SWAP_OPTS)
            elif k == 'enter':
                self.inst_swap = SWAP_OPTS[self.sel % len(SWAP_OPTS)][1]
                self.screen = 'inet'
                self.sel = 0
            elif k == 'esc':
                self.screen = 'isize'

        elif sc == 'inet':
            items = self.net_menu()
            n = len(items)
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'enter':
                it = items[self.sel % n]
                if it.startswith('下一步'):
                    self.screen = 'isum'
                elif it.startswith('扫描'):
                    self.inst_msg = ''
                    try:
                        r = api('/api/wifi/scan')
                        self.inst_wifi = (r or {}).get('networks') or []
                    except Exception as e:
                        self.inst_wifi = []
                        self.inst_msg = '扫描失败：' + str(e)[:60]
                    self.sel = 0
                    for _i, _w in enumerate(self.inst_wifi):
                        if _w.get('connected'):
                            self.sel = _i
                            break
                    self.screen = 'iwifi'
                else:
                    self.screen = 'isum'
            elif k == 'esc':
                self.screen = 'iswap'

        elif sc == 'iwifi':
            n = len(self.inst_wifi)
            if k == 'up' and n:
                self.sel = (self.sel - 1) % n
            elif k == 'down' and n:
                self.sel = (self.sel + 1) % n
            elif k == 'enter' and n:
                w = self.inst_wifi[self.sel % n]
                self.inst_ssid = w.get('ssid') or ''
                if (w.get('security') or '') == '开放':
                    self._wifi_connect('')
                else:
                    self.input_buf = ''
                    self.screen = 'iwifipw'
            elif k == 'esc':
                self.screen = 'inet'
                self.sel = 0

        elif sc == 'iwifipw':
            if k == 'enter':
                pw = self.input_buf
                self.input_buf = ''
                self._wifi_connect(pw)
            elif k == 'esc':
                self.input_buf = ''
                self.screen = 'iwifi'
            elif k == 'backspace':
                self.input_buf = self.input_buf[:-1]
            elif len(k) == 1 and k.isprintable():
                if len(self.input_buf) < 64:
                    self.input_buf += k

        elif sc == 'isum':
            if k == 'enter':
                self.install_err = ''
                self.inst_msg = ''
                self.screen = 'installing'
                self.draw(force=True)
                ok, err = self.do_install(self.inst_disk)
                self.install_err = err or ''
                self.screen = 'installed' if ok else 'installfail'
            elif k == 'esc':
                self.screen = 'iswap'

        elif sc == 'installfail':
            if k in ('enter', 'esc'):
                self.screen = 'isum'

        elif sc == 'installed':
            if k in ('enter', 'esc'):
                self.kernel_reboot()

        elif sc == 'sshinfo':
            if k in ('enter', 'esc'):
                self.screen = 'welcome'

        elif sc == 'menu':
            n = len(self.menu_items())
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'enter':
                if self.sel == 0:
                    self.screen = 'play'; self.sel = 0
                elif self.sel == 1:
                    self.screen = 'settings'; self.sel = 0
                else:
                    self.screen = 'welcome'; self.sel = 0
            elif k == 'esc':
                self.screen = 'welcome'; self.sel = 0

        elif sc == 'play':
            n = 8
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'esc':
                self.screen = 'menu'; self.sel = 0
            elif k == 'enter':
                i = self.sel
                if i == 0:
                    api('/api/action', {'action': 'toggle'})
                elif i == 1:
                    api('/api/action', {'action': 'prev'})
                elif i == 2:
                    api('/api/action', {'action': 'next'})
                elif i == 3:
                    self.set_volume(-5)
                elif i == 4:
                    self.set_volume(5)
                elif i == 5:
                    r = api('/api/fx', {'action': 'next'})
                    if r and r.get('label'):
                        self.msg = '音效：' + r['label']
                elif i == 6:
                    r = api('/api/action', {'action': 'playmode'})
                    if r and r.get('label'):
                        self.msg = '播放顺序：' + r['label']
                else:
                    self.screen = 'menu'; self.sel = 0
                self.refresh_state()
            elif k == 'space':
                api('/api/action', {'action': 'toggle'})
                self.refresh_state()

        elif sc == 'settings':
            n = 9
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'esc':
                self.screen = 'menu'; self.sel = 0
            elif k == 'enter':
                i = self.sel
                if i == 0:
                    self.sub_kind = 'fx'; self.screen = 'sub'; self.sel = 0
                elif i == 1:
                    self.sub_kind = 'mode'; self.screen = 'sub'; self.sel = 0
                elif i == 2:
                    self.refresh_audio_now()
                    self.sub_kind = 'out'; self.screen = 'sub'; self.sel = 0
                elif i == 3:
                    self.screen = 'volume'; self.sel = 0
                elif i == 4:
                    self.refresh_sys_now(); self.info_kind = 'net'; self.screen = 'info'; self.sel = 0
                elif i == 5:
                    self.refresh_sys_now(); self.info_kind = 'sys'; self.screen = 'info'; self.sel = 0
                elif i == 6:
                    self.confirm_kind = 'reboot'; self.screen = 'confirm'; self.sel = 0
                elif i == 7:
                    self.confirm_kind = 'shutdown'; self.screen = 'confirm'; self.sel = 0
                else:
                    self.screen = 'menu'; self.sel = 0

        elif sc == 'sub':
            items = self.sub_items()
            n = max(1, len(items))
            if k == 'up':
                self.sel = (self.sel - 1) % n
            elif k == 'down':
                self.sel = (self.sel + 1) % n
            elif k == 'esc':
                self.screen = 'settings'; self.sel = 0
            elif k == 'enter' and items and self.sel < len(items):
                it = items[self.sel]
                if self.sub_kind == 'fx':
                    r = api('/api/fx', {'mode': it['key']})
                    if r and r.get('ok'):
                        self.msg = '音效：' + r.get('label', '')
                        self.refresh_state()
                        self.screen = 'settings'; self.sel = 0
                    elif r and r.get('error'):
                        self.msg = '失败：' + r['error']
                elif self.sub_kind == 'mode':
                    if it.get('cur'):
                        self.screen = 'settings'; self.sel = 0
                    elif self.set_playmode(it['key']):
                        self.msg = '播放顺序：' + it['label']
                        self.screen = 'settings'; self.sel = 0
                    else:
                        self.msg = '切换播放顺序失败'
                elif self.sub_kind == 'out':
                    o = it['key']
                    if o.get('active'):
                        self.screen = 'settings'; self.sel = 0
                    else:
                        self.msg = '正在切换输出…'
                        self.draw(force=True)
                        r = api('/api/audio/host', {'card': o.get('card'), 'device': o.get('device', 0)},
                                timeout=120)
                        if r and r.get('ok'):
                            self.msg = '已切换：' + (o.get('name') or '')
                        elif r and r.get('error'):
                            self.msg = '失败：' + r['error']
                        self.refresh_audio_now(); self.refresh_state()
                        self.screen = 'settings'; self.sel = 0

        elif sc == 'info':
            if k in ('esc', 'enter'):
                self.screen = 'settings'; self.sel = 0

        elif sc == 'confirm':
            if k == 'esc':
                self.screen = 'settings'; self.sel = 0
            elif k == 'enter':
                r = api('/api/system/power', {'action': self.confirm_kind}, timeout=5)
                if r and r.get('ok'):
                    self.screen = 'powerdone'
                else:
                    self.msg = '操作失败'
                    self.screen = 'settings'; self.sel = 0

        elif sc == 'powerdone':
            pass

        elif sc == 'volume':
            if k == 'esc':
                self.screen = 'settings'; self.sel = 0
            elif k in ('up', '+', 'right'):
                self.set_volume(5)
            elif k in ('down', '-', 'left'):
                self.set_volume(-5)


def parse_key_bytes(data):
    """把从 tty 读到的字节解析成按键名列表"""
    keys = []
    i = 0
    n = len(data)
    mp = {b'\x1b[A': 'up', b'\x1b[B': 'down', b'\x1b[C': 'right', b'\x1b[D': 'left'}
    while i < n:
        if data.startswith(b'\x1b[', i):
            j = i + 2
            while j < n and not (0x40 <= data[j] <= 0x7e):
                j += 1
            seq = data[i:j + 1] if j < n else data[i:]
            keys.append(mp.get(seq, ''))
            i = j + 1
        elif data[i] == 0x1b:
            keys.append('esc')
            i += 1
        elif data[i] in (10, 13):
            keys.append('enter')
            i += 1
        elif data[i] in (8, 127):
            keys.append('backspace')
            i += 1
        elif data[i] == 0x20:
            keys.append('space')
            i += 1
        elif 32 < data[i] < 127:
            keys.append(chr(data[i]))
            i += 1
        else:
            i += 1
    return keys


def main():
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    app = App()
    try:
        sys.stdout.write('\x1b[?25l\x1b[2J\x1b[H')
        sys.stdout.flush()
        app.refresh_state()
        app.draw(force=True)
        last = time.time()
        while True:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                data = os.read(fd, 64)
                if data == b'\x1b':
                    r2, _, _ = select.select([fd], [], [], 0.05)
                    if r2:
                        data += os.read(fd, 64)
                for k in parse_key_bytes(data):
                    if k:
                        app.handle(k)
                        app.draw()
            if time.time() - last >= 1.0:
                app.refresh_state()
                app.draw()
                last = time.time()
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        except Exception:
            pass
        sys.stdout.write('\x1b[0m\x1b[?25h\n')
        sys.stdout.flush()


if __name__ == '__main__':
    main()
