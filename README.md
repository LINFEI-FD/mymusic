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

当前版本 **v0.9.1**（构建 R65，2026-12-25）· 测试版 · 许可证 **GPL-3.0-or-later**

---

## 这是什么

MyMusic 是一套面向 **x86 小主机** 的中文数播（数字音频播放器）系统：

- **纯 Python 标准库** 的 Web 控制台（`server.py`，约 5,100 行，无 pip 依赖），通过 TCP 控制 MPD
- **单文件前端**（`www/index.html`，内联 CSS/JS，无构建步骤）
- 一份可在 **Debian 12 x86_64** 上用的安装脚本（`install.sh`），装好后浏览器访问 `http://<IP>:8088`
- 另有可下载的 **USB 安装器镜像**（一条命令写 U 盘，安装向导为中文）

已经在 Dell Wyse 3040（Intel Atom x5-Z8350 / 2 GB / 16 GB eMMC）上实机验证。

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

## 快速开始

### 方式 A：USB 安装镜像（推荐）

到 <https://mymusic.bogole.com/download.html> 下载当前版本镜像：

- `MyMusic-X86_64-0.9.1.img.zst` — 596,741,179 B
- SHA-256：`80b946d1fb936ff919957b547e9bf2ea94e10f80dd7079e2d95857d963eb5012`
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

## 文档与许可

- [INSTALL.md](INSTALL.md) — 安装与环境
- [PORTABILITY.md](PORTABILITY.md) — 可移植化（声卡 / Wi-Fi / 蓝牙自动探测等）的设计记录
- [SOURCE-OFFER.md](SOURCE-OFFER.md) — GPL 源码提供
- [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) — 第三方组件与许可
- [CHANGELOG.md](CHANGELOG.md) — 版本更新摘要

本项目以 **GNU General Public License v3.0 or later** 发布，见 [LICENSE](LICENSE)。  
第三方组件（MPD、BlueALSA、shairport-sync、upmpdcli、Samba 等）各自遵循其原许可证，详见 `licenses/`。

## 反馈

- GitHub Issues（如果这个仓库已公开）
- 官网：<https://mymusic.bogole.com/> · 邮箱：790467208@qq.com
- 欢迎试用并反馈问题、硬件兼容性报告与 PR。
