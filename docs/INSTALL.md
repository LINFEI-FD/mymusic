# 安装指南 · 我的音乐 (mymusic)

适用于 **Debian 12 (bookworm) x86_64** 的裸机 / 虚拟机。安装后通过浏览器访问 `http://<IP>:8088`。

## 0. 环境要求

- Debian 12 x86_64，systemd，能上网（apt / 电台流）
- 至少一块 ALSA 声卡（板载 HDA、HDMI、USB DAC 都行）；没有声卡也能装，只是没声音
- 2G 内存 / 1G 磁盘空闲（实测安装约 200–400MB）
- 已有的 MPD 配置会被替换（旧文件备份为 `/etc/mpd.conf.pre-mymusic`）

## 1. 安装

```bash
tar xzf mymusic-2.0.0.tar.gz
cd mymusic-2.0.0
sudo ./install.sh
```

`install.sh` 会：

1. `apt-get install`：核心 `python3 alsa-utils mpd mpc avahi-daemon curl`；
   可选（失败只警告）`bluez bluez-alsa-utils shairport-sync upmpdcli samba wpasupplicant iw cifs-utils wsdd`
2. 拷贝程序到 `/opt/mymusic`，数据目录 `/var/lib/mymusic`
3. 写 `/etc/mymusic/config.json`（已存在则保留）
4. 写 `/etc/mpd.conf`（用 `mpd.conf.portable`）、`/etc/systemd/system/mymusic.service`
5. 装 upmpdcli 音量脚本、USB 自动挂载 udev 规则、蓝牙自动重连 timer、wsdd wrapper、shairport-sync / upmpdcli 的 /etc 配置
6. 文档/许可 → `/usr/share/doc/mymusic/`
7. `systemctl enable --now mymusic` → 等待 → `GET /api/audio`、`POST /api/audio/apply` 自动按探测到的声卡生成 `/etc/asound.conf`

常用选项：

| 选项 | 说明 |
|---|---|
| `--dry-run` | 只打印将要做什么 |
| `--skip-deps` | 不跑 apt（依赖自己装） |
| `--no-start` | 不启动服务 |
| `--no-mpd-conf` | 不动 /etc/mpd.conf |
| `--prefix DIR` | 程序目录（默认 /opt/mymusic） |
| `--data DIR` | 数据目录（默认 /var/lib/mymusic） |

## 2. 首次使用

1. 打开 `http://<IP>:8088`（或 `http://<主机名>.local:8088`）
2. 首次会弹 **「欢迎 · 首次设置」** 向导：主机名、时区、声卡、Wi‑Fi（可选）
   - 「稍后设置」会关闭向导，但下次打开还会提示
   - 「完成」后写入 `setup_done=true`，之后可在「设置」里改
3. 设置 → 播放 → **声卡（高级）** 可换声卡；**音频输出设备** 切换 本机 / 蓝牙 / 网页
4. 设置 → 网络 连 Wi‑Fi；设置 → 蓝牙 配对/连接音箱

> 换声卡后，`SoftMaster` 这个 softvol 控制要等 PCM 被打开才注册到 amixer →
> 在切到「本机」输出之前，音量可能显示为空；切到本机输出后即恢复。

## 3. 目录与文件

| 路径 | 内容 |
|---|---|
| `/opt/mymusic/` | server.py、www/、licenses.json、模板 |
| `/etc/mymusic/config.json` | 可移植配置：audio{card,mixer} / wifi{iface} / bluetooth{hci} / paths{data,radio} / setup_done |
| `/var/lib/mymusic/` | settings.json、favorites.json、bt_state.json |
| `/etc/asound.conf` | 按 config 的声卡生成的 ALSA 链（softvol → postVolume → hw）；原文件备份 `.pre-portable` |
| `/etc/mpd.conf` | 从 mpd.conf.portable 生成；备份 `.pre-mymusic` |
| `/etc/systemd/system/mymusic.service` | 服务（Environment=VOLUMIO_CN_DATA=…） |
| `/usr/share/doc/mymusic/` | LICENSE、THIRD-PARTY-NOTICES.md、licenses/（含各包 copyright） |
| `/usr/local/bin/mymusic-*` | upmpdcli 音量脚本、wsdd wrapper |

## 4. 可选组件

- **upmpdcli（UPnP/DLNA 渲染器）** 不在 Debian 仓库 → 安装时会跳过（警告）。
  需要 UPnP 功能时，从 <https://www.lesbonscomptes.com/upmpdcli/downloads.html> 按 Debian 12 说明加第三方源安装；
  `/etc/upmpdcli.conf` 已由本安装器写好（含外部音量钩子）。
- **蓝牙输出** 需要 `bluez` + `bluez-alsa-utils`（会尝试装）；没有蓝牙硬件时界面会自动显示无设备。
- **Wi‑Fi** 走 `wpasupplicant`（wpa_cli）；有线的机器不用管。
- **Samba / wsdd / shairport-sync** 为可选项，失败不影响主功能。

## 5. 线上修改（不用重装）

- 声卡：`设置 → 播放 → 声卡（高级）`，或 `POST /api/audio/apply {"card":N}`
- 主机名/时区：`设置 → 系统 → 设备名 / 时区`，或 `POST /api/system/identity {"hostname":…,"timezone":…}`
- 访问密码（可选）：`设置 → 系统 → 访问密码` → 设置 / 清除。设了以后打开控制台要输入密码（Cookie 会话，服务重启后需重新登录）。
  这是 HTTP 明文 + 简单口令，只防局域网误入，不是加密传输
- 恢复出厂：`设置 → 系统 → 恢复出厂`（或 `POST /api/system/reset`）→ 清 设置 / 收藏 / 蓝牙记忆 / 背景图 / 访问密码，
  `setup_done=false` → 下次打开重新进入首次向导；**声卡/网络配置保留**
- 配置后重启服务：`sudo systemctl restart mymusic`

## 6. 排查

| 症状 | 看哪里 |
|---|---|
| 服务没起 | `systemctl status mymusic` · `journalctl -u mymusic -n 100` |
| 没声音 | `aplay -l` 看声卡；`curl -s localhost:8088/api/audio`；检查 `/etc/asound.conf` 与 `/etc/mpd.conf` 的 device "旧平台" |
| 音量读不出来 | 先切「本机」输出打开 PCM；或 `curl -s localhost:8088/api/state` |
| Wi‑Fi 连不上 | `iw dev`、`wpa_cli -i <iface> status`；`/api/wifi` |
| 出声全是杂音/爆音 | 换输出格式 / 检查蓝发 RT 优先级（bluealsa drop-in 在原型机上有） |
| 完全重来 | `sudo ./uninstall.sh`（保留数据）或 `--purge`，再重装 |

## 7. 卸载

```bash
sudo ./uninstall.sh           # 删除程序 / 配置 / 文档；保留 /var/lib/mymusic
sudo ./uninstall.sh --purge   # 连数据一起删
```

不会恢复原来的 /etc/mpd.conf 等备份（`.pre-mymusic`）—— 需要时手动 `cp` 回去。

## 8. 已验证范围

- 在 **Wyse 3040**（Debian 12 + 旧平台 4.262 底座）上长期跑：全部 UI 自测 90/90
- 在 **干净 Debian 12 minbase chroot** 里跑通 install.sh（apt 依赖能装齐，除可选 upmpdcli）
- 在 **systemd-nspawn 容器**（干净 Debian 12 + systemd）里跑通 install.sh --skip-deps：
  `systemctl enable --now mymusic` 生效 → mymusic / mpd / avahi-daemon / shairport-sync 全 active，
  wom-bt-autoconnect.timer active、wsdd active；容器内 `GET /api/setup` → {"needed": true}、
  `/api/state` 有数据、journal 显示 `mymusic listening on 0.0.0.0:8088`
  （容器无 /dev/snd → `/api/audio` 的 card 为 null，声卡探测/放音未在容器里验到）
- 还没有在第二台真实 x86（不同声卡 / 有/无线网 / 蓝牙）或完整 VM 上验证带声卡的安装与出声
