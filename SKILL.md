---
name: video-updater
description: 使用与维护「视频追更管家」——按剧名每天自动检查新集、下载后无损并回原成片（位置和命名不变）的 Windows 桌面工具。当用户要打开/配置这个客户端、加一部剧进追更清单、跑一次检查、排查没追到/合并异常/定时不生效/回收站没清，或继续开发、打包 exe、上传这个项目时使用。
---

# 视频追更管家（Tkinter + 本地三件套）

> 动手前先读同目录 `ARCHITECTURE.md`：进程模型、`items[]` 全字段、一次追更的 10 步时序、检查/合并/GC 各层函数、并发模型、打包适配、关键常量都在里面。本文件只做速查。
> 只想知道"以后要长什么样"看 `docs/PRODUCT_ARCHITECTURE.md`（To-Be）；想知道"为什么这么改"看 `docs/PHASE_0_1_PLAN.md` 与 `docs/PRODUCTIZATION_AUDIT.md`。**两份文档不要混读**：As-Is 与 To-Be 混在一起正是上一版出错的原因。

## 工具定位

一个单窗口桌面客户端，把三个本地工具串成自动追更链路：

```
每日定时 → 读清单 → 并发检查各片源最新集 → 下载新集 → VideoMerger 无损追加 → 新片写回原路径原名 → 清垃圾
```

核心承诺：**合并后的成片位置不变、命名不变、不产生副本**。

## 固定环境（动手前先 `Test-Path` 核对）

- 工程根：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`（对外发布仓库 `AsherHuangDong/omiyra`）
- Python：`C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe`（GUI 用 `pythonw.exe`）
- 入口三件：`app.py`（打包入口）、`gui.py`（界面）、`video_updater.py`（命令行）、`updater_core.py`（引擎）
- 打包产物：`dist\视频追更管家.exe`（`build_exe.ps1` 生成，约 20 MB，`--onefile --windowed`）
- 配套工具（缺一就跑不通下载+合并）：
  - `D:\tools\youzi-dl`（聚合影库，被 `sys.path` 导入）
  - `D:\tools\VideoMerger`（无损合并，被 `sys.path` 导入）
  - `D:\tools\telegram-downloader\bin\tgsearch.exe`（频道搜索）
  - `C:\tdl\tdl.exe`（Telegram 下载）
  - `D:\ffmpeg-8.0.1-full_build\bin\{ffmpeg,ffprobe}.exe`
- 数据文件（都在工程根/exe 旁边）：`watchlist.json`（清单+设置，带 `rev` 修订号）、`state.json`、`progress.json`、`runs.json`、`check_cache.json`、`logs\<日期>.log`、`logs\config-warnings.log`（清单写入冲突/降级告警）、`logs\recycle_purge_*.log`、`.work\`（临时件）、`.work\segs\<剧名-集数>-<指纹>\`（断点分片缓存 + manifest）、`.running.lock`
- **Python 依赖（不是纯标准库）**：`requests` 2.32.4、`pycryptodome` 3.23.0（`Crypto.Cipher.AES`）、聚合影库内部模块 `juhe.net`；都是函数内延迟导入
- 计划任务：`视频追更管家`（每日追更）、`视频追更管家-回收站自动清理`（每小时，当前账号 + 最高权限）

## 常用操作

| 要做的事 | 怎么做 |
| --- | --- |
| 打开界面 | `Start-Process pythonw.exe gui.py`；exe 版直接双击 |
| 看清单/上次结果 | `python video_updater.py --status` |
| 只检查不下载 | `python video_updater.py --check`（加 `--item <id>` 只查一条） |
| 扫成片库建清单 | `python video_updater.py --init` |
| 自动匹配片源 | `python video_updater.py --match` |
| 改每日定时 | 界面「设置每日定时」；失败会自动提权一次 |
| 清回收站（统计） | `python video_updater.py --purge-bin --check` |
| 装回收站后台清理 | `python video_updater.py --install-purge-task`（需管理员一次） |
| 重新打包 exe | `pwsh -ExecutionPolicy Bypass -File build_exe.ps1` |

> 界面与引擎是**两个进程**：界面点「开始追更」起的是 `engine_cmd()` 拼出来的子进程；
> 关掉窗口不会中断追更，重新打开能看到它在干什么。

## 代码结构要点

- `updater_core.py`
  - 路径/依赖：`FROZEN`、`TOOL_DIR`（exe 旁边）、`RES_DIR`（`_MEIPASS`）、`_first_existing()` 探测四个工具、`engine_cmd()` 拼子进程命令
  - 配置：`load_config`（setdefault 补齐）、`save_config(cfg, keep_disk_settings=)`——**引擎侧写回必须 True**，否则会覆盖界面刚改的设置
  - 检查：`check_item` / `_check_telegram_search` / `_tg_search`（bbolt 独占，必须串行）/ `tg_prefetch_searches`（进程内并发）
  - 解析：`_tg_group_hits`（按正文剧名分组，多候选）、`_tg_parse_hits`（合并集数表）、`_tg_drop_clips`（剔片段）
  - 下载合并：`run_item` → 下载 → `merge_with_videomerger` → 自检 → 原位替换
  - 垃圾回收：`gc_work_dir(max_age_hours=0)`、`gc_logs`、`delete_forever`、`scan_recycle_bin` / `purge_recycle_bin` / `purge_task_exists` / `run_purge_task` / `register_purge_task`
- `engine/episodes.py`（v1.10.0 集级账本）：`write` / `load` / `missing` / `summary` / `rows_from_segments` / `record_merge` / `estimate_from_duration` / `rebuild_from_logs`。`episode` 表（schema v7，只增不改）；界面是清单页右键「看集表…」（`EpisodeLedgerDialog`）
- `engine/family.py`（v1.11.0 版本族谱）：`parts` / `build` / `family_of` / `describe` / `conflicts`。基名 = `normalize_title(strip_season(split_title_tag(name)[0]))`，版本标记与季各自独立成条；界面是清单页右键「同剧多版本…」（`FamilyDialog`，v1.14.0 从「看族谱」改名），体检报「同族重复」。**改 `split_title_tag` 必跑 `tests/test_family_tree.py`**
- `engine/pending.py`（v1.12.0 待跑队列）：`add` / `take` / `drop` / `clear` / `label`。运行中新增的条目不另起 worker，进 `App.pending_ids`，本轮结束由 `_run_next_pending()` 接上；队列只在界面内存里，`stop_task` 会清空
- `engine/status.py`（v1.14.0 唯一条目状态口径）：`failure_summary(conn, cfg)` / `failure_entries` / `latest_item_tasks` / `item_state` / `ahead_text` / `display_note` / `filter_items` / `humanize_note` / `STATE_FILTERS`。**总览卡、任务页页脚、运行监控的失败数只能调它**——以前三处各算一次，18 / 8 / 5 同屏。本地集数 > 源最新一律显示「本地领先 N 集」，不许写「已是最新」。改判定必跑 `tests/test_status_aggregate.py` + `tests/test_list_filter_ui.py`
- 存储安全（v1.13.0）：`updater_core.read_json_checked` / `CONFIG_STATUS` / `config_status()` / `_salvage_config` / `_stash_broken_config`；`write_json(path, data, durable=, keep_bak=)`。**改清单读写必跑 `tests/test_config_safety.py`**——清单读不出来时绝不能用空配置写回磁盘（那是老 bug，133 条会瞬间清零）。自动备份入口 `video_updater.auto_backup()`，开关 `settings.auto_backup`
- 危险默认值与重试（v1.14.0）：`DEFAULT_ITEM_RETRIES=2` / `DEFAULT_MIN_OUTPUT_BYTES=5MB`，`_upgrade_settings` 只在"值仍等于旧默认值"时抬一次并记 `settings_rev=1`。重试走**同一个任务号**（`item_tids` + `rec.step(...PENDING, "retry_attempt")`），不要在任务表里为每次尝试新建行
- `storage/library.py` 的就地修复：`relocate_file(conn, old, new)` 只改 `file_record` 的路径/大小/状态，不碰磁盘文件；新路径已有记录时合并成一条（`path_key` 唯一约束）。界面入口是媒体库右键「重新定位文件…」
- `gui.py`：`App`（三标签页）、`SmartAddDialog`（一个剧名 + 资源库）、`center_window()`、`_silent_gc()`（启动静默清理）、`setup_daily()` / `register_task()` / `query_task_time()`
- `app.py`：`--engine` 转发到 `video_updater.main()`，并把 `None` 的 stdout/stderr 接到 devnull

## 护栏（踩过的坑，勿回退）

- **配置并发写**：引擎/子进程收尾写回必须 `save_config(cfg, keep_disk_settings=True)`，否则「每日定时」会被旧值盖回去。写清单一律经过 `config_lock()`（跨进程锁 + `rev`），**不要绕过它手写 `write_json`**。
- **删条目走 `delete_item(id)`**：整份 `save_config` 覆盖会把别处新增的条目一起抹掉。
- **合并替换不要先删**：`os.replace` 本身原子覆盖，先 `unlink` 只会开出「旧文件已删、新文件没落位」的窗口。
- **计划任务权限**：已有的每日任务是 `/RL HIGHEST` 建的，普通权限 `schtasks /Create /F` 覆盖不了（拒绝访问）→ `register_task` 失败要自动提权重试。
- **判定任务是否注册**：用 `schtasks /Query /FO CSV /NH` 全表找名字，不要用 `/Query /TN <具体名>`（SYSTEM 任务的 DACL 会拒）。
- **回收站**：普通权限删不动 `$Recycle.Bin`（PermissionError），清理只能交给最高权限后台任务；非视频才删，别的视频一律留。
- **不打手动按钮**：垃圾回收全自动，界面上不要放「清理垃圾」这类入口。
- **Telegram 搜索多候选**：命中第一条就返回会让用户只看到一个候选；必须按剧名分组全列出来。
- **bbolt 独占**：两个 `tgsearch` 进程同时开会都超时；并发只能靠 `-batch -jobs` 在进程内做。
- **合并安全闸**：新片不存在 / 0 字节 / 比旧片小 → 保留旧片并写日志，绝不覆盖。
- **不碰用户自己的视频**：只有 `merged_file` / `output_dir` / `material_dir` 下的旧片才允许删。
- **exe 路径**：onefile 下 `__file__` 是临时目录，数据必须写 `TOOL_DIR`（exe 旁边），资源取 `RES_DIR`。
- **弹窗居中**：所有 `Toplevel` 用 `center_window(win, w, h, parent)`，不要依赖默认坐标。

## 交付与验证习惯

- 改完必须 `python -m py_compile updater_core.py gui.py app.py video_updater.py`，再重启客户端（杀 `pythonw.exe` 里 CommandLine 含 `gui.py` 的进程）。
- 真机验证用真实片源跑 `--check --item <id>`，看日志里的集数结论，不要只看返回码。
- 打包后必须实测：`视频追更管家.exe --engine --status`（看日志是否写在 exe 旁边）+ 双击起界面。
- 截图存档放 `.work\`，用 Tk 驱动 + `ImageGrab` 抓指定窗口。
