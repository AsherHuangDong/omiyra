# 己间 Desktop · 项目审查报告（PROJECT AUDIT）

- 审查日期：2026-12-27
- 审查对象：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`（确认为项目根目录：存在 `app.py`/`gui.py`/`updater_core.py`/`docs/`/`tests/`/`.git`）
- 代码基线：`83e2a27`
- 审查性质：**只读**。本阶段未修改任何业务代码、未升级依赖、未迁移目录、未删除数据。
- 配套文档：`docs/CURRENT_ARCHITECTURE.md`（现在是什么）、`docs/GAP_ANALYSIS.md`（差在哪）、`docs/IMPLEMENTATION_PLAN.md`（怎么做）

---

## 1. 审查方法与范围

### 1.1 读过的文档（11 份，全部读完正文）

`docs/00` 索引与基线、`docs/01` 品牌、`docs/02` PRD、`docs/03` FRS、`docs/04` UX、`docs/05` 技术架构、`docs/06` 数据模型、`docs/07` 适配器规范、`docs/08` 测试计划、`docs/09` 执行手册，以及长版 `docs/PRD.md`（1,109 行）。

### 1.2 做过的检查

| 类别 | 具体动作 |
| --- | --- |
| 目录 | 递归列出全部文件（排除 `.git/__pycache__/build/dist/.work/logs`），统计行数与体积 |
| 入口 | 读 `app.py` 全文、`video_updater.py` 参数表、`build_exe.ps1` 全文 |
| GUI | 统计顶层类/函数 14 个，定位三标签页（`gui.py:276-278`）与轮询（`gui.py:721,894`） |
| 引擎 | 提取全部 151 个顶层 `def`/`class`，按职责归 12 类 |
| 数据 | 读 5 个 JSON 的真实大小；`watchlist.json` 解析得 `items=134 / enabled=132 / rev=2` |
| 依赖 | 实测 Python/Tk/sqlite3/requests/pycryptodome/PyInstaller 版本；确认 4 个外部工具存在 |
| 存储 | `Select-String 'sqlite3'` → 0 命中（确认未使用数据库） |
| 异常 | 统计 `try`/`except` 密度（引擎 70/67，界面 28） |
| 测试 | 实跑 `tests/test_phase01.py`、`tests/test_seg_cache.py`、`video_updater.py --status` |
| 环境 | 查计划任务 2 条状态、查 `.gitignore`、查被 Git 跟踪的大文件 |
| 版本 | `git log`、`git status --porcelain` |

### 1.3 明确未做的事

未做性能压测、未做并发压力测试、未做 HLS AES 端到端解密验证（无加密源样本）、未做 UI 自动化测试、未做安装包测试、未做商标检索。

---

## 2. 结论摘要

**一句话**：这是一个**功能密度很高、结构密度很低**的单机工具——真实可用的业务能力（多源检查、HLS 下载、Telegram 解析、无损原位合并、定时与 GC）已经跑了一年量级的使用，但几乎没有产品化所需的骨架（无数据库、无任务实体、无领域模型、无来源接口、无备份、无结构化日志、无首次启动）。

| 维度 | 评级 | 依据 |
| --- | --- | --- |
| 业务能力覆盖（对 PRD 的核心场景） | **较强** | 追更 / 发现 / 下载 / 校验 / 整理 / 调度 / 恢复之外的 6 项已可用 |
| 可复用代码价值 | **高** | 4,665 行引擎里至少 60% 是"真业务"，不是脚手架 |
| 架构符合度（对 05 文档分层） | **低** | 0 层落地；单文件 12 职责；来源靠 kind 分支 |
| 数据模型符合度（对 06 文档） | **极低** | 10 个目标实体中 2 个部分对应、8 个缺失 |
| 界面符合度（对 03/04 文档） | **低** | 7 个一级导航 → 实际 3 个标签页；缺总览、媒体库、来源、规则、任务、日志 |
| 交付成熟度 | **中低** | 有 exe、有 Git、有测试；无安装包、无依赖清单、无备份、无首次向导 |
| 文档一致性 | **需立即处理** | 工作副本删了 3 份旧文档、10 份新文档未提交、`PRD.md` 与 `02-PRD.md` 内容重叠 |

**判断**：不能推倒重写。正确路线是**给现有引擎套骨架**——先把"清单/状态/运行记录"的读写抽成 Repository（行为不变），把来源差异抽成 Adapter（行为不变），再逐步把 GUI 从三标签页扩到七导航。这条路线的前提是：**在骨架搭好之前，任何重构都不许改变现有追更结果**。

---

## 3. 环境与依赖（实测输出）

```
Python 3.12.10
tkinter 8.6
sqlite3 3.49.1
requests 2.32.4
pycryptodome 3.23.0
PyInstaller 6.18.0
ffmpeg version 8.0.1-full_build-www.gyan.dev

D:\tools\youzi-dl                         -> True
D:\tools\VideoMerger                      -> True
D:\tools\telegram-downloader\bin\tgsearch.exe -> True
C:\tdl\tdl.EXE                            -> True
```

计划任务（实测）：

```
"\视频追更管家","2026/12/28 9:00:00","Ready"
"\视频追更管家-回收站自动清理","2026/12/27 16:14:00","Ready"
```

**问题**：项目内没有 `requirements.txt` / `pyproject.toml`。`requests`、`pycryptodome`、`juhe.*` 三个依赖只存在于代码的函数内 import 里，装环境只能靠"跑起来报错再装"。

---

## 4. 代码规模与复杂度

| 文件 | 行数 | 顶层 def/class | 职责数 | 备注 |
| --- | --- | --- | --- | --- |
| `updater_core.py` | 4,665 | 151 | 12 类 | 单文件承担 HTTP、HLS、解密、站点解析、Telegram 解析、命名、合并、GC、配置、日志、调度 |
| `gui.py` | 1,802 | 14 | 1 | `App` + `ItemDialog` + `SmartAddDialog` + `SimpleAsk` + 入口函数 |
| `video_updater.py` | 143 | 1 | 1 | CLI 参数表 |
| `app.py` | 40 | 2 | 1 | 统一入口 + stdout 修复 |
| `set_shortcut_aumid.py` | 145 | — | 1 | 快捷方式 AUMID |
| 合计 | 6,795 | — | — | 测试另计 563 行 |

复杂度信号：
- 引擎 `try/except` 70/67 处 → 错误被大量就地吞掉并转成中文文案，无错误分类。
- `item` 是裸 dict，字段名直接散落在 50+ 函数中，改一个字段要全文搜索。
- 来源差异用 `if kind == "youzi" / "telegram"` 在多个函数内重复判断。

---

## 5. 已有功能清单（按"是否真实可用"标注）

| # | 功能 | 状态 | 证据 |
| --- | --- | --- | --- |
| F1 | 扫描成片目录建清单 | **已实现+已验证** | `scan_library` / `--init`；134 条清单即产物 |
| F2 | 自动匹配片源（只输剧名） | **已实现+已验证** | `smart_search` / `match_items`；`SmartAddDialog` |
| F3 | 多源并行检查取最新集 | **已实现+已验证** | `check_catalog` + `check_workers=4`；130 部 29.7 秒 |
| F4 | Telegram 频道搜索与集数解析 | **已实现+已验证** | `_tg_search` / `_tg_group_hits` / `_tg_parse_hits` |
| F5 | HLS 分片下载 + 断点续传 | **已实现+单测验证；AES 加密源待验证** | `hls_download_to`；`test_seg_cache.py` 15 项 |
| F6 | Telegram 文件下载 | **已实现+已验证** | `run_tdl` / `download_telegram` |
| F7 | 无损追加合并回原位原名 | **已实现+已验证** | `merge_incremental`；Phase 0.1 去掉 `unlink` |
| F8 | 合并前后自检（体积/时长） | **已实现+已验证** | `verify_output` / `expected_output_duration` |
| F9 | 定时任务（当前账号 + 最高权限） | **已实现+已验证** | 两条计划任务 Ready |
| F10 | 运行监控（实时进度） | **已实现+已验证** | `progress.json` + `after(800)` 轮询 |
| F11 | 运行历史（每次运行一条） | **已实现+已验证** | `runs.json`（1,026,473 B） |
| F12 | 垃圾回收（工作目录/日志/回收站） | **已实现+已验证** | `gc_work_dir` / `gc_logs` / 每小时清理任务 |
| F13 | 清单并发写保护 | **已实现+已验证** | `config_lock` + `rev`；B 组 7 项通过 |
| F14 | exe 打包与便携数据 | **已实现+已验证** | 重新打包后 `--engine --status` exit=0，日志写 exe 旁 |
| F15 | 任务队列 / 单任务暂停恢复 | **未实现** | 无 Task 实体 |
| F16 | 规则引擎 | **未实现** | 匹配算法硬编码 |
| F17 | 媒体库检索（文件级） | **未实现** | 只有剧名列表 |
| F18 | 数据库 / 备份恢复 | **未实现** | 5 个 JSON |

---

## 6. 测试实测（真实命令与输出）

```
PS> python tests\test_phase01.py
...
PASS  B7 30 轮双线程并发写，落盘始终是合法 JSON
共 23 项，失败 0 项
全部通过

PS> python tests\test_seg_cache.py
PASS  4 GC 报出了清理数量
PASS  5 segs 空了以后目录本身也被收掉
共 15 项，失败 0 项

PS> python video_updater.py --status
[15:53:20] 素材目录：C:\Users\黄东\Downloads\Telegram Desktop
[15:53:20] 成片目录：F:/girls
[15:53:20] 上次运行：2026-12-27 14:33:53
[15:53:20] 上次结果：检查 1 部，更新 0 部
[15:53:20] 启用   类型        已收录    名称
[15:53:20] 是    youzi     4      33层色欲站台  已是最新
...
```

测试覆盖评价：

| 层级（08 文档要求） | 现状 |
| --- | --- |
| 单元测试 | 部分：合并替换 5 项、清单写入 7 项、分片缓存 15 项、状态机/命名/路径/错误分类/Repository/配置校验 均无 |
| 集成测试 | 无（Service+Repository、Scheduler+Adapter、TaskRunner+Downloader 都不存在） |
| UI 测试 | 无 |
| 故障注入 | 部分：权限拒绝、构建失败、自检拒收、并发写；缺 网络断开/进程崩溃/磁盘满/DB 锁定/文件移动中断 |
| AT-001~014 | 通过约 3 项（AT-007 下载成功、AT-010 文件校验部分、AT-013 日志部分），其余无法执行（缺对应功能） |

---

## 7. 数据与文件安全现状

| 项 | 现状 |
| --- | --- |
| 用户媒体文件 | 只在 `merged_file` / `output_dir` / `material_dir` 下操作旧片与素材；不触碰其他位置 |
| 旧片删除 | 默认永久删除（不进回收站），`delete_forever` |
| 回收站清理 | 每小时最高权限任务，只清"原路径在本项目目录下"的非视频项 |
| 合并替换 | `os.replace` 原子覆盖；失败保留旧片 |
| 崩溃恢复 | **无**。无 FileOperation 记录，进程被杀后临时片由 `finally` 清理，无法判断"是否已提交" |
| 备份 | **无数据库**，故无数据库备份；JSON 无自动备份 |
| 清单写入 | 已有锁 + `rev` + 并集 |
| 权限提权 | 计划任务创建/回收站清理在失败时自动提权重试 |

---

## 8. 文档一致性现状（必须先处理）

`git status` 实测：

```
 M dist/视频追更管家.exe        ← exe 被 Git 跟踪（21,427,599 B），.gitignore 只忽略 dist/*.json 与 dist/*.log
 M icon.ico                     ← 图标已换成 1,261,542 B 的新文件，未提交
 M docs/PRD.md                  ← 长版 PRD（1,109 行 / 26,967 B），未提交
 D docs/PHASE_0_1_PLAN.md       ← 工作副本已删除
 D docs/PRODUCTIZATION_AUDIT.md ← 工作副本已删除
 D docs/PRODUCT_ARCHITECTURE.md  ← 工作副本已删除
 ?? docs/00-…09-…（10 份新文档） ← 全部未纳入版本库
```

三个后果：

1. **旧文档里的证据丢了**：被删的 `PRODUCTIZATION_AUDIT.md` 记录了 Phase 0.1 之前的 4 文件 6,383 行基线、R1–R10 风险与实测数据；`PHASE_0_1_PLAN.md` 记录了四项修复的验收结论。这些内容在 Git 历史里（`de92143` / `efdc1f8`）仍可取回，但工作副本已无。
2. **两版 PRD 并存**：`docs/02-产品需求文档-PRD.md`（121 行，摘要版）与 `docs/PRD.md`（1,109 行，详细版）内容重叠但细节不同。以哪份为准未声明。
3. **仓库体检不合格**：exe（21 MB）与 icon（1.2 MB）进版本库，`clone` 体积大；`docs/08` 要求"提交前检查 diff，不提交密钥、用户数据、媒体文件和临时产物"。

**建议（未执行，等确认）**：把 `dist/*.exe` 加入 `.gitignore` 并 `git rm --cached`；把 10 份新文档、`PRD.md`、`icon.ico` 一次性提交为 `docs:` 与 `chore:` 两个提交；明确以长版 `PRD.md` 为准、`02` 降为摘要或删除。

---

## 9. 技术风险（按对后续阶段的影响排序）

| 编号 | 风险 | 证据 | 影响 | 处置建议 |
| --- | --- | --- | --- | --- |
| PRE-1 | 单文件 4,665 行 / 12 职责 | §4 | 任何分层都要改全链路，回归面大 | 先抽 Repository 与 Adapter 两个"边"，不动内部算法 |
| PRE-2 | 无任务实体 | 无 `Task` 表/类；`run_all` 一次性 | FRS 的 12 态状态机、AT-006/012 无法实现；UI 无法"暂停单个任务" | Phase 1 建 Task 最小模型，先只承载"一次运行 + 每部结果" |
| PRE-3 | 5 个 JSON 整份读写 | `runs.json` 1,026,473 B、`check_cache.json` 474,900 B 全量读写 | 随使用线性变慢；无事务；迁移窗口需双写 | Phase 1 起 SQLite 增量写，JSON 只作导出格式 |
| PRE-4 | 无 FileOperation 记录 | 无该表/该结构 | 断电或杀进程后无法判定"替换是否已提交"；AT-011/012 无法通过 | Phase 4 引入操作记录 + 启动对账 |
| PRE-5 | 依赖 `juhe.*` 内部模块 + 3 处 `sys.path` 注入 | `updater_core.py:1218-1221, 1780-1781, 1975-1977` | 上游改内部接口即断；新用户必须同时装 4 个工程 | Phase 3 把用到的 4 个符号收敛进自有 adapter，pin 或兜底 |
| PRE-6 | exe 与 ico 进版本库 | §8 | 仓库膨胀、clone 慢 | 加入 `.gitignore` + `git rm --cached`（需确认） |
| PRE-7 | 默认配置硬编码个人路径 | `default_config()` 含 `F:\girls`、`C:\Users\黄东\...` | 新用户装完即报错，商业交付阻塞 | Phase 1 末尾改空值 + 探测（需确认，会影响本机首次启动） |
| PRE-8 | 无错误码与错误分类 | 67 处 `except` 全转中文文案 | FRS「错误可见」只能显示异常字符串；无法做重试策略 | Phase 1 定义 `ErrorCode` 最小集合，先覆盖 8 类 |
| PRE-9 | GUI↔Engine 靠 `progress.json` 无 schema 版本 | 轮询 `after(800)` 读文件 | 两侧字段漂移即静默错；无握手 | Phase 1 给 `progress.json` 加 `schema_version` 与必填校验 |
| PRE-10 | 断点缓存与 GC 依赖 mtime | `_gc_seg_cache` 按目录最新 mtime 判过期 | 系统时间回拨或改表会导致误删/不删 | Phase 4 改为 manifest 内记 `updated_at` |
| PRE-11 | Telegram 会话 bbolt 独占 | 只能用 `-batch -jobs` 进程内并发 | 并发上限固定；多实例冲突 | 保持现状，Phase 3 在 adapter 里声明该限制 |
| PRE-12 | 无依赖清单，打包未声明 hidden-import | 无 `requirements.txt`；`build_exe.ps1` 未传 `--hidden-import Crypto` | 换机器构建可能缺 `Crypto`；目前 exe 内已含（42 处 `.pyd`，见旧审计） | Phase 1 加 `requirements.txt`；Phase 6 打包脚本显式声明 |
| PRE-13 | HLS AES-128 路径未端到端验证 | `_unpad_aes` + `Crypto.Cipher.AES` 存在，但无加密源实测 | 加密源可能整集失败（打包版尤甚） | 标注"待验证"，Phase 3 找真实加密源验证后再写入能力声明 |

---

## 10. 可复用性分级

| 级别 | 内容 | 处置 |
| --- | --- | --- |
| **直接复用（不动）** | `_http_get/_http_bytes/_http_text`、`_unpad_aes`、`hls_download_to` 及分片缓存、`tg_*` 解析族、`name_similarity`/`score_title`/`match_queries`、`merge_incremental`、`verify_output`、`gc_*`/回收站族、`RunLock`、`config_lock`/`save_config` | 原样搬进新模块，接口不变 |
| **包壳复用** | `check_catalog` → `YouziAdapter.fetch_items`；`check_telegram` → `TelegramAdapter.fetch_items`；`download_youzi` → `YouziDownloader`；`run_tdl` → `TdlDownloader`；`run_all`/`run_item` → `TaskRunner` | 保持函数体，外层加接口与能力声明 |
| **必须新建** | 数据库与迁移、Repository、Task 状态机、FileOperation、规则引擎、事件日志、首次向导、安装包 | 无现成可搬 |
| **需要改造** | `gui.py`（三标签 → 七导航，拆分视图）、`load_config/save_config`（JSON → Repository）、`Logger`（文本 → 结构化 + 文本双写） | 分阶段，每步保持行为一致 |

---

## 11. 本阶段结论与建议

1. **不重写**。引擎里的下载、解析、合并、匹配代码是资产，重写等于把已验证的 134 部真实数据变成风险。
2. **先补骨架，不补功能**。Phase 1 只做 Repository + Adapter 两个边界 + `requirements.txt` + `progress.json` 版本号，验收标准是"134 条清单在两种后端下 `--status` 输出一致"。
3. **文档口径先统一**。长版 `PRD.md` 与 `02-PRD.md` 二选一；被删的三份旧文档从 Git 历史取回归档到 `docs/archive/`（建议，待确认）。
4. **仓库先体检**。exe/ico 出库、10 份文档入库，避免后续每次提交都夹带 21 MB 二进制。

---

## 附录：本次审查的复现命令

```powershell
cd 'C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家'

# 结构
Get-ChildItem -Recurse -Force | Where-Object { $_.FullName -notmatch '\\\.git\\|\\__pycache__\\|\\build\\|\\dist\\|\\\.work\\|\\logs\\' }
Get-ChildItem *.py | ForEach-Object { "{0}  {1} lines" -f $_.Name, (Get-Content $_.FullName).Count }

# 引擎职责
Get-Content updater_core.py | Select-String -Pattern '^(def |class )'        # 151 条

# 依赖
python -V ; python -c "import requests, Crypto; print(requests.__version__, Crypto.__version__)"
python -c "import sqlite3; print(sqlite3.sqlite_version)"
Get-Content updater_core.py | Select-String -Pattern 'sys\.path|import requests|from Crypto|from juhe'

# 未使用数据库
Get-Content updater_core.py, gui.py | Select-String -Pattern 'sqlite3'          # 0 命中

# 测试
python tests\test_phase01.py        # 23 项，失败 0
python tests\test_seg_cache.py      # 15 项，失败 0
python video_updater.py --status    # 正常，134 条

# 数据规模
(Get-Content watchlist.json -Raw | ConvertFrom-Json) | ForEach-Object { $_.items.Count }   # 134
Get-ChildItem watchlist.json, state.json, runs.json, check_cache.json, progress.json | Select-Object Name, Length

# 版本与工作副本
git log --oneline -6 ; git status --porcelain ; git ls-files
Get-Content .gitignore

# 计划任务
schtasks /Query /FO CSV /NH | Select-String '视频追更管家'
```

审查人：Doubao（Agent）｜ 状态：**待用户确认后进入 Phase 1**
