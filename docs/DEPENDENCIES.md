# 己间 OMIYRA 依赖清单与运行环境

- 文档版本：V1.2
- 核对日期：2027-01-03（本轮逐项查上游最新版并实测，数字都在回执里可复核）
- 状态：**已实现**（所列版本均为本机实测得来；「最新可用」均从上游官方发布口取得，不是推测）
- 上一版：V1.1（2027-01-03 首轮），差异见文末第 7 节

## 0. 对齐结论一览（先看这张表）

| 依赖 | 本机当前 | 上游最新可用 | 判定 | 说明 |
|---|---|---|---|---|
| tgsearch（搜索能力） | **0.6.0**（tag `v0.6.0`，commit `589946d`，可执行 19,873,280 B / sha256 `f3186c8f…cbe8e2`） | 0.6.0 | **已最新** | 跑出来的快照 `meta.version=0.6.0` 自证；`-pages`/`-cursor`、到底空游标、续翻零重合当天复测 rc=0 |
| tdl（下载能力） | 0.20.4（commit 9d7d49e，`C:\tdl\tdl.EXE` 48,958,464 B） | 0.20.4（`iyear/tdl` 标签数值排序最大） | **已最新** | `tdl version` 子命令取版本，`--version` 不支持 |
| ffmpeg / ffprobe | 9.1-full_build（`D:\ffmpeg-9.1-full_build\bin`） | 9.1（gyan.dev `release-version`；ffmpeg.org `/releases/` 最高同为 9.1） | **已最新**（本轮从 8.0.1 升上来） | 真跑一次拼接冒烟（2+2=4.000000 s）通过；旧 8.0.1 目录保留以便回退 |
| Python | 3.12.10 | 3.12 分支**没有更新的 Windows 安装包**（3.12.11/14/15/16 的 `python-3.12.x-amd64.exe` 全 404，只有源码/安全发布） | **已最新**（安装器口径） | 要再升只能换 3.13/3.14，属跨小版本、需产品方点头，本轮不动 |
| requests | 2.34.2 | 2.34.2（PyPI） | **已最新**（本轮从 2.32.4 升上来） | `requirements.txt` 已同步 |
| pycryptodome | 3.23.0 | 4.8.1（PyPI） | **待升级但升不动** | 同解释器里 `streamlink 7.3.0` 钉 `pycryptodome<4`，装 4.8.1 会立刻被回退并波及别的工具，见 §5 |
| pyinstaller | 6.22.3 | 6.22.3（PyPI） | **已最新** | V1.0 里写的 6.18.0 是旧记录 |
| 聚合影库 youzi-dl | 本地 HEAD `v4.5.2-1-g267ceac` | 自带仓库，按本地 HEAD | **已最新** | 以 Python 包方式导入，不复制其解析逻辑 |
| VideoMerger | `v0.2.9-2-gf02f956` | 他部门领地 | **不适用**（只读引用） | 只调用 `merge_core`，版本由其技术方维护，我们不代升级 |
| TG-CLI-CONTRACT-v1 契约文本 | 已登记 **r3**，目标版本 **v0.6.0** | 上游 v0.6.0（`589946d`） | **已对齐** | 头区 `errorCode` 按缺失容错、不判成败；书面兼容确认 `contracts\CONFIRM-TG-CONTRACT-v0.6.0-TM03.md` 待 TM-02 回执 |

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
| requests | 2.34.2 | HTTP 抓取短剧站点、Telegram 网页预览 | `updater_core.py` |
| pycryptodome | 3.23.0 | `Crypto` 命名空间，视频分片解密 | `updater_core.py` |

安装：

```powershell
& "C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe" -m pip install -r requirements.txt
```

## 3. 构建依赖（不是运行时依赖）

| 包 | 版本 | 说明 |
|---|---|---|
| pyinstaller | 6.22.3 | 仅打包 `dist\OMIYRA\OMIYRA.exe` 与 `dist-onefile\OMIYRA.exe` 时使用 |

约定：`--add-data` 必须传绝对路径；onefile 引导进程的 `MainWindowHandle` 为 0，不要据此判断窗口是否起来。

## 4. 外部可执行文件（必须已存在，程序不自动下载）

| 名称 | 路径 | 被谁调用 | 缺失后的表现 |
|---|---|---|---|
| ffmpeg | `D:\ffmpeg-9.1-full_build\bin\ffmpeg.exe` | 合并、切片 | 合并类任务直接失败 |
| ffprobe | `D:\ffmpeg-9.1-full_build\bin\ffprobe.exe` | 探测时长/分辨率/帧率 | 无法做帧级裁剪与自检 |
| tdl | `C:\tdl\tdl.EXE` | Telegram 下载 | Telegram 源不可用 |
| tgsearch | `D:\tools\telegram-downloader\bin\tgsearch.exe` | Telegram 频道搜索（含 `-pages`/`-cursor` 续翻） | 添加条目时选不到 Telegram 候选 |
| 聚合影库 | `D:\tools\youzi-dl`（作为 Python 包导入 `youzi_dl` / `juhe`） | 短剧站点检查与下载 | 短剧类源不可用 |
| VideoMerger | `D:\tools\VideoMerger`（作为 Python 包导入 `merge_core`） | 增量合并复用其探测/拼接/自检 | 合并步骤不可用 |

路径写在程序设置里（`watchlist.json` 的 settings 段），换机器时需要改这里或改设置界面。
代码里的兜底常量（`FFMPEG_DEFAULT` / `FFPROBE_DEFAULT`）与设置同源指向 9.1。

## 5. 升不动的项：原因、影响面、回退方式

### 5.1 pycryptodome 3.23.0 → 4.8.1（PyPI 最新）

- **原因**：同一个 3.12 解释器不只我一个人在用。`pip install pycryptodome==4.8.1` 当场成功，
  但 `pip check` 立刻报 `streamlink 7.3.0 requires pycryptodome<4,>=3.4.3`，把 4.8.1 卸回去。
  为追一个自己用不到的版本，去动同机别的工具（streamlink 及其下游）的依赖，不划算，也不该由我这边单方面做。
- **影响面**：只影响「新版本才有的 API」。我们自己用到的是 `Crypto.Cipher.AES` 的 CBC pad/unpad，
  3.23.0 与 4.x 的用法一致；实测往返 `b'hello omiyra'` 通过。安全补丁类差异见上游 release notes，3.23.0 为 2026 年内版本。
- **回退方式**：无需回退（没真升上去）；若将来升了想退：`py -3.12 -m pip install pycryptodome==3.23.0`。
- **跟进条件**：等 streamlink 放开 `<4` 上限，或我们把 HLS 解密从 pycryptodome 换成标准库方案（另行立项）。

### 5.2 Python 3.12.10 → 更高（3.12.11/14/15/16）

- **原因**：这些补丁版 python.org **只发源码与安全补丁，不发 Windows 安装器**。
  实测：`python-3.12.11/14/15/16-amd64.exe` 全部 HTTP 404，`3.12.10` 为 200。
- **影响面**：无（没升）；要用更新的标准库/安全修复，只能跨到 3.13/3.14，
  这会改 PyInstaller 打包基线并波及同解释器的其他工具，属跨小版本决策。
- **回退方式**：不适用。
- **跟进条件**：产品方批准跨小版本时，另开一轮「解释器迁移」需求单。

### 5.3 TG-CLI-CONTRACT-v1 文本版本（v0.3.1 → v0.5.2 → v0.6.0）

- **原因**：契约文本 2027-01-01 登记时目标版本是 v0.3.1；上游当天连发 v0.5.2、v0.6.0。
  本轮把文本登记到 **r3 / v0.6.0**（`TG-CLI-CONTRACT v1` 标识 + 头区 `errorCode` + 官方四份样本），
  并出具书面兼容确认给 telegram-downloader 技术方。
- **口径**：0.6.0 只多一个头区键，我方按**缺失容错**读（`SUCCESS` 时该键根本不存在），
  **判成败只看 `status`**，`PARTIAL_SUCCESS` 仍算可用非失败。已用缺键 / null / 异值三形态反证。
- **影响面**：运行代码零改动；只新增夹具与断言套（44 项，rc=0）。
- **回退方式**：把契约文本头区 `r3 / v0.6.0` 两行改回 `r2 / v0.5.2` 即回滚登记；夹具与测试可整体删掉，不影响运行。
- **跟进条件**：TM-02 回 `contracts\TG-CLI-CONTRACT-r3-ACK-TM02.md`（三句话）后，r3 才算双向确认。

## 6. 已知限制（必须写进交付说明，不得隐瞒）

- **HLS AES-128 加密源未做端到端验证**：代码里有解密分支，但没有加密样本跑通全程，
  因此不得对外声明"支持加密源"。
- **Telegram 会话库独占**：`%APPDATA%\TelegramDownloader\session\kv.db` 是 bbolt，
  多进程并发会挂；并发搜索只能用 `tgsearch -batch -jobs` 在单进程内做。
- **tgsearch 单频道续翻有额外开销（已批准保留默认 2 页）**：首屏没认出剧名时才会再带游标补一页，
  默认最多补到 `telegram_search_pages=2` 轮。2027-01-03 分开进程实测：首屏命中时 **1 次请求、时延增量
  0.02–0.05 s**（阈值 1.5 s）；首屏没认出且上游没给游标时仍是 1 次（不会盲翻）；只有「首屏确实没有 +
  上游给了游标」才多打一次，代价≈一次搜索（本机 5.8–10.4 s）。数据见 `docs/UPSTREAM-ALIGNMENT.md` §5.1。
- **数据量增长**：`runs.json` 已到 1 MB 量级，`check_cache.json` 约 475 KB。
  不做 SQLite 迁移前，JSON 全量重写的成本会随条目数上升；P2 评估时点另行决定。
- **打包产物不入库**：`dist/*.exe` 由 `.gitignore` 排除，发布走 Release 附件。
- **抓取样本只在本地**：真机快照含真实频道名/正文/消息 ID，只落本机目录，
  仓库里只放洗过的夹具与 manifest（红线：抓取数据只本地不上传）。

## 7. 相对 V1.0 的变化

| 项 | V1.0（2026-12-27） | V1.1（2027-01-03） |
|---|---|---|
| requests | 2.32.4 | 2.34.2（本轮实升） |
| ffmpeg / ffprobe | 8.0.1 | 9.1（本轮实升，装机设置同步） |
| pyinstaller | 6.18.0 | 6.22.3（记录纠正，实际早已是 6.22.3） |
| tgsearch | 未写版本 | 0.5.2 → **0.6.0**（当天二次对齐；写明 `-pages`/`-cursor` 能力、不变量、头区 `errorCode` 缺失容错） |
| tdl | 未写版本 | 0.20.4 |
| 聚合影库 / VideoMerger | 未写版本 | 写本地 HEAD 与「只读引用、不代升级」 |
| 新增 | — | §0 对齐结论表、§5 升不动项的原因/影响面/回退、`docs/UPSTREAM-ALIGNMENT.md` |

## 8. 自检命令

```powershell
# 依赖是否齐
& $py -c "import requests, Crypto; print(requests.__version__, Crypto.__version__)"

# 外部工具是否在位
& $py video_updater.py --status     # 会打印素材目录、成片目录、上次运行结果

# 上游契约还成不成立（工具见 docs/UPSTREAM-ALIGNMENT.md）
& $py tools\probe_upstream.py --chat t.me/<示例频道> --out-dir C:\Users\Public\omiyra-probe
```
