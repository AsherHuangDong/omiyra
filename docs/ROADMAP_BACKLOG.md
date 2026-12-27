# 己间 OMIYRA · 迭代路线与待办清单

- 收口版本：**v1.6.1**（2026-12-27；v1.6.0 四项能力 + 干净机复核修一处不一致）
- 对应 schema：**v6**
- 用途：下次接手（人或 Agent）只读这一份，就能知道**已经有什么、在哪、哪些有意没做、接下来该干什么**。
- 与其它文档的关系：`PRD.md` 说"要什么"，`CURRENT_ARCHITECTURE.md` 说"现在是什么"，
  本文说"差在哪、下一步怎么走"。冲突时以代码与本文的实测记录为准，并回头改 PRD/架构文档。

---

## 1. 已完成能力总览

每个模块一行，附代码落点，方便直接跳读。

| 模块 | 已具备的能力 | 主要落点 |
| --- | --- | --- |
| 索引库 | SQLite `library.db`，WAL，迁移只增不改，6 个版本；12 张业务表 | `storage/database.py`（`SCHEMA_VERSION=6`） |
| 媒体库 | 扫描入库（asset + file_record）、名称搜索、缺失/疑似重复视图、**按列排序（8 列）**、**按扩展名筛选**、双击打开文件、打开所在目录 | `storage/library.py`、`gui.App._build_library_tab` / `refresh_library` / `sort_library` |
| 来源 | 增删改、启停、手动检查、适配器能力声明、来源级检查间隔（15 分钟～每天）、**检查历史流水** | `adapters/sources/*`、`engine/sources_due.py`、`gui.SourceHistoryDialog` |
| 规则 | 六类条件（标题包含/不包含、扩展名、大小区间、来源）+ AND/OR + 三动作（建任务/目标目录/命名模板）；规则测试模式；内置"只输剧名找源"规则 | `engine/rule_engine.py`、`gui.RuleDialog` / `RuleTestDialog` |
| 检查与追更 | 只检查 / 开始追更 / 停止；多源取最新；并发检查按来源加锁（`SourceGate`）；每部剧独立重试上限与退避 | `updater_core.py`、`engine/scheduler.py` |
| 任务 | 一轮 = run，每部 = item；12 态状态机（暂停两态明确不支持）；阶段事件带序号；重试选中 / 取消本轮 | `domain/task.py`、`engine/tasks.py`、`gui` 任务页 |
| 活动日志 | 结构化活动流；级别/类型/关键词筛选；导出（UTF-8 BOM txt）；清空（先自动导出留底，再写 `activity_cleared`） | `storage/database.py::list_activity`、`engine/activity.py`、`gui` 活动子页 |
| 文件安全 | 校验六态、命名模板、唯一名、跨盘安全移动、受管清单（只有自己写的文件才能覆盖）、**没能确认结果的替换逐条收尾** | `engine/verify.py` / `naming.py` / `paths.py` / `managed.py` / `recovery.py`、`gui.RecoveryDialog` |
| 备份 | SQLite Backup API 备份索引库 + 清单一同备份，最多 10 份，恢复前给当前库自保 | `engine/backup.py`、任务页两个按钮、CLI `--backup/--restore/--list-backups` |
| 总览 | 媒体库/任务/活动/来源/清单/规则六类聚合 + 卡片 + 空态 | `engine/overview.py`、`gui` 总览页 |
| 自动检查 | 来源到期自动检查（客户端开着时每分钟看一次），只在状态变化或真发现新内容时记活动 | `engine/sources_due.py` / `source_events.py`、`gui._auto_source_check_tick` |
| 界面 | clam 主题 + 设计令牌、八个顶部标签、统一对话框样式、空态、表头排序箭头 | `ui/theme.py`、`ui/widgets.py`、`gui.py` |
| 分发 | PyInstaller onedir 打包 + 安装/卸载脚本 + 版本资源 + 快捷方式 AUMID 保持任务栏固定 | `build_exe.ps1`、`packaging/*`、`brand.py` |

**规模（实测）**：`gui.py` 4,706 行 / `updater_core.py` 5,167 行 / `engine/` 16 个模块 /
`tests/` 15 套 / 真实索引库 139 部资产 · 141 个文件记录 · 3 个来源。

---

## 2. schema 演进（只增不改）

| 版本 | 加了什么 | 背景 |
| --- | --- | --- |
| v1 | `schema_migrations` / `asset` / `file_record` / `app_setting` | P2 建立影子索引库 |
| v2 | `source` / `discovered_item` | P3 来源与发现条目 |
| v3 | `task` / `task_event` / `file_operation` / `activity_log` | P4 任务状态机与审计 |
| v4 | `managed_file` | P5 受管文件清单（覆盖权限凭据） |
| v5 | `source.check_interval_seconds`（默认 0） | U2 来源级周期检查 |
| v6 | `source_check`（+ 两条索引） | v1.6 来源检查历史，只增不删，删来源不删流水 |

**下次加表/加列时**：`storage/database.py` 里加 `_MIGRATION_7`、把 `SCHEMA_VERSION` 改成 7、
`MIGRATIONS` 追加 `(7, _MIGRATION_7)`、`table_counts()` 里登记表名；测试里不要写死版本号，
一律读 `db.SCHEMA_VERSION`。老库打开自动升级，不需要用户操作。

---

## 3. 文档要求但**有意未做**（附真实理由，不是忘了）

| 项 | 出处 | 为什么不做 | 什么时候能做 |
| --- | --- | --- | --- |
| 规则条件「时间范围」 | FRS §6 / PRD 规则条件表 | 来源侧拿不到可信发布时间：`discovered_item.published_at` 长期为空，真实站点列表页不给时间。硬做等于给用户一个永真或永假的条件 | 等某个来源侧真的能稳定取到发布时间，再按"有值才参与匹配"的方式加 |
| 任务队列 / 暂停 / 恢复 | FRS §9 操作列表 | 执行器是"一轮串行跑完"的单线程流水，HLS 下载与 tdl 子进程都没有挂起续跑能力。做成可暂停属执行器级改造（架构级），不是界面加按钮能解决 | 需要明确的产品决定 + 单独一轮改造，先评估收益 |
| 媒体库「查看详情」面板 | FRS §4 功能列表 | 现在双击 = 打开文件、选中 = 打开所在目录，字段已在表格八列里全展示，没有"表里看不到但用户需要"的信息 | 真有需求时再加（例如显示 checksum、所属来源、首次收录时间） |
| 媒体库按「大小 / 导入时间」排序 | FRS §4 字面 | 库内 `asset` 无"导入时间"列，大小挂在 `file_record`；只按一列排会产生"N 条没有大小"的歧义排序 | 需要先决定"没有大小的行排在哪"，或改为"大小（未知置底）" |
| 活动日志「按时间过滤」 | FRS §12 字面 | 视图本身时间倒序、默认最近 500 条，加时间区间对本地单人使用没有实际收益 | 日志量上到"翻不动"的量级再说 |
| 任务记录「清理」入口 | FRS §9 操作列表 | 没有用户可见的痛点；加"删除历史"按钮反而多一个误删风险点 | 任务表长期膨胀到影响打开速度时 |
| 照片 / 音频 / 文档多类型资产 | PRD 非目标 | PRD 明确 V1 只做视频 | 不在 1.x 范围 |
| 云端同步、AI 摘要、向量检索 | PRD 非目标 | 违反 Local-first 与 Rule-driven 两条硬约束 | 不做 |
| `desktop/views` 等目标目录拆分 | 05 文档"建议" | 用户明确禁止大规模重构；`gui.py` 单文件虽长但事件绑定集中、改动面清楚 | 用户确认后再分期搬 |

---

## 4. 待用户拍板的决定（做之前不动）

1. **PRD §12 的系统级行为**：开机自启 / 托盘常驻 / 关窗后台继续跑 / 应用内版本更新。
   现在：关窗即退出，每日追更靠 Windows 计划任务；没有托盘、没有自更新。
2. **总览页是否改为默认启动页**：现在默认仍停在「运行监控」。
3. **干净机复核方式**：目录级复核已完成（`CLEAN_MACHINE_VERIFY.md`）；是否再上 Windows 沙盒 /
   新建本地账号 / 虚拟机做一次"真干净机"，以及 `%LOCALAPPDATA%\Programs\OMIYRA` 与源码根的
   数据是否只保留一份，请你定。
4. **空清单 / 没成片时 CLI 退出码**：`--check`（清单为空）与 `--init`（没扫到成片）现在返回 1，
   计划任务会记成失败。改成 0（"正常结束、没事可做"）还是保持 1（"这次没做成事"）需拍板。
5. **任务队列**是否值得做（见第 3 节第二行）。

---

## 5. 下一阶段候选（按建议顺序）

| 顺序 | 事项 | 为什么排这里 | 预估 |
| --- | --- | --- | --- |
| ~~1~~ | ~~**干净机安装复核**~~ | **已完成（2026-12-27，结论见 `CLEAN_MACHINE_VERIFY.md`）**：空目录首启、缺依赖降级、空清单引擎、备份恢复四组实测通过；发现并修掉"总览说没有片源、来源页有三条"的不一致（v1.6.1） | — |
| 2 | 打包产物与源码根数据的一致性核对 | PyInstaller 每次重建 `dist\OMIYRA` 会清掉手工放入的数据，装机版看到的数据要和源码一致 | 1 小时 |
| 3 | 媒体库「查看详情」+ 任务记录清理（如果第 3 节两条你认为该做） | 小改动、独立阶段 | 半天 |
| 4 | 活动日志按时间过滤（如果要） | 同上 | 半天 |
| 5 | 规则「时间范围」条件（前提是发布时间的取数方案落地） | 需要先验证来源侧数据 | 1–2 天 |
| 6 | 任务队列 / 暂停恢复 | 架构级，需单独设计文档 | 3–5 天 |

**不要做的事**（写在这里防止下一轮"顺手"）：换 GUI 框架、推倒重写 `gui.py`、
把主存从 JSON 切到 SQLite（Repository 整体切换未拍板）、引入新第三方依赖、
把顶部标签改成左侧导航、给没实现的机制放假按钮。

---

## 6. 开发约定速查

### 每次开发的固定纪律

1. 一次只做一个明确阶段；改前说明"改哪些文件、为什么、影响哪些现有功能"。
2. 小范围修改，不做无关重构；不通过绕过掩盖问题。
3. 改完跑对应测试并贴**真实命令与原始输出**；不确定的 API 先查证或做最小实验。
4. 代码和文档同步更新（本次改动涉及 `docs/03`、`docs/06`、`CURRENT_ARCHITECTURE.md`、
   `CHANGELOG.md`、`README.md`）。
5. 版本号四处同步：`brand.VERSION` / `packaging/version_info.txt`（`filevers`、`prodvers`、
   `FileVersion`、`ProductVersion`）/ `CHANGELOG.md` / git tag。

### 测试

```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
& $py tests\test_phase01.py            # 27 项
& $py tests\test_repository.py         # 31 项
& $py tests\test_p2_migration.py       # 25 项
& $py tests\test_p3_sources_rules.py   # 53 项
& $py tests\test_p4_tasks.py           # 51 项
& $py tests\test_p4_engine_wiring.py   #  4 项
& $py tests\test_p5_files.py           # 81 项
& $py tests\test_seg_cache.py          # 15 项
& $py tests\test_source_events.py      # 31 项
& $py tests\test_ui_overview.py        # 20 项
& $py tests\test_ui_sources_due.py     # 31 项
& $py tests\test_p7_gate.py            #  7 项
& $py tests\test_recovery.py           # 30 项
& $py tests\test_activity.py           # 22 项
& $py tests\test_source_history.py     # 23 项
```

UI 契约脚本放在 `.work\`（不入库，见下文"坑"）：`test_t1_ui` / `test_t2_ui` / `test_t3_ui` /
`test_t4_ui` / `test_p7_ui` / `test_u1_ui` / `test_u2_ui` / `test_u3_ui` / `test_lib_sort` /
`test_recovery_ui` / `test_activity_ui` / `test_source_history_ui`。

**跑测试前后的数据基线校验**（六项，2026-12-27 v1.6 收口时的基线）：

| 文件 | sha256 前 8 位 |
| --- | --- |
| `watchlist.json` | `43DC8D29` |
| `state.json` | `65775913` |
| `runs.json` | `0AD2E075` |
| `progress.json` | `5B5D3770` |
| `check_cache.json` | `B44993BB` |
| `library.db` | 会因 WAL checkpoint 重排字节（内容不变），比对**表计数**而不是哈希 |

```powershell
Get-FileHash watchlist.json,state.json,runs.json,progress.json,check_cache.json -Algorithm SHA256
```

### 打包与安装

```powershell
pwsh -NoProfile -File build_exe.ps1                       # 30–40 s，产物 dist\OMIYRA
pwsh -NoProfile -File packaging\install.ps1 -NoImport     # 装到 %LOCALAPPDATA%\Programs\OMIYRA
```

### 已知坑（都踩过，别再踩）

| 坑 | 现象 | 正解 |
| --- | --- | --- |
| Tk pack 顺序 | 页脚按钮被压成 1px（本次在 `SourceHistoryDialog` / `RecoveryDialog` 各踩一次） | 固定侧先 pack：页脚 `pack(side="bottom", fill="x")` **在** 表格容器之前 |
| `.work` 会被清 | GUI 启动 / `run_all` 开跑会清 `.work` 下的本轮产物 | 跨进程临时状态放 `tempfile.gettempdir()` |
| 测试碰真实数据 | 任何跑 `run_all` 的用例必须打桩 `save_config` / `save_state` / `append_run_record` / `gc_work_dir` | 参照 `tests/test_p7_gate.py::_run_check_peak` |
| 同一进程第二个 `tk.Tk()` | `image "pyimage2" doesn't exist` | 契约脚本里需要第二个窗口的用例走子进程 |
| 本机绑不上 pythonw 窗口 | `omni_device_use` 选不到 Tk 窗口 | 截图统一 `gui.py --tab X` + `.work\shot_window.py` |
| `--check` 递增 `rev` | 清单哈希变了但不是事故 | 判断"数据被改"先看是不是自己跑过检查 |
| PowerShell | 不支持 bash heredoc；`-c "..."` 里带 `\"` 会 SyntaxError；`Copy-Item` 目标位必须用 `-Destination` | 多行/复杂 SQL 写成 `.work` 下的 `.py` 再跑 |
| `Set-Content -NoNewline` | 会去掉文件尾换行 | 需要保留换行就别加 `-NoNewline` |
| PyInstaller 重建 `dist\OMIYRA` | 手工放进去的数据文件被清 | 打包后重新 `Copy-Item` 数据，或直接看装机目录 |

---

## 7. 关键接口速查（下一轮大概率要用）

```python
# 索引库
storage.database.open_db(path=None)      # 打开即自动迁移到 SCHEMA_VERSION
storage.database.table_counts(conn)      # {表名: 行数}
storage.database.list_activity(conn, limit=200, level="", event_type="", keyword="")
storage.database.activity_types(conn)
storage.database.clear_activity(conn)
storage.database.record_source_check(conn, source_id, status, error="", note="",
                                     found=0, new_count=0, auto=False)
storage.database.list_source_checks(conn, source_id="", limit=200)

# 媒体库
storage.library.SORT_KEYS                # ("title","season","files","have_upto","duration","res","status","path")
storage.library.extensions(conn)         # 小写、不带点
storage.library.list_assets(conn, query="", ext="", status="", limit=0,
                            sort="title", desc=False)

# 文件收尾
engine.recovery.listing(db_path=None)    # 界面要的 4 列
engine.recovery.inspect(op)              # 单条建议 + 依据 + can_restore
engine.recovery.apply(db_path=None, op=None, action="", note="")
engine.recovery.auto_resolve(db_path=None)   # 只收 suggest=="done"

# 活动导出
engine.activity.to_text(rows, title="")
engine.activity.export_text(rows, path, title="")
engine.activity.default_name(prefix)

# 来源
adapters.sources.describe_sources(conn)
adapter.fetch_items(config, cfg, log=None, progress=None)  # -> {"items": [...], "notes": [...]}
engine.sources_due.due_sources(rows, now=None)

# 概览 / 任务 / 文件操作
engine.overview.summarize(conn, cfg, recent=6)
domain.task.SUPPORTED_STATUSES           # 10 个（PAUSING/PAUSED 故意不含）
engine.fileops.pending_recovery(db_path) / reconcile(db_path, task_id="")
```

---

## 8. 本文怎么维护

- 每完成一个阶段：更新第 1 节对应行、第 2 节（若动了 schema）、第 5 节（把做完的划掉）、
  第 6 节的测试项数与数据基线哈希。
- 每个"有意未做"的决定：写进第 3 节并附理由，**不要只在聊天里说一声**。
- 需要用户拍板的事：写进第 4 节，别自己决定。
- 本文与 `CURRENT_ARCHITECTURE.md` 是"事实文档"，与 `PRD.md` 冲突时以事实为准并回头改 PRD。
