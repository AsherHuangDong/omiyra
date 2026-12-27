# 己间 Desktop · 当前真实架构（CURRENT ARCHITECTURE）

- 审查对象：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`
- 审查日期：2026-12-27
- 代码基线：`83e2a27`（工作副本另有未提交改动，见 §9）
- 证据原则：本文所有结论来自实际读代码、实际跑命令；未验证项标 **待验证**
- 说明：本文描述**现在是什么**，不描述应该是什么。目标架构见 `docs/05-技术架构与工程规范.md`，差距见 `docs/GAP_ANALYSIS.md`

---

## 1. 技术栈（实测）

| 项 | 实测值 | 证据 |
| --- | --- | --- |
| 语言 | Python 3.12.10 | `python -V` |
| GUI | tkinter / Tk 8.6（含 ttk） | `tkinter.TkVersion` |
| SQLite 可用性 | sqlite3 3.49.1（标准库可用） | `sqlite3.sqlite_version` |
| **SQLite 实际使用** | **0 处** | `Select-String 'sqlite3'` 在 `updater_core.py`/`gui.py` 中命中 0 条 |
| HTTP | requests 2.32.4 | `requests.__version__` |
| 加密 | pycryptodome 3.23.0（`Crypto.Cipher.AES`） | `Crypto.__version__` |
| 打包 | PyInstaller 6.18.0，`--onefile --windowed` | `build_exe.ps1`、`PyInstaller.__version__` |
| 第三方内部模块 | `juhe.catalog` / `juhe.config` / `juhe.net` / `juhe.domain` | `updater_core.py:1218-1221, 1780-1781, 1975-1977` |

外部工具（全部实测存在）：

| 工具 | 路径 | 用途 |
| --- | --- | --- |
| ffmpeg / ffprobe | `D:\ffmpeg-8.0.1-full_build\bin\`（8.0.1 gyan.dev） | 探测时长、封装、合并 |
| 聚合影库 | `D:\tools\youzi-dl` | 多站片源搜索、剧集页、HLS 播放列表 |
| VideoMerger | `D:\tools\VideoMerger` | 无损追加合并、时间裁剪 |
| tgsearch / tdl | `D:\tools\telegram-downloader\bin\tgsearch.exe`、`C:\tdl\tdl.EXE` | 频道搜索、Telegram 下载 |

---

## 2. 目录结构（真实）

```text
视频追更管家/
├── app.py                40 行   统一入口；--engine 转发；修 stdout=None
├── gui.py             1,802 行   Tk 界面（3 标签页 + 4 个对话框类）
├── updater_core.py    4,665 行   全部业务逻辑（151 个顶层函数/类）
├── video_updater.py     143 行   CLI（--check/--status/--init/--match/--purge-bin…）
├── set_shortcut_aumid.py 145 行  设置快捷方式 AUMID（保持任务栏固定项）
├── build_exe.ps1        1,194 B  PyInstaller 打包
├── install_daily_task.ps1 2,491 B 每日任务安装（备用）
├── icon.ico         1,261,542 B  应用图标（工作副本已变更，未提交）
├── README.md / ARCHITECTURE.md / SKILL.md   三份旧文档
├── docs/            00-09 十份产品与规范文档 + PRD.md（长版）
├── tests/           test_phase01.py（13,683 B）、test_seg_cache.py（6,922 B）
├── dist/视频追更管家.exe  21,427,599 B（已跟踪进 Git，未忽略）
└── 运行时数据：watchlist.json 130,787 B / state.json 21,804 B /
    runs.json 1,026,473 B / check_cache.json 474,900 B / progress.json 658 B
```

**关键事实**：没有 `desktop/ application/ domain/ engine/ adapters/ storage/ shared/` 任何一层；没有 `main.py`；没有 `requirements.txt` / `pyproject.toml`；没有 `CHANGELOG`。

---

## 3. 进程模型

```text
[GUI 进程]  pythonw gui.py  ── 或 ──  己间?/视频追更管家.exe（无参数）
     │  用户点「开始追更 / 只检查」
     │  subprocess + engine_cmd() 拼参（updater_core.engine_cmd）
     ▼
[引擎进程] python video_updater.py --check  ── 或 ──  exe --engine --check
     │  写 logs/<日期>.log（文本，逐行）
     │  写 progress.json（每部结束后整体覆盖）
     │  写 runs.json（整次运行结束后追加一条）
     ▼
[GUI 主线程]  root.after(800, poll) 读 progress.json / 日志尾部 → 刷新界面
```

- 两类进程只通过**文件**通信，没有 socket、没有 IPC 协议、没有事件总线。
- GUI 轮询周期实测：`gui.py:894 self.root.after(800, self.poll)`；`gui.py:721` 同频。
- 单实例保护：`.running.lock` 文件 + PID 存活判定（`updater_core.RunLock`）。GUI 侧若发现已有 PID，只提示不启动。
- 关闭 GUI 不影响已在跑的引擎；重开 GUI 能接管显示（读 progress.json）。

---

## 4. 引擎内部结构（`updater_core.py`，151 个顶层 def/class）

按职责归类（括号内为代表性函数）：

| # | 职责 | 代表函数 |
| --- | --- | --- |
| 1 | 路径与外部工具探测 | `_first_existing` `_which` `_find_python` `engine_cmd` `ffmpeg_paths` `tdl_exe` `tgsearch_exe` |
| 2 | 通用工具 | `safe_name` `human_size` `human_duration` `read_json` `write_json` `now_text` |
| 3 | 日志与运行锁 | `Logger` `RunLock` `pid_alive` `read_log_tail` `append_run_record` `load_runs` `ProgressBoard` `parse_log_progress` |
| 4 | 配置（清单） | `default_config` `load_config` `ConfigBusy` `config_lock` `config_note` `config_rev` `union_items` `save_config` `delete_item` `new_item` |
| 5 | 状态与对账 | `load_state` `save_state` `scan_library` `_scan_one_dir` `parse_merged_file` `refresh_item_from_file` `reconcile_items` `find_same_item` `find_similar_item` `dedupe_items` |
| 6 | 检查缓存 | `_check_key` `_load_check_cache` `save_check_result` `cached_check_result` `reuse_minutes` |
| 7 | 聚合影库检查 | `juhe_catalog` `source_id_of_url` `candidates_of` `prefetch_details` `check_catalog` `refresh_sources` `pick_season` `_episodes_of` |
| 8 | 聚合影库下载 | `download_youzi` `download_by_spec` `download_catalog` `hls_download_to` `seg_cache_dir` `write_seg_manifest` `_http_get/_http_bytes/_http_text` `_unpad_aes` |
| 9 | Telegram | `_tg_search` `_tg_search_once` `tg_prefetch_searches` `_tg_group_hits` `_tg_parse_hits` `_tg_drop_clips` `check_telegram` `download_telegram` `run_tdl` `tg_episode_of` |
| 10 | 合并与文件处理 | `merge_incremental` `item_output_dir` `cleanup_downloaded` `delete_forever` `_drop_old_files` `_old_movie_really_superseded` |
| 11 | 垃圾回收与回收站 | `gc_work_dir` `_gc_seg_cache` `gc_logs` `purge_task_exists` `run_purge_task` `register_purge_task` `scan_recycle_bin` `purge_recycle_bin` `run_elevated_purge` |
| 12 | 匹配与编排 | `normalize_title` `name_similarity` `score_title` `match_queries` `smart_search` `match_items` `run_item` `run_all` |

**结构特征（事实，非评价）**：
- 一个 4,665 行模块同时承担「HTTP 客户端 + HLS 下载器 + 解密 + 站点解析 + Telegram 解析 + 文件名规则 + 合并 + GC + 配置 + 日志 + 调度」。
- 来源差异靠 `item["kind"]` 分支（`youzi` / `telegram`）在 `run_item`、`check_*` 内散开，没有统一接口。
- 没有领域实体：`item` 是裸 dict，键名直接出现在 50+ 个函数里。
- 没有任务实体：一次运行 = 一次 `run_all`，进度写 `progress.json`，历史追加 `runs.json`。

---

## 5. 数据模型（实际）

### 5.1 五个 JSON 文件

| 文件 | 大小（实测） | 内容 | 写入方式 |
| --- | --- | --- | --- |
| `watchlist.json` | 130,787 B | `version` / `settings` / `items[]` / `rev` | 锁内读-改-原子写（`save_config`） |
| `state.json` | 21,804 B | 每部剧本地已收录集数、最近检查时间、上次结论 | 整份覆盖（`save_state`） |
| `runs.json` | 1,026,473 B | 运行历史数组，每次运行追加一条 | 读全量 → append → 写全量 |
| `check_cache.json` | 474,900 B | 检查结果缓存，TTL 20 分钟 | 读全量 → 改 → 写全量 |
| `progress.json` | 658 B | 当前运行的实时进度（供 GUI 读取） | 每部结束后整份覆盖 |

### 5.2 `items[]` 单条结构（实际字段）

```
id, name, season, kind(youzi|telegram), enabled,
merged_file, output_dir, material_dir,
sources[]: {url, source_id, latest, last_checked},
start_ep, end_ep(本地已收录区间), latest(源最新集),
last_check, last_result, created_at, updated_at …
```

字段全集以 `new_item()` 与 `load_config()` 的 `setdefault` 为准。**没有** `asset_id`、`file_record`、`fingerprint`、`status` 枚举。

### 5.3 与目标数据模型的关系

`docs/06-数据模型与存储规范.md` 定义 Asset / FileRecord / Source / DiscoveredItem / Rule / Task / TaskEvent / ActivityLog / AppSetting / FileOperation（10 个实体）。当前实际对应关系：

| 目标实体 | 当前承载物 | 差距 |
| --- | --- | --- |
| Asset | `items[]` 一条 | 无状态枚举、无 media_type、无 imported_at |
| FileRecord | `merged_file` 一个路径字符串 | 无 size / checksum / file_status / last_verified_at |
| Source | `items[].sources[]` 内嵌数组 | 无独立 id、无 enabled、无 check_interval、无 last_result 结构化 |
| DiscoveredItem | 不持久化（只在内存 `EpisodeRef` / 结果里） | 完全缺失 |
| Rule | 无 | 完全缺失（匹配是硬编码算法） |
| Task | 无（`run_all` 一次性执行） | 完全缺失 |
| TaskEvent | `runs.json` 一条运行摘要 + 文本日志 | 无事件类型、无状态迁移记录 |
| ActivityLog | `logs/<日期>.log` 纯文本 | 不可按对象/级别查询 |
| AppSetting | `watchlist.json.settings` | 无独立表、无版本号 |
| FileOperation | 无 | 完全缺失（合并只有临时文件 + `os.replace`） |

---

## 6. 一次追更的真实时序

```text
1  GUI 点「开始追更」→ engine_cmd(["--check"|""]) → Popen
2  引擎 subprocess 启动 → RunLock 取锁（.running.lock 写 PID）
3  load_config()（setdefault 补齐）→ scan_library 若需要
4  run_all：
   4.1 进度初始化 → ProgressBoard 写 progress.json
   4.2 check_workers=4 并发 check_item（每部）
       a youzi：juhe_catalog → prefetch_details(detail_workers=12) → check_catalog
              → 结果写 check_cache（TTL 20 分钟可复用）
       b telegram：tgsearch -batch -jobs 3（进程内并发，bbolt 独占不能多进程）
              → _tg_group_hits 按正文剧名分组 → _tg_parse_hits 合并集数 → _tg_drop_clips 剔片段
   4.3 有新增的 → run_item：
       a 下载：youzi 走 HLS 分片（segs/<剧名-集数>-<指纹>/ + manifest），
               telegram 走 tdl（下载到素材目录）
       b 合并：merge_incremental → 旧片 + 新片 → VideoMerger 无损追加 → 自检（体积/时长）
              → os.replace 原子覆盖
       c 清理：素材永久删除（不进回收站）
   4.4 写 state.json、runs.json，逐部刷新 progress.json
5  释放 RunLock → 引擎退出
6  收尾：gc_work_dir（白名单 + segs 按每集 mtime）、gc_logs、回收站清理（最高权限任务）
```

---

## 7. 并发与安全机制（已实现并验证）

| 机制 | 实现 | 证据 |
| --- | --- | --- |
| 单实例追更 | `.running.lock` + PID 存活检查 | `RunLock`；实测无锁残留 |
| 清单并发写 | 跨进程锁文件 + `rev` + 旧快照并集 + 降级写入告警 | `config_lock/save_config`；`tests/test_phase01.py` B 组 7 项 |
| 检查并发 | `check_workers=4`；`detail_workers=12` | 130 部实测 29.7 秒 |
| Telegram 并发 | `tgsearch -batch -jobs 3`（进程内） | 会话库 bbolt 独占，不能多进程 |
| 分片断点 | 目录指纹 + manifest 大小校验 + 换源清空 | `tests/test_seg_cache.py` 15 项 |
| 合并替换 | 只 `os.replace`，不再先 `unlink` | `tests/test_phase01.py` A 组 5 项 |
| 计划任务 | `schtasks /Create /RL HIGHEST` + 当前账号；失败自动提权重试 | `gui.py:1723-1777` |

---

## 8. 日志与错误处理（实际）

- `Logger` 类：写 `logs/<YYYY-MM-DD>.log`（逐行 `[HH:MM:SS] 文本`），同时 `print` 到 stdout；打包后 stdout 为 None 时静默跳过。
- 异常处理密度：`updater_core.py` 70 处 `try` / 67 处 `except`；`gui.py` 28 处 `try`。
- 错误表达：**中文文案 + 异常字符串**，无错误码、无错误分类（可重试/不可重试/需人处理）、无结构化字段。
- 用户可见错误：`messagebox.showerror` 直接展示异常文本。
- 日志轮转：`gc_logs` 按 `log_keep_days=30` 删除旧文件。

---

## 9. 版本控制与工作副本状态（实测）

```
git log: 83e2a27 → 1d83ac6 → 802d272 → efdc1f8 → e5c285c → de92143
git status:
  M dist/视频追更管家.exe     ← exe 被跟踪，且 .gitignore 未忽略 dist/*.exe
  M icon.ico                  ← 图标已换（1,261,542 B），未提交
  M docs/PRD.md               ← 长版 PRD（1,109 行），未提交
  D docs/PHASE_0_1_PLAN.md    ← 旧执行文档已从工作副本删除
  D docs/PRODUCTIZATION_AUDIT.md
  D docs/PRODUCT_ARCHITECTURE.md
  ?? docs/00-…09-…（十份新文档，未纳入版本库）
```

**风险**：删掉的三份文档里包含 Phase 0.1 的执行证据与 To-Be 架构；十份新文档尚未提交。若此时重置工作副本，会同时丢失文档与图标改动。

---

## 10. 已知边界（容易误以为"已经有"的东西）

| 容易被误认为已有 | 实际 |
| --- | --- |
| 媒体库列表 / 搜索 / 筛选 | 无。只有"追更清单"列表（按剧名），无文件级检索 |
| 资产状态（正常/缺失/重复） | 无状态字段。缺失靠 `refresh_item_from_file` 反查，不落状态 |
| 规则引擎 | 无。匹配算法（`name_similarity` / `score_title`）不可配置 |
| 任务队列 / 暂停 / 恢复 / 取消单个任务 | 无。只有"停止整个进程" |
| 结构化事件日志 | 无。只有文本日志 + 运行摘要 |
| 数据库 / Repository | 无。直接读写 JSON |
| 备份 / 恢复数据库 | 无。有 GC 与回收站清理，方向相反 |
| 命名模板 | 无。命名规则固定（`build_series_name` 等） |
| 来源独立管理（增删改启停） | 无独立实体。来源写在每部剧的 `sources[]` 里 |
| 首次启动向导 | 无。默认配置硬编码个人路径 |

---

## 11. 与目标架构的目录映射建议（仅建议，未实施）

| 目标目录（05 文档） | 现状可复用来源 |
| --- | --- |
| `desktop/views` | `gui.py` 的 `App` 三标签页 + 4 个对话框类 |
| `application/services` | `run_all` / `run_item` / `match_items` / `check_item` 编排部分 |
| `domain/entities` | `new_item` 的字段集 → 可提炼 Asset / Source；`EpisodeRef` / `CheckResult` → DiscoveredItem |
| `engine/` | 检查、调度、下载、合并、GC（`check_*` / `download_*` / `merge_incremental` / `gc_*`） |
| `adapters/sources` | `check_catalog`（youzi）、`check_telegram`（telegram） |
| `adapters/downloaders` | `hls_download_to` + `run_tdl` |
| `storage/` | `load_config` / `save_config` / `load_state` / `append_run_record` + 5 个 JSON |
| `shared/logging` | `Logger` |

此映射是 Phase 1 的输入，不代表已经执行。

---

**本文不修改任何代码。** 审查命令与输出见 `docs/PROJECT_AUDIT.md` 附录。
