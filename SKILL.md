---
name: video-updater
description: 使用与维护「己间 OMIYRA（原视频追更管家）」——按剧名每天自动检查新集、下载后无损并回原成片（位置和命名不变）的 Windows 桌面工具。当用户要打开/配置这个客户端、加一部剧进追更清单、跑一次检查、排查没追到/合并异常/定时不生效/回收站没清/失败数字口径，或继续开发、打包 exe、发 Release、上传这个项目时使用。
---

# 己间 OMIYRA（原「视频追更管家」· Tkinter + 本地三件套）

> 动手前先读同目录 `ARCHITECTURE.md`：进程模型、`items[]` 全字段、一次追更的 10 步时序、检查/合并/GC 各层函数、并发模型、打包适配、关键常量都在里面。本文件只做速查。
> 只想知道"以后要长什么样"看 `docs/PRODUCT_ARCHITECTURE.md`（To-Be）；想知道"为什么这么改"看 `docs/PHASE_0_1_PLAN.md` 与 `docs/PRODUCTIZATION_AUDIT.md`。**两份文档不要混读**：As-Is 与 To-Be 混在一起正是上一版出错的原因。

## 工具定位

一个单窗口桌面客户端，把三个本地工具串成自动追更链路：

```
每日定时 → 读清单 → 并发检查各片源最新集 → 下载新集 → VideoMerger 无损追加 → 新片写回原路径原名 → 清垃圾
```

核心承诺：**合并后的成片位置不变、命名不变、不产生副本**。

当前版本 **1.15.19**（`brand.py` 的 `VERSION`，与 `packaging\version_info.txt` 同步）；GitHub Release 已挂 `OMIYRA.exe` + `.sha256`（v1.15.19：39,989,063 B / SHA256 `442ca2c4…ad071f`，构建 2027-01-03 00:56:49）。1.15.19 的 `dist-onefile\OMIYRA.exe` 是本机新打包产物，装机版仍按验收单不动（装机后要重启界面才读得到新清单）。

## 固定环境（动手前先 `Test-Path` 核对）

- 工程根：`C:\Users\黄东\Doubao\chats\2026-12-26\new-chat-1\视频追更管家`（对外发布仓库 `AsherHuangDong/omiyra`）
- Python：`C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe`（GUI 用 `pythonw.exe`）
- 入口三件：`app.py`（打包入口）、`gui.py`（界面）、`video_updater.py`（命令行）、`updater_core.py`（引擎）
- 打包产物（**两种形态，别混**）：`dist\OMIYRA\OMIYRA.exe`（onedir，给 `packaging\install.ps1` 装机用，约 46 MB 目录）；
  `dist-onefile\OMIYRA.exe` + `.sha256`（`build_exe.ps1 -OneFile`，单文件版，挂 Release 给用户双击即用）
- 装机位置：`%LOCALAPPDATA%\Programs\OMIYRA`（**程序和 `watchlist.json` / `library.db` / `logs\` 在同一目录**）
- 配套工具（缺一就跑不通下载+合并）：
  - `D:\tools\youzi-dl`（聚合影库，被 `sys.path` 导入）
  - `D:\tools\VideoMerger`（无损合并，被 `sys.path` 导入）
  - `D:\tools\telegram-downloader\bin\tgsearch.exe`（频道搜索）
  - `C:\tdl\tdl.exe`（Telegram 下载）
  - `D:\ffmpeg-8.0.1-full_build\bin\{ffmpeg,ffprobe}.exe`
- 数据文件（都在工程根/exe 旁边）：`watchlist.json`（清单+设置，带 `rev` 修订号）、`state.json`、`progress.json`、`runs.json`、`check_cache.json`、`logs\<日期>.log`、`logs\config-warnings.log`（清单写入冲突/降级告警）、`logs\recycle_purge_*.log`、`.work\`（临时件）、`.work\segs\<剧名-集数>-<指纹>\`（断点分片缓存 + manifest）、`.running.lock`
- **Python 依赖（不是纯标准库）**：`requests` 2.32.4、`pycryptodome` 3.23.0（`Crypto.Cipher.AES`）、聚合影库内部模块 `juhe.net`；都是函数内延迟导入
- 计划任务：`OMIYRA`（每日追更，`OMIYRA.exe --engine --quiet`）、`OMIYRA-回收站自动清理`（每小时，当前账号 + 最高权限）

## 常用操作

| 要做的事 | 怎么做 |
| --- | --- |
| 打开界面 | `Start-Process pythonw.exe gui.py`；exe 版直接双击 |
| 看清单/上次结果 | `python video_updater.py --status` |
| 只检查不下载 | `python video_updater.py --check`（加 `--item <id>` 只查一条） |
| 扫成片库建清单 | `python video_updater.py --init` |
| 自动匹配片源 | `python video_updater.py --match` |
| 改每日定时 | 界面「设置每日定时」；失败会自动提权一次 |
| 清回收站（统计） | `python video_updater.py --purge-bin --check` |
| 装回收站后台清理 | `python video_updater.py --install-purge-task`（需管理员一次） |
| 重新打包 exe（装机用） | `pwsh -ExecutionPolicy Bypass -File build_exe.ps1` → `dist\OMIYRA\` |
| 打单文件版（挂 Release） | `pwsh -ExecutionPolicy Bypass -File build_exe.ps1 -OneFile` → `dist-onefile\OMIYRA.exe` + `.sha256` |
| 装机 | 先 `Get-Process OMIYRA \| Stop-Process`，再 `pwsh -File packaging\install.ps1 -NoImport` |
| 装机版截图取证 | `OMIYRA.exe --tab task` → 等 16 s → `.work\shot_window.py "己间 OMIYRA" <png>`（PrintWindow，抓不到原生菜单/弹窗） |
| 全量回归 | `pwsh -NoProfile -File .work\run_all_192.ps1`（自动 glob `tests\*.py`，末行「套数 N 通过 X 失败 Y」；v1.15.7 起自动建沙箱并断言两个真实库哈希/条目数前后一致） |
| 造取证沙箱 | `py -3.12 tools\evidence_sandbox.py --root %TEMP%\omiyra-sbx --clean`（真实库快照 + 清单副本，目录已平移） |
| 库路径守门自检 | `py -3.12 -m storage.dbguard <库路径>`（`ok=false` 时退出码 3） |
| 真实库快照（守门取证） | `py -3.12 tools\db_snapshot.py <库路径>...`（sha256 覆盖 db/-wal/-shm + 条目数，只读） |
| 端到端取证（10 条链路） | `py -3.12 tools\e2e_local_chain.py --root %TEMP%\omiyra-r10-sbx --out C:\Users\Public\e2e-omiyra-r10`（自动清沙箱、现场生成夹具、起本地 HTTP、约 73 s；`--only cNN` 可单跑一例） |
| 存量条目补绑对面 | `python video_updater.py --bind-alt`（预览只出报告；确认后加 `--apply` 写清单，写前备份、只合并 `alt`/`alt_lookup`；`--limit N` 分批、`--side`/`--force` 可指定/重认） |
| 本机片源单测 | `py -3.12 tests\test_v1158_localhttp.py`（回环边界 / 目录解析 / 落盘命名 / 1 MB 闸 / HLS 转封装 / 加密拒绝，31 项） |

> 界面与引擎是**两个进程**：界面点「开始追更」起的是 `engine_cmd()` 拼出来的子进程；
> 关掉窗口不会中断追更，重新打开能看到它在干什么。

## 代码结构要点

- `updater_core.py`
  - 路径/依赖：`FROZEN`、`TOOL_DIR`（exe 旁边）、`RES_DIR`（`_MEIPASS`）、`_first_existing()` 探测四个工具、`engine_cmd()` 拼子进程命令
  - 配置：`load_config`（setdefault 补齐）、`save_config(cfg, keep_disk_settings=)`——**引擎侧写回必须 True**，否则会覆盖界面刚改的设置
  - 检查：`check_item` / `_check_telegram_search` / `_tg_search`（bbolt 独占，必须串行）/ `tg_prefetch_searches`（进程内并发）
  - 解析：`_tg_group_hits`（按正文剧名分组，多候选）、`_tg_parse_hits`（合并集数表）、`_tg_drop_clips`（剔片段）
  - 下载合并：`run_item` → 下载 → `merge_with_videomerger` → 自检 → 原位替换
  - 垃圾回收：`gc_work_dir(max_age_hours=0)`、`gc_logs`、`delete_forever`、`scan_recycle_bin` / `purge_recycle_bin` / `purge_task_exists` / `run_purge_task` / `register_purge_task`
- `engine/episodes.py`（v1.10.0 集级账本）：`write` / `load` / `missing` / `summary` / `rows_from_segments` / `record_merge` / `estimate_from_duration` / `rebuild_from_logs`。`episode` 表（schema v7，只增不改）；界面是清单页右键「看集表…」（`EpisodeLedgerDialog`）
- `engine/family.py`（v1.11.0 版本族谱）：`parts` / `build` / `family_of` / `describe` / `conflicts`。基名 = `normalize_title(strip_season(split_title_tag(name)[0]))`，版本标记与季各自独立成条；界面是清单页右键「同剧多版本…」（`FamilyDialog`，v1.14.0 从「看族谱」改名），体检报「同族重复」。**改 `split_title_tag` 必跑 `tests/test_family_tree.py`**
- `engine/pending.py`（v1.12.0 待跑队列）：`add` / `take` / `drop` / `clear` / `label`。运行中新增的条目不另起 worker，进 `App.pending_ids`，本轮结束由 `_run_next_pending()` 接上；队列只在界面内存里，`stop_task` 会清空
- `engine/status.py`（v1.14.0 唯一条目状态口径）：`failure_summary(conn, cfg)` / `failure_entries` / `latest_item_tasks` / `item_state` / `ahead_text` / `display_note` / `filter_items` / `humanize_note` / `STATE_FILTERS`。**总览卡、任务页页脚、运行监控的失败数只能调它**——以前三处各算一次，18 / 8 / 5 同屏。本地集数 > 源最新一律显示「本地领先 N 集」，不许写「已是最新」。改判定必跑 `tests/test_status_aggregate.py` + `tests/test_list_filter_ui.py`
- 存储安全（v1.13.0）：`updater_core.read_json_checked` / `CONFIG_STATUS` / `config_status()` / `_salvage_config` / `_stash_broken_config`；`write_json(path, data, durable=, keep_bak=)`。**改清单读写必跑 `tests/test_config_safety.py`**——清单读不出来时绝不能用空配置写回磁盘（那是老 bug，133 条会瞬间清零）。自动备份入口 `video_updater.auto_backup()`，开关 `settings.auto_backup`
- 危险默认值与重试（v1.14.0 / v1.14.2）：`DEFAULT_ITEM_RETRIES=2` / `DEFAULT_MIN_OUTPUT_BYTES=5MB` /
  `MIN_OUTPUT_BYTES_FLOOR=1MB`（运行时地板：手改 json 写回 1024 也按 1 MB 判坏片），
  `_upgrade_settings` 只在"值仍等于旧默认值"时抬一次并记 `settings_rev=1`；
  `SettingsDialog.NUM_SPECS` 的 `min_output_bytes` 区间是 `1 MB–50 MB`，显示时把超范围的历史值夹回区间。
  重试走**同一个任务号**（`item_tids` + `rec.step(...PENDING, "retry_attempt")`），不要在任务表里为每次尝试新建行
- 计划任务退出码：`video_updater._engine_exit_code(got)` 是唯一映射——正常 0、真出错 1、
  **抢不到闸门（已有一轮在跑）也是 0**（并发跳过不是失败，旧版统一返回 3 会让计划任务长期显示红叉）
  - 实证做法（不用等 18:00）：往 `TOOL_DIR\.running.lock` 写一个**活着**的 PID（起个 `Start-Sleep` 占位进程），
    再用计划任务同款命令 `OMIYRA.exe --engine --quiet` + `Start-Process -Wait` 取 `ExitCode`，应为 **0**，
    日志首条是「已有任务在跑，等它结束再试」；清掉锁和占位进程。空闲再跑一次应 **0**。
    「1」的实证：在**装机目录的副本**里挪走 `watchlist.json` 与 `.bak`，跑同款命令 → 日志「追更清单为空…」、退出码 **1**
    （别动真目录：首次运行会写一份默认清单）。
  - **3 在当前构建里构造不出来**：`run_guarded` 的未启动原因只有「已有任务在跑」这一条（已映射 0），
    3 只是给将来新增闸门原因留的保留值，别把它写成预期结果。
- 任务页页脚（v1.14.1）：右脚印的是**行**（`近 200 行：失败 8 行`），左脚印的是**条目**
  （`当前 5 条失败待处理（按条目去重）`）；两者关系必须在同一句里写出来，不许只丢一个裸数字
- `storage/library.py` 的就地修复：`relocate_file(conn, old, new)` 只改 `file_record` 的路径/大小/状态，不碰磁盘文件；新路径已有记录时合并成一条（`path_key` 唯一约束）。界面入口是媒体库右键「重新定位文件…」
- `gui.py`：`App`（八标签：总览 / 追更清单 / 运行监控 / 运行历史 / 媒体库 / 来源 / 规则 / 任务）、
  `SmartAddDialog`（一个剧名 + 资源库）、`center_window()`、`_silent_gc()`（启动静默清理）、
  `setup_daily()` / `register_task()` / `query_task_time()`
  - 总览：`refresh_overview` + `_bind_card_click`，`task` 卡跳「失败待处理」、`library` 卡跳「缺失文件」
  - 清单页（v1.14.0）：`list_search` / `list_state` / `list_fail_btn` / `_only_failed_items` / `refresh_table`
    （`filter_items` + `item_state` + `display_note`，失败行红字 tag）；右键多了「检查这一条」「立即追更」
    （`_check_one_item` / `_run_one_item` → `_start_or_queue` 支持排队）
  - 任务页（v1.14.0/1）：`_task_filter_state` / `_task_filter_kw`（200ms 防抖 `_schedule_task_refresh`）/
    `_task_row_match` / `refresh_tasks`（说明列走 `status_mod.humanize_note`，页脚双口径）
  - 媒体库右键「重新定位文件…」→ `relocate_lib_file` → `storage/library.py:relocate_file`
- **长文字一律"…"收尾 + 悬停给全文（v1.15.6）**：`ui/widgets.py` 的
  `measure_text()`（带字体/宽度缓存）、`elide_text(mode="tail"|"middle")`、
  `ClipLabel`（标签）、`TreeElide`（表格单元格）、`CellTip`（悬停全文）。
  **表格单元格不许靠"Tk 直接裁"**：`attach_tree_elide(*trees)` 会把每格显示成
  带 … 的截断版，全文留在 `TreeElide._full` 里；要拿真值（复制路径、打开文件、
  加成清单）必须用 `ui_w.tree_values(tree, iid)`，**不要再去读 `tree.item(iid,"values")`**。
  列宽变了由 `<Configure>` 自动重裁，别把省略号写进数据本身。
- **表格列宽随 DPI 缩放、表头永不被裁（v1.15.6）**：一律走
  `ui_w.configure_columns(tree, spec, stretch=(...))`——它把 96dpi 设计值过 `px()`，
  并把 `minwidth` 设成 `max(该值, 表头实测宽 + 22px)`。**写死 `tree.column(width=数字)`
  会在 150% 下把表头压成"启 / 本 / 源最"**（字号放大了列宽没放大）。
- **卡片要 weight+minsize，别让它顶出窗口（v1.15.6）**：指标卡 `columnconfigure(i,
  weight=1, uniform="metric", minsize=0)`；`_scroll_page()` 的 page 右侧留 6px 呼吸位，
  否则最后一张卡的右边框正好压在画布右边、看起来"被切了一刀"。
- **状态栏路径居中截断（v1.15.6）**：`_refit_status()` 按行宽算——右段上限
  `max(120, 行宽*0.46)`、`mode="middle"`、`keep_head=6`（保住 `日志 C:\`）；左段上限按
  右段实际文字宽反算。**pack(side="right") 只认请求宽度**，路径比整行长时它不会变窄，
  会把末字顶到窗口右沿——所以两段都不能挂 textvariable，得由这个函数自己裁。
- 高 DPI 与"整页可滚"（v1.15.5）：窗口尺寸是 96dpi 设计值，`App.__init__` 用
  `ui_theme.px()` 同比放大（屏幕装不下按屏幕收）；任务页与总览页走
  `_scroll_page()`（Canvas + 内层 Frame），`_on_page_wheel()` 只在指针落在该页、
  且该页确实放不下时才滚，指针停在 Treeview 上时先让表格自己滚。
  **别把"两张大表都 expand"写回去**——后 pack 的那块会被压成 0~1px。
- 失败要说清楚（v1.15.5）：`engine/errinfo.py` 把原文分到
  体检异常/片源失效/磁盘写满/库被占用/已取消/未归类 六类；监控结果表的说明列走
  `errinfo.explain()`（`片源失效 · 原文`），「详情 / 日志」窗（`DetailDialog`）给
  状态标题、原因、下一步、原始说明、日志尾巴 + 四个按钮。四个入口：总览「体检异常」
  那句话、清单/来源行右键、运行监控右端「看详情 / 日志」、任务页「详情 / 日志」。
  **结果表去重签名 `last_items_sig` 必须含 `message`**，否则只有原因变了不刷新。
- 取证用命令行开关（v1.15.5，只用命令行+临时目录时靠它们，不必手点界面）：
  `--dpi-scale N`（等价于 N×屏上的 tk scaling）、`--ui-selftest <json>`（写
  `{widgets,clipped,overlap,overflow,...}`）、`--shot <png>`
  （本进程 PrintWindow 抓客户区）、`--shot-delay`、`--quit-after <秒>`、
  `--invisible`（透明窗口，回归时不占用户屏幕）。`ui/selftest.py` 的口径：
  已映射却只剩 1~2px **算被裁**（真没布局的 ismapped=0 才跳过）。
- **越界断言（v1.15.6）**：`--ui-assert` 与 `--ui-selftest` 同源，扫完所有可见控件后
  打一行 JSON（`overflow/overflow_h/overflow_v/scrolled_ok/clipped/overlap/hard`），
  **有硬越界就 `os._exit(4)`**，命令行能直接当门禁用：
  `py -3.12 gui.py --tab list --dpi-scale 1.5 --ui-assert --invisible`。
  口径：普通控件比窗口客户区（`rootx+width <= 窗口宽`），落在 `_scroll_page()` 的
  Canvas 里的控件比该 Canvas 的矩形；**纵向超出且整页可滚**记 `scrolled_ok`
  （内容本来就该滚），横向一律硬失败。`Frame/TFrame` 也必须查——卡片被顶出窗口
  喊疼的正是 Frame，早期把它放进 `_SKIP_CLASSES` 就漏判了。
- **取证必须进沙箱（v1.15.7，硬规矩）**：`--shot / --shot-add / --ui-selftest / --ui-assert /
  --invisible / --quit-after / --dpi-scale` 任一出现时，**必须**同时给
  `--root <临时目录>`，否则 gui.py 直接打一行 JSON 并退出码 3，一个窗口都不开。
  `--root` 会把 `OMIYRA_ROOT`/`OMIYRA_TEST_MODE`/`OMIYRA_SANDBOX_ROOT` 三件事
  在 import `updater_core` **之前**写进环境（`TOOL_DIR` 是模块级常量，导入后改不动）。
  沙箱怎么造：`py -3.12 tools\evidence_sandbox.py --root <目录> --clean`
  （真实库在线快照 + 清单副本，`library_dir`/`material_dir`/各条 `merged_file`
  全部平移到沙箱内，沙箱里跑追更**不会**写到 `F:\girls`）。标准取证命令：
  `py -3.12 gui.py --root %TEMP%\omiyra-sbx --tab overview --dpi-scale 1.5 --ui-assert --shot x.png --invisible`。
- **索引库守门（v1.15.7）**：`storage/dbguard.py` 是唯一的判定点，`storage/database.py`
  的 `connect()`（全项目唯一库连接入口）每次都过一遍。测试模式下（`OMIYRA_TEST_MODE=1`）
  只允许写沙箱根或系统临时目录里的库；命中真实库（`%LOCALAPPDATA%\Programs\OMIYRA\library.db`
  与程序目录 `library.db`）抛 `DbGuardError`。测试模式下 `default_db_path()` 直接返回
  沙箱库路径，**不设环境变量也拿不到真实库**。自检：`py -3.12 -m storage.dbguard <库路径>`。
- **端到端只认本机片源（v1.15.8）**：`engine/localhttp.py`（`kind=localhttp`）只接受
  `127.0.0.1 / localhost / ::1` 的目录地址与集地址，外网/内网一律直接拒（`is_loopback`）；
  目录格式是 `index.json`（`{title, season, episodes:[{no,name,duration,url}]}`）。
  `.m3u8` 走明文 HLS 分片下载 + 流复制转封装，`.mp4` 直链流式落盘，命名 `剧名-集数.mp4`；
  加密 HLS 明确报不支持。**夹具每集必须 ≥45 秒且 ≥3 MB**，否则体检会把每轮都刷成
  「体检异常」（阈值就是这两条）。调用方四处：`run_item` 检查分派、`download_catalog`
  分派、`SRC_LABELS`、`_sources_stale`/`series_targets` 跳过（这条源不去聚合影库匹配）。
- **引擎单条失败也是退出码 0（v1.15.8，别再被骗）**：`video_updater.py --item` 里某一条
  报错，进程照样返回 0。判成败要看日志汇总行「失败 N 部」与 `✗` 计数（`tools/e2e_local_chain.py`
  的 `run.failed` 即此口径）；只看 rc 会得到"假通过"。
- **ffmpeg 输出名带 `.part` 必须显式 `-f mp4`**（v1.15.8）：从 `xxx.mp4.part` 猜不出封装器，
  报 `Error initializing the muxer … Invalid argument`。
- **多集并行下载（v1.15.12）**：三条站点链路（柚子 / 通用片源 / 本机 HTTP）统一走
  `updater_core._download_episodes(item, targets, cfg, log, progress, worker)`，
  `worker(ep, tick)` 只负责"这一集"，并行度取 `settings.episode_parallel`
  （设置页「单剧下载并发」，默认 3，上限 8）；`settings.episode_jobs` 仍是**一集内分片数**
  （默认 8，多集并行时 `max(2, jobs // parallel)` 均分，保住总连接数）。
  Telegram 侧是 `settings.telegram_download_tasks` → `tdl download -l N`（tdl 默认只有 2）。
  并行的三个坑别踩回去：① `youzi_dl.progress_hook` 是模块级全局且不带集号，多集时只能挂
  空钩子（进度按已完成集数），串行才给细粒度百分比；② 每个下载线程要自己的
  `youzi_dl.Http`（CookieJar/opener 不线程安全，共用会 403）；③ `engine/managed.mark`
  靠进程内 `_WRITE_LOCK` 串行化写 SQLite。语义：一集失败**不连坐**，其余跑完再抛第一条。
  改这块必跑 `tests/test_v11512_episode_parallel.py`（含实测并发度与串行/并行墙上时间）。
- **`--item` 只做条目级对账（v1.15.8）**：`record_verify` 写的 `file_record.asset_id` 为空，
  asset/file_record 的挂接要靠 `sync_assets_from_watchlist` + `reconcile_files`（界面同一路径），
  单独跑引擎不会有 `file_rows_on_disk`。
- **候选表两个分数别混（v1.15.9）**：`updater_core.score_candidate(typed, title)` 是给
  「添加追更条目」那张表**显示**用的（同名 1.00 / 一边有季 0.85 / 季号不同 0.75 /
  版本后缀 0.85 / 无关 <0.60），`score_title()` 仍是引擎侧判定"是不是同一部"用的，
  它进门先 `strip_season()`，所以带季也照样给 1.00——别再拿它往表上贴。
  候选表第 4 列是 `site_of_url(url)`（`youzidj.com/dramas/<slug>`），不是 `SRC_LABELS` 品牌名。
- **候选表抓图两条路（v1.15.9）**：`gui.py --shot-add <png> --root <沙箱>` 用固定假候选
  画一次（不联网）；要对**旧版本**拍"改前"图，用 `py -3.12 tools/shot_add_dialog.py
  --repo <那份仓库根> --out <png>`——它按 `--repo` 导入那个版本的 `gui.py`，
  把 `core.smart_search` 换成假数据后走真 `_search → _done`，只读临时目录。
- `app.py`：`--engine` 转发到 `video_updater.main()`，并把 `None` 的 stdout/stderr 接到 devnull

## 护栏（踩过的坑，勿回退）

- **取消要收干净（v1.15.5）**：`stop_task()` 先 `taskkill /PID <pid> /T /F`，
  再 `clean_partial_files(cfg)`：只扫条目 `output_dir`/`material_dir` 与
  `settings.material_dir` 的**顶层**，删 `.part/.building.mp4/.tmp/.crdownload/.download/.partial`，
  回报「清掉 N 个（X MB）」；`.work\segs` 的续传分片**不许动**（那是续传的命）。
- **配置并发写**：引擎/子进程收尾写回必须 `save_config(cfg, keep_disk_settings=True)`，否则「每日定时」会被旧值盖回去。写清单一律经过 `config_lock()`（跨进程锁 + `rev`），**不要绕过它手写 `write_json`**。
- **删条目走 `delete_item(id)`**：整份 `save_config` 覆盖会把别处新增的条目一起抹掉。
- **合并替换不要先删**：`os.replace` 本身原子覆盖，先 `unlink` 只会开出「旧文件已删、新文件没落位」的窗口。
- **计划任务权限**：已有的每日任务是 `/RL HIGHEST` 建的，普通权限 `schtasks /Create /F` 覆盖不了（拒绝访问）→ `register_task` 失败要自动提权重试。
- **判定任务是否注册**：用 `schtasks /Query /FO CSV /NH` 全表找名字，不要用 `/Query /TN <具体名>`（SYSTEM 任务的 DACL 会拒）。
- **回收站**：普通权限删不动 `$Recycle.Bin`（PermissionError），清理只能交给最高权限后台任务；非视频才删，别的视频一律留。
- **不打手动按钮**：垃圾回收全自动，界面上不要放「清理垃圾」这类入口。
- **Telegram 搜索多候选**：命中第一条就返回会让用户只看到一个候选；必须按剧名分组全列出来。
- **频道留空 = 不限频道（v1.15.11 起，别改回「锁一个频道」）**：条目的 `telegram_chat` 为空时，
  `check_telegram()` 走 `_tg_channels_for_item()`：全局搜（`-kind media`）找出「哪些频道提过这部剧」，
  再 `_tg_probe_channels()` 逐个频道核实集数（先 `tg_prefetch_searches` 批量预搜，取缓存，别 N×8 秒），
  只留**确实属于该频道**的命中（`_tg_only_chat_hits`，防跨会话串剧），
  最后 `_tg_merge_channel_eps()` 按集并成一张表、**每集记住来源频道**，
  由 `_check_telegram_multi()` 报「N 个频道合并后到第 M 集（各频道覆盖…），本地第 K 集，待补 X 集」。
  频道清单写回 `telegram_chats[]`（`{chat, chat_id, title}`），`telegram_chat` 保持空。
  用户明确否决过「先锁一个主频道、只补缺集」的方案——别实现成那个。
  添加条目的候选在跨会话模式下**并成一条**（`chat=""` + `chats[]`，`chat_title` 写「N 个频道合并」）。
  跨会话那条命令**必须带 `-kind media`**（v1.15.10 实测定下来的）：
  不带时服务端按频道热度混排，头部 100 条全是高频刷屏频道的文字/图片帖
  （实测命中 100 条里视频文件 0 个、正文含关键词 1 条），追更只认视频文件，
  整批被滤掉 → 界面报「全部会话里没搜到」；带 `-kind media` 后实测命中 20 条里
  视频文件 44 个，同一个词直接出候选。也别用 `-kind document`（全局 + document
  服务端直接 `scanned=0`）。单频道那条命令保持不带 `-kind`，别顺手改。
  **读 `-out` 只能走 `_tg_read_out()`（2026-12-31）**：tgsearch 的输出是「证据包装」三段——
  `# tgsearch-evidence v1` 头 / meta / payload。裸 `read_json`（`json.load`）会整体解析失败并被吞成
  `{}`，实测现象是「CLI 命中 39 条，追更报全部会话里没搜到」。`_tg_search_once` 与
  `tg_prefetch_searches` 都改走它了，`tests` 里 `tests\test_tg_read_out_wrapper.py` 把这条钉成 7 项断言。
  **深埋的剧靠游标续翻**：`_tg_search_once(..., pages=, cursor=)` 透传 tgsearch 的 `-pages/-cursor`，
  `_tg_all_channels` 只在「搜出来的频道核实后都没有这部剧的集数」时按 `nextCursor` 再翻一轮
  （默认 2 轮，`telegram_search_pages` 可调 1–4）；别做成无条件多翻，正常条目仍是一次搜索就结束。
  真机口径：`-global -q 双生 -kind media -limit 100 -pages 2` → 39 条 / total 11529 /
  `nextCursor` 续翻一批 50 条只与上批重叠 1 条。
  **v1.15.19 起读快照认真结构**：`_tg_read_snapshot(path) -> (meta, payload)` 按
  `magic / meta 单行 / 空行 / 正文` 拆，头区坏了不影响正文；`_tg_read_out()` 只是取 payload。
  「还能不能翻」统一走 `_tg_page_next()`：`hasMore=false` 或游标空串即停（到绝不拿空游标再打一次）。
  命令行拼装统一走 `_tg_search_cmd()`，默认参数与旧版逐字一致。
  **上游发新版当天必跑 `tools\probe_upstream.py`**（真机四调用 + 不变量断言，rc=1 即有不变），
  夹具落 `tests/fixtures/upstream/tgsearch-<版本>/`，口径与实测记录见 `docs/UPSTREAM-ALIGNMENT.md`；
  依赖对齐表见 `docs/DEPENDENCIES.md` V1.1。
  下载必须**按频道分组**（`download_telegram`）：每个频道各自 subset + 各自数字 ID 各跑一次 tdl，
  下到独立暂存目录再按集收进素材目录——不同频道的消息 ID 会撞号，混在一个目录会串集；
  定名也不要再靠消息 ID 反查（改用 `_tg_last_files` 的「文件→集数」）。
  改这块必跑 `tests/test_tg_global_media_filter.py`（20 项）、
  `tests/test_v1150_global_search.py`（33 项）、`tests/test_v11511_tg_multi_channel.py`（26 项），都不联网。
- **季号别串**：`_tg_group_hits()` 会剔掉「正文明写第 N 季、且与条目不同季」的命中（`_tg_season_ok`）。
  以前频道里第二季的 10 集会算进第三季的进度，第三季明明 3 集会显示 10 集。正文没写季号的仍放行。
  改这块必跑 `tests/test_v1150_global_search.py`。
- **影库候选的集数**：添加条目的「集数」一列，影库候选要 `_juhe_annotate_counts()` 额外读剧集页
  （`_cached_detail`，≤8 条 4 路并发）才有数；多季页面按「剧名点明的第 N 季」报，没点明报最多的一季。
  读不到就留「—」，**不要拿整页总数或磁盘上的集数顶上**。改这块必跑 `tests/test_v1151_juhe_episode_counts.py`。
- **条目名比正文少一段也要认（v1.15.3）**：用户写「琼明暗黑版」，频道正文写「琼明神女录暗黑版」，
  老规则（互相包含 / 前 5 字相同 / 长度 ≥6 且相似度 ≥0.88）三条都够不着，于是**搜到了消息也判成不是这部剧**，
  报「没填频道，全部会话里也没认出这部剧属于哪个频道」。现在 `_tg_same()` 加逐字子序列（短名 ≥4 字、
  多插 ≤6 字），`_tg_span_match()` 负责在没书名号的正文里把这一段抠出来当剧名。
  **放宽匹配必须同时收紧边界**：短名 <4 字不放宽（「妈妈」会串剧）、插字 >6 个不认（广告号长文案）。
  认不出时 `_tg_locate_chat(hint=...)` 会回填「正文里的剧名是 X（在 Y 频道）」拼进错误说明，别再只报一句没认出。
  改这块必跑 `tests/test_v1153_telegram_alias.py` + `tests/test_v1150_global_search.py`。
- **双侧比数：影库和 Telegram 谁新用谁（v1.15.15，别退回「kind 是唯一身份」）**：`kind` 现在只表示
  「这一轮用哪一侧取片」，另一侧身份存在 `item["alt"]`（`{"catalog": …, "telegram": …}`）。
  `activate_side()` 切侧时把 `last_message_id` / `sources` 整组跟着走，并清掉另一侧专有字段
  （切到 Telegram 后条目本体不许还挂着 url；「频道留空＝不限频道」用 `alt.telegram.unlimited` 记住）。
  `race_sides()` 每轮两侧各出一份集数，按「本地下一集谁真有 → 最新集数 → 沿用上次那侧」选
  （`side_signal()` / `pick_newest()`），赢的一侧整轮取片；快照写 `item["source_race"]`，
  界面「详情 / 日志」用 `race_line()` 显示同一句话。认对面走 `discover_side()`：影库 ≥0.95、
  Telegram ≥0.86，还要 `_season_ok` 与 `same_edition` 都过（认错版本比不认更糟），找不到就按
  `settings.alt_lookup_hours` 退避，**绝不自动加入频道**；本侧检查报错时切另一侧再试一次
  （`✓ 改用…`），两侧都不行才报错。开关 `settings.source_race`（关掉＝完全旧行为）。
  这一版是**整轮单侧取片**，集级拼接不在其中。改这块必跑 `tests/test_v11515_source_race.py`（54 项）。
- **存量条目补绑对面（v1.15.16）**：`--bind-alt` 默认只预览（真去搜、只写报告 md+json），
  `--apply` 才写清单：写前备份 `watchlist.backup-bindalt-<时间>.json`，**只合并 `alt` / `alt_lookup`**，
  别顺手 `save_config(cfg)` 整份写回（会把集数、链接、settings 一起盖掉）。整清单实测 45.8 秒/条
  （143 条 103 分钟，分 13 轮跑完，见 v1.15.18 那次全量补绑），必须留 `--limit` 分批；tgsearch 会话库独占，认对面期间不能并发跑 GUI 搜索。
  每轮额度走 `race_probe_reset` / `race_probe_take`（`settings.alt_lookup_per_run`，默认 3，0=退回
  「只在补不动时认」的 1.15.15 口径）；额度只在 `run_all` 开头充，单条调用（`_RACE_PROBE["left"] is None`）
  不扣。改这块必跑 `tests/test_v11516_bind_alt.py`（55 项）。**新命令行参数必须同时加进
  `app.py` 的 `CLI_FLAGS`**，否则单文件 exe 会当成「没参数」直接开界面（1.15.16 就翻在这儿，
  py-spy 抓到主线程停在 `gui.mainloop`）。
- **认对面要过「同版」闸门（v1.15.18，实测踩了 10 条）**：`discover_side()` 认对面时季号必须按
  **对面标题自己的**「第 N 季」算（没写＝第 1 季），分卷词（番外/上篇/下篇/中篇/特别篇/特辑/前传/外传/剧场版）
  两侧必须一致，最后交给 `same_edition()` 判版本标记。老写法 `same_edition(orig, title, want, want)`
  把条目季号**同时当成对面的季号**，两侧永远同季，于是「母上攻略第二季」认到了 24 集的「母上攻略」
  ——下一轮按「对面集数大就整轮走对面取片」，等于把第一季的集合进第二季成片。条目 `season` 字段为空时
  按名字算（`want_eff`），`_episodes_of()` / `_season_ok()` 也跟着用它。改这块必跑
  `tests/test_v11518_alt_edition_guard.py`（30 项）。
- **bbolt 独占**：两个 `tgsearch` 进程同时开会都超时；并发只能靠 `-batch -jobs` 在进程内做。
  **别把 `D:\tools\telegram-downloader\bin\tgsearch.exe` 换回旧版**：2026-12-28 起新版在会话库被占用时会
  自动改用只读快照（stderr 会有一行「会话库被其它进程占用，改用只读快照继续」），旧版会 `open bolt: timeout`。
- **媒体库必须跟着磁盘走（v1.15.2）**：列表只 `SELECT` 库里的行就是「假正常」——
  在资源管理器里改名/合并/删掉的片子会一直以「● 正常」挂着。`refresh_library()` 现在先跑
  `storage/library.py: reconcile_files()`：① 每条记录 `stat` 一次，没了→`MISSING`、回来→`OK`、
  大小变了就地更新；② 同目录同大小同扩展名且新名字没登记的文件认成**改名**（不产生"一缺失一新增"）；
  ③ `asset_id` 为空的文件记录（`record_verify()` 写下的合并成片全是这种）按文件名挂回对应资产
  并把 `have_upto` 提到实际集数。默认视图 `list_assets(status="present")` 只列"盘上真有片"的条目，
  「缺失文件」视图才留给对不上的。改这块必跑 `tests/test_v1152_library_reconcile.py`。
  **别把对账塞进 `refresh_library` 之外的地方单独跑**：界面、右键修复、扫描三处必须同一条路径。
- **页脚数字**：报「行」和报「条目」是两个口径，永远不要只给一个裸数字；`engine/status.py` 是唯一口径来源。
  媒体库页脚同理：写「磁盘上 N 个成片 · 条目 M 部 · 缺失 K」（v1.15.2 前写的是
  「索引 145 部 / 160 个文件 · 缺失 5」，把清单条目算成了片子、缺失数也和磁盘实测对不上）。
- **集数怎么数**：新素材只认文件名末尾的 `-N`（`new_episode_no`），剧名里的「第N期 / 第N季 / 第N部」**不是集数**——`merge_core.parse_episode_number` 会把它们认成集号，导致成片名 `1-2`、账本记第 3 集、检查报「本地领先 1 集」。合并收尾用 `merged_file_span` 按 `剧名1-N` 兜底，开跑前 `reconcile_have_upto` 自愈这类历史记录（只修「剧名数字 == 记录且成片名更小」，记录偏小不往上抬）。改这块必跑 `tests/test_episode_numbering.py`。
- **清单是权威、索引库是投影**：`watchlist.json` 的 `have_upto` 是判定用的唯一口径，`library.db` 的
  `asset.have_upto` 必须跟它一致。历史上扫描入库用的是 `MAX(have_upto, ?)`（只升不降），清单却会被
  逐集对齐往下修，于是同一个条目出现「清单 16 集 / 媒体库 15 集」。1.14.4 起由
  `storage/library.py: sync_assets_from_watchlist()` 按清单整条覆盖（允许往下修、补缺失条目、
  不碰 `file-`/`lib-` 扫描资产、不冲 `broken` 状态），并挂在 `engine/scheduler.py: run_guarded()`
  的跑前/跑后各一次；索引库不存在时跳过（不建空库）。改这块必跑 `tests/test_v1144_lib_sync.py`。
- **合并安全闸**：新片不存在 / 0 字节 / 比旧片小 → 保留旧片并写日志，绝不覆盖。
- **不碰用户自己的视频**：只有 `merged_file` / `output_dir` / `material_dir` 下的旧片才允许删。
- **exe 路径**：onefile 下 `__file__` 是临时目录，数据必须写 `TOOL_DIR`（exe 旁边），资源取 `RES_DIR`。
- **弹窗居中**：所有 `Toplevel` 用 `center_window(win, w, h, parent)`，不要依赖默认坐标。
- **exe 上跑命令行要认入口**：`app.py` 只把 `CLI_FLAGS` 里的参数（`--check/--status/--init/
  --match/--item/--backup/--restore/--list-backups/--managed/--forget-missing/--purge-bin/
  --install-purge-task/--quiet`）和 `--engine` 转给引擎，其余落到 `gui.main()`。v1.14.5 前只认
  `--engine`，于是 `OMIYRA.exe --check --item <id>` 会静默弹一个窗口——**进程不退、日志一字不写**，
  很容易被当成卡死（真机上就这么误判过一轮）。老版本 exe 一律写成
  `OMIYRA.exe --engine --check --item <id> --quiet`。
- **体检要指对库**：`tools/audit_library.py` 的 `--root` 决定读哪份 `library.db`（v1.14.5 起
  一进来就设 `OMIYRA_DB`）。不指就是源码目录那份，报告数字会和装机库对不上（32/134 vs 134/134）。
- **别再用 `OMIYRA_DB` 指库**（v1.15.7）：`gui.py` **从来没有**读过 `OMIYRA_DB`——第 8 轮就是
  设了这个变量以为进了"装机库"，实际全程写的是程序目录那份 `library.db`，6 条测试条目因此
  落进用户库（`asset` 146 → 140 才清干净）。现在只有三条路：`--root <临时目录>`（取证/回归）、
  `OMIYRA_ROOT`（改整个数据目录，在 import 前设）、测试模式下的沙箱库。任何"觉得设了变量就安全"
  的写法都要按 `py -3.12 -m storage.dbguard <库路径>` 验一遍再信。
- **测试建立临时库要走临时目录**：`tempfile.mkdtemp()`，不要建在仓库里（`.work\xxx\library.db`
  以前能用，现在属于"沙箱外"会被守门拒掉）。
- **集级账本**：`--rebuild-ledger` 只认 `logs\` 里还留着的合并记录，跑第二遍零变化（幂等，
  549 行 → 549 行）。一条账本都没有的条目用 `episodes.estimate_from_duration()`
  按集数均分补（`source='estimate'`、`verified=0`）——它只声称"有几集"，不许当逐集精确数据用。
- **按季拆条目：先改盘上文件名，再改清单**。`run_item` 在 `merged_file` 不存在时会按
  `剧名*` 在同目录兜底认底片；顺序反了，新加的第二季条目首轮合并会把第一季的大成片认成
  自己的底片（`有五个姐姐的我第一二季` 就是这么踩的：拆条后第一季 10/10「已是最新」、
  第二季「发现 10 个新集」才算真的分开）。
- **账本 ↔ 磁盘双向差集（v1.15.4）**：加 `--diff` 才多出这一节，回答「这条账本记录指着的
  文件还在不在」。口径写死：只有 `episode.verified=1` 才算「有文件依据」，
  `source='estimate'`/`verified=0` 的行单列、绝不进文件差集（否则一部剧按集数均分的 N 行
  会被当成 N 个文件）。磁盘侧只扫清单里出现过的 `output_dir`（不递归），跳过
  `.part/.tmp/.building`。`file_record` 口径另出一版，用来找「索引里有、盘上没有」的死记录。
- **checksum 补算（v1.15.4）**：`--checksum-missing --limit N`。只补空值（SQL 里也带
  `checksum is null or ''` 条件），算前算后核对字节数，索引字节与实际不符就跳过不写；
  不加这个参数体检全程只读。先在对副本上跑 `--limit 3` 看行为，再动装机库。
- **`--batch` 默认 10 条、`--dry-run` 只报数（v1.15.4+）**：163 条 × 平均 3 GB ≈ 466 GB，
  不设上限等于「一条命令读掉半块盘」。默认每次补 10 条，`--batch -1` 才是不限；
  `--dry-run` 读装机库本身、不建工作副本、一条都不算——**先 dry-run 报数再动手**。
- **进度文件是"绝不重算"的兜底（v1.15.4+）**：`.work\audit_checksum\progress.json` 记
  `done{路径: {sha256,size}}`，每算一条原子写一次，打印口径是「已完成 N/总、本次补 M 条」。
  副本被 `--fresh-copy` 重建或删掉时，从进度文件把哈希搬回去，**不再二次读那几个 GB**；
  `size` 与磁盘现状不一致才重算。别把这个文件挪进装机库，也别把它当成 checksum 的替代。
- **`--json` 与 markdown 同源（v1.15.4+）**：`tools\audit_library.py --json`（不带路径
  = `tools\library-audit-<秒>.json`，`-` = stdout）。两边都从 `audit()` + `build_diff()` 取数，
  数字不可能对不上。对账只比 `layers/diff/status_codes/audit/checksum/evidence`，
  `metadata.generated_at` 是瞬时字段。schema 与新增字段见 `docs\evidence-schema.md` §7。
- **开跑前预检（v1.15.4+）**：`engine\scheduler.py: run_guarded()` 在 `core.run_all()` **之前**
  调 `precheck_before_run()` → `engine\precheck.py`（`probe=False`，只读、不弹窗）。
  有硬性问题或没人认领的成片时，任务日志必有 `⚠ 开跑前预检：体检异常 …`，
  结论写到 `<数据目录>\precheck.json`，总览页在「任务一句话」后标 **「体检异常」** 并转红。
  60 秒内重复开跑沿用上次结论；预检自己挂了只留一行话，**绝不许挡住追更**。
  `precheck.json` 是跨进程约定（引擎写、界面读），别改成弹窗，也别把 `ok` 判宽
  （硬性问题 + 孤儿成片都为 0 才算正常）。

## 交付与验证习惯

- 改完必须 `python -m py_compile updater_core.py gui.py app.py video_updater.py engine\*.py storage\*.py`，
  再重启客户端（杀 `pythonw.exe` 里 CommandLine 含 `gui.py` 的进程）。
- 真机验证用真实片源跑 `--check --item <id>`，看日志里的集数结论，不要只看返回码。
- 全量回归：`pwsh -NoProfile -File .work\run_all_192.ps1`（新增 `tests\*.py` 自动纳入），
  必须「套数 N 通过 X 失败 0」才算过。
- 打包后必须实测：`OMIYRA.exe --engine --status`（看日志是否写在 exe 旁边）+ 双击起界面；
  单文件版另跑一次 `dist-onefile\OMIYRA.exe --preflight`（退出码 3 表示缺外部工具，属正常）并核对 `.sha256`。
- 发版顺序：改 `brand.py` 的 `VERSION` 与 `packaging\version_info.txt` → CHANGELOG 条目 → 全量回归 →
  打包（onedir + `-OneFile`）→ 装机 → git commit/tag/push → Release 挂 `OMIYRA.exe` + `OMIYRA.exe.sha256`。
- 截图存档放 `.work\`，用 `--tab <页>` 起窗 + `.work\shot_window.py` 抓（原生 tk 菜单/弹窗抓不到）。
- **追更对齐要拿行为证据，不能只回退出码**：照 `docs/VERIFY-追更行为取证.md` 走——
  先按源站 `season-N/episode-K/` 链接冻结「剧名-季-集」预期 → 跑前给成片拍字节数+SHA-256 底片 →
  跑一轮 → 回四项数字（季集各出现一次 / 每季只一份成片 / 重复条目 0 / 汇总==去重）→
  立刻跑第二轮看新增条目 0 且成片哈希不变。只给「`--preflight` exit 0」会被判不通过。
- 换机器从零验证：临时目录 `git clone` → `pip install -r requirements.txt` → `python video_updater.py --status`
  → `python app.py --preflight`，不依赖开发目录与已装环境。

- **改名/移库后三处一起走**：`file_path`、`path_key`、`filename`+`extension`。只改前两个会让界面
  露出旧文件名（1.14.6 才修）。历史漏改用 `storage/library.py: repair_filenames(conn)` 幂等修正。
- **目录对照别对成片全量哈希**：几十 GB 的成片按字节数核对（取 `file_record.size_bytes`），SHA 只对
  本轮新生成/改名的文件算一次；索引库 `checksum` 列目前是空的，没有现成 SHA 可复用。
