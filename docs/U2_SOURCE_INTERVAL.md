# U2 · 来源级周期检查（2026-12-27 · v1.4.0）

FRS §5 要求来源字段含 `check_interval_seconds`，但 P3 起一直只有「手动检查 + 每日 09:00 整轮追更」。
这一阶段补上"每个来源按自己的间隔到期就查一次"，并把「检查历史只留最近一次」的口径写清楚。

## 一、边界（哪些没动）

| 项 | 状态 |
| --- | --- |
| 每日 09:00 计划任务 | **没动**：仍是 `OMIYRA` 那条 schtasks，仍是整轮追更 |
| 手动「立即检查」 | 行为不变，只是和自动检查共用同一段执行代码 |
| 数据库旧数据 | 只加一列，默认 0；升级后行为与升级前逐字一致 |
| 联网量 | 默认 0 = 不单独检查，所以升级本身**不会**多出任何请求 |
| GUI 之外的常驻 | **没有做**：不发生"关掉窗口还在后台抓"的行为 |

## 二、schema v5

```sql
ALTER TABLE source ADD COLUMN check_interval_seconds INTEGER NOT NULL DEFAULT 0;
```

- `storage/database.py`：`SCHEMA_VERSION = 5`，`_MIGRATION_5` 只增不改，`init_db` 幂等。
- `_SOURCE_SQL` / `_source_params` 带上这一列；`_as_interval()` 把非法值（`"abc"`、负数）统一按 0 处理，
  不让 UI 的输入把库写坏。
- `record_source_check` 不动这一列（检查结果只更新状态、时间、错误）。

## 三、到期判定（`engine/sources_due.py`）

纯函数，不联网、不写库：

| 函数 | 作用 |
| --- | --- |
| `interval_seconds(row)` | 取间隔，非法按 0 |
| `next_check_at(row)` | `last_check_at + interval`；间隔 0 或没跑过返回 None |
| `is_due(row, now)` | 启用 + 间隔>0 + （没跑过 或 已过间隔） |
| `due_sources(rows, now)` | 筛到期并按"最欠的排前面"（没跑过的排最前） |
| `interval_text / next_text` | 界面上的人话（「每 30 分钟」「14 分钟后」） |

判定口径：

- 间隔 0 → 永不到期（=不单独检查，默认值）；
- 停用 → 不到期；
- 从没跑过 → 立即到期（先抓一遍）；
- 上次失败（`status=error`）→ 仍按间隔重试，一次失败不会永久停摆；
- 时间解析不了 → 当作没跑过，不编造"已到期"。

## 四、执行（`gui.py`）

- `_start_source_check(row, auto=False)`：手动与自动共用的执行器（校验配置 → 后台线程 `fetch_items`
  → 回主线程 `upsert_discovered_many` + `record_source_check`）。自动模式下配置不全时直接写
  `invalid`，**不会每 60 秒重试一遍**。
- `_auto_source_check_tick()`：挂到 800ms 的 `poll` 上，内部 60 秒节流；手上已有检查（`_src_checking`
  非空）就跳过；一次只启一个来源（串行，不并发打站点）；`settings.auto_source_check` 为 False 时整条链路不动。
- 界面：来源表新增「检查间隔」「下次检查」两列；能力全文从表格移到选中行时的提示行（原来那列在
  1180px 下必然截断）。

## 五、真机验证（2026-12-27）

把真实库里「柚子短剧」的间隔临时设成 900 秒（它上次检查是 16:34:54，早已到期），启动客户端：

```
BEFORE  iv=0   last=2026-12-27 16:34:54  status=ready
AFTER   iv=900 last=2026-12-27 19:29:47  status=ready  note=取到 1 条
discovered_item 行数 1 → 1（同一部剧去重，没有重复入库）
```

界面同时显示「每 15 分钟 / 14 分钟后 / 自动检查完成：可用（取到 1 条）」。验证后已把间隔改回 0
（保留这次真实的检查时间，那是正常数据更新）。

## 六、测试

```powershell
& $py tests\test_ui_sources_due.py    # 31 项：迁移、写入、到期口径、文案
& $py .work\test_u2_ui.py             # 23 项：对话框字段、表列、tick 的四种守卫
& $py tests\*.py                      # 十一套全 exit=0
& $py .work\test_t1..t4/p7_ui/u1/u2   # 七个 UI 契约全 exit=0
```

## 七、未做（留待后续）

- 设置页里还没放「按来源间隔自动检查」的勾选（开关已在 `settings.auto_source_check`，
  默认 True，需要时可在配置文件里关）。
- 自动检查还没写 `activity_log`（与手动检查保持一致，避免每 15 分钟一条噪音）；
  总览页的"最近活动"暂时看不到自动检查记录。
- 来源检查历史仍只留最近一次（多次历史在 `task_event` / `activity_log` 里，不含来源粒度）。
