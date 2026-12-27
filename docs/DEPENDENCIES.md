# 己间 OMIYRA 依赖清单与运行环境

- 文档版本：V1.0
- 核对日期：2026-12-27
- 状态：**已实现**（本文件所列版本均在本机实测得来，不是推测）

## 1. 运行环境

| 项 | 实测值 |
|---|---|
| 操作系统 | Windows 10/11（本机 Windows，x64） |
| Python | 3.12.10（`C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe`） |
| GUI 解释器 | 同目录 `pythonw.exe`（无控制台窗口，快捷方式与计划任务用它） |
| Tk | 8.6 |
| sqlite3 模块 | 3.49.1 可用，但**代码中未使用**（数据仍是 JSON 文件） |

## 2. Python 依赖（pip）

| 包 | 固定版本 | 用途 | 用在哪 |
|---|---|---|---|
| requests | 2.32.4 | HTTP 抓取短剧站点、Telegram 网页预览 | `updater_core.py` |
| pycryptodome | 3.23.0 | `Crypto` 命名空间，视频分片解密 | `updater_core.py` |

安装：

```powershell
& "C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe" -m pip install -r requirements.txt
```

## 3. 构建依赖（不是运行时依赖）

| 包 | 版本 | 说明 |
|---|---|---|
| pyinstaller | 6.18.0 | 仅打包 `dist\视频追更管家.exe` 时使用 |

约定：`--add-data` 必须传绝对路径；onefile 引导进程的 `MainWindowHandle` 为 0，不要据此判断窗口是否起来。

## 4. 外部可执行文件（必须已存在，程序不自动下载）

| 名称 | 路径 | 被谁调用 | 缺失后的表现 |
|---|---|---|---|
| ffmpeg | `D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe` | 合并、切片 | 合并类任务直接失败 |
| ffprobe | `D:\ffmpeg-8.0.1-full_build\bin\ffprobe.exe` | 探测时长/分辨率/帧率 | 无法做帧级裁剪与自检 |
| tdl | `C:\tdl\tdl.EXE` | Telegram 下载 | Telegram 源不可用 |
| tgsearch | `D:\tools\telegram-downloader\bin\tgsearch.exe` | Telegram 频道搜索 | 添加条目时选不到 Telegram 候选 |
| 聚合影库 | `D:\tools\youzi-dl`（作为 Python 包导入 `youzi_dl` / `juhe`） | 短剧站点检查与下载 | 短剧类源不可用 |
| VideoMerger | `D:\tools\VideoMerger`（作为 Python 包导入 `merge_core`） | 增量合并复用其探测/拼接/自检 | 合并步骤不可用 |

路径写在程序设置里（`watchlist.json` 的 settings 段），换机器时需要改这里或改设置界面。

## 5. 已知限制（必须写进交付说明，不得隐瞒）

- **HLS AES-128 加密源未做端到端验证**：代码里有解密分支，但没有加密样本跑通全程，
  因此不得对外声明"支持加密源"。
- **Telegram 会话库独占**：`%APPDATA%\TelegramDownloader\session\kv.db` 是 bbolt，
  多进程并发会挂；并发搜索只能用 `tgsearch -batch -jobs` 在单进程内做。
- **数据量增长**：`runs.json` 已到 1 MB 量级，`check_cache.json` 约 475 KB。
  不做 SQLite 迁移前，JSON 全量重写的成本会随条目数上升；P2 评估时点另行决定。
- **打包产物不入库**：`dist/*.exe` 由 `.gitignore` 排除，发布走 Release 附件。

## 6. 自检命令

```powershell
# 依赖是否齐
& $py -c "import requests, Crypto; print(requests.__version__, Crypto.__version__)"

# 外部工具是否在位
& $py video_updater.py --status     # 会打印素材目录、成片目录、上次运行结果
```
