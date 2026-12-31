# 源码提供 · SOURCE OFFER

我的音乐 / mymusic 以 **GPL-3.0-or-later** 发布（见 `LICENSE`）。
本文件说明如何取得对应源码，以及面向 GPL/LGPL 组件的书面要约。

## 1. 我们自己的代码

本发行包（`mymusic-<版本>.tar.gz`）**本身就是完整源码**，没有编译步骤：

- `server.py`（Python 3 标准库）
- `www/`（index.html 单文件前端 + 静态资源）
- `install.sh`、`mpd.conf.portable`、`shairport-sync.conf.portable`、`upmpdcli.conf.portable`、`wom-bt-autoconnect.*`、`wsdd*`、`upmpdcli-*.sh`、`usb-music-*.sh`、`90-usb-music.rules` 等
- `licenses.json`、`licenses/`、`LICENSE`、`THIRD-PARTY-NOTICES.md`

源码与安装包同发；发布时附 `SHA256SUMS`。源代码仓库：<https://github.com/…>（发布时填写）。

## 2. 第三方组件的源码

| 组件 | 版本（实测） | 许可证 | 源码 / 获取方式 |
|---|---|---|---|
| MPD | 0.24.6-1旧平台1（旧平台 改版；Debian 12 原版为 0.24.6） | GPL-2+ | <https://www.musicpd.org/> ｜ Debian: `apt-get source mpd` ｜ <https://sources.debian.org/src/mpd/> |
| BlueALSA (bluez-alsa-utils) | 4.3.1旧平台1 | Expat (MIT) | <https://github.com/arkq/bluez-alsa> |
| shairport-sync | 3.3.8 | MIT | <https://github.com/mikebrady/shairport-sync> |
| upmpdcli | 1.9.17 | LGPL-2.1+ | <https://www.lesbonscomptes.com/upmpdcli/> |
| Samba | 4.17.12 | GPL-3.0+ | <https://www.samba.org/> ｜ `apt-get source samba` |
| Avahi | 0.8 | LGPL-2.1+ | <https://avahi.org/> ｜ `apt-get source avahi` |
| wsdd | 0.9 | MIT | <https://github.com/christgau/wsdd> |
| Python | 3.11 | PSF-2.0 | <https://www.python.org/> |
| Debian base system | 12 bookworm | 各包 | <https://www.debian.org/> · <https://sources.debian.org/> |
| 旧平台（若仍基于其镜像） | 4.262 x86_amd64 | GPL-3.0-only | <https://旧平台.com/>（其源码仓库 / 构建脚本） |

Debian 包对应源码可在装有 `deb-src` 源时用 `apt-get source <包名>` 取得；
各组件许可证原文见 `licenses/` 与 `/usr/share/doc/mymusic/licenses/`。

## 3. 书面要约（GPL 合规）

适用于本发行物中的 GPL-2+ / GPL-3+ / LGPL-2.1+ 组件（见上表）。

> 任何第三方可在收到本软件之日起**三年内**，联系分发者索取本发行所对应组件的完整对应源码
> （含修改、构建与安装所需的脚本、接口定义等）。我们将提供 GPL 所要求的源码，收取的费用
> 不超过实际执行源码分发的成本（通常为空，随网络下载）。
>
> For any GPL/LGPL-covered component distributed with this software, the distributor offers,
> valid for at least three years from the date of distribution, to give any third party the
> complete corresponding source code for those components on request, at no more than the
> actual cost of distribution.

**分发者联系信息**（发布时填写）：`<开发者邮箱 / 发布页面 URL>`

## 4. 备注

- 若最终发布采用「干净 Debian 12 + 本安装包（不含 旧平台 镜像）」，则无需提供 旧平台 的源码/商标；
  但仍需履行 MPD / Samba 等 GPL 组件的源码义务。
- 若继续基于 旧平台 4.262 镜像分发：旧平台 为 GPL-3.0-only，需要提供完整对应源码，
  且不得使用其名称/商标作为本产品名。
- 本文件由项目自动生成，发布前请补上第 1/3 节的联系信息与仓库地址。
