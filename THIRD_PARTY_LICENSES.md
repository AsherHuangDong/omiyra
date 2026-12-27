# 第三方组件清单

本清单只覆盖**随安装包分发**的内容。ffmpeg、tdl、VideoMerger、聚合影库（youzi-dl）等
外部程序不随包分发，由使用者自行安装，其许可与版本以各自项目的声明为准。

## 随包分发

| 组件 | 版本 | 用途 | 许可 |
| --- | --- | --- | --- |
| Python | 3.12（随 PyInstaller 收集运行时） | 运行环境 | PSF License Agreement |
| Tcl/Tk | Python 3.12 自带 | Tkinter 界面 | BSD-style（Tcl/Tk license） |
| PyInstaller bootloader | 6.18.0 | 启动引导 | GPLv2 + Bootloader exception（允许分发专有程序） |
| 本项目代码 | 1.0.0 | 业务逻辑与界面 | 见 LICENSE.txt（保留所有权利） |
| 本项目图标 | 1.0.0 | assets/omiyra.ico 等 | 同上，由 `packaging/build_icon.py` 程序化生成 |

## 构建期使用（不打进安装包）

| 组件 | 用途 | 说明 |
| --- | --- | --- |
| Pillow | 生成图标 PNG/ICO 各尺寸 | 只在 `packaging/build_icon.py` 里用；运行时不 import，PyInstaller 不会收集 |

## 外部依赖（用户自备，不随包分发）

| 程序 | 用途 | 许可提示 |
| --- | --- | --- |
| ffmpeg / ffprobe | 合并、封装、时长校验 | 官方构建为 GPL/LGPL，具体以所用构建的 LICENSE 为准 |
| tdl | 从 Telegram 下载 | 以 tdl 项目声明为准 |
| tgsearch（Telegram 下载器自带） | 频道内按剧名搜索 | 以该下载器项目声明为准 |
| VideoMerger（merge_core.py） | 增量合并 | 本项目同作者作品，见其目录内声明 |
| 聚合影库 youzi-dl | 短剧站点找新集 | 本项目同作者作品，见其目录内声明 |

`OMIYRA.exe --preflight` 会把上述外部程序的实际路径打出来，缺哪个就指哪一项。
