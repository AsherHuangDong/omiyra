# U3 · 自动检查的开关与活动流（2026-12-27 · v1.5.0）

U2 把「按来源间隔自动检查」做通了，但有两条尾巴，这一阶段一起收：

1. 总开关 `settings.auto_source_check` 只能改配置文件，界面上没有入口；
2. 自动检查不写活动流，总览页的「最近活动」里看不到它。

顺带修掉一个**测试污染用户数据**的真缺陷（见第五节）。

---

## 一、设置页的开关（界面）

`设置 · 性能与可靠性` 栏最下面新增：

- 勾选框「按来源间隔自动检查（客户端开着才生效）」
- 说明：「只查「来源」页里设了间隔的；间隔默认「不单独检查」，所以勾着也不会多联网。
  发现新内容或状态变了才记一条活动。」

行为：
- 缺键时默认**勾选**（与 `gui.py` 里 `.get("auto_source_check", True)` 一致）；
- 保存写 `settings.auto_source_check`，关掉后 `_auto_source_check_tick` 整条链路不动；
- 只改 `settings`，不碰 items；保存前仍走既有的目录/数值校验（校验不过整体不落盘）。

## 二、什么情况才记一条活动（`engine/source_events.py`）

自动检查可能每 15 分钟跑一次，每次都写 `activity_log` 的话一天近百条，会把总览页的
「最近活动」冲掉。所以只认两种有信息量的变化（纯函数，不读写库）：

| 情形 | 记不记 | 级别 | 文案 |
| --- | --- | --- | --- |
| `ready → error/invalid`（**状态变了**） | 记 | warn | `自动检查「X」失败：<原因或状态>` |
| `error → error`（一直坏着） | **不记** | — | 同一条故障不刷屏 |
| `error/invalid → ready/empty`（恢复） | 记 | info | `自动检查「X」恢复正常（<说明>）` |
| 有新内容（`new_count > 0`） | 记 | info | `自动检查「X」新内容 N 条` |
| 恢复 + 新内容 | 合成一条 | info | `自动检查「X」恢复正常，新内容 N 条` |
| `ready → empty`、`empty → ready` | 不记 | — | 正常侧的来回不算变化 |
| `ready → ready` 且无新内容 | 不记 | — | 最常态，必须零噪音 |

`new_count` 由 `gui.py::_count_new_discovered` 算：upsert **之前**先按 id 查一遍索引库
（400 个一批，避开 SQLite 999 变量上限），只有库里没有的才算"新内容"。

## 三、接线（`gui.py::_on_source_checked`）

写库顺序保持不变（upsert → `record_source_check`），只在 `auto=True` 时多一步：
取检查前的 `status` → `src_events.check_event(...)` → 非 None 才 `append_activity`
（`object_type="source"`、`object_id=<来源 id>`、details 带 status 与 new）。

手动「立即检查」的写库与提示**一行都没改**，也不写活动流（它在提示行里当场就有反馈）。

## 四、真机验证（2026-12-27 19:39）

把真实库「柚子短剧」临时设成"上次失败 + 已到期"，启动客户端，等一次自动检查：

```
before  iv=900  status=error  last_check_at=2026-12-27 00:00:00
after   iv=900  status=ready  last_check_at=2026-12-27 19:39:21  note=取到 1 条
activity_log 新增 1 条：
  [info] source_check 2026-12-27 19:39:21  自动检查「柚子短剧」恢复正常（取到 1 条）
```

再等 75 秒：没有第二条（状态没再变、也没有新内容），`last_check_at` 也没动（未到期）。
总览页「任务与最近活动」里能看到这条。验证后间隔已改回 0、造出来的活动记录已删。

## 五、修掉的真缺陷：契约测试会覆盖真实数据

**现象**（2026-12-27 19:30 实测）：跑完 `tests/*.py` 全量后：

- 真实 `watchlist.json` 从 **134 条 / 130,813 B** 被覆盖成 **8 条假条目**
  （`id=it0..it7`、`name=剧0..剧7`、`url=https://example.com/N`），体积掉到 2,796 B；
- 真实 `state.json` 从 **132 条进度 / 21,804 B** 被写成 `items: {}` / 107 B。

**根因**：`tests/test_p7_gate.py` 的 `_run_check_peak()` 为了测并发闸门真的跑了
`core.run_all(dry_run=True)`，而 `run_all` 内部会对账/补候选源，触发
`save_config(cfg, keep_disk_settings=True)` 与 `save_state(state)` —— 落点是
`core.CONFIG_FILE` / `core.STATE_FILE`，即**工程根的真实数据文件**。它造的那 8 条
假条目就这样整份写了进去。同样的问题在 P7 阶段就出现过一次（当时留下了
`.work/watchlist.p7-before.json` 作为修复痕迹），U2 复跑全量测试时再次发生。

**修复**（最小改动，不动业务代码）：`_run_check_peak` 里把四个写盘函数打桩 ——
`save_config` / `save_state` / `append_run_record` / `gc_work_dir`（后者会扫 `.work`），
`finally` 里恢复。这个用例要验的是"同源不交叠、跨源并行"，不是持久化，打桩不影响结论。

**数据恢复**：`watchlist.json`、`state.json` 从装机目录
`%LOCALAPPDATA%\Programs\OMIYRA`（安装器 19:32 备份的副本与本机实测一致，sha256 相同）
拷回，确认 134 条 / rev 9 / 132 条进度；被污染的版本留档在
`%TEMP%\omiyra-polluted-watchlist-1930.json`、`%TEMP%\omiyra-polluted-state-1943.json`。

**守卫**：全量测试 + 8 个 UI 契约连跑两遍，`watchlist.json` / `state.json` /
`runs.json` / `progress.json` / `check_cache.json` / `library.db` 六个文件的 sha256
全部不变（见下）。

## 六、测试

```powershell
& $py tests\test_source_events.py     # 31 项：失败/恢复/新内容/零噪音/边界
& $py .work\test_u3_ui.py             # 13 项：开关的默认值、回显、保存写盘、新增条数统计
& $py tests\*.py                      # 12 套全 exit=0
```

跑完再比对数据文件的 sha256：

```
watchlist.json     未变
state.json         未变
runs.json          未变
progress.json      未变
check_cache.json   未变
library.db         未变
```

## 七、没做（留待后续）

- 手动「立即检查」仍不写活动流（当场有提示行反馈，且用户主动动作不需要事后翻）；
- 来源检查历史仍只留最近一次（多次历史在 `task_event` / `activity_log` 里，不含来源粒度）；
- 没有"活动流筛选/清空"入口（总览页只显示最近 6 条）。
