<div align="center">
  <img src="docs/screenshots/now.webp" alt="MyMusic 正在播放界面" width="820">
</div>

<h1 align="center">MyMusic · 我的音乐</h1>

<p align="center"><b>中文数播系统</b> —— 把一台 x86 小主机 / 瘦客户机，变成全家的音乐中枢。</p>

<p align="center">
  <a href="https://mymusic.bogole.com/">官网</a> ·
  <a href="https://mymusic.bogole.com/download.html">下载镜像</a> ·
  <a href="https://mymusic.bogole.com/guide.html">安装教程</a>
</p>

当前版本 **v0.9.1**（构建 R67，2026-12-30）· 测试版 · 许可证 **GPL-3.0-or-later**

---

## 这是什么

MyMusic 是一套面向 **x86 小主机** 的中文数播（数字音频播放器）系统：

- **纯 Python 标准库** 的 Web 控制台（`server.py`，约 5,100 行，无 pip 依赖），通过 TCP 控制 MPD
- **单文件前端**（`www/index.html`，内联 CSS/JS，无构建步骤）
- 一份可在 **Debian 12 x86_64** 上用的安装脚本（`install.sh`），装好后浏览器访问 `http://<IP>:8088`
- 另有可下载的 **USB 安装器镜像**（一条命令写 U 盘，安装向导为中文）

已经在 Dell Wyse 3040（Intel Atom x5-Z8350 / 2 GB / 16 GB eMMC）上实机验证。

## 与其它方案对比

| 方案 | 硬件 | 中文 | 本地曲库 | AirPlay / UPnP / 蓝牙 / SMB | 开源可改 |
|---|---|---|---|---|---|
| **MyMusic（本项目）** | 复用闲置 x86 小主机 / 瘦客户机 | ✅ 全中文（安装器 / 控制台 / 文档） | ✅ | ✅（视可选组件） | ✅ GPL-3.0 |
| 成品数播 | 专用整机 | 视产品 | ✅ | 视产品 | ❌ |
| NAS 音乐套件 | 已有 NAS | 视套件 | ✅ | 视套件 | 部分 |
| 树莓派 + 开源数播系统 | 另购树莓派及存储 | 多为英文 / 社区汉化 | ✅ | 视安装 | ✅ |

> ⚠️ 主观对比，仅供选型参考；请以各产品实际规格为准。

## 功能

- **黑胶唱片机式播放界面**、沉浸模式、封面动画、频谱律动
- **本地曲库**：按文件夹 / 艺术家 / 专辑浏览，搜索、队列、收藏、播放歌单（支持本地 / 远程筛选）
- **网络电台**：分类、搜索、收藏、自定义电台（Shoutcast 电台搜索可选；需设置环境变量 `MYMUSIC_SHOUTCAST_KEY` 自备 API key）
- **播放队列**：本地音乐队列与电台队列分开管理；随机 / 循环 / 单曲循环
- **多输出方式**：本机声卡（ALSA，softvol 音量）、蓝牙音箱、网页播放（浏览器出声）
- **投放协议**：AirPlay 接收、UPnP / DLNA、SMB 文件共享、WS-Discovery（取决于安装的可选组件）
- **存储空间管理**：多存储空间的新建 / 卸载 / 重新挂载 / 删除；NAS（SMB/CIFS）远程挂载与失效保护
- **网络 & 外设**：Wi-Fi 管理 / 热点、蓝牙配对与连接、USB 自动挂载
- **音效**：低音增强 / 人声清晰 / 高音明亮（alsaequal 十段均衡）+ 宽声场
- **其它**：网页访问密码（可选）、首次设置向导、全屏 / 手机适配、安卓 App（MyMusic 遥控）、
  关机 / 重启网页端状态提示与自动恢复

> 说明：AirPlay / UPnP / SMB / 蓝牙 / Wi-Fi 等功能依赖安装的可选系统组件与硬件；没有相应硬件时界面会自动隐藏或显示无设备。

## 系统要求

| | |
|---|---|
| 系统 | Debian 12 (bookworm) **x86_64**，systemd |
| 内存 / 磁盘 | 2 GB 内存，≥ 1 GB 空闲（安装约 200–400 MB） |
| 音频 | 至少一块 ALSA 声卡（板载 HDA、HDMI、USB DAC 均可）；没有声卡也能装，只是没声音 |
| 已验证设备 | Dell Wyse 3040（Intel Atom x5-Z8350 · 2 GB · 16 GB eMMC） |

详细要求与排查见 [INSTALL.md](INSTALL.md)。

## 硬件兼容性（实测）

| 设备 | 验证程度 | 备注 |
|---|---|---|
| Dell Wyse 3040（Atom x5-Z8350 · 2 GB · 16 GB eMMC） | ✅ 长期实机 | 声卡 cht-bsw-rt5672；日常使用验证 |
| Hyper-V 虚拟机（Gen2 UEFI） | ✅ 安装流程 | 安装器 / 启动流程验证（无真实声卡） |
| 其它 x86_64 小主机 / 瘦客户机 / 迷你主机 | ⚠️ 未逐一验证 | 欢迎反馈（附 `aplay -l`、`lspci`） |
| ARM / 树莓派等 | ❌ 不支持 | 镜像为 x86_64 |

> 没声卡也能装（只是没声音）；音频设备强相关，有板载 / USB DAC 的请反馈。

## 快速开始

### 方式 A：USB 安装镜像（推荐）

到 <https://mymusic.bogole.com/download.html> 下载当前版本镜像：

- `MyMusic-X86_64-0.9.1.img.zst` — 596,636,206 B
- SHA-256：`456e331ac7a2a52a8fc40a91d1676cbb36ec0a6724a1136960d5e561594e9b1c`
- 用 Rufus（DD 模式）写到 U 盘（≥ 8 GB），UEFI 启动 → 中文安装向导 → 装到内部硬盘 / eMMC

### 方式 B：在 Debian 12 上从源码安装

```bash
git clone https://github.com/LINFEI-FD/mymusic.git
cd mymusic
sudo ./install.sh
```

`install.sh` 会 apt 安装依赖（python3 / alsa-utils / mpd / mpc / avahi-daemon 等，另有一些可选组件），
把程序装到 `/opt/mymusic`、服务装到 systemd，然后打开 `http://<设备IP>:8088`。

常用选项：`--dry-run` / `--skip-deps` / `--no-start` / `--prefix DIR` / `--data DIR`，详见 [INSTALL.md](INSTALL.md)。

> 安装会替换已有 `/etc/mpd.conf`（自动备份为 `.pre-mymusic`）。安装前请确认你不需要原来的 MPD 配置。

## 目录结构

```text
mymusic/
├─ server.py             后端全部（HTTP API + MPD 客户端 + 系统管理）
├─ www/                  前端（index.html 单文件 + 图标 / manifest / sw.js）
├─ tools/                控制台信息、自检、镜像构建等脚本
├─ install.sh / uninstall.sh
├─ *.service / *.sh / *.rules / *.portable    systemd/udev/ALSA/MPD 配置模板
├─ PORTABILITY.md        可移植化设计说明（开发记录，较详细）
├─ INSTALL.md            安装 / 首次使用 / 排查
├─ SOURCE-OFFER.md       GPL 源码提供说明
├─ THIRD-PARTY-NOTICES.md + licenses/   第三方组件许可
├─ docs/screenshots/     README 用界面截图
└─ website/              官网静态站源码（同目录可单独部署）
```

## 架构一眼

```
浏览器 (www/index.html, 单文件)
        │  HTTP :8088  /api/*
        ▼
server.py  (Python 3 标准库, ThreadingHTTPServer)
        │  MPD 协议 TCP 127.0.0.1:6600
        ▼
       MPD  ──►  ALSA / 蓝牙 (bluealsa) / 网页音频流 (httpd)
```

所有数据都存在本机的 JSON 文件里（`/var/lib/mymusic/`、`/etc/mymusic/`），不需要数据库。

## 音频链路说明（本机声卡输出）

```
MPD (alsa output "mymusic")
  └─ pcm.mymusic → softvolume (plug) → mymusicSoftVol (softvol: SoftMaster, -50..0 dB)
       └─ postVolume (empty)  ← 其 slave 指向当前音效
            ├─ mymusicOutput   (plug) → mymusicHw (hw:card,device)   # 原声
            ├─ mymusicWide     (route, M/S 1.45 / -0.45) → mymusicOutput
            ├─ mymusicEqBass   (plug → equal / CAPS Eq10) → mymusicOutput
            ├─ mymusicEqVocal  （同上）
            └─ mymusicEqBright （同上）
```

- 音效切换：`POST /api/fx` 修改 `postVolume` 的 slave（并重新启用 ALSA 输出）
- EQ 预设：`/etc/mymusic/eq_bass.bin` / `eq_vocal.bin` / `eq_bright.bin`（840 B；控件 0–100 → −48…+24 dB）
- **不是 bit-perfect**：默认链路固定经过 `plug` + `softvol`（PCM 格式 / 采样率由 ALSA 协商）；
  音效会再经过 Eq10。UI 的 `audio` 字段显示 MPD 当前输出格式（如 `44100:24:2`）。
- **网页输出**：MPD `httpd` 输出（`:8890`，LAME MP3 192 kbps，48000:16:2 转码）→ 浏览器 `<audio>`；有损转码，不是无损。
- **蓝牙输出**：bluealsa（`womBluetooth`）→ 蓝牙音箱（SBC/AAC 等取决于设备）。
- 多房间（fifo）只是预留、默认关闭，不属于当前功能。

> 本项目**没有宣称 bit-perfect 输出**；需要独占 / 直通的用户请等后续版本。

## Docker 轻量版（Docker Compose）

除了整机镜像，也可以用 Docker 跑**核心服务**：网页控制台 + 本地曲库 + 网络电台 + 网页播放（MP3 192k 流）。
宿主相关的 WiFi / 蓝牙 / 存储管理 / 远程挂载 / 重启关机 / 音效等包含在整机版、**Docker 版不提供**（UI 自动隐藏）。

```bash
cp .env.example .env      # 改 MUSIC_PATH / DATA_PATH 为你的宿主路径
docker compose up -d --build
# 打开 http://<host>:8088
```

- 卷：`/music`（宿主音乐目录，ro）、`/data`（设置/收藏/队列/歌单/MPD 数据库）
- 端口：`8088` 网页控制台、`8890` 网页播放音频流（MPD httpd）
- 首次打开走首次设置向导（设用户名 + ≥8 位密码）；输出固定为网页播放
- 需要 Docker 20.10+（Compose v1.29+ 的 `docker-compose` 或 v2 的 `docker compose`）
- 实现：`MYMUSIC_DOCKER=1` + `Dockerfile` + `docker/entrypoint.sh` + `docker-compose.yml`

## 文档与许可

- [INSTALL.md](INSTALL.md) — 安装与环境
- [PORTABILITY.md](PORTABILITY.md) — 可移植化（声卡 / Wi-Fi / 蓝牙自动探测等）的设计记录
- [SOURCE-OFFER.md](SOURCE-OFFER.md) — GPL 源码提供
- [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) — 第三方组件与许可
- [CHANGELOG.md](CHANGELOG.md) — 版本更新摘要

本项目以 **GNU General Public License v3.0 or later** 发布，见 [LICENSE](LICENSE)。  
第三方组件（MPD、BlueALSA、shairport-sync、upmpdcli、Samba 等）各自遵循其原许可证，详见 `licenses/`。

## 非目标（Non-goals）

- 多房间同步（初期不做；代码里有 `multiroom` fifo 预留，默认关闭）
- 商业流媒体原生集成（Spotify / Tidal 等涉及授权）
- 全自动刮削（依赖外部 API，不稳定、易失效）

## 已知限制 & 免责声明

- **测试版**（v0.9.1）：请先备份数据；功能与接口仍可能变化。
- 仅支持 **Debian 12 x86_64（systemd）**；ARM 不支持。
- 根文件系统目前为**可读写**（尚未做只读根 + 配置分区分离）；误操作 / 断电可能损坏系统，请自行备份。
- 不提供 **bit-perfect** 认证；默认链路经过 softvol / plug。
- 网页控制台为 **HTTP 明文**（`:8088`）：首次向导强制设置用户名 + ≥ 8 位密码；**不要直接暴露公网**，外网请用 HTTPS 反代。
- **SMB 共享**：登录用户名固定为 `mymusic`，需在「设置 → 访问密码 → SMB 共享凭据」**单独设置独立密码**（≥ 8 位）；
  不设置则 SMB 不可用；**不再与网页登录密码同步**。
- 登录失败限速：5 分钟内失败 5 次 → 锁定 120 秒（按 IP）；会话 Cookie 30 天过期。
- 只有 Dell Wyse 3040 长期实机验证；其它硬件欢迎反馈。

## 后续计划（Roadmap，按 issue 热度）

- 休眠唤醒音频恢复
- 中文标签编码 / 刮削兜底
- 日志 Web 查看器
- 配置版本迁移
- 蓝牙可选组件
- AirPlay 延迟可调

## 反馈

- GitHub Issues（如果这个仓库已公开）
- 官网：<https://mymusic.bogole.com/> · 邮箱：790467208@qq.com
- 欢迎试用并反馈问题、硬件兼容性报告与 PR。
