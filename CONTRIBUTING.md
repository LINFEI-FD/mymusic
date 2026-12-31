# 贡献指南（Contributing）

欢迎用 Issue 反馈问题、报告硬件兼容性，或直接提 PR。

## 开发环境

- Debian 12 (bookworm) x86_64，Python 3（**只用标准库**，不需要 pip 依赖）
- 前端是单文件 `www/index.html`（CSS / JS 全内联，无构建步骤）
- 运行时需要 MPD（`mpc` 可选）与 ALSA；没有声卡的环境也能启动，只是没有模拟音频输出

## 改代码前

1. 先读 [docs/INSTALL.md](docs/INSTALL.md) 和 README
2. `python3 -m py_compile server.py` 确认语法
3. 改前端后，用浏览器打开 `http://<设备IP>:8088/` 做一次手动回归
4. 涉及系统配置（MPD / ALSA / systemd / 存储）的改动，请在真机或 VM 上验证后再提 PR

## 代码约定

- Python：4 空格缩进；函数名 / 变量沿用现有风格；注释可用中文
- 不要引入第三方 Python 依赖（保持 `server.py` 只用标准库）
- 不要提交：真实密码 / token / API key / 私有 IP / 个人路径 / 私钥
  - 需要密钥的配置走环境变量或本地 `config.json`，不要把值写进源码
- 不要提交 `__pycache__`、日志、构建产物

## 提交 PR

- 说明：改了什么、为什么、怎么验证的（设备 / 系统 / 浏览器）
- 涉及界面改动的话，附一张截图
- 一次 PR 只做一件事（方便 review）

## 报告问题

请写清：版本（页面「关于」里的版本 / 构建号）、设备 / 系统、复现步骤、期望与实际、相关日志
（`journalctl -u mymusic -n 100`）。
安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。
