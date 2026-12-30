# MyMusic 官网（静态站）

MyMusic 的官方网站：纯静态 HTML/CSS/JS，无需数据库、后端或构建。
线上示例：**https://mymusic.bogole.com/**

## 页面

| 文件 | 内容 |
|---|---|
| `index.html` | 首页：功能概览、界面预览、下载入口、常见问题 |
| `features.html` | 功能介绍 |
| `download.html` | 下载安装镜像 + 校验值 + 硬件要求 |
| `guide.html` | 安装教程（U 盘写盘 → UEFI 启动 → 安装向导） |
| `shubo.html` | 数播系统入门科普 |
| `x86-shubo.html` | x86 小主机做数播的完整指南 |
| `changelog.html` | 更新日志 |
| `manifest.json` | 版本信息 + 文件 sha256（页面 JS 读取后填版本号） |
| `sitemap.xml` / `robots.txt` / `llms.txt` | 搜索引擎 / AI 摘要 |
| `assets/` | `style.css`、`app.js`、`logo.png`、`og.png`、`shots/` 截图 |
| `nginx.conf.example` | Nginx 部署示例 |

## 本地预览

```bash
python3 -m http.server 8765 --directory website
# 浏览器打开 http://127.0.0.1:8765/
```

## 部署

把整个目录作为站点根目录即可，示例见 `nginx.conf.example`。
HTTPS 可用 certbot：`certbot --nginx -d 你的域名`。

## 发布新版本

1. 把新镜像放到站点可下载的位置（`downloads/`），记录大小与 sha256
2. 改 `manifest.json`（version / build / date / size / sha256 / url）
3. 改各页面里的版本号 / 日期 / 大小文字（`data-mf` 的字段由 app.js 从 manifest 填充）
4. 更新 `changelog.html` 和 `sitemap.xml` 的 lastmod
5. 上传这几个文件（纯静态，无需重启服务）

> `manifest.json` 的 `url` 指向实际下载地址（可放对象存储 / CDN）；`downloads/` 仅放需要同源直链的文件。
