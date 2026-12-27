# 己间 OMIYRA · 分阶段开发计划（IMPLEMENTATION PLAN）

- 日期：2026-12-27
- 依据：`docs/00`–`09` 十份规范 + `docs/PROJECT_AUDIT.md` + `docs/GAP_ANALYSIS.md`
- 前置条件：Phase 0 审查已交付，**待用户确认后**才进入 Phase 1
- 原则：小步、可验证、行为不变优先；每阶段独立提交与打标签；任何破坏性数据操作前必须有备份与回滚

---

## 0. 贯穿全程的 6 条铁律

1. **不动入口**：`app.py` / `gui.py` / 桌面与任务栏快捷方式 / AUMID / 计划任务名与时间，未经确认不改。
2. **不动数据位置**：`watchlist.json` 等运行数据仍在 exe（工程根）旁边；迁移到 `%LOCALAPPDATA%` 需单独确认。
3. **不动已验证的算法**：合并、下载、分片缓存、匹配打分、GC、回收站隔离，改造只允许"包壳"，不允许改内部行为。
4. **每阶段必须能一键回退**：独立 commit + tag；数据库阶段保留 `storage=json` 回退开关。
5. **每阶段结束必须给 9 项汇报**（目标/已完成/文件/决策/测试命令/测试结果/未解决/下一步 + 回滚点）。
6. **不猜 API**：第三方与外部工具的每个参数都要有实测或文档依据；做不到就标"待验证"并写进报告。

---

## 1. 阶段总览

| 阶段 | 名称 | 目标一句话 | 用户可见变化 | 风险等级 | 状态（2026-12-27） |
| --- | --- | --- | --- | --- | --- |
| P0 | 审查（已完成） | 摸清现状 | 无 | — | 已交付 `1696e6f` |
| P1 | 地基与一致性 | 让"改代码"这件事本身安全 | 无（界面不变） | 低 | 已交付 `735662d`，tag `v0.1.0-foundation` |
| P2 | 媒体库 | 让"资产"成为一等公民 | 新增媒体库页 | 中 | 已交付 `681a940`，tag `v0.2.0-library` |
| P3 | 来源与规则 | 让"来源"和"规则"可配置 | 新增来源页、规则页 | 中高 | 已交付 `6d7d9da`，tag `v0.3.0-sources-rules` |
| P4 | 任务与恢复 | 让每次获取都成为可追踪任务 | 新增任务页、重启对账 | 高 | 已交付，tag `v0.4.0-tasks` |
| P5 | 文件安全与校验 | 让崩溃不再等于丢文件 | 任务页三个数据安全入口（受管文件 / 备份 / 恢复） | 高 | 已交付，tag `v0.5.0-safety` |
| P6 | 发布 | 形成可安装可交付的产品 | 安装包、品牌、关于页 | 中 | 已完成（v1.0.0） |
| P7 | 补漏 | 把 v1.0.0 收尾时的遗留项补齐 | 设置页、关于页、任务页重试/取消 | 中 | 已完成（v1.1.0） |

P2–P4 的界面增补按阶段增量做（每阶段只加该阶段对应的一页），**不单独安排一次性 UI 重构**，避免"界面先行、数据空壳"。

---

## 2. P1 地基与一致性（Phase 1）

**目标**：在不改变任何用户可见行为的前提下，建立后续所有阶段依赖的四个边界与一个清单。

### P1 执行状态（2026-12-27）

| 任务 | 状态 | 证据 |
|---|---|---|
| T1.1 文档与仓库一致性 | 已实现（仓库改名待用户操作） | `02` 已标摘要、`00` 已记废弃文档、`GLOSSARY.md` 已建、`dist/*.exe` 已移出版本库；**GitHub 仓库改名 `omiyra` 需在网页执行，本地无 gh/token** |
| T1.2 依赖清单 | 已实现 | `requirements.txt`（requests 2.32.4 / pycryptodome 3.23.0）、`docs/DEPENDENCIES.md` |
| T1.3 Repository 抽象 | 已实现 | `storage/repository.py`；`gui.py` 16 处读写改道 `repo.*`，残留直调 0 |
| T1.4 进度契约 | 已实现 | `shared/schema.py` + `updater_core.ProgressBoard` 写 `schema_version`；把版本改成 99 后界面提示「进度版本 v99 比程序支持的 v1 新」且不崩 |
| T1.5 错误码 | 已实现 | `shared/errors.py` 8 码；真实 `--check` 后 `progress.json` 出现 `code: "NO_UPDATE"` |
| T1.6 回归基线 | 已实现 | `tests/test_repository.py` 31 项全过；`tests/baseline/snapshot.json`（只存计数与哈希，不含剧名/URL） |

**出口条件达成情况**：旧测试 23 + 15 全过，新测试 31 项全过；界面截图与改造前一致；标签 `v0.1.0-foundation`。
唯一未闭环项是 GitHub 仓库改名（属外部操作，不影响代码正确性）。

### T1.1 文档与仓库一致性（0 代码风险）

| 项 | 动作 |
| --- | --- |
| 两版 PRD | 以长版 `docs/PRD.md` 为准，`02-产品需求文档-PRD.md` 降为摘要并在文首标注"摘要，详情见 PRD.md"（待用户确认后执行） |
| 被删的三份旧文档 | 从 `efdc1f8` 取回放入 `docs/archive/`，或明确标注废弃 |
| 仓库体积 | `dist/*.exe` 加入 `.gitignore` 并 `git rm --cached`；`icon.ico` 是否入库由用户决定 |
| 术语 | 新增 `docs/GLOSSARY.md`：Asset↔条目、Source↔片源、Merge↔合并回原位、Managed File↔受管文件 |
| 提交 | `docs:` 与 `chore:` 两个独立提交 |

**验收**：`git status` 干净；`git ls-files` 中无 > 5 MB 文件；两份 PRD 关系有明确声明。

### T1.2 依赖清单（可执行，无行为变化）

- 新增 `requirements.txt`：`requests==2.32.4`、`pycryptodome==3.23.0`（版本取自实测）。
- 新增 `docs/DEPENDENCIES.md`：Python 版本、4 个外部工具、许可证、`juhe.*` 的耦合说明。
- **验收**：在干净虚拟环境 `pip install -r requirements.txt` 后 `python video_updater.py --status` 可运行（`--status` 不触发网络）。

### T1.3 Repository 抽象（第一个边界，行为不变）

- 新增 `storage/repository.py`（JSON 后端）：`load_items/get_item/add_item/patch_item/delete_item`、`load_settings/save_settings`、`load_state/save_state`、`append_run/load_runs`。
- 内部仍调用现有 `load_config/save_config/load_state/append_run_record`，**加锁与 rev 逻辑一行不改**。
- `gui.py` 与 `updater_core.py` 的读写点逐步改为经 Repository（首批只改 5 个最高频点：清单列表、增、改、删、状态）。
- **验收**：
  - `python tests\test_phase01.py` 23 项仍全过；
  - 134 条清单 `python video_updater.py --status` 输出与改造前逐行一致（先存基线文本再 diff）；
  - GUI 增删改各一次，`watchlist.json` 的 `rev` 连续递增且 `items` 数正确。

### T1.4 GUI↔Engine 契约化（最小）

- `progress.json` 增加 `schema_version: 1` 与必填字段校验；GUI 读到未知版本时显示"引擎版本不一致"而不是静默空白。
- 新增 `shared/schema.py`：`PROGRESS_SCHEMA_VERSION`、字段必填表。
- **验收**：手工把 `progress.json` 的 `schema_version` 改为 `99`，GUI 出现明确提示且不崩；正常引擎写入后 GUI 显示与改造前一致。

### T1.5 错误码最小集

- 新增 `shared/errors.py`：`ErrorCode` 枚举 + 中文文案表，先覆盖 8 类：`SOURCE_UNAVAILABLE`、`SOURCE_PARSE_FAILED`、`NO_UPDATE`、`MATCH_UNRESOLVED`、`DOWNLOAD_FAILED`、`MERGE_REJECTED`、`DISK_OR_PERMISSION`、`UNKNOWN`。
- 引擎在写 `runs.json`/`progress.json` 每部结果时**追加** `code` 字段（不删原 `message`）。
- **验收**：跑 `--check --item <真实 id>`，`progress.json` 中出现 `code`；旧字段 `message` 保持不变；GUI 仍能正常显示（此时尚未展示 code）。

### T1.6 影子回归基线

- 新增 `tests/baseline/`：记录改造前 3 部真实剧的 `--check` 结论文本、`watchlist.json` 关键字段快照。
- 新增 `tests/test_repository.py`：Repository 五个动作 + 并发写 + 越界 id。
- **验收**：`python tests\test_repository.py` 全过；影子对比 3 部结论与基线一致。

**P1 出口条件**：两套旧测试 + 一套新测试全过；`--status` 输出与基线 diff 为空；界面行为零变化（截图对比）；`git tag v0.1.0-foundation`。

**风险与回滚**：Repository 若引入读写不一致，回退方式是把 5 个调用点改回直接调 `load_config/save_config`（单 commit 可 revert）。

---

## 3. P2 媒体库（Phase 2）

**目标**：从"剧名清单"升级为"资产 + 文件记录"，新增媒体库页。

### P2 执行状态（2026-12-27）

| 任务 | 状态 | 证据 |
|---|---|---|
| T2.1 索引库 | 已实现 | `storage/database.py`：SQLite + WAL + `busy_timeout=5000` + `foreign_keys=ON`；`asset`/`file_record`/`app_setting` + `schema_migrations`；`SCHEMA_VERSION=1`；路径唯一键 `path_key`（`normcase(abspath)`），`file_path` 保留原大小写用于展示 |
| T2.2 JSON 迁移 | 已实现 | `storage/migrate_json.py`：备份到 `.work/backups/` 并逐字节比对；迁移后 `verify`（条数 + id 集合 + 文件归属）；**不删原件**，`watchlist.json` 原样保留，删库可重来 |
| T2.3 扫描入库 | 已实现 | `storage/library.py::scan_and_ingest`：复用 `core.parse_merged_file`；同剧多文件归一个资产；二次扫描新增 0 |
| T2.4 MISSING 检测 | 已实现 | `db.mark_missing` 只改状态不删记录；真机缺失 1 条在"缺失文件"视图可见，文件回归即复活 |
| T2.5 媒体库页 | 已实现 | `gui.py` 第 4 标签「媒体库」：搜索（250ms 防抖）/ 视图（全部·缺失·疑似重复）/ 打开文件 / 打开所在目录；扫描与 ffprobe 都在后台线程 + `after` 回主线程，不阻塞 UI |
| T2.6 时长/分辨率 | 已实现 | `probe_metadata` 调 `ffprobe`，失败留空不阻断 |

**出口条件达成**：`tests/test_p2_migration.py` 25 项全过；三套旧测试 23 / 15 / 31 全过；真机 `F:/girls` 扫到 140 个视频文件、资产 139（迁移 134 + 扫描新增 5）、文件记录 141、缺失 1、疑似重复 0。

**P2 期间的三个实现决定**（已告知用户）：
1. 本阶段 DB 是**影子索引**——GUI 仍以 `watchlist.json` 为唯一读写源，DB 只写不读；等价性由 `tests/test_p2_migration.py` 保证，切换主存放 P3。
2. 迁移不删任何原件，删除 `library.db` 即可重来。
3. 媒体库是**新增第 4 标签**，现有三个标签布局零改动。

**真实数据暴露并修掉的两个问题**（写进代码注释）：
- 扫描若命中迁移来的业务条目，早期版本会用 `kind='local'` 覆盖它并抹掉 `meta_json`（sources/url）→ 改为命中时只提升 `have_upto`，绝不改写业务条目的 kind/meta/启停。
- 无集数区间的散片（如 `精华/<剧名>.mp4`）会单独建一条同名资产，列表里看着像重复 → 改为先按同名同季挂到已有资产，确无才单独建条；并清理无文件挂载的扫描空壳。

| 任务 | 内容 | 关键约束 |
| --- | --- | --- |
| T2.1 | 建 `storage/database.py` + `schema_migrations`（SQLite 3.49.1，WAL） | 只建 `asset`、`file_record`、`app_setting` 三表，不一次性十表 |
| T2.2 | JSON → SQLite 迁移脚本 `storage/migrate_json.py` | 迁移前自动备份 `watchlist.json`；迁移后比对条目数与 id 集合；不一致即回滚 |
| T2.3 | 扫描入库：复用 `scan_library`/`parse_merged_file`，写入 asset + file_record | 重复扫描幂等（唯一键：规范化绝对路径） |
| T2.4 | MISSING 检测：重扫时文件不存在 → `file_record.file_status = MISSING`，资产记录不删 | 不删除任何记录，只改状态 |
| T2.5 | 媒体库页（新导航项）：列表 + 名称搜索 + 扩展名筛选 + 排序 + 打开文件/打开目录 + 缺失/重复视图 | 复用 `ttk.Treeview`；不得阻塞 UI（扫描在后台线程 + `after` 刷新） |
| T2.6 | 时长/分辨率入库（ffprobe，复用 `ffprobe` 路径探测） | 失败不阻断入库，字段留空 |

**验收（对应 AT-002/003）**：
- 指定目录扫描后资产数与文件数一致；二次扫描新增 0 条；
- 移走一个文件重扫 → 该 file_record `MISSING`，asset 仍在，媒体库"缺失"视图可见；
- `assets` 表条目数 = 迁移前 `items` 数（134）；
- GUI 在扫描 1 万文件期间仍可切换页面（`after` 刷新，无卡顿）。

**风险**：SQLite 与磁盘真实状态不一致 → 以磁盘为准（扫描为唯一真相源），DB 只做索引。

---

## 4. P3 来源与规则（Phase 3）

**目标**：来源成为独立实体，规则可配置且可测试。

### P3 执行状态（2026-12-27）

| 任务 | 状态 | 证据 |
|---|---|---|
| T3.1 适配器契约 | 已实现 | `adapters/sources/base.py`：`DiscoveredItem`（规范 §3 字段 + `stable_key()`）、`SourceAdapter`（`capabilities/validate_config/check_source/fetch_items/to_discovered/describe_capabilities`）、`check_capabilities`（6 个布尔项 + `rate_limit_notes` 必填，缺项报"能力声明不完整"） |
| T3.2 柚子适配器 | 已实现 | `adapters/sources/youzi.py`：`_CatalogAdapter` 基类 → `YouziAdapter`(youzidj.com) / `YeguoAdapter`(yeguodj.com)。`check_source` 直接调 `core.check_catalog`，`fetch_items` 调 `core.smart_search(mode="juhe")` 再按 `cand["source"]` 过滤，**原抓取逻辑一行未改** |
| T3.3 Telegram 适配器 | 已实现 | `adapters/sources/telegram.py`：包壳 `core.check_telegram` 与 `smart_search(mode="telegram")`；`rate_limit_notes` 写明"会话库 bbolt 独占、不能多进程并发；一次翻 1200 条以上会被限速" |
| T3.4 能力如实 | 已实现 | youzi：分页✓ 增量✗ 稳定条目ID✗ 详情✓ 直链✓ 登录✗；telegram：分页✓ 增量✗ 稳定条目ID✗ 详情✓ 直链✓ 登录✓；两者 `supports_encrypted_stream=False`（HLS AES-128 未端到端验证，不作宣称） |
| T3.5 来源页 | 已实现 | `gui.py` 第 5 标签「来源」+ `source` 表：新增/编辑/删除/启用停用/立即检查/刷新；能力列用短符号（`分页✓ 增量✗ …`），完整声明在编辑对话框；内置来源可停用但**不可删**；「立即检查」在后台线程跑 `fetch_items`，回主线程 `upsert_discovered_many` + `record_source_check` |
| T3.6 条目表与幂等 | 已实现 | `discovered_item` 表 + 唯一索引 `(source_id, source_item_id)`；`adapters/ids.py` 的 `source_row_id`/`item_row_id` 都是内容派生 → 重复入库不翻倍（真机连跑两次仍 1 条） |
| T3.7 规则引擎 | 已实现 | `engine/rule_engine.py`：六种条件（标题包含/不包含、扩展名、大小下限/上限、来源）+ AND/OR + 三种动作（建任务/目标目录/命名）；`evaluate` 是纯函数、每条条件给中文原因；规则存 `app_setting` 的 `rules` 键 |
| T3.8 规则页与测试模式 | 已实现 | `gui.py` 第 6 标签「规则」+ `RuleDialog`（固定字段，不用表达式语言）+ `RuleTestDialog`（输入标题/文件名/大小/来源 → 逐条规则、逐条件原因，**不建任务、不写库**） |

**出口条件达成**：五套测试 23 / 15 / 31 / 25 / 53 共 147 项全过（`tests/test_p3_sources_rules.py` 为新增，53 项）。真机联网：`.work/p3_live_check2.py` 用真实清单首条剧名「金鳞岂是池中物」跑「立即检查」，youzidj.com 返回 `金麟岂是池中物` 与剧集页 URL，写入 1 条并在来源页显示"可用 · 取到 1 条（真实剧名：…）"；再跑一次不新增。

**P3 期间的四个实现决定**（前两条已与用户确认）：
1. `smart_search`（只输剧名自动找源）**保留为内置默认规则** `builtin-smart-search`（无条件 → 全匹配 → 建任务），不做成用户必配项——用户已明确"可以，继续"。
2. 野果与柚子共用 `_CatalogAdapter`，因为 `core.check_catalog` 本身就同时支持两站；不为此新写抓取逻辑。
3. 条目指纹锚在 **URI 而非标题**：实测清单写「金鳞岂是池中物」、站内标题是「金麟岂是池中物」，标题进指纹会把同一部剧算成两条。
4. 规则里未知条件类型**保留并判不通过**，不静默丢弃——丢弃会让规则变成"无条件"，是最坏的静默放行。

**本阶段修掉的两个真问题**（写进代码注释/测试）：
- `normalize_rule` 早期版本会丢掉未知条件类型 → 规则退化成无条件 → 全部匹配。已改为保留 + 判不通过，并由 `C11` 固化。
- `SCHEMA_VERSION` 常量漏随 v2 迁移更新，导致 `tests/test_p2_migration.py` 报 `2 vs 1`。已改为 `SCHEMA_VERSION = 2`，并把 A1/A2/A3 断言改成跟 `SCHEMA_VERSION` / `len(MIGRATIONS)` 走，避免下次加迁移再断。

**本阶段未做的（明确留给后续）**：规则动作里的 `naming` 模板只保存不生效（等 P4 任务化）；AT-006"同一条目重复发现不产生第二个活动任务"只到"条目不重复入库"这一层，task 层幂等随 P4；来源检查暂无定时化。

| 任务 | 内容 |
| --- | --- |
| T3.1 | `adapters/sources/base.py`：`capabilities / validate_config / check_source / fetch_items`，返回统一 `DiscoveredItem` |
| T3.2 | `adapters/sources/youzi.py`：包壳现有 `check_catalog`（内部逻辑不动） |
| T3.3 | `adapters/sources/telegram.py`：包壳现有 `check_telegram`，并把 bbolt 独占写成 `rate_limit_notes` |
| T3.4 | 能力声明如实填写：youzi `supports_pagination=True / supports_stable_item_id=False`；telegram `supports_incremental=False`；**加密源能力标 False 直至验证** |
| T3.5 | `source` 表 + 来源页（列表/详情/启停/手动检查/检查历史） |
| T3.6 | `discovered_item` 表 + 唯一约束 `(source_id, source_item_id)`，无稳定 id 时用指纹 |
| T3.7 | `engine/rule_engine.py`：条件 = 标题包含/不包含、扩展名、大小区间、来源；AND/OR；动作 = 创建任务、目标目录、命名（默认沿用现命名） |
| T3.8 | 规则页 + 规则测试模式（只返回匹配结果与原因，不建任务） |

**验收（对应 AT-004/005/006）**：
- 同一输入在"规则测试"与"实际执行"下匹配结果一致；测试模式不产生 task 行；
- 来源不可用时记录明确错误码，不产生"空成功"；
- 同一条目重复发现不产生第二个活动任务；
- 现有 134 条剧的检查结论与 P1 基线一致（规则默认值等价于现行为）。

**关键决策（已确认 2026-12-27）**：现有"只输剧名自动找源"的算法（`smart_search`）保留为**默认内置规则**，不做成用户必配项，否则会破坏现有手感。

---

## 5. P4 任务与恢复（Phase 4）

**目标**：把"一次 run_all"升级为"每部/每集都是任务"，并能在重启后对账。

### 落地情况（2026-12-27，已交付）

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| T4.1 状态机与任务表 | 已实现 | `domain/task.py`：12 态常量、`TRANSITIONS` 表、`SUPPORTED_STATUSES`（**故意不含 PAUSING/PAUSED**，因为 HLS 与 tdl 都不支持暂停，界面上不显示假按钮）、`ensure_transition/next_statuses/label`。`storage/database.py` 升 **v3**：`task`（含 `item_id` 便于按剧反查）、`task_event`（`UNIQUE(task_id,seq)`）、`file_operation`、`activity_log` + 6 个索引，全部 CRUD 与 `MIGRATIONS=(1,2,3)` 就位 |
| T4.2 调度与重试 | 已实现 | `engine/scheduler.py`：`retry_plan`（30/60/120…上限 600 秒）、`due`、`SourceGate`（同来源不并发）、`RunGate`（进程内锁 + 复用 `core.RunLock` 的 `.running.lock`）、`run_guarded`。**每日 09:00 仍由 Windows 计划任务负责**，进程内不做第二个定时器 |
| T4.3 任务页 | 已实现（只读 + 取消入口在库层） | `gui.py` 第 7 标签「任务」：任务列表（状态/范围/标题/进度/开始/说明，失败红、需人工橙、完成绿）+ 子标签「阶段事件」「活动日志」+「需要人工处理的文件」；切到该页时 2.5 秒自刷新。**没有假暂停按钮**，重试/取消按钮本阶段未上界面（库里已有 `request_cancel` / `cancel_requested` 能力） |
| T4.4 文件操作记录 | 已实现 | `engine/fileops.py`：六态常量、`judge()` 六种磁盘组合、`reconcile()`（**只判不改，绝不删移文件**）、`pending_recovery()`；`gui.py` 启动 500ms 后自动对账，有需人工项则弹窗列文件名与依据 |
| T4.5 合并接入操作记录 | 已实现 | `merge_incremental` 在 `os.replace` 前 `begin_fileop(replace, temp=.xxx.building.mp4, target=成片)`，替换成功 `TARGET_VERIFIED → COMPLETED`，替换抛错写 `FAILED` 并原样上抛。真机小样验证：记录里目标/临时/状态/期望字节数齐全，人为改回 `IN_PROGRESS` 后启动对账能判为"已完成" |
| T4.6 事件与活动日志 | 已实现 | `engine/tasks.py::TaskRecorder`：`create_run/create_item/event/step/progress/fail/finish/request_cancel/begin_fileop/update_fileop/activity/open_tasks/events`；**所有写库过 `_guard`，记录失败只累加 `errors` 并吐一行文本，绝不影响追更**；非法状态转换写 `status_violation` 事件 + 警告，但**仍按真实结果落库**（可审计、不阻断）。一轮 = 一个 run 任务，每部 = 子任务，条目事件走 `checking → downloading → merge_start/merge_done → finished` |
| 引擎接线 | 已实现 | `updater_core.run_all(..., recorder=None)`：处理完条目集合后建 run 任务并 `PENDING → PREPARING`；`_one()` 里建 item 任务并登记 `item_id → task`；串行循环在**条目边界**检查取消；`finally` 里按 summary 有无写 `COMPLETED / CANCELLED / FAILED(RUN_CRASHED)`；`run_item._finish()` 统一收口（`error → FAILED`、`skip → NEEDS_ATTENTION`、其余 `COMPLETED`）；进度回调节流（0.5 秒或 2% 才写一次库） |
| 入口切到调度器 | 已实现 | `video_updater.py` 的主流程改为 `scheduler.run_guarded(...)`，抢不到锁如实返回"已有任务在跑"（退出码 3）；GUI 仍以子进程方式启动引擎，行为不变 |

**出口条件达成**：八套测试 23 / 15 / 31 / 25 / 53 / 51 / 4 共 **202 项全过**（`tests/test_p4_tasks.py` 51 项、`tests/test_p4_engine_wiring.py` 4 项为新增）。真机：`library.db` 升到 v3，`python video_updater.py --check --item 1a2ae1b166d-10258` 跑一轮，库里留下 `run` + `item` 两条任务与 `run_created → run_started → finished`、`item_created → checking → finished` 完整事件链，无状态机违规；任务页截图与渲染探针（7 标签、任务 2 行、事件 3 行、活动 3 行）均正常。

**P4 期间的四个实现决定**：
1. **不重写 `run_all`**：只在外面套"虚拟任务"层（`recorder` 参数为 `None` 时整条链路完全静默，`W4` 用例固化这一点），内层业务逻辑一行未改。
2. **状态机只约束、不阻断**：非法转换留痕后仍按真实结果落库。宁可留下一条 `status_violation` 供审计，也不让一次状态写错把追更搞崩。
3. **`PREPARING` 允许直接 `COMPLETED`**：只检查/已是最新这类任务在编译期就到头了，没有下载环节，硬塞一个假的 `DOWNLOADING` 才是撒谎。
4. **重试默认 0 次**：`settings.item_retries` 为 0 时行为与改造前完全一致；调大后才按 `retry_plan` 退避重试，等待期间可被取消打断。

**本阶段修掉的三个真问题**：
- run 任务创建后直接 `PENDING → COMPLETED`，被状态机记为违规（第一次真机跑就抓到）。已改为创建后立刻 `step(PREPARING)`，复跑干净。
- `ffmpeg_paths()` 在 `find_binary` 返回空串时不报错，直接把空路径传下去，表现为 `probe` 抛"ffprobe failed"、看不出根因。已补 `not found or not Path(found).exists()` 双重校验。
- `tests/test_p3_sources_rules.py` 的 E1 写死"升到 v2"，v3 一上就红。已改为跟 `db.SCHEMA_VERSION` 走（P2 的同类断言上一阶段已改）。

**本阶段未做的（明确留给后续）**：
- **任务页的重试/取消按钮**：库里 `request_cancel`/`cancel_requested` 与引擎取消边界都已就绪，但界面上还没放按钮（取消目前只能在库层或代码里触发）。
- **`file_operation` 的 BACKUP 记录**：计划里的"记录 BACKUP → 清理"没做，因为当前替换流程是 `os.replace` 原子覆盖，不产生备份文件；是否要为此引入备份，等 P5 的 `T5.5` 一起决定。
- **`activity_log` 全量双写**：目前只写 run 起止、状态违规、文件对账这几类，检查/发现/匹配的细粒度双写还没铺开。
- **`naming` 模板与 `AT-006` 的 task 层幂等**：规则动作里的命名模板仍只保存不生效。

### 最初计划（保留供对照）

| 任务 | 内容 |
| --- | --- |
| T4.1 | `domain/task.py` + `task`/`task_event` 表；状态机按 03 §9 的 12 态，但**只允许执行器声明支持的状态转换** |
| T4.2 | `engine/scheduler.py`：周期检查（默认沿用每日 09:00 + 可配置）、同源不并发、重试上限（默认 3） |
| T4.3 | 任务页：列表/筛选/详情（事件时间线）/重试/取消；**不显示未支持的暂停按钮** |
| T4.4 | `file_operation` 表 + 启动对账：`PLANNED→IN_PROGRESS→TARGET_VERIFIED→COMPLETED/FAILED/NEEDS_RECOVERY` |
| T4.5 | 合并流程接入操作记录：`building` → 自检 → **记录 BACKUP** → `os.replace` → 记录 COMMITTED → 清理 |
| T4.6 | `activity_log` 表：检查/发现/匹配/任务/校验/整理/错误全量双写（文本日志保留） |

**验收（对应 AT-006/008/012/013）**：
- 任务执行中强杀进程 → 重启后出现"上次任务未完成"，按记录回滚或续跑，**旧片完整可播**；
- 同一条目重复触发不产生并行任务；
- 手写 `file_operation` 记录为 `NEEDS_RECOVERY` 后启动，程序能识别并给出人工处理入口；
- 任一 task_id 可查出完整事件链。

**风险（最高）**：状态机与现有 `run_all` 双轨并存。做法：先在 `run_all` 外套一层"虚拟任务"（一次运行 = 一个 task，每部 = 一个子事件），不改变内层逻辑；稳定一轮后再拆。

---

## 6. P5 文件安全与校验（Phase 5）

| 任务 | 内容 |
| --- | --- |
| T5.1 | 校验升级：存在/非零/可读/时长/可选 SHA-256；结果写 `file_record` |
| T5.2 | 命名模板（`{source}{title}{filename}{date}`），未知变量报错、缺失字段安全回退、防路径穿越（`..`、绝对路径、保留名 CON/PRN 等） |
| T5.3 | 冲突处理统一：目标存在且非同一文件 → 自动唯一名，**永不覆盖非受管文件** |
| T5.4 | 跨盘移动：复制 → 校验 → 再处理源文件（同盘用 `os.replace`） |
| T5.5 | 备份恢复：SQLite Backup API；界面明确区分"数据库备份"与"媒体文件备份" |
| T5.6 | 受管文件清单与清理策略（承接 GAP D-2 的裁决） |

**验收（对应 AT-009/010/011/014）**：
- 目标同名文件存在 → 生成 `_1` 后缀，原文件字节不变；
- 零字节 / 不可读 / 时长异常 → 不标记 COMPLETED；
- 权限拒绝时源文件保留，操作记录 `FAILED`；
- 备份后恢复到干净环境，完整性检查通过，134 条清单一致。

### P5 执行状态（2026-12-27）

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| T5.1 校验升级 | 已实现 | 新增 `engine/verify.py`：`verify_file()` 永不抛异常，返回 `path/ok/status/reasons/exists/size/readable/duration/sha256/expected_duration/detail`；状态 `OK / MISSING / ZERO_BYTES / UNREADABLE / NO_DURATION / DURATION_MISMATCH` 配中文 `LABELS`。合并链路改两处：`building` 落位前按 `expected_output_duration` 校验（不通过直接 `RuntimeError`，不动旧成片），落位后再校验一次并写库；下载链路把"小于 1MB 就算不完整"换成同一套校验（`min_download_bytes`，默认 1MB，`require_duration=True`）。结果经 `storage/library.py::record_verify` 写 `file_record.file_status = OK/BAD` + `checksum_algorithm='sha256'` + `last_verified_at` |
| T5.2 命名模板 | 已实现（此前"只保存不生效"） | 新增 `engine/naming.py`：变量 `{source}{title}{filename}{date}{year}{month}{episodes}`；`variables_of()` 用 `string.Formatter().parse`，未知变量/格式说明符/空 `{}`/括号不配对一律抛 `NamingError`；`sanitize()` 剔非法字符与 `..`、Windows 保留名加 `_`、截断到 120 字符；`build_stem()` 返回 `(stem, note)`，`note=fallback` 表示模板失败已回退旧命名。执行链：`run_item` 读该条目命中的第一条规则（`rule_engine.load_rules` → `first_action`），把 `actions["naming"]` 作为 `naming_template` 传进 `merge_incremental`；模板可用时日志写"命名：按模板得到 X"，不可用时回落 `build_series_name` 并写明原因。规则对话框新增即时提示（空/可用/错在哪一行三态）与保存前校验 |
| T5.3 冲突唯一名 | 已实现 | 新增 `engine/paths.py`：`same_file()`（`os.path.samefile` 优先，失败比 realpath）、`unique_path()`（`_1/_2…` 上限 999）。`merge_incremental` 的落位改由 `_pick_final_path()` 决定，**只允许覆盖三种**：目标就是旧成片、目标在受管清单里、目标等于条目记的成片；否则走唯一名并日志"已存在且不是本程序的成片，改写到 X（不覆盖）"。**修掉一个真 bug**：素材重命名原来是 `if target.exists(): target.unlink()` —— 会静默删掉用户放在素材目录的同名文件，现在受管才覆盖、否则改名 |
| T5.4 跨盘安全移动 | 已实现 | `paths.safe_replace()` 返回 `"replace"`（同盘 `os.replace`）/`"copy"`（跨盘：`copyfile` → 比 size → 头尾各读一块 → `os.replace` 落位 → **最后才** unlink 源）；失败清理 `.copying` 暂存。`_same_volume` 比盘符（无盘符时比 `st_dev`）。合并、下载、HLS 分段封装、素材改名共 6 处 `os.replace` 全部改走 `_move_into_place()`，跨盘时日志写明"源与目标不在同一块盘…"。**修掉一个真 bug**：`_same_volume` 把 `os.path.splitdrive()` 返回的 tuple 当字符串 `.lower()`，跨盘判定直接崩 |
| T5.5 备份与恢复 | 已实现 | 新增 `engine/backup.py`：`backup_database()` 用 `sqlite3` 的 `Connection.backup`（不是 copy2，界面不关也能备）、文件名精确到秒且同秒撞名加 `-1/-2`、默认保留 10 份（`prune_backups`）；`backup_json()` 复制 `watchlist.json` / `state.json`。`restore_database()` **先给当前库另存一份自保**再覆盖。界面（任务页右上）：「备份索引与清单」「从备份恢复」，弹窗明说"数据库备份只含索引库与清单，媒体文件不在这里备份"。CLI 补 `--backup / --list-backups / --restore <文件>`。**修掉一个真 bug**：备份名精确到秒时，"恢复前自保"会与要恢复的那份撞名覆盖，等于把要恢复的数据删掉（B5 用例抓到） |
| T5.6 受管清单与清理策略 | 已实现 | `storage/database.py` 升 **schema v4**：`managed_file(path_key PK, file_path, kind, item_id, origin, size_bytes, first_seen_at, last_seen_at)` + 两个索引，`MIGRATIONS` 扩到 4；`_FILE_SQL` 的 ON CONFLICT 补 `checksum` 的 `COALESCE`（以前校验结果不落）。新增 `engine/managed.py`（`mark/is_managed/unmark/mark_output/claim_existing/list_all/counts/audit/plan_cleanup/forget_missing/describe_policy`），全部吞异常，`is_managed` 出错返回 False（宁可改名也不覆盖）。清理策略：只清 `temp` 类且超 TTL（默认 24h）、`output/material` 一律不动、文件已不在的记录从清单摘掉。界面：「受管文件」窗口列清单 + 失效标记 + 「摘掉失效记录」；CLI 补 `--managed / --forget-missing` |

**出口条件达成**：八套测试 27 / 15 / 31 / 25 / 53 / 51 / 4 / **81** 共 **287 项全过**（`tests/test_p5_files.py` 81 项为新增，连跑两次无 flaky）。真机验证三件：
1. `python video_updater.py --backup` 生成 `backups\library-20261227-170420.db`（0.29 MB，0.02s），`--list-backups` 能列出来；
2. `.work\p5_merge_live.py` 用真 ffmpeg 造 1 秒视频跑四次真实合并：模板 `{title}{episodes}` 生效（`测试追更剧1-2.mp4`）、目录里放"别人的同名文件"时改写到 `_1` 且原文件字节不变、`_1` 后缀不污染下一次的集数解析（仍是 1-4 集）、区间不变时原地覆盖且不留第二份；
3. 任务页截图（三个入口按钮）+ 规则对话框模板提示探针（空/可用/未知变量/路径分隔符/格式说明符五种输入文案正确）。

**关键技术决策**：
1. **"受管文件"是写入权限的唯一凭据**：判断永远以磁盘实况为准，清单只是旁证；清单查不到就当成用户的文件——多一个 `_1` 可以接受，吞掉用户一个文件不可接受。
2. **校验失败不回滚**：落位后二次校验失败只写 `⚠` 日志。此时新成片已经在目标位置、旧成片已被覆盖，回滚反而制造第二份；正确做法是把问题写进 `file_record` 和任务事件，交给用户判断。
3. **命名模板走规则、不走全局设置**：模板属于"这类内容该怎么落位"，天然是规则的 action；留空则沿用 `build_series_name`，旧行为零变化。
4. **备份只管索引与清单**：媒体文件几十 GB 且位置由用户决定，程序不复制。弹窗与 CLI 都明写这一句，避免用户误以为"备份过了视频就安全"。

**遗留（本阶段明确不做）**：
- `file_operation` 的 `BACKUP` 类型仍未使用：T5.5 的备份是索引库级别，不是"每次替换前备份成片"，替换仍是原子覆盖 + 校验；是否要为成片引入逐次备份留待用户决定。
- `settings.item_retries` / `min_output_bytes` / `checksum_output` 三个开关只存在于配置文件，未上界面（默认值不改变旧行为）。
- `engine.servlet` 之外的"来源能力闸门"（`SourceGate`）仍未接执行链，属 P3 遗留。

---

## 7. P6 发布（Phase 6）· 执行状态

| 任务 | 内容 | 状态 |
| --- | --- | --- |
| T6.1 | 品牌替换：窗口标题、图标（ICO 多尺寸核验）、关于页；仓库名与包名改 `omiyra` | 完成（W1/W2；AUMID 故意沿用旧值，仓库改名需用户在网页操作） |
| T6.2 | 安装包：Inno Setup 或 MSIX（先做最小实验再定），安装后数据目录策略需确认（当前便携） | 完成（W3/W4；定为 PyInstaller onedir + 自写用户级安装器，装到 `%LOCALAPPDATA%\Programs\OMIYRA`，程序与数据同目录） |
| T6.3 | 首次启动向导：成片目录 + 素材目录 + 外部工具自检 | 完成（W5；`engine/preflight.py` + 向导页，缺项标红不阻断启动） |
| T6.4 | 文档：用户手册、开发说明、CHANGELOG、许可证清单 | 完成（W6；USER_GUIDE / DEVELOPMENT / CHANGELOG / THIRD_PARTY_LICENSES / LICENSE / README.txt） |
| T6.5 | 发布检查：08 §4 八条门槛逐条取证据 | 完成 7/8，第 6 条"真·干净机"待用户按 `RELEASE_CHECKLIST.md` §5 操作单复核 |

**验收**：干净 Windows 虚拟机安装→向导→第一条追更成功→卸载不留残留（数据目录按策略保留或提示）。
本机已用"全新目录 + 零数据"模拟干净机通过启动与卸载；真机复核待用户执行。
方案与拍板记录见 `docs/P6_PLAN.md`，取证表见 `docs/RELEASE_CHECKLIST.md`。

---

## 7.1 P7 补漏（Phase 7）· 执行状态（v1.1.0）

| 任务 | 内容 | 状态 |
| --- | --- | --- |
| T7.1 | 关于页（T6.1 只做了改名，页面本身没做） | 完成：`AboutDialog` + 标题行「关于」+ `--about` |
| T7.2 | 设置页：三个只存在于配置文件的开关（`item_retries` / `min_output_bytes` / `checksum_output`）上界面 | 完成：`SettingsDialog` + 标题行「设置」+ `--settings`，含目录存在性与数值范围校验 |
| T7.3 | 任务页「重试选中 / 取消这轮」 | 完成：复用 `start_task(only_id=...)` 与 `stop_task()`，整轮行与已删条目都有明确拦截 |
| T7.4 | `SourceGate` 接入执行链（P4 实现但未接线） | 完成：`hold()` 阻塞排队 + 接进「只检查」并发分支，同源串行、跨源并行 |
| T7.5 | `file_operation` 的 BACKUP 记录 | **不做**：当前替换是 `os.replace` 原子覆盖，不产生备份文件；备份动作已由 `activity_log` + `backups\` 目录记录，再补一条台账只会增加噪音 |
| T7.6 | 打包版索引库路径错误 | 完成：`storage.default_db_path()` 改为跟随 `TOOL_DIR`，修掉"安装版任务页/媒体库永远空" |

**测试**：九套 294 项全过（新增 `tests/test_p7_gate.py` 7 项；界面逻辑另用 `.work/test_p7_ui.py` 9 项离线验证，不入库）。
**验收**：安装版打开即见任务记录与阶段事件（此前为空），设置/关于可开、保存校验生效。

---

## 8. 每阶段汇报模板（固定）

```text
1 本阶段目标
2 已完成工作
3 修改的文件（逐个说明为什么改）
4 关键技术决策（含被否决的方案与理由）
5 实际测试命令
6 测试结果（原始输出）
7 尚未解决的问题（含"待验证"项）
8 下一阶段计划
9 回滚点（commit / tag / 恢复命令）
```

---

## 9. 与验收用例的映射

| AT | P1 | P2 | P3 | P4 | P5 |
| --- | --- | --- | --- | --- | --- |
| AT-001 启动 | ✅基线 | | | | |
| AT-002 媒体扫描 | | ✅ | | | |
| AT-003 缺失检测 | | ✅ | | | |
| AT-004 规则测试 | | | ✅ | | |
| AT-005 来源检查 | ✅基线 | | ✅ | | |
| AT-006 任务幂等 | | | ✅ | ✅ | |
| AT-007 下载成功 | ✅基线 | | | | |
| AT-008 下载失败 | | | | ✅ | |
| AT-009 文件冲突 | | | | | ✅ |
| AT-010 文件校验 | | | | | ✅ |
| AT-011 移动失败 | | | | ✅ | ✅ |
| AT-012 重启恢复 | | | | ✅ | ✅ |
| AT-013 日志 | | | ✅ | ✅ | |
| AT-014 备份恢复 | | | | | ✅ |

P5 列的 ✅ 都有实测证据：AT-009 → `tests/test_p5_files.py` 的 U/M 组 + 真机合并第 2 步（同名非受管文件字节不变、新成片落 `_1`）；AT-010 → V 组 + 真机合并的两次校验（`building` 与落位后）；AT-011 → M 组（跨盘/源缺失/建目录）+ `tests/test_phase01.py` 的替换窗口与故障注入；AT-014 → B 组 + 真机 `--backup` / `--list-backups`。

---

## 10. 需要用户先拍板的 4 件事

| # | 问题 | 不回复时的默认 |
| --- | --- | --- |
| 1 | 以长版 `docs/PRD.md` 为准，短版降为摘要？ | 按"长版为准"执行 |
| 2 | 接受「受管文件」方案（不覆盖/不删除只作用于非受管文件）？ | 按此方案执行，并在文档中写明 |
| 3 | 恢复被删三份旧文档到 `docs/archive/`，还是废弃？ | 恢复归档（不占运行路径，仅存档） |
| 4 | `dist/*.exe` 移出版本库；仓库是否改名？ | 移出 exe，**不改仓库名** |

其余按本计划执行，不额外询问。

---

**当前状态**：P0–P7 已交付（P7 = `v1.1.0`）。产品名「己间 OMIYRA」，安装形态为 onedir + 用户级安装器，
首启向导与环境自检已上线，设置页与关于页已补齐。剩余一项非代码工作：请用户在 Windows 沙盒或新本地账号按
`docs/RELEASE_CHECKLIST.md` §5 复核"干净机安装启动"。
P5/P6 遗留项已收敛：三个设置开关已上界面、`SourceGate` 已接并发检查、任务页已有重试与取消按钮、
关于页已做、打包版索引库路径已修；`file_operation` 的 BACKUP 记录经评估不做（见 §7.1 T7.5）。

