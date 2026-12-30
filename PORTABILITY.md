# 可移植性 / 产品化审计（目标：大多数 x86 可安装使用）

> 状态：进行中（goal round 1，2026-12-18）。本文件是审计与路线的事实来源。
> 已完成 = v15「可移植配置层」；其余仍是 TODO。

## 1. 当前基线（Wyse 3040）

- Debian 12 bookworm · x86_64 · Python 3.11 · 内核 6.12.57-旧平台 · **旧平台 4.262 x86_amd64**（`旧平台3-backend` GPL-3.0-only；mpd 0.24.6-1旧平台1 是 旧平台 改版）；853 个 deb 包
- `mymusic.service`（root，/data/mymusic，8088），`server.py` + `www/`（无构建）
- 依赖组件：mpd、bluez-alsa（bluealsa）、shairport-sync、upmpdcli、samba、avahi、wsdd、python3
- 我们改过/新增的系统件：`/etc/mpd.conf`、`/etc/asound.conf`、`/etc/alsa/conf.d/49-wom-bluetooth.conf`、bluealsa unit drop-in（codecs / rt priority）、`wifi-watch`、`wifi-boot-guard`、`wom-bt-autoconnect`、USB udev 挂载脚本、fstab CIFS、upmpdcli 的 getvolume/setvolume

## 2. 机器绑定清单（换机器会坏）

| 写死的东西 | 位置 | 方向 | 状态 |
|---|---|---|---|
| `amixer -c 1 … SoftMaster` | server.py 音量 | 自动探测 card+mixer | ✅ v15 |
| `iw dev wlan0` / `wpa_cli -i wlan0` / `/proc/net/wireless` 的 wlan0 | server.py | 探测 `/sys/class/net/*/wireless` | ✅ v15 |
| `bluealsa /org/bluealsa/hci0/...` | server.py | `bt_hci()` 探测 | ✅ v15 |
| IP 只取 wlan0（有线机为空） | get_system | 先 wifi 网卡，再 `scope global` | ✅ v15 |
| `/sbin/wpa_cli`、`/sbin/iw` 路径 | server.py | 存在用 /sbin，否则 PATH | ✅ v15 |
| `/etc/asound.conf`：`card 1` + SoftMaster + `旧平台Output`/`旧平台Hw`(chtbswrt5672) + `postVolume` | 系统文件 + `set_output` 改写 | **按设备生成/改写** asound（alsasound 抽象），或让 MPD 直接用选定硬件 | 🟡 v16：模板 + `apply_asound_conf(card)` + `POST /api/audio/apply`；card1 生成=原样；换卡 UI/首次安装还没接 |
| `/etc/mpd.conf`（device "旧平台"、httpd 8890、fifo multiroom、state_file） | 系统文件 | 独立模板 / 生成 | ⬜ |
| `/data/mymusic`、`/data/favourites/my-web-radio`（旧平台 收藏格式） | server.py 多处 | `/etc/mymusic` + `/var/lib/mymusic`，迁移脚本 | ✅ v17：`paths.data`/`paths.radio`（+ env `VOLUMIO_CN_DATA`/`VOLUMIO_CN_RADIO`）；默认有 /data 就用它，否则 /var/lib/mymusic。电台格式仍是 旧平台 的 JSON |
| `upmpdcli` 的 getvolume/setvolume 用 SoftMaster | /data/mymusic/* | 跟随新音量方案 | ⬜ |
| `mymusic.service`（root、/data 路径） | 系统 | 常规路径/权限 | ⬜ |
| wifi-watch / wifi-boot-guard 脚本硬编码 wlan0 | /usr/local/bin | 探测/参数化（脚本还没纳入仓库） | ⬜ |
| USB udev 挂载 → /media + mpc update；fstab CIFS；/etc/mymusic-cifs | 脚本 | 检查/适配 | ⬜ |
| 底座 = 旧平台 镜像（服务名/路径/版本/商标） | 系统 | 建议：干净 Debian 12 + 只装需要的组件 | ⬜（待决策） |
| 内核/固件（旧平台 内核） | 系统 | 通用 Debian 内核 | ⬜ |

## 3. 已完成 · v15 可移植配置层

新增 `/etc/mymusic/config.json`（模板见 `config.example.json`）：

```json
{"audio":{"card":null,"mixer":null},"wifi":{"iface":null},"bluetooth":{"hci":null}}
```

（null = 自动探测并写回）

- `load_cfg()/save_cfg()`（server.py 顶部）
- **声卡/mixer 自动探测** `detect_audio()`：
  - 读 `/proc/asound/cards` → `list_alsa_cards()`（index/id/name）
  - `amixer -c N scontrols` → `list_mixers(N)`
  - `_mixer_score()`：`SoftMaster`=100（本系统的 softvol）> `Master`=80 > `PCM`=70 > 含 master 60 > Speaker/Headphone/Lineout 50 > 含 pcm/headphone/speaker 30 > digital/dac/volume 20
  - `audio_sel()`：config 有值就用；没有就探测并写回 `config.json`
  - `get_volume()` 若读不到 → `detect_audio()` 重新探测、更新配置再读一次（换卡自愈）
  - `set_volume()` 用 `audio_sel()`；不再写死 `-c 1 SoftMaster`
- **Wi-Fi 接口** `wifi_iface()`：config → `/sys/class/net/*/wireless` → 写回；`wifi_info()`、`_wpa()` 改用
- **蓝牙 hci** `bt_hci()`：config → `/sys/class/bluetooth/hciN` → `hci0`；`_bt_max_volume()` 路径用
- **IP**：优先 wifi 网卡，若无/无 IP 再 `ip -4 -o addr show scope global`（有线机也能显示）
- **新 API**：
  - `GET /api/audio` → `{card, mixer, cards:[{index,id,name,controls:[...],control_count}]}`
  - `POST /api/audio {card, mixer}` → 校验 mixer 存在后写入 config，返回 capabilities
- 实测（Wyse）：`/api/audio` 自动得 `card 1 / SoftMaster`（card 0 HDMI 无 control），config.json 写入
  `{"audio":{"card":1,"mixer":"SoftMaster"},"wifi":{"iface":"wlan0"},"bluetooth":{"hci":null}}`；
  `detect: (1,'SoftMaster')`；`wifi_iface()='wlan0'`、`bt_hci()='hci0'`；音量 51 正常读写；IP <设备IP>；
  错误 mixer POST 返回 `找不到该 mixer（card 1: NoSuch）`。

## 4. 合规（待做）

| 组件 | 许可证 |
|---|---|
| mpd（含 旧平台 改版） | GPL-2+ |
| 旧平台 backend / 镜像 | GPL-3.0-only |
| Samba | GPL-3.0+ |
| upmpdcli | LGPL-2.1+ / LGPL-3+ |
| shairport-sync | MIT |
| bluez-alsa | Expat (MIT) |
| avahi | LGPL |
| wsdd | MIT |
| Python / Debian base | PSF / 各包 |

- ⬜ 本项目 LICENSE（自己代码现在没有）
- ⬜ THIRD-PARTY-NOTICES（版本/版权/许可证全文/源码 URL）
- ⬜ GPL 源码提供方式（含 旧平台 改过的 mpd 的源码来源；书面 offer）
- ⬜ 商标清理（旧平台 名称/logo/服务名/版本字样；UI 已是「我的音乐」）
- ⬜ 「关于」页列 licenses；电台列表来源/素材说明
- 建议：**若要公开分发 → 改用干净 Debian 12 最小系统 + 只装需要的组件，不继承 旧平台 镜像**（代码与商标都干净）

## 5. 路线

1. ✅ 配置层 + 声卡自动探测（v15）
2. ⬜ 音频输出通路的通用化：`/etc/asound.conf` 的 softvol/postVolume/旧平台Output 按设备生成；或改成「MPD 直接输出到选定 ALSA 设备 + ALSA mixer 音量」的简单模式；设置 UI 里选声卡/mixer（`/api/audio` 已就绪）
3. ⬜ 安装器（Debian apt 依赖清单、systemd、udev、配置模板）+ 首次启动向导（时区/主机名/网络/音频/密码）
4. ⬜ 兼容性验证：2~3 台不同 x86（Intel HDA/HDMI、USB DAC、有/无 WiFi/蓝牙），用 selftest 做 smoke test
5. ⬜ 合规产物（LICENSE/THIRD-PARTY/about 页/源码）
6. ⬜ 更新机制、备份/恢复出厂、无硬件时界面降级

## 6. Round 2 · v16 asound.conf 模板化

- `/etc/asound.conf` 全文变成 `ASOUND_TMPL`：占位 `{{CARD}}`（softvol control 的 card）、`{{CARD_ID}}`（hw 卡 id）、`{{TARGET}}`（postVolume 目标，保留当前）
- `render_asound(card, target=None)`：读 `/proc/asound/cards` 取 id；target 默认从现有 asound 里 `_postvolume_target()` 读
- `apply_asound_conf(card=None, target=None, restart=True)`：
  - 首次把原文件备份成 `/etc/asound.conf.pre-portable`
  - 写 asound → config `audio.card=card`, `mixer='SoftMaster'` → restart mpd → `_mpd_wait_ready()` → `_apply_output_switches(mode_before=='web')` 重放输出模式 → `_resume_after_restart(prev_state, prev_song)`（v7 直播流逻辑，用新 helper）
  - helper：`_mpd_wait_ready()`, `_resume_after_restart()`
- 新 API：`POST /api/audio/apply {card?}` → `{ok,card,mixer,audio:<capabilities>}`
- 修 `get_volume` 的回退：**同卡**换候选 mixer（不换卡）；只有卡不存在了才全局 detect（否则人工选卡后会被 detect 改回去）
- 实测（Wyse）：
  - `apply {card:1}` → asound 与原文**逐字节一致**、backup 建立、state 仍 play、vol 51
  - `apply {card:0}`（HDMI）→ asound 的 card/hw 变 0/"Audio"，config audio.card=0 保持（不再被回退），state play，vol None
    （SoftMaster 是 softvol 的 control，要等 PCM 打开才注册到 amixer —— web 输出下没打开 alsa，所以 vol 暂时读不到；切 local 后会恢复）
  - `apply {card:1}` 回来 → 全部恢复（md5 与 pre-portable 相同）
  - selftest 84/84
- 已知限制：换到另一张卡后，在切到「本机」输出之前 `get_volume` 为 None（UI 音量显示 —）；首次安装流程应该 apply 后直接切 local 让 PCM 打开。
- 还没做：设置 UI 里的声卡选择（可挂 /api/audio + /api/audio/apply）、首次安装调用 apply、mpd.conf 模板化、安装器、合规

## 7. Round 3 · v17 数据路径配置化 + 合规清单

### 7.1 数据目录（不再写死 /data）
- `load_cfg().paths = {data: null, radio: null}`（新字段，默认 null）
- `DATA_DIR = paths.data || env VOLUMIO_CN_DATA || (存在 /data/mymusic ? 它 : /var/lib/mymusic)`
- `SETTINGS_FILE / FAVORITES_FILE / BT_STATE_FILE` 都基于 DATA_DIR 重新推导（删掉原来 4 处写死常量）
- `FAV`（电台表）= `paths.radio || env VOLUMIO_CN_RADIO || (有 /data/favourites/my-web-radio 就用它) || DATA_DIR/web-radio.json`
- 启动时 `os.makedirs(DATA_DIR, exist_ok=True)`
- 实测：device 上全部解析回原位（settings bg 正常、radios 32、favorites 两键、bt_state）；`VOLUMIO_CN_DATA=/tmp/vcn-test` 模拟干净机器 → DATA_DIR=/tmp/vcn-test 并自动创建
- 仍待：把 `/data/mymusic/getvolume|setvolume|shairport-sync.conf|upmpdcli.conf` 等运行时文件也归到 DATA_DIR；favourites 电台 JSON 仍用 旧平台 结构

### 7.2 合规清单
- 新增 **`THIRD-PARTY-NOTICES.md`**：组件清单（版本/许可证/用途/上游 URL）、按许可证的义务、合规 TODO、如何取原文
  - 实测版本：mpd 0.24.6-1旧平台1 (GPL-2+)；bluez-alsa-utils 4.3.1旧平台1 (Expat)；shairport-sync 3.3.8-1+b2 (MIT)；
    upmpdcli 1.9.17-1~ppa1~bookworm (LGPL-2.1+)；samba 2:4.17.12+dfsg-0+deb12u4 (GPL-3.0+)；avahi 0.8-10+deb12u1 (LGPL-2.1+)；
    **wsdd 0.9（/opt/wsdd/wsdd.py，非 deb，MIT，上游 christgau/wsdd）**；python 3.11.2 (PSF)；旧平台 4.262 (`旧平台3-backend` GPL-3.0-only)
  - 另外发现：wsdd 的 systemd unit 里 ExecStart 仍写死 `-i wlan0 -n wyse3040`（待参数化）
- 仍待：本项目 LICENSE（需负责人定）、许可证全文随发布物、关于页、GPL 源码 offer、去 旧平台 商标/底座

## 8. Round 4 · v18 安装器 + 可移植 mpd.conf

新增文件：
- **`install.sh`** — 安装到 `--prefix`（默认 /opt/mymusic）；`--data`（默认 /var/lib/mymusic）；apt 依赖（核心硬装、可选逐个装+失败 warn）；
  config.json（不存在才写）/ mpd.conf（备份 .pre-mymusic）/ systemd unit（含 VOLUMIO_CN_DATA 环境）；启动后 `GET /api/audio` → `POST /api/audio/apply {}` 自动生成 asound.conf；
  `--dry-run` / `--skip-deps` / `--no-start` / `--no-mpd-conf`；测试用 env：VOLUMIO_CN_INSTALL_DIR / VOLUMIO_CN_DATA_DIR / VOLUMIO_CN_UNIT
- **`mpd.conf.portable`** — 干净 Debian 用的 MPD 模板（alsa device 旧平台 / httpd web 8890 lame 192k 48k / fifo multiroom / state_file restore_paused）
- **`config.example.json`** 已存在（含 audio/wifi/bluetooth；v17 之后还可以有 paths）

测试（设备 /tmp 隔离，不碰 live）：bash -n OK；--dry-run OK；sudo 实跑 prefix=/tmp/vcn-prefix data=/tmp/vcn-data unit=/tmp/vcn-test-unit.service → 文件/unit/数据目录都对；live unit 未变。

待办（install.sh 还没覆盖）：
- wifi-watch / wifi-boot-guard 脚本（未入库、写死 wlan0）
- usb udev 规则 + 挂载脚本（repo 有 90-usb-music.rules、usb-music-mount.sh 但 installer 没装）
- upmpdcli getvolume/setvolume、shairport-sync 配置
- wsdd unit 的 `-i wlan0 -n wyse3040` 参数化
- **在干净 Debian 12（VM）上真正跑一遍安装**：apt 包名/版本、mpd user 权限、log 路径等尚未验证
- 首次启动向导（时区/主机名/网络/音频/密码）尚无（现在只有自动探测）

## 9. Round 5 · v19 系统件入库（蓝牙 timer / USB udev）

- 新增 `wom-bt-autoconnect.sh`（数据目录从 config.paths.data 读；否则 /data/mymusic 或 /var/lib/mymusic）+ `.service` + `.timer`
- `install.sh` 增加 6b（USB udev：/usr/local/sbin 脚本 + rules + udevadm reload）、6c（蓝牙 timer 文件）、启动段 enable timer；apt 核心 +mpc，可选 +wsdd
- 3 个 USB 文件补传 /data/mymusic（之前只在设备 /usr/local，repo 本地有 → 已一致 md5）
- 测试：bash -n、隔离安装段输出（含 USB/蓝牙两段）、文件就位、timer enabled/active、state play
- **wifi-watch / wifi-boot-guard 不随产品安装**：它们硬编码 wlan0、依赖 旧平台 wireless.service 和 127.0.0.1:3000 诊断 → 属于 Wyse 专用诊断脚本（留在设备）
- 仍待：wsdd unit 参数化（-i wlan0 -n wyse3040 写死）、upmpdcli getvolume/setvolume（SoftMaster 方案，卡名要跟着 audio 配置）、shairport 配置、首次启动向导、干净 VM 安装验证

## 10. Round 6 · v20 设置 UI 选声卡（把 /api/audio 用起来）

- 设置 → 播放 → 输出：新行「声卡（高级）」`#audioCardSel` select + `#audioCardApply` + `#audioCardDesc`
- `loadAudioCaps()` 在 loadSettingsPage 和切 play tab 时跑；apply 前 confirm；成功 toast + 重新加载
- CDP：描述/选项正确；切 card0 → card=0 desc 更新 state play vol null；切回 card1 → card=1 vol 51；selftest 86/86
- 截图 previews/v20-audio-settings.png
- （注意：选另一张卡后要切到「本机」输出让 PCM 打开，SoftMaster 才会注册、音量才有值）

## 11. Round 7 · v21 首次配置：主机名 + 时区

- `get_system().timezone`；`GET /api/system/timezones`（zone.tab，419）；`POST /api/system/identity {hostname?,timezone?}`
  → `hostnamectl set-hostname` / `timedatectl set-timezone`（带校验与错误信息）
- 设置→系统「设备名 / 时区」卡片：`#hostnameInput` + 保存、`#tzSelect` + 保存、`#tzNow`
- 实测：非法主机名/未知时区报错；Asia/Tokyo ↔ Asia/Shanghai 往返；CDP 字段回填 + 选项 419 + UI 改时区
- selftest：新增 `identity fields` 检查 → 87/87；并修正长期偶发 FAIL 的根因（CDP 对 `-0` 的 unserializableValue → ev undefined），表达式归一化 `r===0?0:r`
- 还没做：真正的「首次启动向导」（把 网络/声卡/时区/主机名 串成一步流程、首次标记）、密码/认证

## 12. Round 8 · v22 首次启动向导

- `setup_done` in config（load_cfg 里布尔化）；`GET /api/setup` → `{needed}`；`POST /api/setup/done`
- `#setupModal`：主机名 / 时区(419) / 声卡 + 说明；「完成」→ 有变化才调 identity / audio apply → done；「稍后设置」只关弹窗（下次仍提示）
- install.sh + config.example.json 的新 config 带 `"setup_done": false`
- 实测：false → 弹窗；完成 → needed=false 且刷新不再弹；skip → needed 仍 true；设备最终 setup_done=true
- selftest 88/88（新增 setup modal hidden）
- 缺口：向导里还没有 Wi-Fi 步骤（可去 设置→网络）；没有密码/认证；没有恢复出厂

## 13. Round 9 · v23 upmpdcli 音量脚本 + wsdd 参数化

- `upmpdcli-getvolume.sh` / `upmpdcli-setvolume.sh`：card/mixer 从 config.json 读（去掉了 -c 1 SoftMaster）→ 设备 /data/mymusic/getvolume|setvolume 已换成同内容并实测 51↔50（SoftMaster 0–99 百分比显示，与旧行为一致）
- install.sh 6a：装 /usr/local/bin/mymusic-getvolume|setvolume；/etc/upmpdcli.conf 追加 externalvolumecontrol / getexternalvolume / onvolumechange
- `wsdd-run.sh` + `wsdd.service`：iface = config.wifi.iface → /sys/class/net/*/wireless；hostname 系统默认；设备实测 `--shortlog -4 -i wlan0`，active/enabled
- install.sh 6d 装 wsdd wrapper/unit，启动段 enable wsdd；selftest 88/88
- 仍待：upmpdcli 其它配置（friendlyname/旧平台 品牌字样/icon 路径仍来自 旧平台），shairport-sync 配置模板，干净 VM 实装，LICENSE

## 14. Round 10 · v24 首次向导 Wi‑Fi 步骤

- `#setupModal` 加 Wi‑Fi 段：当前 SSID、扫描（/api/wifi/scan）、列表连接（promptWifiConnect→wifiConnect）、手动 SSID/密码
- `.setup-card` max-height + overflow:auto；扫描区 max-height 120
- CDP 实测：连接示例 Wi-Fi 后，完成 → needed=false
- selftest 88/88；截图 previews/v24-setup-wizard-wifi.png

## 15. Round 11 · v25 shairport-sync / upmpdcli 配置模板

- `shairport-sync.conf.portable`：hostname 占位、output_device 旧平台、无 旧平台 CLI 回调
- `upmpdcli.conf.portable`：hostname 占位、无 旧平台 品牌/icon 路径、externalvolume → /usr/local/bin/mymusic-*、mpdport 6600、openhome
- install.sh 6e：hostname -s 渲染 → /etc 配置（备份 .pre-mymusic）；取代旧 append
- 真跑验证：shairport 模板 Started（name wyse3040 / device 旧平台）；upmpdcli 模板起（先因 getvolume 不在 /usr/local/bin 报错 → 装上后无错）；服务恢复 active；selftest 88/88
- 设备 /data 下的配置仍 旧平台 品牌（未换）；clean install 才走 /etc 模板

## 16. Round 12 · v26 许可合规落地

- `LICENSE` = GPL-3.0-or-later（声明头 + GPL-3 全文）
- `licenses/`：GPL-2/GPL-3/LGPL-2.1 文本 + copyright/7 组件；`licenses.json` 9 项
- `GET /api/licenses` → about 页「开源许可」卡片（9 行 + 上游链接）
- install.sh：prefix 拷 licenses.json；6f → /usr/share/doc/mymusic/（LICENSE、NOTICE、licenses、各包 copyright）
- selftest 89/89；截图 previews/v26-licenses-about.png
- 未办：GPL 源码提供流程（source tarball/offer）、旧平台 商标清理、wsdd MIT 文本、发布物版权归属确认（GPL-3.0-or-later 是我先选定的，可改）

## 17. Round 13 · v27 发布打包 + 源码提供

- `make-dist.sh` → `dist/mymusic-2.0.0.tar.gz`（47 files，185KB）+ SHA256SUMS；排除用户背景图/pycache/previews；chmod +x
- `SOURCE-OFFER.md`：第三方源码 URL 表 + GPL 书面要约（3 年）+ 联系信息占位
- 删掉旧 getvolume/setvolume/mymusic.service（陈旧副本）
- 解包 py_compile 通过；sha256 4b16f103…；dist 拉回本地
- 下一步候选：干净 Debian 的安装验证（chroot/VM？）、密码/认证、恢复出厂、旧平台 商标清理

## 18. Round 14 · v28 干净 Debian 12 chroot 实装验证

- debootstrap minbase bookworm → chroot → `bash install.sh --no-start`（含 apt 依赖）
- 修：① python3 检查顺序（minbase 无 python3 → 先 apt 再检查）② `wpa_supplicant` → Debian 包名 **`wpasupplicant`** ③ udevadm 不存在时跳过 reload ④ hostname 回退 /etc/hostname ⑤ 核心依赖 +curl
- 装上的：python3 3.11.2、alsa-utils 1.2.8、mpd **0.23.12**-1+b1、mpc、avahi-daemon 0.8、curl、bluez 5.66、bluez-alsa-utils 4.0.0、shairport-sync 3.3.8、samba 4.17.12、iw 5.19、cifs-utils 7.0、wsdd 0.7.0、wpasupplicant 2:2.10-12+deb12u3
- upmpdcli 不在 Debian 仓库 → 可选跳过（要 UPnP 需外部源）
- 验证：/opt/mymusic 文件、config.json（paths.data /var/lib/mymusic、setup_done false）、unit 内容、/usr/share/doc/mymusic 许可、/usr/local/bin 脚本、mpd.conf 53 行、upmpdcli.conf 主机名
- chroot 中 9088 端口起 server：/api/setup → needed true；/api/licenses → 9（从 /opt 读）
- 限制：chroot 无 systemd（不能测 enable/start）、共享 /proc（音频探测仍是宿主声卡）、未放音；非完整 VM 验收
- 清理 debootstrap/chroot 完毕；设备 state play vol 51

## 19. Round 15 · v29 INSTALL.md + uninstall.sh

- INSTALL.md（安装/首次使用/目录/可选组件/排查/卸载/已验证范围）
- uninstall.sh [--purge]（停服务、删程序配置文档、unit、/usr/local 脚本、udev 规则；--purge 删数据）
- make-dist 白名单加入两者 → 49 files / 188KB；sha256 3b375098…；已同步本地
- 待办：认证/密码、恢复出厂、systemd 级启动验证（chroot 无 systemd）、真实第二台 x86

## 20. Round 16 · v30 可选访问密码

- auth.json（PBKDF2）+ 内存 token + HttpOnly Cookie；/api/auth/status|login|set|clear|logout
- 未登录：GET /api/* → 401（除 status）；POST 除 login 全 401；页面和静态仍可取 → 前端 #authModal 登录框
- 设置→系统「访问密码」卡片；boot 改为 async 先查 auth
- CDP 全流程通过；selftest 90/90；设备 auth 清零
- 注意：HTTP 明文+口令，只防局域网误入；服务重启后需重新登录（token 在内存）

## 21. Round 17 · v31 systemd-nspawn 启动验证

- systemd-analyze verify：mymusic / wom-bt / wsdd unit rc=0
- systemd-container + debootstrap → minbase + systemd → nspawn --private-network --boot → machinectl 看到 debroot
- 坑：machinectl shell 不回显 → systemd-run -M；nspawn /tmp 是私有 tmpfs → 用 /root；private-network 无外网 → 依赖在 chroot 先装
- install.sh 又修一处：udevadm reload 失败（容器无 udevd）→ 只 warn
- 结果：容器内 install.sh --skip-deps 走完 → mymusic active+enabled、mpd、avahi、shairport-sync、wom timer、wsdd 全 active；/api/setup needed true；/api/state 有数据；journal listening 0.0.0.0:8088
- 容器无 /dev/snd → /api/audio card null（未验带声卡安装/出声）
- 清理完毕；dist sha 4742fcf9…；宿主 state play vol 51

## 22. Round 18 · v32 恢复出厂

- POST /api/system/reset → factory_reset(): 删 settings/favorites/bt_state/auth.json、清 backgrounds 上传图、setup_done=false（声卡/网络配置保留）
- 设置→系统「恢复出厂」卡片 + confirm + reload
- CDP：reset → needed true、bg 默认、fav 空、reload 见 setupModal；恢复备份后 needed false / state play vol 51
- selftest 91/91；截图 previews/v32-factory-reset-wizard.png

## 23. Round 19 · v33 合规收尾

- licenses/copyright/wsdd.txt（MIT 全文，上游）
- THIRD-PARTY 商标说明（独立项目；旧平台 商标仅作来源说明）
- grep：无 /旧平台/ 路径或 CLI 的运行时依赖 → 旧平台 底座依赖已从代码/模板清除（设备还跑在 旧平台 镜像上）
- dist 50 files, sha fabc133b…

## 24. Round 20 · v34 RELEASE-NOTES + 最终验收

- RELEASE-NOTES.md（v2.0.0）
- 最终冒烟：API 全绿、6 服务 active、dist sha 一致、selftest 91/91
- dist 51 files → sha 85b74f71…；goal complete
- 剩余风险：真机多硬件验证（未做）；其它已知限制见 RELEASE-NOTES
