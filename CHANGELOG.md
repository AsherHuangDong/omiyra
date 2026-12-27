# 更新记录

## v1.1.0（2026-12-27 · P7）

补完 v1.0.0 收尾时留下的口子，并修掉一个只在打包版才出现的索引库路径错误。

### 修掉的真实问题
- **打包版的索引库落错地方**：`storage/database.py` 原来按 `__file__` 推算库路径，
  onedir 打包后文件在 `_internal\` 里，于是界面读 `_internal\library.db`（空库）、
  引擎写 `TOOL_DIR\library.db`——安装版的任务页永远显示"还没有任务记录"，媒体库也空。
  现在库路径跟 `TOOL_DIR` 走，源码与 exe 指向同一个库。

### 设置与关于
- 顶部新增「设置」（或 `--settings`）：成片目录、素材目录（必须已存在）、画质上限、
  旧文件处理方式、回收站两项开关、日志相关，以及过去只藏在配置文件里的
  `check_workers / detail_workers / episode_jobs / telegram_max_per_run /
  item_retries / min_output_bytes / checksum_output`。
  保存前逐项校验，任一项不合法就整体不落盘，窗口保持打开并写明原因。
- 顶部新增「关于」（或 `--about`）：版本、口号、数据与日志目录、清单条目数、
  出问题该带哪三份文件；只有「打开数据目录」，不提供任何上传入口。

### 任务页
- 新增「重试选中」：选中一条**条目**任务，只重跑那一部剧（`--item <id>`），
  不重排整轮；整轮行、条目已从清单删除、已有任务在跑，都会明确提示而不硬启动。
- 新增「取消这轮」：和运行监控里的「停止」同一动作，两个入口。

### 引擎
- `engine/scheduler.py` 的 `SourceGate` 补 `hold()`（阻塞排队上下文管理器），
  并接到「只检查」的并发分支：**同源串行、跨源并行**，避免 4 路一起压同一个站。
- 新增 `tests/test_p7_gate.py` 7 项（闸门排他/跨源并行/异常放行/acquire 语义/
  索引库路径/并发检查同源不交叠/跨源仍并行）。

### 界面细节
- 「设置」「关于」移到标题行右侧，工具栏不再被挤变形；两个目录框改为随窗口自适应宽度。
- 工具栏「设置每日定时」→「每日定时」、「打开日志目录」→「日志目录」（仅文案，功能不变）。

## v1.0.0（2026-12-27）

第一个可安装、可卸载、有发布门槛的版本。品牌从「视频追更管家」迁到「己间 OMIYRA」，
功能面沿用 P5 收尾时的能力，没有新增业务功能。

### 品牌与外观
- `brand.py` 成为名字、标语、计划任务名、安装目录名的唯一来源；界面上所有可见文案改用新名。
- 图标重制：深墨黑圆角方块 + 暖白四段圆头角线 + 中心方块，按 16/24/32/48/64/128/256
  七档分别绘制（小尺寸自动换成"完整框"构型），由 `packaging/build_icon.py` 程序化生成。
  旧图标（PNG 冒充 ICO、以播放按钮为主体、含复杂渐变）已废弃。
- 任务栏身份（AUMID）**故意保持不变**：改它等于让你手动取消再固定一次任务栏。

### 打包与安装
- `build_exe.ps1` 改为 onedir 打包，带版本资源（`1.0.0`、产品名、文件描述），
  产物目录 45.4 MB，冷启动约 0.7 s。
- 新增用户级安装器 `packaging/install.ps1`：数据先备份再装程序再回填，首装从旧目录导入
  并用 `--inspect` 做"条目数 / rev / 库版本"三值比对；建桌面与开始菜单快捷方式；
  迁移计划任务；写"应用和功能"登记。免管理员。
- 新增 `packaging/uninstall.ps1`：默认只删程序、保留清单与索引；`-PurgeData` 才清数据；
  带"必须在真安装目录里跑"的护栏，避免误删源码目录或用户数据。
- `packaging/brand_migrate.ps1`：旧任务名/旧快捷方式的原地迁移，`-WhatIf` 可干跑；
  名字对但指向旧程序、或权限不对的任务会被识别并重建。

### 诊断
- `OMIYRA.exe --diag` → `diag.txt`（AUMID、frozen、各路径、图标探测结果）
- `OMIYRA.exe --preflight` → `preflight.txt`（八项环境体检，缺必需项退出码 3）
- `OMIYRA.exe --inspect <目录>` → `inspect.json`（条目数、rev、schema、各表行数）
- `OMIYRA.exe --set-aumid <lnk>` → 给快捷方式写任务栏身份
- 以上都不会弹"未捕获异常"窗口（异常写日志），否则会把安装器卡死。

### 首次启动
- 新增「环境检查」向导（`--wizard` 可强制打开）：列出 ffmpeg/ffprobe/VideoMerger/
  聚合影库/tdl/tgsearch/成片目录/素材目录，缺哪项标红并写明补法；可直接定两个目录。
  **不做启动阻断**：缺工具也能进主界面。

### 文档
- 新增 `USER_GUIDE.md`、`DEVELOPMENT.md`、`THIRD_PARTY_LICENSES.md`、`LICENSE.txt`、
  `README.txt`、`docs/RELEASE_CHECKLIST.md`。

## v0.5.0（P5 · 文件安全）

- 六态校验（`OK/MISSING/ZERO_BYTES/UNREADABLE/NO_DURATION/DURATION_MISMATCH`）、
  命名模板、冲突唯一名、跨盘安全替换、备份与恢复、受管文件清单；schema 升到 4。
- 任务页新增「受管文件 / 从备份恢复 / 备份索引与清单」三入口；CLI 新增五个命令；
  `tests/test_p5_files.py` 81 项。

## v0.4.0（P4 · 任务）

- 12 态任务状态机、`TaskRecorder`、`engine/fileops.py`、`run_guarded`、任务页；
  schema v3。

## v0.3.0（P3 · 来源与规则）

- `adapters/sources/*` 声明式适配器、`engine/rule_engine.py`、来源页与规则页；
  `smart_search` 保留为内置规则 `builtin-smart-search`。

## v0.2.0（P2 · 媒体库）

- SQLite 影子索引 + 「媒体库」标签；JSON 仍是权威数据源。

## v0.1.0（P1 · 地基）

- Repository 层、共享契约、依赖清单；`docs/` 十份规范与长版 PRD 落地。

## v0.9.0-phase0.1（Phase 0 · 审查）

- 项目审查报告、当前架构、差距分析、实施计划；修掉合并丢片窗口、配置写入保护、
  断点续传安全条件，补故障注入测试。
