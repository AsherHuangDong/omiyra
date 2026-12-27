# U1 · 总览页（2026-12-27 · v1.3.0）

PRD 一级导航第 1 项「总览」、`GAP_ANALYSIS.md` 差异清单第 1 项的落地实现。
定位是"一眼看清"，不是数据分析后台 —— PRD §4.1 原话：
「总览页面不应成为复杂的数据分析后台」。所以只做四张指标卡 + 三张小表。

## 一、页面结构

```
┌ 媒体库 ─────┬ 占用空间 ────┬ 追更清单 ────┬ 任务 ─────────┐   ← 四张指标卡（等宽）
│ 139 部·141 个 │ 399.8 GB    │ 8/8          │ 0 在跑·0 等待  │
│ 1 个文件已找不到│ 已索引体积   │ 8 部自动并入  │ 历史完成 2 条   │
├ 最近入库（6 条）──────────────┬ 任务与最近活动 ─────────┤   ← 权重 3 : 2
│ 剧名 / 收录到 / 文件 / 入库时间 │ 一句话统计 + 活动 3 列     │
├ 片源状态（整行）─────────────────────────────────────────┤
│ 名称 / 适配器 / 启用 / 上次检查 / 上次结果                   │
└──────────────────────────────────────────────────────┘
```

- 顶部导航第 1 位 = 总览，其余七页顺序不变（顶部标签，**没有**改成左侧导航）。
- **默认启动页仍是「运行监控」**（`--tab` 默认值未动）。总览是否当首页待用户拍板。

## 二、数据来源（全部只读）

`engine/overview.py::summarize(conn, cfg, recent=6)` 一次返回：

| key | 来源 | 口径 |
| --- | --- | --- |
| `library` | `asset` / `file_record` | 资产数、文件数、`SUM(size_bytes)`、`file_status='MISSING'` 计数 |
| `recent_assets` | `asset` + 子查询 `file_record` | 按 `asset.created_at DESC`，带该资产的文件数 |
| `tasks` | `task.status` | 在跑 5 态 / 等待 3 态 / 失败 2 态 / 累计 / 完成 |
| `activity` | `activity_log` | `ORDER BY id DESC` |
| `sources` | `source` | 名称、适配器、启用、上次检查、上次错误 |
| `watchlist` | 配置 `items` | 总数 / 启用 / 自动并入 |
| `rules` | 配置 `rules` | 总数 / 启用 |

不写库、不改文件、不调外部命令。表不存在或库是空壳时返回空结构，不抛异常
（`_rows()` 捕获 `sqlite3.Error` 返回 `[]`）。

## 三、与现有代码的接法

| 改动 | 位置 | 原因 |
| --- | --- | --- |
| 新增 `tab_overview` 并第一个 `nb.add` | `_build_ui` | PRD 导航顺序 |
| `_metric_card()` / `_build_overview_tab()` / `refresh_overview()` | `gui.py` 清单页之前 | 新页构建与刷新 |
| `tabs` 映射加 `overview` | `_build_ui` | `--tab overview` 能选中 |
| `_on_tab_changed` 加 overview 分支 | 同上 | 每次切进来立即刷（`_ov_at = 0.0`） |
| `poll()` 改按 widget 判断 + 总览 5 秒节流 | `poll` | 总览插到第 1 位后，原来的 `nb.index("current") == 2` 会指错页 |
| `--tab` choices 加 `overview` | `main()` | 截图与排查入口 |

**踩到的坑（已修）**：`_metric_card` 第一版把 `tk.Label` 当成变量用，报
`'Label' object has no attribute 'set'`；改为返回 `(卡, 数字StringVar, 副文本StringVar, 副文本Label)`
后正常。数字必须走 `StringVar` 才好逐轮刷新。

## 四、验证

```powershell
$py = 'C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe'
& $py tests\test_ui_overview.py      # 20 项，聚合口径
& $py .work\test_u1_ui.py            # 26 项，界面契约 + 空库（子进程）
```

实测（2026-12-27，真实库 139 部 / 141 文件 / 399.8 GB / 缺失 1）：

```
tests\test_ui_overview.py   20 项，失败 0
.work\test_u1_ui.py         26 项，失败 0（含历史页 poll 仍刷新、总览 5 秒节流生效）
其余八套 tests 与五个 UI 契约脚本全部 exit=0
```

行为实测：切到「运行历史」时 `poll` 仍触发 `refresh_history`（50 条记录）；
切到「总览」时 5 秒内只刷一次；切到「追更清单」时两者都不触发。

## 五、未做（等确认再做）

- 总览是否作为默认启动页。
- 「最近新增内容」按时间分组、任务失败一键跳转任务页、来源一键检查入口。
- 总览不显示图表（PRD 明确不做分析后台）。
