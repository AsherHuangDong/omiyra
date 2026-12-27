# 开发手册

## 1. 环境

- Windows 10/11，Python 3.12：`C:\Users\<你>\AppData\Local\Programs\Python\Python312\python.exe`
- GUI 用同目录 `pythonw.exe`（无控制台）
- 只用标准库；构建额外需要 `pyinstaller`、`Pillow`（仅生成图标）
- 外部工具：ffmpeg/ffprobe、tdl、tgsearch、VideoMerger、聚合影库（路径探测见
  `updater_core` 第 272–290 行，可用 `VIDEO_UPDATER_JUHE_DIR` 等环境变量覆盖）

## 2. 目录

```
video_updater.py      CLI / 引擎入口（计划任务直接跑它）
gui.py                Tkinter 界面（App + 各对话框）
app.py                统一入口，也是 exe 入口（--engine / --diag / --preflight /
                      --inspect / --set-aumid）
brand.py              品牌常量唯一来源（名字、任务名、AUMID、安装目录名）
updater_core.py       引擎与业务逻辑（很大的单文件，改动要小步）
engine/               fileops / verify / naming / paths / backup / managed / scheduler /
                      rule_engine / preflight
storage/              repository / database / library / migrate_json
adapters/sources/     片源适配器（声明式 spec + 适配器）
shared/               契约与 schema
packaging/            构建与安装：build_icon.py、version_info.txt、install.ps1、
                      uninstall.ps1、brand_migrate.ps1
assets/               omiyra.ico 与各尺寸 PNG/SVG（由 build_icon.py 生成）
tests/                九套测试
docs/                 10 份规范 + 各阶段方案与审查报告
```

## 3. 测试（十二套，全部 exit=0）

```powershell
$py = 'C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe'
& $py tests\test_phase01.py            # 27
& $py tests\test_seg_cache.py          # 15
& $py tests\test_repository.py         # 31
& $py tests\test_p2_migration.py       # 25
& $py tests\test_p3_sources_rules.py   # 53
& $py tests\test_p4_tasks.py           # 51
& $py tests\test_p4_engine_wiring.py   # 4
& $py tests\test_p5_files.py           # 81
& $py tests\test_p7_gate.py            # 7（同源闸门 / 并发检查 / 索引库路径）
& $py tests\test_ui_overview.py        # 20（U1 总览页聚合）
& $py tests\test_ui_sources_due.py     # 31（U2 来源间隔与到期口径）
& $py tests\test_source_events.py      # 31（U3 自动检查的活动流判定）
```

`tests/test_p7_gate.py` 里的"索引库跟着数据目录走"是给打包版兜底的回归：
`storage/database.py` 的默认路径必须等于 `core.TOOL_DIR/library.db`，不能落到 `_internal\`。
界面逻辑（设置校验、任务页重试分支）用 `.work/test_p7_ui.py` 离线跑，不并入版本库。

**测试绝不许碰真实数据**（2026-12-27 踩过）：任何会调用 `run_all` 的用例，必须把
`save_config` / `save_state` / `append_run_record` / `gc_work_dir` 打桩 —— 否则它会把用例
自己造的假条目整份写进工程根的 `watchlist.json`（实测把 134 条真实清单覆盖成 8 条
`example.com` 假数据），并清空 `state.json` 的 132 条进度。跑完用 sha256 对一遍：

```powershell
Get-ChildItem watchlist.json,state.json,runs.json,progress.json,check_cache.json,library.db |
    Get-FileHash    # 跑测试前后必须一模一样
```

用 `VIDEO_UPDATER_TASKS` 指向临时目录做数据隔离；不要在测试里删真实素材。
改完先 `& $py -m compileall -q <改过的文件>`，再跑受影响的那几套。

## 4. 构建与安装

```powershell
pwsh -File build_exe.ps1                 # onedir 打包 → dist\OMIYRA\（含版本资源与 assets）
pwsh -File packaging\install.ps1         # 装到 %LOCALAPPDATA%\Programs\OMIYRA
pwsh -File packaging\install.ps1 -WhatIf  # 只打印步骤
```

要点（踩过的坑，别再踩）：

- **onedir 不是 onefile**：onefile 每次启动都要解包，媒体工具打包后启动慢一倍。
- `build_exe.ps1` 每次都会**重建** `dist\OMIYRA`，手工放进去的数据会被清掉；
  安装器因此必须"先备份数据 → 装程序 → 回填"。
- windowed exe 没有 stdout：诊断一律写文件（`--diag`→`diag.txt`、
  `--preflight`→`preflight.txt`、`--inspect`→`inspect.json`）。
- 用 `Start-Process -ArgumentList` 传数组时**不会**给含空格的参数补引号，
  会一路拆错参；`install.ps1` 里的 `Invoke-App` 已统一处理，别绕开它。
- 计划任务跑 exe 时必须 `--engine`：`OMIYRA.exe --quiet` 会被当成"打开界面"。
- `--set-aumid` / `--inspect` 都不会弹异常框（异常写日志），否则会卡死安装器。
- 索引库路径必须跟着 `TOOL_DIR`（`storage.default_db_path()`）；**别改回 `__file__` 推算**，
  onedir 下那会算到 `_internal\library.db`，界面和引擎各用一个库，任务页永远空。
- 版本号要一起改四处：`brand.VERSION`、`packaging/version_info.txt`、`CHANGELOG.md`、git tag。

## 5. 提交与发布

- 一次一个阶段，先跑测试再提交；`git status --short` 复核。
- 阶段收尾：`feat pN` 一次、`docs pN` 一次，然后 `git tag -a vX.Y.Z -m ...` 并推送。
- 发布前逐条过 `docs/RELEASE_CHECKLIST.md` 的八条门槛并留下证据。

## 6. 硬约束（产品决定，不是偏好）

- Local-first、规则驱动；**不引入 LLM / RAG / 向量库 / AI 视频理解**。
- GUI 与业务解耦；耗时操作不得阻塞主线程。
- 文件操作必须有校验、冲突唯一名、恢复路径；**用户已有媒体与清单优先于整洁**。
- 不擅自升级核心依赖、不改变技术路线；不确定的 API 先做最小实验。
