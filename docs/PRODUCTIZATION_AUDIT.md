# Video Library Agent V1.0 · Phase 0 产品化架构审计

> 审计对象：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`（对外仓库 `AsherHuangDong/video-updater`）
> 审计时点：2026-12-27，代码版本为仓库 `main@eaa595e` 之后的工作副本
> 审计纪律：**本报告只做审计，未修改任何业务代码**；未删除、移动、覆盖任何用户视频；未改动配置、数据库、任务计划
> 注意：审计过程中发现工作副本里**已存在一份未提交的 `updater_core.py` 改动**（HLS 分片断点续传），不是本次审计产生的，详见 §14
> 行号基准：`updater_core.py` 4397 行、`gui.py` 1803 行、`video_updater.py` 143 行、`app.py` 40 行

---

## 1. 当前架构真实情况

### 1.1 物理结构

四个 Python 文件，共 6383 行，全部落在一个目录（`TOOL_DIR`）：

| 文件 | 行数 | 实际职责 |
| --- | --- | --- |
| `updater_core.py` | 4397 | **承担 12 类职责**：路径/依赖探测、配置读写、成片库扫描、命名与匹配、检查（影库+Telegram）、下载（HLS/直链/tdl）、增量合并、垃圾回收、回收站提权、计划任务、进度板、日志 |
| `gui.py` | 1803 | 三标签页界面 + 每日任务注册 + 提示/弹窗 + 静默清理触发 |
| `video_updater.py` | 143 | argparse 命令分发（7 个子命令） |
| `app.py` | 40 | 打包入口，`--engine` 转发到 `video_updater.main()` |

`updater_core.py` 单文件 4397 行是本次审计最重要的结构性事实：**除 UI 之外的一切都在一个模块里**，且模块级状态（见 §3.2）被所有功能共享。

### 1.2 运行时形态（与文档一致）

- 双进程：GUI 进程 `pythonw gui.py`（或 `视频追更管家.exe`）＋ 引擎子进程 `engine_cmd()` 拼出，见 `gui.py:670 start_task` 与 `updater_core.py:133 engine_cmd`。
- 进程间只通过文件通信：`progress.json`（`ProgressBoard`，0.4s 节流）、`logs\<日期>.log`（GUI 正则解析，`gui.py:884 poll` → `_tail_log`）、`.running.lock`（`RunLock` + `pid_alive`）。
- 打包形态：`dist\视频追更管家.exe`，21,418,071 字节，`--onefile --windowed`。

### 1.3 真实第三方依赖（与文档不符，见附录 A）

代码里是**函数内延迟导入**，静态看顶层全是标准库，但运行时强依赖三个外部包：

| 依赖 | 位置 | 用途 | 环境实测 |
| --- | --- | --- | --- |
| `requests` | `updater_core.py:1530`（`_http_get` 内） | 全部 HTTP（检查、HLS 分片、直链、密钥） | 2.32.4，已装 |
| `pycryptodome`（`Crypto.Cipher.AES`） | `:1580`（`hls_download_to` 内） | HLS AES-128 分片解密 | 3.23.0，已装 |
| 聚合影库内部模块 `juhe.net`（`parse_playlist`/`pick_variant`） | `:1581` | HLS 播放列表解析、清晰度选择 | 来自 `D:\tools\youzi-dl`，靠 `sys.path` 注入 |

另有一个隐式运行时依赖：`merge_core()`（`:629`）把 `VIDEOMERGER_DIR` 插入 `sys.path` 后 `import merge_core`，合并、探测、命名解析、时长校验、写章节全部来自 VideoMerger 工程。

**打包验证（实测，非推断）**：把 exe 与真实 `watchlist.json` 复制到临时目录 `%TEMP%\vu_audit`，执行 `视频追更管家.exe --engine --check --item 1a2ae1b166c-78823`：
- 退出码 0，耗时 6 秒；
- 日志出现真实结论：`[野果短剧] 全部剧集 共 4 集，最新第 4 集（柚子短剧 没有解析到集数）` → `改用 野果短剧（第 4 集最全）` → `已是最新：本地第 4 集，站点第 4 集`。

结论：**打包版的网络检查链路可用**（说明 `requests` 已被收进包）。`Crypto` 在 CArchive 内有 42 个 `.pyd`（`_raw_aes.pyd`、`_raw_aesni.pyd` 等），但 **HLS AES 解密路径未做真机实测**，见 §9 风险 R3。

### 1.4 数据面

全部业务数据在 `TOOL_DIR`（exe / 脚本旁边）：

| 文件 | 实测体积 | 结构 |
| --- | --- | --- |
| `watchlist.json` | 130,774 B | `{version:1, settings:{39 键}, items:[133]}` |
| `state.json` | 21,804 B | `items{}`（每条目上次结果）＋ `last_run` / `last_summary` |
| `runs.json` | 1,026,544 B | 运行历史数组，`MAX_RUNS=50` 截断（`:290`） |
| `check_cache.json` | 474,902 B | 每条目 `CheckResult` 快照 + 时间戳，20 分钟 TTL |
| `progress.json` | 672 B | `ProgressBoard` 快照 |
| `logs\*.log` | 每日一个 | 人读流水 + `recycle_purge_*.log` 清单 |

`state.json` 已有 21 KB、`runs.json` 已过 1 MB：这是 JSON 承载业务数据的规模信号，与 §5 的迁移判断直接相关。

### 1.5 扩展面（哪里写死了）

- 类型不是抽象，是分支：`item["kind"]` 只有 `"youzi"` / `"telegram"` 两个取值，检查层在 `run_item`（`:3332`）里按 kind 分派到 `check_catalog`（`:1294`）或 `check_telegram`（`:2314`），下载层分派到 `download_catalog`（`:1805`）或 `download_telegram`（`:2554`）。
- 站点身份硬编码在核心：`SRC_LABELS = {"youzi": "柚子短剧", "yeguo": "野果短剧"}`、`SRC_DOMAINS = {"youzi": ("youzidj.com",), "yeguo": ("yeguodj.com",)}`（`:1088`、`:1092`）。
- 个人路径进了默认配置：`default_config`（`:495`）里 `material_dir = r"C:\Users\黄东\Downloads\Telegram Desktop"`、`library_dir = r"F:\girls"`；模块顶部 `FFMPEG_DEFAULT = D:\ffmpeg-8.0.1-full_build\bin\ffmpeg.exe`（`:149`）。

---

## 2. 当前架构的优点与必须保留的设计

这七条是产品资产，不是历史包袱。任何重构都不得改变其语义：

| # | 设计 | 证据 | 为什么必须保留 |
| --- | --- | --- | --- |
| 1 | GUI 与引擎分进程，关界面不中断追更 | `gui.py:670` + `updater_core.py:133` | 用户真实使用方式：点完就关，第二天地看结果 |
| 2 | 条目级串行、预读并发 | `run_all` `:3584`；`prefetch_details` 12 路 | 串行保证进度可读且写入有序；并发只放在纯读的 HTTP 上，是被实测数据校准过的（6 路 30s / 12 路 9.5s / 20 路 7.4s，见 `:519-521` 注释） |
| 3 | 成片原位替换，路径与命名不变 | `merge_incremental` `:2650`、`item_output_dir` | 产品核心价值：用户的库不被搬动，播放器历史不失效 |
| 4 | 合并前有安全闸，合并后有自检 | `:3557-3562`、`:2756-2762`（`core.verify_output` 校验时长/帧数/音频时长/源间隙） | 一次网络抽风不能换掉整部剧 |
| 5 | 仅限白名单删除 | `cleanup_downloaded` `:2808`、`_own_output_dirs` | 绝不碰用户自己的视频 |
| 6 | Telegram 会话库单实例 | `_TGSEARCH_LOCK` `:1920`、`tg_prefetch_searches` | bbolt 独占锁，多进程必挂，这是环境事实 |
| 7 | 引擎写配置保留磁盘 settings | `save_config(keep_disk_settings=True)` `:568`，调用点 `:3607/3634/3674/3740/3945/4396` | 已修过一次真实事故（每日定时被盖回 09:00） |

另有两条产品级约定必须固化进 V1.0：**没有手动清理按钮**（垃圾回收全自动）、**弹窗一律居中**（`gui.py:55 center_window`）。

---

## 3. 架构耦合问题

按"会不会导致数据损失或无法交付"排序。

### 3.1 配置是裸 JSON，且写回是整份覆盖（严重度：高）

`save_config`（`:568`）做的是 `write_json(CONFIG_FILE, cfg)`——整份覆盖。两个进程各自持有内存副本：

- GUI 侧 10 处直接写：`gui.py` 的 `298 / 500 / 558 / 639 / 654 / 666 / 689 / 758 / 815 / 911`；
- 引擎侧 6 处写，全部带 `keep_disk_settings=True`。

`keep_disk_settings` **只保护 `settings`，不保护 `items`**（代码见 `:576-581`：`cfg["settings"] = disk["settings"]`，items 仍用内存版本）。

当前不出事故，靠的是 UI 层自律：`_guard_running`（`gui.py:515`）在 add/edit/delete 前检查 `.running.lock`，任务在跑就拒绝改清单。但这是**界面层的约定，不是数据层的保证**：
- 新入口（CLI `--item`、MCP、脚本、第二个 GUI 实例）不经过这个检查；
- 定时任务在跑时，任何直接改 `watchlist.json` 的工具都会与引擎的收尾写回打架，后被写者胜出；
- `new_item` 的 id 是 `f"{ms:x}-{abs(hash(name))%100000:05d}"`（`:600`），依赖进程级字符串 hash，不具可重现性（现存 id 已落盘，所以不影响既有数据，但无法从名字反推 id）。

结论：**需要在数据层引入事务与唯一写者**，而不是靠 UI 记得加 `_guard_running`。

### 3.2 七个模块级可变字典 + 两个 bool 充当全局状态（严重度：高）

| 全局 | 位置 | 生命周期 |
| --- | --- | --- |
| `_LIB_DIR_CACHE` | `:678` | 进程级，按目录 mtime 判失效 |
| `_CHECK_CACHE` / `_CHECK_CACHE_LOADED` | `:979-980` | 进程级 + 落盘，20 分钟 TTL |
| `_DETAIL_CACHE` / `_DETAIL_ERRORS` / `_DETAIL_TTL=900` | `:1083-1085` | 进程级，`clear_detail_cache()` 每轮清 |
| `_TG_SEARCH_MEM` | `:1922` | 进程级，`run_all` 开跑清空 |
| `_TG_CHECK_MEM` | `:2333` | 同上 |
| `_TASK_EXISTS_MEM` | `:3006` | 60 秒缓存 |
| `_PURGE_TRIGGER_MEM` | `:3032` | 300 秒防抖 |

这些缓存是 130 部剧 72s → 30s 的性能来源，必须保留；但它们是**隐式单例**，凡是"把条目处理并行化"的改造都会踩：两个线程同时写 `_TG_SEARCH_MEM`、同时 `clear_detail_cache()`，行为不可预测。V1.0 应把它们收敛为一个显式的 `CacheRegistry`（带锁、可注入、可测试），而不是散在模块顶层。

### 3.3 Provider 逻辑写死在引擎（严重度：高，直接决定扩展成本）

- 检查：`check_catalog`（`:1294`，聚合影库，走 spec + 多源比较）与 `check_telegram`（`:2314`，频道搜索 / 频道扫描两条子路径）是两套完全独立的实现，没有共同接口；
- 下载：`download_catalog` → `download_by_spec` → `hls_download_to`（HLS/直链），`download_telegram` → `tdl` 子进程；命名、校验、清理逻辑各自重复；
- 分派：全靠 `run_item` 里对 `kind` 的判断。

后果：新增一个片源（第三个站、网盘、RSS、本地 NAS）必须改 `updater_core.py` 里 3~4 处，且要读懂 4397 行上下文。这与"声明式适配器、新增站点少改代码"的产品要求直接冲突。

### 3.4 调度能力散落在 GUI（严重度：中）

- 每日任务注册在 `gui.py`：`query_task_time`（`:1704`）、`register_task`（`:1758`）、`_register_task_elevated`，直接 `subprocess.run(["schtasks", ...])`（`:1709/1745/1764`）；
- 回收站每小时任务在 `updater_core.py`：`register_purge_task`（`:3069`）、`purge_task_exists`、`run_purge_task`；
- 进程终止在 GUI：`taskkill`（`gui.py:736`）。

同一个能力（Windows 计划任务）有两套实现、两处权限策略。无人值守、CLI-only、将来服务化都会缺少入口。

### 3.5 重复定义与别名（严重度：低，但会误导改造）

- `VIDEO_EXTS` 定义两次：`:152`（扫描用）与 `:3134`（回收站清理用，语义不同但同名）；
- `_CN_NUM` 定义两次：`:154` 与 `:1870`；
- `check_youzi = check_catalog`（`:1376`）别名；
- 文件路径常量分布在三处：`CONFIG_FILE`（`:52`）、`PROGRESS_FILE`/`RUNS_FILE`（`:287-289`）、`CHECK_CACHE_FILE`（`:978`）。

改造时容易只改一处，留下"改了一半"的行为。

### 3.6 异常被静默吞掉（严重度：中）

`gui.py:691`（对账失败 `except Exception: pass`）、`gui.py:893`（整个 `poll` 兜底 `pass`）。界面看起来"没反应"，实际是把错误吃掉了。产品化必须把这类异常变成可见事件（任务事件流），否则用户报"没追到"时无从定位。

---

## 4. 目标模块边界

不改技术栈（Python + Tkinter + 独立引擎 + FFmpeg + PyInstaller + Task Scheduler），只做分层。目标依赖方向：**外层依赖内层，内层不知道外层存在**。

```
desktop/      Tkinter 视图与对话框（只依赖 application 的用例，不 import infrastructure）
app/          入口、bootstrap、cli（组装依赖）
core/application/   用例：task_service / library_service / update_service
core/domain/        纯数据与规则：series / season / episode / media_asset / check_result / match_rule
core/engine/        orchestrator / downloader / merger / validator（现有 run_all/run_item/merge_incremental 语义搬入）
providers/          base.py + youzi/ + telegram/（现有两套链路各自成包，仅通过 base 接口暴露）
infrastructure/     database(SQLite) / ipc(progress·lock·log) / logging / filesystem(删除·提权) / scheduler(计划任务)
licensing/          entitlement 查询（V1.0 只做接口与本地许可文件）
```

搬家映射（供 Phase 1 使用，逐项对应现有函数）：

| 现有 | 去向 |
| --- | --- |
| `run_all` / `run_item` | `core/engine/orchestrator.py` |
| `check_catalog` / `download_catalog` / `download_by_spec` / `hls_download_to` | `providers/youzi/`（`hls_download_to` 抽到 `infrastructure/http`） |
| `check_telegram` / `download_telegram` / `tg_prefetch_searches` / `_tg_*` | `providers/telegram/` |
| `merge_incremental` / `ffmpeg_paths` / `_old_movie_really_superseded` | `core/engine/merger.py` + `validator.py` |
| `scan_library` / `parse_merged_file` / `reconcile_items` / `dedupe_items` | `core/application/library_service.py` |
| `save_config` / `load_config` / `new_item` | `infrastructure/database`（Repository） |
| `ProgressBoard` / `RunLock` / `Logger` | `infrastructure/ipc` + `logging` |
| `purge_recycle_bin` / `gc_work_dir` / `delete_forever` / `register_purge_task` | `infrastructure/filesystem` + `scheduler` |
| `gui.py` 全部 | `desktop/`（保留现有交互与中文文案） |

硬约束：Provider 只做"搜索/详情/集数/下载落盘"，**不得直接操作数据库、不得直接动最终成片、不得弹 UI**。成片的替换只能由 `merger` + `validator` 完成。

---

## 5. SQLite 迁移设计

### 5.1 为什么现在就该迁

- `runs.json` 1 MB、`state.json` 21 KB 且只增不减（`MAX_RUNS=50` 是硬截断，等于丢历史）；
- 检查缓存 474 KB 靠 TTL 手动失效；
- 133 条 items 每次写回都是整份序列化，任何一次崩溃都可能留下半写文件（`write_json` 是否原子需确认，见 §9 R6）；
- 没有"谁在什么时候改了什么"的审计，追更事故无法复盘。

### 5.2 表结构（对应真实字段，不是照抄模板）

```sql
series(id TEXT PRIMARY KEY, title TEXT, normalized_title TEXT, season_numbers INT, created_at, updated_at)
seasons(id TEXT PRIMARY KEY, series_id TEXT, season_number INT, enabled INT, target_dir TEXT, auto_merge INT,
        have_upto INT, last_check, last_result, note)
sources(id INTEGER PK, season_id TEXT, provider_id TEXT, source_ref TEXT, source_url TEXT,
        is_primary INT, latest_seen INT, refreshed_at TEXT)
media_assets(id INTEGER PK, season_id TEXT, file_path TEXT UNIQUE, file_size INT, duration REAL,
             episode_start INT, episode_end INT, mtime REAL, verified_at TEXT, verify_note TEXT)
check_cache(key TEXT PRIMARY KEY, payload TEXT, checked_at REAL)
tasks(id TEXT PK, task_type TEXT, mode TEXT, status TEXT, started_at, finished_at, summary TEXT, error TEXT)
task_events(id INTEGER PK, task_id TEXT, level TEXT, item_id TEXT, message TEXT, created_at)
merge_operations(id INTEGER PK, season_id TEXT, old_path TEXT, new_path TEXT, backup_path TEXT,
                 status TEXT, verify_note TEXT, created_at)
settings(key TEXT PRIMARY KEY, value TEXT, updated_at)
schema_migrations(version INT PRIMARY KEY, applied_at)
```

字段映射要点：
- `items[].id` 原样作为 `seasons.id`（不改 id，避免用户历史断链）；
- `items[].url` / `source_id` / `sources[]` → `sources` 多行（当前 `sources` 是数组，迁移时按 `source_id+url` 去重）；
- `items[].merged_file` / `have_upto` → `media_assets`（路径）与 `seasons.have_upto`（进度）分开放，避免"文件被改名"时连带丢掉进度；
- `settings` 39 个键逐条落 `settings` 表；`version` 进 `schema_migrations`。

### 5.3 迁移顺序（不可跳步）

1. 复制原始 JSON 到 `backups/pre_sqlite_<时间戳>/`，只读；
2. 建库（`journal_mode=WAL`、`synchronous=NORMAL`、`busy_timeout=5000`）；
3. 导入 items → series/seasons/sources；
4. 用 `scan_library`（`:704`）扫磁盘，与 `media_assets` 交叉核对，冲突以磁盘为准并记 `merge_operations` 之外的 `task_events`；
5. 导入 runs/state/check_cache（可延后，非阻塞）；
6. 对账报告：条目数、路径数、集数总和、来源数、settings 键数，逐项比对；
7. 切换唯一真相到 SQLite；JSON 降级为"导出格式"，不再被两个进程写；
8. 保留 30 天回滚窗口（回滚 = 用导出功能重建 JSON）。

### 5.4 并发边界（WAL 的真实能力）

WAL 允许 **多读一写**，不是多写。因此：
- GUI 与 Engine 各持一个连接；
- 所有写走 Repository 的单写事务，并用现有 `.running.lock` 之外再加 `BEGIN IMMEDIATE`；
- 集合操作（批量更新 133 条）放进一个事务，避免 133 次 fsync；
- **数据库不得放 NAS/网络盘**（WAL 语义不保证）；视频文件可以放 NAS。

---

## 6. Provider 接口设计

### 6.1 接口（草案，按现有能力反推，不虚构）

```python
class SourceProvider(Protocol):
    id: str                     # "youzi" / "telegram"
    label: str                  # 中文展示名
    supports_search: bool       # 能否按剧名搜索（youzi 能，telegram 需给定频道）
    supports_scan: bool         # 能否在已知源内增量扫（telegram 能，youzi 靠详情页）

    def search(self, keyword: str, limit: int) -> list[SeriesHit]: ...
    def detail(self, ref: SourceRef) -> SeriesDetail: ...      # 含季、集列表、每集 locked/duration
    def latest(self, ref: SourceRef) -> int: ...               # 供多源比较
    def download(self, eps: list[EpisodeRef], target_dir: Path, progress: Callable) -> list[Path]: ...
```

### 6.2 专有能力不能塞进通用接口

| Provider | 专有 | 处理方式 |
| --- | --- | --- |
| youzi | 多站源比较（`others`）、`sources[]` 候选、spec 驱动直链/HLS、AES 解密 | `detail()` 返回 `alternates: list[SourceRef]`，比较逻辑留在 orchestrator |
| telegram | 会话单实例、`-batch -jobs` 进程内并发、相册配对、切片剔除、消息基线 `last_message_id` | `download()` 内部自管并发；基线字段进 `sources.latest_seen` 之外的 `provider_state` 文本列 |
| local | 扫描本地视频、解析集数区间、校验损坏 | 只提供 `detail()`/`latest()`，`download()` 抛 `NotSupported` |

纪律：**接口按现有真实调用顺序设计**。现有 `run_item` 的顺序是"检查→算 targets→下载→合并→回写"，接口只需覆盖前两步，后两步归 engine。

### 6.3 扩展成本目标

新增一个站点 = 新建 `providers/<name>/` + 在 `providers/registry.py` 注册一行；`core/` 与 `desktop/` 零改动。这是可验收的指标，不是口号。

---

## 7. 媒体安全与恢复方案

### 7.1 现状（实测代码）

好的部分：
- 合并写隐藏临时名 `.{stem}.building.mp4`（`:2737`），失败时 `finally` 清临时件（`:2788-2794`）；
- 自检 `core.verify_output`（`:2756`）校验时长、真实帧数、音频时长、源间隙，不通过就抛错，旧片不动；
- 替换前判"旧片是否真被取代"（`_old_movie_really_superseded` `:2871`），判不过就保留旧片并写日志（`:3557-3562`）。

**必须修的部分（这是本次审计最重的一条）**：

```python
2770  if final_path.exists():
2771      # 同名旧文件：新片已经过自检，直接替换掉，不再往回收站丢
2772      with contextlib.suppress(OSError):
2773          final_path.unlink()          # ← 旧片在这里已经没了
2774  os.replace(building, final_path)     # ← 这里才把新片放进去
```

`unlink()` 与 `os.replace()` 之间是一个**真实的丢片窗口**：此刻断电/崩溃/被安全软件拦截，旧成片已被删除，新片还是 `building`，而 `finally`（`:2788`）会把 `building` 一起删掉。结果：**这部剧的成片彻底消失**，且 `item["merged_file"]` 仍指向不存在的路径。

同时，`os.replace` 在 Windows 上本身就能原子覆盖已存在的目标，这个 `unlink` 完全多余——它没有带来任何好处，只制造了风险。

### 7.2 目标：事务式合并 + 可恢复

状态机（写入 `merge_operations`，每步落库后再做下一步）：

```
PENDING → DOWNLOADED → VALIDATED → MERGED → BACKUP_CREATED → REPLACED → VERIFIED → COMMITTED
                     ↘ 任一步失败 → FAILED（记录"旧片是否仍在""building 是否保留"）
```

关键改动语义（Phase 3 实施）：
1. **禁止先删后替换**：直接用 `os.replace(building, final_path)` 覆盖；要保留旧片就先 `os.replace(final_path, backup)`，再 `os.replace(building, final_path)`，两步都在同一磁盘卷上，各自原子；
2. **建恢复点**：`backups/<season_id>/<时间戳>_<原文件名>`，按用户设置保留最近 N 次（默认 2）与总空间上限（默认 10 GB）；
3. **验证持久化**：`verify_output` 的结论、文件大小、时长、甚至内容哈希写进 `media_assets`，不再只活在日志里；
4. **崩溃自愈**：启动时扫 `merge_operations` 中处于中间态的记录，按"旧片在不在/building 在不在/最终文件对不对"三问决定回滚或补提交；
5. **人工恢复入口**：列出恢复点，一键还原到某个时间点（V1.0 必做，不能只做自动）。

### 7.3 明确禁止的设计假设

- 不能用"新文件体积更大"证明内容更正确（现在 `_old_movie_really_superseded` 主要看体积/时长）；
- 不能把"集数连续"当作"内容正确"（站源重编号是真实存在的）；
- 不能在自检未完成时删除任何旧文件。

---

## 8. Windows 商业交付方案

### 8.1 双部署模式（当前只有一种）

现在所有数据写 `TOOL_DIR`（exe 旁边），便携但不利于升级。V1.0 必须分开：

| 模式 | 程序 | 数据 | 适用 |
| --- | --- | --- | --- |
| 安装版 | `%ProgramFiles%\VideoLibraryAgent\` | `%LOCALAPPDATA%\VideoLibraryAgent\{database,logs,cache,backups,settings}` | 普通用户，升级不动数据 |
| 便携版 | 任意文件夹 | 同目录（保持现状行为） | 进阶用户、U 盘、多机拷走 |

判定：启动时若检测到同目录有 `portable.flag`，或同目录可写且已有 `watchlist.json`，则走便携；否则走安装版路径。用户视频目录永不由程序决定。

### 8.2 交付件清单

- 安装包：Inno Setup 或 MSIX；带版本资源（`--version-file`）、卸载程序、开始菜单项；
- 快捷方式与任务栏固定：沿用现有 `set_shortcut_aumid.py` 的 AUMID 思路，安装/升级后 AUMID 不变（用户已明确要求入口不被打乱）；
- 计划任务：沿用 `schtasks` + `/RL HIGHEST` + 「当前账号」注册（已踩过 SYSTEM 任务导致普通权限查询被拒的坑）；安装时申请一次提权，之后不再需要；
- 升级：`schema_migrations` 驱动数据库迁移，禁止清空用户数据；
- 日志与隐私：本地日志默认不上传；诊断包需用户显式导出。

### 8.3 授权（V1.0 只做骨架）

- 代码层面只暴露 `entitlement.has(feature)`，业务代码不得出现 `if paid`；
- 许可证为本机签名的离线文件 + 可选联网续期，**校验失败不得阻止读取自己的视频**；
- 云端只做账号/续期/版本检查，不参与本地视频处理，不做远程下载控制。

---

## 9. 主要技术风险

| # | 风险 | 依据 | 影响 | 缓解 |
| --- | --- | --- | --- | --- |
| R1 | 先删后替换的窗口 | `:2770-2774` | ~~用户成片彻底丢失~~ → **更正**（见 §15.1）：丢的是「与目标同名的既存文件」，旧片同名时会先改名为 `*_new.mp4` 规避；但崩溃时目标与 `building` 会同时消失 | ✅ Phase 0.1 已修：去掉 `unlink`，直接 `os.replace`（原子覆盖） |
| R2 | 配置整份覆盖、约束只在 UI 层 | `save_config` `:568`、`gui.py:515` | 清单被旧副本覆盖，条目消失 | ✅ Phase 0.1 已缓解：跨进程锁 + `rev` + 旧快照并集 + `delete_item`；彻底解决仍靠 Phase 1 SQLite 行级更新 |
| R3 | HLS AES 解密未真机验证 | `:1580` `from Crypto.Cipher import AES` | 加密分片的源在打包版可能整集下载失败 | 用一个真实有 AES-128 的源跑一次 `--check`+单集下载验证；打包加 `--hidden-import` 保障 |
| R4 | 依赖聚合影库内部模块 `juhe.net` | `:1581`、`merge_core()` `:629` | 上游改内部 API 即断，且新用户必须同时装三个工程 | Provider 化时把 HLS 解析收敛为本项目自有实现或 pin 版本 |
| R5 | 个人路径进默认配置 | `:149-150`、`:508-509` | 别人装完指向 `F:\girls`、`C:\Users\黄东\...` | 首次启动向导 + 空默认值 |
| R6 | `write_json` 原子性未确认 | `:195` | 崩溃留下半写 JSON，配置全丢 | 迁 SQLite 后自然消失；迁移期改"写临时文件 + `os.replace`" |
| R7 | 全局缓存单例 | §3.2 | 任何并行化改造都会出现不可复现的错乱 | 收敛为带锁的 CacheRegistry |
| R8 | 站点/频道可用性波动 | 实测：`1a2ae1b166c-78823` 今日柚子站解析失败、靠野果兜底 | 单源失效即漏追 | 源健康度 SLI + 多源交叉验证（后续版本） |
| R9 | 计划任务权限 | `register_task` 提权重试、`schtasks /Query /TN` 对 SYSTEM 任务报拒绝访问 | 定时不生效、回收站清不掉 | 保持"当前账号 + HIGHEST"、判定用全表查询（已有实现，勿回退） |
| R10 | 断点分片目录不在垃圾回收白名单内 | 工作副本改动把分片放 `.work\segs\<剧名-集数>\`，而 `gc_work_dir` 只清 `_GC_DIR_PREFIX = ("hls_","vmerge_","tmp")`（`:2935`） | 下载失败的集，分片会永久留在 `.work\segs`，逐集累积 | ✅ Phase 0.1 已修：`segs` 单独分支按「每集目录最新 mtime」清理，并给缓存加 manifest 身份 + 大小校验（见 §15.3） |

---

## 10. V1.0 最小功能范围

必须做（缺一项不能算 V1.0）：

1. 首次启动向导（选素材目录、成片目录、探测 ffmpeg/依赖、可选 Telegram 频道）；
2. 剧集增删改、季、多源（沿用现有交互）；
3. 本地媒体库扫描与识别（`scan_library`）：新用户第一次用就能看到"我库里已有什么"；
4. 聚合影库 Provider + Telegram Provider（包成接口，不改行为）；
5. 自动检查 → 下载 → 安全合并 → 原位替换（含 R1 修复与恢复点）；
6. 失败可定位：任务事件流 + 运行历史 + 手动恢复入口；
7. 定时追更（每日 + 回收站清理），任务注册集中到一处；
8. 普通模式 / 专业模式（同一引擎，两套界面密度）；
9. SQLite 数据层与 133 部剧迁移工具（带对账报告）；
10. 安装版 / 便携版双模式；
11. 授权接口骨架 + 离线宽限；
12. 导入/导出/备份（JSON 导出保留为兼容格式）。

明确不做（V1.0）：AI 内容理解、pHash/音频指纹、自动画质替换、Whisper 字幕、多设备云同步、第三方 Provider 市场、MCP Server、手机端、云端转码。

---

## 11. Phase 1—5 实施顺序

| 阶段 | 内容 | 依赖 | 风险控制 |
| --- | --- | --- | --- |
| Phase 1 | 骨架 + 数据层：目录分层、SQLite、Repository/Service、迁移工具、日志/事件、IPC 规范化 | 本报告 | 迁移前后对账；JSON 只读备份；不删旧数据 |
| Phase 2 | 业务搬入新骨架：youzi/telegram 两 Provider、统一 CheckResult、统一下载任务、库扫描、调度 | P1 | 新旧引擎并行跑一轮，对比结论逐条一致再切 |
| Phase 3 | 文件安全：事务式合并、恢复点、验证持久化、崩溃自愈、手动恢复 | P1 | 故障注入（断网/断电模拟/磁盘满/进程强杀）后旧片必须可恢复 |
| Phase 4 | 桌面体验：向导、双模式、库页面、任务页面、错误提示、安装版/便携版 | P2 | 干净 Windows 机器上由非开发者走通全流程 |
| Phase 5 | 商业交付：版本号、自动更新、授权、安装包、文档、诊断导出、回滚 | P3/P4 | 装-升-卸-重装四次循环，用户数据始终可控 |

工期不在本次给出：Phase 1 的 SQLite 迁移与 Phase 3 的文件事务都必须以真实代码改造量估算，Phase 0 不做虚假承诺。

---

## 12. 每阶段验收标准

| 阶段 | 可验证验收 |
| --- | --- |
| Phase 1 | 133 部剧迁移后：条目数=133、路径数一致、集数总和一致、来源数一致、settings 键数 39 全在；`runs`/`check_cache` 可选但需记录条数；迁移可重复执行且幂等 |
| Phase 2 | 同一批条目在新旧引擎各跑一次 `--check`，每条结论（最新集号、选中源、有无新集）逐条一致；差异必须有解释 |
| Phase 3 | 8 类故障注入全过，且每次都满足「旧成片可恢复」：断网、磁盘满、进程强杀于合并中、进程强杀于替换中、building 被占用、旧片被外部改名、目标目录只读、电源中断模拟（kill at replace） |
| Phase 4 | 非开发者在一台干净 Windows 上：装 → 首次向导 → 添加一部剧 → 追更 → 改名后自动对账 → 恢复一次历史版本，全程无需命令行 |
| Phase 5 | 装/升/卸/重装后：清单、集数、设置、备份全在；授权离线可用；卸载不删用户视频与备份 |

另需建立**回归测试媒体库**（真实文件，不是 mock）：正常连续剧、缺集、重复集、错季、异命名、损坏文件、比旧片更小的新文件、合并中断残留、被外部移动/改名的成片。每次改 Provider/匹配/合并都要跑。

---

## 13. 当前不能贸然改动的模块清单

| 模块/函数 | 为什么不能动 |
| --- | --- |
| `save_config(..., keep_disk_settings=True)` 及 6 处引擎写回 | 直接对应"定时变回 9 点"这个已修事故，改错会复发 |
| `RunLock` / `pid_alive` / `.running.lock` | 双进程互斥与"界面能看到谁在跑"都靠它 |
| `ProgressBoard` 字段与 `progress.json` 结构 | GUI 按字段读，改字段名会静默失去进度显示 |
| `_tg_search` / `tg_prefetch_searches` / `_TGSEARCH_LOCK` | bbolt 独占是环境事实，改成多进程必挂 |
| `_tg_group_hits` / `_tg_put_ep` / `_tg_drop_clips` / `_tg_chain_ok` | 多候选与切片剔除的规则是反复真机调出来的，动之前先补测试 |
| `_old_movie_really_superseded` | 安全闸最后一道，放宽等于允许坏片替换好片 |
| `engine_cmd` / `_first_existing` / `FROZEN` / `TOOL_DIR` / `RES_DIR` | 打包版能不能启动全靠这几个 |
| `purge_task_exists`（全表查询）与 `register_purge_task`（当前账号+HIGHEST） | 换成 `/Query /TN` 或 SYSTEM 会立刻失效 |
| `center_window` / `_guard_running` / 无手动清理按钮 | 用户明确要求过的交互约定 |
| `parse_merged_file` 依赖的 VideoMerger `merge_core` 命名规则 | 改动会同时影响扫描、对账、去重、合并命名 |

---

## 14. 审计中发现的工作副本未提交变更（不是本轮产生的）

`git status` 显示 `updater_core.py` 有未提交改动（`+69 / -32`）。**本轮审计只读代码，没有产生任何业务代码变更**；这份改动是先前工作留下的半成品/成品，必须先决定"提交还是回退"，再进 Phase 1，否则 Phase 1 的迁移基线是模糊的。

改动内容（逐项核过）：

| 改动 | 位置 | 评价 |
| --- | --- | --- |
| `hls_download_to(..., cache_key: str = "")` 新增参数 | `:1576` | 合理，向后兼容（默认空走原逻辑） |
| 有 `cache_key` 时分片存到固定目录 `.work\segs\<safe_name(剧名-集数)>` | `:1629-1635` | 设计意图是"这次没下完下次接着补" |
| 单分片失败不再抛异常打断整集，改为收集后最多重试 3 轮 | `fetch` + `while pending and attempt < 3` | 合理，显著降低因单片抖动而整集失败的概率 |
| 成功时删缓存；失败时保留缓存（`if ok or not reuse_cache: rmtree`） | `:1737-1739` | 与设计意图一致 |
| `download_by_spec` 传入 `cache_key=f"{name}-{ep.index}"` | `:1789-1790` | 调用方已适配，无参数不匹配 |

验证结果：`python -m py_compile updater_core.py` 通过（exit=0）；`.work\segs` 当前为空（说明带 cache_key 的下载尚未真正跑到失败分支）。

发现的三个缺口（进 Phase 1 前应补齐，否则会变成"隐形垃圾"）：

1. **`segs` 不在回收白名单**：`gc_work_dir` 只清 `hls_/vmerge_/tmp` 前缀（`:2935`），失败集的分片永久驻留（对应 R10）；
2. **没有过期策略**：断点缓存按"剧名-集数"命名，某部剧改名或被删条目后，对应目录永远不会再被使用，也没有 TTL 兜底；
3. **缓存键不含源**：同一集若换了源（多源取最新会换源），旧源的分片可能被当成新源的分片复用——`.ts` 分片是同一内容的加密段时无害，但若两源切片边界不同，会产生花屏/错位。稳妥做法是把 `source_id` 并入 `cache_key`。

建议：这三个缺口在 Phase 1 一起收口（改动量很小），并把这份改动作为独立 commit 先落库，避免与新架构改造混在一起。

---

## 附录 A：架构文档与真实代码的差异（按纪律单列，不选边）

| # | 文档说法 | 代码事实 | 判定 |
| --- | --- | --- | --- |
| A1 | `ARCHITECTURE.md` §7："`hls_download_to` 自实现拉流 …… AES-128 分片解密（`_unpad_aes` 自实现，不依赖第三方库）" | `:1580 from Crypto.Cipher import AES`，`:1530 import requests`，`:1581 from juhe.net import ...`；`_unpad_aes` 只做 PKCS#7 去填充，不做解密 | **文档错**：解密靠 pycryptodome，HTTP 靠 requests，解析靠聚合影库 |
| A2 | `ARCHITECTURE.md` §9："`delete_forever` 直接永久删，不进回收站" | `:2843-2847`：删除失败的文件会 `merge_core().delete_files_to_recycle_bin(leftovers)` 退回收站，并写日志 | **不完整**：默认路径是永久删，失败会兜底进回收站 |
| A3 | `ARCHITECTURE.md` §9："`gc_work_dir(max_age_hours=0)` —— `0` = 全清" | `:2904-2907` 有白名单：`_GC_KEEP_SUFFIX = {".py",".png",".bat",".ps1",".ico"}`、`_GC_KEEP_PREFIX = ("watchlist",)`、`_GC_DIR_PREFIX = ("hls_","vmerge_","tmp")` | **不准确**：不是全清，是"清本轮产物但保留自己的脚本与图片" |
| A4 | `ARCHITECTURE.md` §2："GUI 每 1 秒 `poll()`" | `gui.py:895 self.root.after(800, self.poll)` | 小偏差，800 ms |
| A5 | `ARCHITECTURE.md` §1："没有手动清理按钮"等 7 条不变量 | 与代码一致（`_silent_gc`、`center_window`、`_guard_running` 均在） | 一致 |
| A6 | `README.md`："界面和清单管理不依赖任何东西；真正下载+合并要有下面这几个" | 界面/清单确实只需标准库；但**检查**就需要 `requests` 与聚合影库，不只是"下载+合并" | **表述偏窄**：检查阶段就依赖 requests + juhe |
| A7 | `SKILL.md` 未提第三方包 | 同上，缺 `requests` / `pycryptodome` / `juhe.net` 三条 | 需补 |

---

## 附录 B：本次审计的复现命令与证据

```
# 1) 结构
python -c "..."                 # 统计四个文件行数与顶层 import（无第三方顶层依赖）
# 2) 依赖真实性
python -c "import requests, Crypto; print(requests.__version__, Crypto.__version__)"   # 2.32.4 / 3.23.0
# 3) 打包内容
pyi-archive_viewer -l dist\视频追更管家.exe | findstr Crypto                          # 42 处 .pyd
# 4) 打包版真实链路（隔离目录，不污染工程数据）
copy dist\视频追更管家.exe + watchlist.json → %TEMP%\vu_audit
视频追更管家.exe --engine --check --item 1a2ae1b166c-78823                            # exit=0，6s，真实多源结论
# 5) 数据规模
watchlist.json 130,774 B / state.json 21,804 B / runs.json 1,026,544 B / check_cache.json 474,902 B
```

审计执行人：Doubao（MainAgent）｜ 报告位置：`docs/PRODUCTIZATION_AUDIT.md`｜ 未修改任何业务代码

---

## 15. Phase 0.1 执行记录与更正（2026-12-27）

> 本章是**事后补记**：审计本身已完成，这里记录三件事——更正一处说过头的描述、落地了四处安全修复、以及它们各自的实测证据。
> 对齐文档见 `docs/PHASE_0_1_PLAN.md`，目标架构见 `docs/PRODUCT_ARCHITECTURE.md`。

### 15.1 更正：R1 的影响面被高估

原文写「整部剧成片彻底丢失」，复核代码后不成立：`merge_incremental` 在 `final_path.exists() and old_file and final_path.samefile(old_file)` 时会改用 `*_new.mp4`，旧成片不会进入 `unlink` 分支。

准确表述：**丢的是「与目标同名的既存文件」**（例如用户自己放进去的同名成片、或上次崩溃残留），崩溃时该文件与 `building` 会同时消失。
修复方式也与最初的「两次 `os.replace`」不同——ChatGPT 指出两次 `replace` 之间仍有「正式路径不存在」窗口，除非配状态机与启动恢复，否则不如只去掉 `unlink`。**最终采用后者**，备份与事务留给 Phase 3。

### 15.2 已落地的四处修复

| 位置 | 改了什么 |
| --- | --- |
| `merge_incremental` | 去掉 `final_path.unlink()`，改为「自检通过 → 直接 `os.replace`」。失败时旧片原样保留，`building` 由 `finally` 清掉 |
| `config_lock` / `save_config` / `delete_item` | 跨进程锁（独占锁文件 + 90 秒陈旧接管）、`rev` 自增、界面写回遇版本不一致按 id 并集、拿不到锁降级写入并记 `logs/config-warnings.log`；界面「删除」改走 `delete_item(id)`，不再整份覆盖 |
| `hls_download_to` | 分片缓存目录带身份指纹（provider + source + 集号 + 分片数），`manifest.json` 记身份与每片大小；分片 `.part` → `os.replace`；复用时大小不符即重下；换源或分片数变化则清空重下，并清掉同集旧身份目录 |
| `gc_work_dir` | `segs` 单独分支：按每集目录的最新 mtime 判断，只有整集都超时才删；目录空了连 `segs` 一起回收 |

### 15.3 实测证据

```
python tests\test_phase01.py     → 23 项全过（合并替换 5 类故障 + 清单写入 7 类，含并发 30 轮）
python tests\test_seg_cache.py   → 15 项全过（离线：断点保留 / 只补缺片 / 换源清空 / GC 边界）
python video_updater.py --check --item 1a2ae1b166c-78823
   → exit=0，6.1s，[柚子短剧] 共 4 集 … 已是最新：本地第 4 集，站点第 4 集
watchlist.json → items=134（与备份一致，零增零减），新增 rev=2；无残留锁文件
```

### 15.4 仍未验证 / 仍未解决

- **HLS AES-128 解密路径**在打包版里尚未端到端跑过（只有「Crypto 已进包」这一个证据）。
- 配置并发保护只在单机双进程范围内成立；多实例同时写仍是「锁 + 并集」的缓解，不是数据库级保证 → Phase 1 彻底解决。
- 合并仍是「先建后换」，没有备份与崩溃恢复 → Phase 3。

