<div align="center">
  <img src="docs/screenshots/now.webp" alt="MyMusic 正在播放界面" width="820">
</div>

# MyMusic · 我的音乐

把一台闲置的 x86 小主机变成全家人都能用的音乐播放器。

MyMusic 自带中文网页界面：手机或电脑浏览器打开就能选歌、听电台、调音量；电视或旧显示器接上小主机，就是一台唱片机样子的播放器。底层用 MPD 播放，所以本地曲库、网络电台、AirPlay、UPnP/DLNA、蓝牙音箱和 SMB 共享都能用。

[官网](https://mymusic.bogole.com/) · [下载](https://mymusic.bogole.com/download.html) · 当前版本 **v0.9.1**（2026-12-31，构建 R69）· 许可证 GPL-3.0-or-later

## 能做什么

- 唱片机式播放界面、沉浸模式、封面和频谱动画
- 本地曲库：按文件夹 / 歌手 / 专辑浏览，搜索、队列、收藏、播放歌单
- 网络电台：分类、搜索、收藏，也可以添加自己的电台
- 多种出声方式：本机声卡、蓝牙音箱、浏览器播放
- 隔空投送：AirPlay、UPnP/DLNA、SMB 文件共享
- 音频输出：SoftMaster 音量、低音增强 / 人声清晰 / 高音明亮 / 宽声场，以及 bit-perfect 直通（实验）
- 其他：网页访问密码、首次设置向导、手机适配、安卓遥控 App、开关机网页提示

> AirPlay / UPnP / 蓝牙 / Wi-Fi 这些能力需要安装对应的系统组件和硬件；没有硬件时界面会自动隐藏或不显示。

## 需要什么

- Debian 12 x86_64，systemd
- 2 GB 内存，1 GB 以上空闲磁盘
- 一块 ALSA 声卡（没有声卡也能装，只是没声音）
- Dell Wyse 3040 已长期实机验证；Hyper-V 虚拟机验证过安装流程；其它 x86_64 小主机欢迎反馈
- 树莓派等 ARM 设备不支持

更详细的安装、首次使用和排查见 [docs/INSTALL.md](docs/INSTALL.md)。

## 开始使用

### 方式一：USB 安装镜像（推荐）

到 <https://mymusic.bogole.com/download.html> 下载镜像：

- `MyMusic-X86_64-0.9.1.img.zst` —— 1,302,922,919 字节
- SHA-256：`f060a5b0f7a19df1799970148a567f6da617423565b7666cabb1810d136b7ba1`
- 解压后的 `.img`：15,758,000,128 字节（约 14.68 GiB），SHA-256 `f46a430867d8dd0c00ffd627614d5314a8b6c7befead5be681e42f24ed9a0dc4`

用 Rufus（DD 模式）写到 16 GB 以上（建议 32 GB）的 U 盘，UEFI 启动后按中文向导安装即可。

### 方式二：Debian 12 上从源码安装

```bash
git clone https://github.com/LINFEI-FD/mymusic.git
cd mymusic
sudo ./install.sh
```

脚本会安装依赖并把程序部署到 `/opt/mymusic`，然后打开 `http://<设备IP>:8088` 按向导设置。会替换已有 `/etc/mpd.conf`（旧文件备份为 `.pre-mymusic`）。

常用选项：`--dry-run`、`--skip-deps`、`--no-start`、`--prefix DIR`、`--data DIR`。完整说明在 [docs/INSTALL.md](docs/INSTALL.md)。

## Docker 轻量版（Docker Compose）

想在 NAS 的 Docker 里先试试，可以用这个版本。它只包含核心听歌功能：网页控制台、本地曲库、网络电台、队列 / 歌单和网页播放。声卡、音效、WiFi、蓝牙、存储管理和开关机不包含在内（界面会自动隐藏）。

```bash
cp .env.example .env    # 把 MUSIC_PATH / DATA_PATH 改成你的路径
docker compose up -d --build
# 打开 http://<主机IP>:8088
```

- `/music` 放音乐（只读），`/data` 存设置、收藏、队列和歌单
- 端口 `8088` 是网页控制台，`8890` 是网页播放的音频流
- 第一次打开按向导设置用户名和密码（至少 8 位）

## 目录说明

```
server.py            后端（纯 Python 标准库）
www/                 网页控制台（单文件前端 + 图标）
system/              systemd 服务、ALSA / MPD / 蓝牙 / 网络等系统配置与脚本
docs/                安装文档、许可说明、截图
licenses/            第三方组件的许可证
docker/              Docker 轻量版的入口脚本
Dockerfile、docker-compose.yml
install.sh / uninstall.sh
```

## 音频链路

本机声卡默认走这样一条路：

```
MPD → mymusic → softvolume(plug) → mymusicSoftVol(SoftMaster 音量)
    → postVolume → 音效链（可选）→ mymusicOutput(plug) → 硬件
```

- 音效：`原声 / 低音增强 / 人声清晰 / 高音明亮 / 宽声场`
- bit-perfect 直通（设置 → 播放 里开启）：MPD 直接输出到硬件，绕过音量与音效；这时音量要用功放控制。只有文件格式与声卡完全匹配时才是真正的 bit-perfect，不匹配会播放失败
- 网页播放是 MPD httpd 流（MP3 192k，有损）
- 蓝牙通过 bluealsa 输出
- 默认链路经过 `plug` 与 `softvol`，**不是 bit-perfect**

## 已知限制

- 这是 **测试版**，请先备份重要数据
- 目前只有 Debian 12 x86_64（systemd）；ARM 不支持
- 网页控制台是 HTTP 明文（8088）：请只在局域网使用；公网请加 HTTPS 反向代理
- 网页登录密码至少 8 位；登录失败 5 次锁 120 秒
- SMB 共享的登录用户名固定是 `mymusic`，密码在「设置 → 访问密码 → SMB 共享凭据」单独设置，不与网页密码共用
- root 文件系统是只读的 overlayroot，配置写在独立分区 `MYMUSIC_CONF` 上
- 只有 Dell Wyse 3040 长期实机验证过，其它硬件欢迎反馈

## 不打算做

- 多房间同步
- 商业流媒体原生集成（Spotify / Tidal 等，涉及授权）
- 全自动刮削（依赖外部 API，不稳定）

## 参与

- 问题和建议：GitHub Issues
- 安全漏洞：请按 [SECURITY.md](SECURITY.md) 私下告知
- 参与开发：看 [CONTRIBUTING.md](CONTRIBUTING.md)
- 更新记录：[CHANGELOG.md](CHANGELOG.md)
- 许可：GPL-3.0-or-later；第三方组件见 [docs/THIRD-PARTY-NOTICES.md](docs/THIRD-PARTY-NOTICES.md)
