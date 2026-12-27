# 己间 OMIYRA · 当前真实架构（CURRENT ARCHITECTURE）

- 审查对象：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`
- 审查日期：2026-12-27（初版 P3 收口；此后 P4/P5/P6/P7、UI T1–T5、U1–U3、v1.6 逐轮回写）
- 代码基线：Phase 0 时为 `83e2a27`；此后逐阶段提交（提交链见 `git log --oneline`），v1.6 对应 `v1.6.0` 标签
- 证据原则：本文所有结论来自实际读代码、实际跑命令；未验证项标 **待验证**
- 说明：本文描述**现在是什么**，不描述应该是什么。目标架构见 `docs/05-技术架构与工程规范.md`，差距见 `docs/GAP_ANALYSIS.md`

---

## 1. 技术栈（实测）

| 项 | 实测值 | 证据 |
| --- | --- | --- |
| 语言 | Python 3.12.10 | `python -V` |
| GUI | tkinter / Tk 8.6（含 ttk） | `tkinter.TkVersion` |
| SQLite 可用性 | sqlite3 3.49.1（标准库可用） | `sqlite3.sqlite_version` |
| **SQLite 实际使用** | Phase 0 时为 0 处（`updater_core.py` / `gui.py` 里 `sqlite3` 命中 0 条）；❗P2 起另开 `storage/database.py` + `library.db` 影子索引（v1.6 为 schema v6），业务主存仍是 JSON |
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

## 2. 目录结构（真实，2026-12-27 核对，P5 收口）

```text
视频追更管家/
├── app.py                30 行   统一入口；--engine 转发；修 stdout=None
├── gui.py             4,706 行   Tk 界面（8 标签页 + 11 个对话框/输入框类）
├── ui/              3 文件       界面样式层（T1 起）：theme.py（令牌 + apply() + brand_mark()）、
│                            widgets.py（section/empty_state/paint_tree_tags…）、__init__.py
├── updater_core.py    5,146 行   全部业务逻辑（151 个顶层函数/类；P4 插任务打点、P5 改为调用纯模块）
├── video_updater.py     204 行   CLI（--check/--status/--init/--match/--purge-bin/--backup/--restore/--managed…）
├── set_shortcut_aumid.py 145 行  设置快捷方式 AUMID（保持任务栏固定项）
├── build_exe.ps1          30 行  PyInstaller 打包
├── install_daily_task.ps1 49 行  每日任务安装（备用）
├── icon.ico          1,261,542 B 应用图标
├── requirements.txt        403 B 依赖清单（P1 加入，仅第三方包声明）
├── README.md / ARCHITECTURE.md / SKILL.md  三份文档（SKILL.md 供 Agent 速查）
├── docs/            00-09 十份规范 + PRD.md（长版）+ 审查/架构/差距/计划/术语/依赖
├── storage/         5 文件：database.py（SQLite 索引，schema v6，12 张业务表）、migrate_json.py、
│                            library.py、repository.py（JSON 主存）、__init__.py
├── shared/          3 文件：errors.py（8 错误码）、schema.py（进度契约 v1）、__init__.py
├── adapters/        2 文件：ids.py（内容派生行 id）、__init__.py
│   └── sources/     4 文件：base.py（DiscoveredItem + SourceAdapter + 能力自检）、
│                            youzi.py（柚子/野果）、telegram.py、__init__.py（注册表）
├── domain/          2 文件：task.py（12 态常量 + 转换表 + 校验函数）、__init__.py
├── engine/          16 文件：rule_engine.py（六条件 + AND/OR + 三动作）、tasks.py（TaskRecorder）、
│                            fileops.py（文件操作判定与启动对账）、scheduler.py（重试/闸门）、
│                            verify.py（通用校验）、naming.py（命名模板）、paths.py（唯一名 + 安全移动）、
│                            backup.py（索引库备份恢复）、managed.py（受管文件清单）、
│                            overview.py（U1 总览页只读聚合：媒体库/任务/活动/来源/清单/规则）、
│                            sources_due.py（U2 来源到期判定：间隔/下次检查/到期待查）、
│                            source_events.py（U3 自动检查"要不要记一条活动"的判定）、
│                            recovery.py（v1.6 没能确认结果的文件操作：判定建议 + 四种收尾动作）、
│                            activity.py（v1.6 活动流导出：txt/CSV 转义/默认文件名）、
│                            preflight.py（环境体检）、__init__.py
├── tests/          15 文件：test_phase01 / test_seg_cache / test_repository /
│                            test_p2_migration / test_p3_sources_rules / test_p4_tasks /
│                            test_p4_engine_wiring / test_p5_files / test_p7_gate /
│                            test_ui_overview / test_ui_sources_due / test_source_events /
│                            test_recovery / test_activity / test_source_history
│                            （2026-12-27 实测 15 套逐套 exit=0；跑完五个 JSON 数据文件 sha256 不变）
├── .work/           验证脚本与截图（不入库）
├── library.db       SQLite 索引（gitignore，删了只丢索引与任务历史）
├── backups/         索引库与清单的备份（gitignore，最多 10 份）
├── dist/视频追更管家.exe  历史产物（P1 起移出版本库，仅本地保留）
└── 运行时数据：watchlist.json 130,787 B / state.json 21,804 B /
    runs.json 1,026,520 B / check_cache.json 474,902 B / progress.json 711 B
```

**关键事实**：`storage/ shared/ adapters/ engine/ domain/` 五层已经存在于磁盘（P1–P5 陆续开出），
但仍**按"不搬目录、不重写"的方式挂在原平铺结构旁边**——`updater_core.py` 仍是业务主体，
GUI 仍以 JSON 清单为主存。`.work/` 与 `library.db`、`backups/`、`dist/` 之外没有任何新目录。
P4 新开的 `domain/` 只有任务状态机一个文件，理由是它是唯一"判错就会悄悄写坏数据"的地方；
P5 把"校验 / 命名 / 落位 / 备份 / 受管"五件事抽成 `engine/` 下的纯函数模块（互不 import 彼此，
也不 import `updater_core`），core 只做编排——这样它们能脱离整个追更流程被测试。
没有 `desktop/ application/` 层，没有 `main.py`，没有 `pyproject.toml`，没有 `CHANGELOG`。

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
| 13 | **文件安全编排（P5 新增，逐个都是薄封装，实现落在 `engine/`）** | `_verify_mod` `_paths_mod` `_managed_mod` `_naming_mod` `_move_into_place` `_verify_output_file` `_mark_material` `_record_verify` `_rule_actions_for` `_claim_item_output` `_series_paths` `_episode_span` `_resolve_stem` `_same_as_merged` `_pick_final_path` |

**结构特征（事实，非评价）**：
- 一个 5,146 行模块同时承担「HTTP 客户端 + HLS 下载器 + 解密 + 站点解析 + Telegram 解析 + 文件名规则 + 合并 + GC + 配置 + 日志 + 调度」。
- 来源差异靠 `item["kind"]` 分支（`youzi` / `telegram`）在 `run_item`、`check_*` 内散开，没有统一接口。
- 没有领域实体：`item` 是裸 dict，键名直接出现在 50+ 个函数里（唯一例外是 `domain/task.py` 的任务状态机，P4 加入）。
- **任务实体在 P4 出现，但只在"影子"位置**：一次运行仍是一次 `run_all`，进度写 `progress.json`、
  历史追加 `runs.json`；`library.db` 的 `task` / `task_event` 只是**旁路记录**，
  由 `engine/tasks.py::TaskRecorder` 从 `run_all` / `run_item` / `merge_incremental` 里"顺手写一笔"，
  业务不读它。这样记录层整块失效也不影响追更（`test_p4_engine_wiring.py::W4` 固化）。
- **P5 的判断逻辑首次离开 core**：校验、命名、唯一名/跨盘移动、备份、受管清单五个模块互相不 import，
  也不 import `updater_core`，因此可以脱离整条追更链单独测试（`test_p5_files.py` 81 项就是这么跑的）。
  core 里留下的只有 13 类那批 `_xxx_mod()` 懒加载与几个 `_pick_*` 决策函数。
- **P5 给 `merge_incremental` 加了一个参数**：`naming_template: str = ""`。默认空串时行为与 P4 完全一致，
  这保证了"不配置规则就不改变旧行为"。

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

`docs/06-数据模型与存储规范.md` 定义 Asset / FileRecord / Source / DiscoveredItem / Rule / Task / TaskEvent / ActivityLog / AppSetting / FileOperation（10 个实体）+ P5 新增的 ManagedFile。当前实际对应关系：

| 目标实体 | 当前承载物 | 差距 |
| --- | --- | --- |
| Asset | `items[]` 一条（索引层另有 `asset` 表） | 业务主存仍是裸 dict；`asset` 表只是索引 |
| FileRecord | `merged_file` 一个路径字符串（索引层另有 `file_record` 表） | 业务无 size / checksum / file_status 的权威记录；**P5 起校验结果会写进索引层的 `file_record`**（`record_verify`），但业务判断仍不读它 |
| Source | `items[].sources[]` 内嵌数组（索引层另有 `source` 表，P3） | 业务仍按内嵌数组判断；`source` 表供来源页使用 |
| DiscoveredItem | 索引层 `discovered_item` 表（P3） | 已落库，但只有"来源检查"这一条写入路径 |
| Rule | `app_setting` 的 `rules` 键（P3） | 已落库，**P5 起 `naming` 动作在 `run_item` 里真正被读**（该条目命中的第一条规则）；`target_dir` 只在条目没有 `output_dir` 时生效 |
| Task | 索引层 `task` 表（P4），由 `TaskRecorder` 旁路写入 | ❗**已有任务实体，但业务不读它**：编排仍是 `run_all` 一气跑完 |
| TaskEvent | 索引层 `task_event` 表（P4，`seq` 同任务内单调） | 已落库；事件类型是字符串常量，尚无枚举校验 |
| ActivityLog | 索引层 `activity_log` 表（P4）= `logs/<日期>.log` 纯文本 | ❗双写只铺了 run 起止/状态违规/文件对账几类，检查与匹配的细粒度还没写 |
| AppSetting | `watchlist.json.settings` + `app_setting` 表 | 索引层有表，业务仍以 JSON 为准 |
| FileOperation | 索引层 `file_operation` 表（P4），由 `merge_incremental` 在 `os.replace` 前后写入 | ❗已记录"本程序自己的替换"，不是全盘文件审计；`NEEDS_RECOVERY` 尚无界面处理动作（只弹窗报账） |
| **ManagedFile** | 索引层 `managed_file` 表（**P5**，`path_key` 主键） | **P5 起业务真的读它**：`_pick_final_path` 用它裁决"能不能覆盖"，`run_item` 在素材改名时用它判断"这个同名文件是不是我的"。这是唯一"业务依赖索引库"的地方，因此清单缺失时一律退化为"不覆盖" |

---

## 6. 一次追更的真实时序

```text
1  GUI 点「开始追更」→ engine_cmd(["--check"|""]) → Popen
2  引擎 subprocess 启动 → scheduler.run_guarded：RunGate 抢进程内锁 + 复用 RunLock（.running.lock 写 PID）
   抢不到就输出"已有任务在跑"并退出码 3，绝不并行开工（P4）
3  load_config()（setdefault 补齐）→ scan_library 若需要
4  run_all（P4 在外套了一层任务记录，内层逻辑一行未改）：
   4.0 TaskRecorder 建 run 任务 → PENDING → PREPARING → 写 activity(run_start)
   4.1 进度初始化 → ProgressBoard 写 progress.json
   4.2 check_workers=4 并发 check_item（仅"只检查"且 >4 部时；真追更串行）
       a youzi：juhe_catalog → prefetch_details(detail_workers=12) → check_catalog
              → 结果写 check_cache（TTL 20 分钟可复用）
       b telegram：tgsearch -batch -jobs 3（进程内并发，bbolt 独占不能多进程）
              → _tg_group_hits 按正文剧名分组 → _tg_parse_hits 合并集数 → _tg_drop_clips 剔片段
       * 每部进来先 create_item（子任务，PREPARING→checking），进度节流写 task.progress
   4.3 有新增的 → run_item：
       a 下载：youzi 走 HLS 分片（segs/<剧名-集数>-<指纹>/ + manifest），
               telegram 走 tdl（下载到素材目录）；进下载前 step(DOWNLOADING)
              → 落位走 _move_into_place（同盘 os.replace / 跨盘 copyfile→校验→replace→删源）
              → _verify_output_file(require_duration=True) 不通过即报"第 N 集校验未通过"
              → _mark_material（清单里登记 material）
       b 合并：merge_incremental(naming_template=规则里的模板)
              → 模板渲染（失败回落 build_series_name）
              → _pick_final_path（同名只能是"旧成片/受管/条目记的成片"才允许覆盖，否则唯一名）
              → VideoMerger 无损追加 → 自检（体积/时长）+ _verify_output_file(building)
              → begin_fileop(replace) → _move_into_place 原子覆盖 → TARGET_VERIFIED → COMPLETED
              → 落位后再 _verify_output_file(final) + _record_verify（写 file_record）
              → _mark_output（清单里登记 output）
              → step(VERIFYING/merge_start → ORGANIZING/merge_done)
       c 清理：素材永久删除（不进回收站）
       * _finish() 统一收口：error→FAILED、skip→NEEDS_ATTENTION、其余→COMPLETED
   4.4 写 state.json、runs.json，逐部刷新 progress.json
   4.5 串行循环在**条目边界**检查取消；finally 里按 summary 有无写 run 的 COMPLETED/CANCELLED/FAILED
5  释放 RunLock → 引擎退出（自己开的录制器连接在这里 close）
6  收尾：gc_work_dir（白名单 + segs 按每集 mtime）、gc_logs、回收站清理（最高权限任务）
7  GUI 侧：启动 500ms 后 fileops.reconcile() 对账上次未收尾的文件替换（只判断不改文件）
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
- 提交链从 `1696e6f`（Phase 0 四份审查）起，依次 `9756d8a`（P1 文档）→ `735662d`（P1 代码）→ `5b57cd8`（改名同步）→ `681a940`（P2 媒体库）→ `4ca700a`（P2 状态回写）→ `6d7d9da`(P3 代码) → `06f4e5b`(P3 文档)，其后是 P4 的提交与 `v0.4.0-tasks` 标签（最新以 `git log --oneline -n 8` / `git tag` 为准）。
- 运行时数据与索引不入库：`watchlist.json` / `state.json` / `runs.json` / `check_cache.json` / `progress.json` / `library.db` / `.work/`。

---

## 10. 已知边界（容易误以为"已经有"的东西）

> 下表是 **Phase 0 的原始快照**，保留以记录起点；右侧"实际"列加 ❗ 的是被后续阶段改过的，
> 以当前代码为准（P1 已加 Repository/错误码/进度契约、P2 已加媒体库索引与页面、
> P3 已加来源与规则、P4 已加任务记录/文件对账/任务页）。

| 容易被误认为已有 | 实际 |
| --- | --- |
| 媒体库列表 / 搜索 / 筛选 | ❗P2 已实现（第 4 标签「媒体库」，搜索 + 全部/缺失/疑似重复三视图）；❗v1.6 补上按列排序（八列，点表头切换升降序）与按扩展名筛选（下拉选项按库内实际格式生成） |
| 资产状态（正常/缺失/重复） | ❗P2 已实现（`asset.status`、`file_record.file_status`，重扫更新） |
| 规则引擎 | ❗P3 已实现条件/动作与测试模式；❗P5 起 `naming` 动作在 `run_item` 里真正被读（该条目命中的第一条规则），`target_dir` 仅在条目无 `output_dir` 时生效 |
| 任务队列 / 暂停 / 恢复 / 取消单个任务 | ❗P4 部分实现 + P7-B 补界面：`task` 表 + 状态机 + 任务页（「重试选中」重跑一部、「取消这轮」= 运行监控的「停止」）；**暂停/恢复明确不支持**（执行器没有这能力，界面也不放按钮）；仍**没有"任务队列"**——一轮内串行，没有等待排队的池 |
| 结构化事件日志 | ❗P4 已实现：`task_event`（带 `seq`）+ `activity_log`，任务页可按任务查；文本日志继续保留；❗v1.6 活动子页加级别/类型/关键词筛选 + 导出（UTF-8 BOM txt）+ 清空（先自动导出留底再删） |
| 数据库 / Repository | ❗P1 已加 `storage/repository.py`（JSON 后端）；❗P2 已加 SQLite `library.db`（影子索引，**v1.6 起 schema v6**）；业务主存仍是 JSON。**唯一例外**：`managed_file` 被落位决策读取（P5），读不到就退化为"不覆盖" |
| 备份 / 恢复数据库 | ❗P5 已实现（`engine/backup.py` + 任务页两个按钮 + CLI `--backup/--restore/--list-backups`）：只备索引库与清单，**不含媒体文件**，最多留 10 份，恢复前先给当前库自保一份 |
| 命名模板 | ❗P5 起生效（`engine/naming.py`，模板来自规则 action）；留空则沿用 `build_series_name`，旧行为零变化 |
| 文件校验 | ❗P5 已实现（`engine/verify.py`）：存在/非零/可读/时长/可选 SHA-256，六态结果写 `file_record`；**校验失败不回滚已落位成片** |
| 同一文件"能不能覆盖"的判定 | ❗P5 已实现（受管清单 `managed_file`）：只有本程序写出/认领的文件允许覆盖，其余改唯一名；素材改名那次"先 unlink 再 replace"的**静默删用户文件**问题同时修掉 |
| 来源独立管理（增删改启停） | ❗P3 已实现（`source` 表 + 第 5 标签「来源」），同时保留旧 `item.sources[]` 语义；❗v1.6 加「检查历史」（`source_check` 流水，只增不删） |
| 文件操作审计表 | ❗P4 已实现 `file_operation`，但只记录**本程序自己的替换**（`merge_incremental` 的 `os.replace`），不是全盘文件审计；❗v1.6 起 `NEEDS_RECOVERY` 有「需要人工处理的文件」入口：逐条给建议（确认完成 / 把临时文件放回 / 重试 / 标为丢失），「一键落定」只收"目标大小与预期一致"的那批，唯一动磁盘的动作是目标缺失时把临时文件放回 |
| 首次启动向导 | ❗P6 已实现（`WelcomeWizard`，`gui.py --wizard`）：只解决"东西放哪"，不阻断启动，关掉不再反复弹 |

---

## 11. 与目标架构的目录映射建议（仅建议，未实施）

| 目标目录（05 文档） | 现状可复用来源 | 状态 |
| --- | --- | --- |
| `desktop/views` | `gui.py` 的 `App` 七标签页 + 6 个对话框/输入框类 | 未搬（P1–P5 只加边界，不动结构） |
| `application/services` | `run_all` / `run_item` / `match_items` / `check_item` 编排部分 | 未拆；❗P4 只把入口收到 `scheduler.run_guarded` |
| `domain/entities` | `new_item` 的字段集 → Asset / Source；`EpisodeRef` / `CheckResult` → DiscoveredItem | 未拆；❗P3 已有 `DiscoveredItem` 实体类，❗P4 已有 `domain/task.py` 任务状态机 |
| `engine/` | 检查、调度、下载、合并、GC | ❗P3 落了 `rule_engine.py`，❗P4 落了 `tasks.py` / `fileops.py` / `scheduler.py`，❗P5 落了 `verify.py` / `naming.py` / `paths.py` / `backup.py` / `managed.py`，❗U1–U3 落了 `overview.py` / `sources_due.py` / `source_events.py`，❗v1.6 落了 `recovery.py` / `activity.py`；抓取与合并主体仍在 `updater_core.py` |
| `adapters/sources` | `check_catalog`（youzi）、`check_telegram`（telegram） | ❗P3 已落包壳（`adapters/sources/`），原函数未搬 |
| `adapters/downloaders` | `hls_download_to` + `run_tdl` | 未做（计划外，暂不排期） |
| `storage/` | `load_config` / `save_config` / `load_state` / `append_run_record` + 5 个 JSON | ❗P1/P2 已落 `repository.py` / `database.py` / `library.py`；JSON 仍是主存 |
| `shared/logging` | `Logger` | 未拆；❗P1 已落 `shared/errors.py` / `schema.py` |

此映射是 Phase 1 的输入，不代表已经执行。

---

**本文不修改任何代码。** 审查命令与输出见 `docs/PROJECT_AUDIT.md` 附录。

