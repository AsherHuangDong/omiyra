# 更新记录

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
