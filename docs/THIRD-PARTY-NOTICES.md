# 第三方组件与开源许可 · THIRD-PARTY NOTICES

「我的音乐」是一个独立的开源项目。本文件列出运行所需第三方组件、许可证与义务。
实际安装版本请以「设置 → 关于 → 开源许可」为准（该列表动态读取本机 dpkg 版本）；
各许可证全文与各包 copyright 见 `licenses/` 与 `/usr/share/doc/mymusic/licenses/`。

## 组件清单

| 组件 | 许可证 | 用途 | 上游 |
|---|---|---|---|
| MPD | GPL-2+ | 播放守护进程 | https://www.musicpd.org/ |
| BlueALSA (bluez-alsa-utils) | Expat (MIT) | 蓝牙 A2DP 输出 | https://github.com/arkq/bluez-alsa |
| shairport-sync | MIT | AirPlay 接收 | https://github.com/mikebrady/shairport-sync |
| upmpdcli | LGPL-2.1+ | UPnP/DLNA 渲染器（可选） | https://www.lesbonscomptes.com/upmpdcli/ |
| Samba | GPL-3.0+ | SMB 文件共享 | https://www.samba.org/ |
| Avahi | LGPL-2.1+ | mDNS/Bonjour | https://avahi.org/ |
| wsdd | MIT | Windows WS-Discovery | https://github.com/christgau/wsdd |
| Python | PSF-2.0 | 后端运行时 | https://www.python.org/ |
| Debian base system | 各包不同（`/usr/share/doc/<pkg>/copyright`） | 基础系统 | https://www.debian.org/ |

其它通过 apt 安装的库（alsa-utils、wpasupplicant、iw、cifs-utils、mpc、curl 等）同样
遵循各自 Debian 包的许可证。

## 义务清单（按许可证）

- **GPL-2+（MPD）**：分发二进制需附对应源码或书面要约（有效期≥3 年的 offer）。
- **GPL-3.0+（Samba）**：同上（源码 + 许可证文本，不得附加额外限制）。
- **LGPL-2.1+（upmpdcli、Avahi）**：附许可证文本；允许替换/重新链接（动态链接即可）；提供源码获取途径。
- **MIT / Expat（shairport-sync、bluez-alsa、wsdd）**：保留版权声明 + 许可文本。
- **PSF（Python）**：保留 Python 的许可文本。
- **Debian base**：各包 copyright 在 `/usr/share/doc/<pkg>/copyright`。

## 合规状态

- [x] 本项目 LICENSE：GPL-3.0-or-later
- [x] `licenses/`：GPL-2 / GPL-3 / LGPL-2.1 全文 + 各组件 copyright（含 wsdd MIT 全文）
- [x] `install.sh` 把 LICENSE、本文件、licenses/ 装到 `/usr/share/doc/mymusic/`
- [x] 「关于」页「开源许可」卡片：版本动态读 dpkg（未安装显示 `未安装`）
- [x] `SOURCE-OFFER.md`：GPL 3 年书面要约 + 第三方源码 URL
- [x] 代码/服务名/路径已无第三方品牌的字样（`mymusic` / 我的音乐）
