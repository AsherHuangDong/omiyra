# 己间 OMIYRA · 当前真实架构（CURRENT ARCHITECTURE）

- 审查对象：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`
- 审查日期：2026-12-27（P3 收口时复核目录与测试，§2/§9 已按当前真实更新）
- 代码基线：Phase 0 时为 `83e2a27`；此后 P1/P2/P3 逐阶段提交（提交链见 `git log --oneline`）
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

## 2. 目录结构（真实，2026-12-27 核对，P3 收口）

```text
视频追更管家/
├── app.py                40 行   统一入口；--engine 转发；修 stdout=None
├── gui.py             2,839 行   Tk 界面（6 标签页 + 7 个对话框类）
├── updater_core.py    4,673 行   全部业务逻辑（151 个顶层函数/类，P3 未改动其抓取逻辑）
├── video_updater.py     143 行   CLI（--check/--status/--init/--match/--purge-bin…）
├── set_shortcut_aumid.py 145 行  设置快捷方式 AUMID（保持任务栏固定项）
├── build_exe.ps1          30 行  PyInstaller 打包
├── install_daily_task.ps1 49 行  每日任务安装（备用）
├── icon.ico          1,261,542 B 应用图标
├── requirements.txt        403 B 依赖清单（P1 加入，仅第三方包声明）
├── README.md / ARCHITECTURE.md / SKILL.md  三份文档（SKILL.md 供 Agent 速查）
├── docs/            00-09 十份规范 + PRD.md（长版）+ 审查/架构/差距/计划/术语/依赖
├── storage/         5 文件：database.py（SQLite 索引，schema v2，6 表）、migrate_json.py、
│                            library.py、repository.py（JSON 主存）、__init__.py
├── shared/          3 文件：errors.py（8 错误码）、schema.py（进度契约 v1）、__init__.py
├── adapters/        2 文件：ids.py（内容派生行 id）、__init__.py
│   └── sources/     4 文件：base.py（DiscoveredItem + SourceAdapter + 能力自检）、
│                            youzi.py（柚子/野果）、telegram.py、__init__.py（注册表）
├── engine/          2 文件：rule_engine.py（六条件 + AND/OR + 三动作）、__init__.py
├── tests/           5 文件 147 项：test_phase01(23) / test_seg_cache(15) /
│                            test_repository(31) / test_p2_migration(25) / test_p3_sources_rules(53)
├── .work/           验证脚本与截图（不入库）
├── library.db       SQLite 索引（gitignore，删了只丢索引）
├── dist/视频追更管家.exe  历史产物（P1 起移出版本库，仅本地保留）
└── 运行时数据：watchlist.json 130,787 B / state.json 21,804 B /
    runs.json 1,026,520 B / check_cache.json 474,902 B / progress.json 711 B
```

**关键事实**：`storage/ shared/ adapters/ engine/` 四层已经存在于磁盘（P1–P3 陆续开出），
但仍**按"不搬目录、不重写"的方式挂在原平铺结构旁边**——`updater_core.py` 仍是业务主体，
GUI 仍读 JSON 清单。`.work/` 与 `library.db`、`dist/` 之外没有任何新目录。
没有 `desktop/ application/ domain/` 层，没有 `main.py`，没有 `pyproject.toml`，没有 `CHANGELOG`。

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

Phase 0 时的原始状态（保留作对照）：`83e2a27 → 1d83ac6 → 802d272 → efdc1f8 → e5c285c → de92143`，
当时工作副本里有 `M dist/视频追更管家.exe`、`M icon.ico`、`M docs/PRD.md`、
`D docs/PHASE_0_1_PLAN.md` 等一批未提交改动，且 exe 被 Git 跟踪。

当前状态：

- `dist/*.exe` 已在 **P1 移出版本库**（`.gitignore` 覆盖），本地文件仍保留但不入库；`icon.ico`、`docs/PRD.md`、十份规范文档均已提交。
- 提交链从 `1696e6f`（Phase 0 四份审查）起，依次 `9756d8a`（P1 文档）→ `735662d`（P1 代码）→ `5b57cd8`（改名同步）→ `681a940`（P2 媒体库）→ `4ca700a`（P2 状态回写），其后是 P3 的提交与 `v0.3.0-sources-rules` 标签（最新以 `git log --oneline -n 8` / `git tag` 为准）。
- 运行时数据与索引不入库：`watchlist.json` / `state.json` / `runs.json` / `check_cache.json` / `progress.json` / `library.db` / `.work/`。

---

## 10. 已知边界（容易误以为"已经有"的东西）

> 下表是 **Phase 0 的原始快照**，保留以记录起点；右侧"实际"列加 ❗ 的是被后续阶段改过的，
> 以当前代码为准（P1 已加 Repository/错误码/进度契约、P2 已加媒体库索引与页面、P3 已加来源与规则）。

| 容易被误认为已有 | 实际 |
| --- | --- |
| 媒体库列表 / 搜索 / 筛选 | ❗P2 已实现（第 4 标签「媒体库」，搜索 + 全部/缺失/疑似重复三视图） |
| 资产状态（正常/缺失/重复） | ❗P2 已实现（`asset.status`、`file_record.file_status`，重扫更新） |
| 规则引擎 | ❗P3 已实现条件/动作与测试模式；**未接入执行链**，动作 `naming` 不生效 |
| 任务队列 / 暂停 / 恢复 / 取消单个任务 | 无。只有"停止整个进程"（P4 才做任务化） |
| 结构化事件日志 | 无。只有文本日志 + 运行摘要（P4/P5） |
| 数据库 / Repository | ❗P1 已加 `storage/repository.py`（JSON 后端）；❗P2 已加 SQLite `library.db`（影子索引，GUI 不读） |
| 备份 / 恢复数据库 | 无。只有 `watchlist.json` 迁移前的字节级备份 + GC / 回收站清理 |
| 命名模板 | ❗P3 规则里能填命名动作，但**只保存不生效**；实际命名仍固定（`build_series_name` 等） |
| 来源独立管理（增删改启停） | ❗P3 已实现（`source` 表 + 第 5 标签「来源」），同时保留旧 `item.sources[]` 语义 |
| 首次启动向导 | 无。默认配置仍硬编码个人路径（P6 处理） |

---

## 11. 与目标架构的目录映射建议（仅建议，未实施）

| 目标目录（05 文档） | 现状可复用来源 | 状态 |
| --- | --- | --- |
| `desktop/views` | `gui.py` 的 `App` 六标签页 + 7 个对话框类 | 未搬（P1–P3 只加边界，不动结构） |
| `application/services` | `run_all` / `run_item` / `match_items` / `check_item` 编排部分 | 未拆 |
| `domain/entities` | `new_item` 的字段集 → Asset / Source；`EpisodeRef` / `CheckResult` → DiscoveredItem | 未拆；❗P3 已有 `DiscoveredItem` 实体类 |
| `engine/` | 检查、调度、下载、合并、GC | ❗P3 只落了 `engine/rule_engine.py`；其余仍在 `updater_core.py` |
| `adapters/sources` | `check_catalog`（youzi）、`check_telegram`（telegram） | ❗P3 已落包壳（`adapters/sources/`），原函数未搬 |
| `adapters/downloaders` | `hls_download_to` + `run_tdl` | 未做（P4） |
| `storage/` | `load_config` / `save_config` / `load_state` / `append_run_record` + 5 个 JSON | ❗P1/P2 已落 `repository.py` / `database.py` / `library.py`；JSON 仍是主存 |
| `shared/logging` | `Logger` | 未拆；❗P1 已落 `shared/errors.py` / `schema.py` |

此映射是 Phase 1 的输入，不代表已经执行。

---

**本文不修改任何代码。** 审查命令与输出见 `docs/PROJECT_AUDIT.md` 附录。
