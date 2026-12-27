# Phase 0.1 · 数据安全止血与基线冻结（三方对齐文档）

> 参与方：**用户**（产品决策 / 验收）、**ChatGPT**（产品化路线与审计任务书）、**豆包 Agent**（代码实施与实测）
> 基线提交：`de92143`（Phase 0 审计报告）　对齐日期：2026-12-27
> 本文档是 Phase 0.1 的唯一执行依据：**先对齐，再动手；每项独立提交；不做文档没写的事。**

---

## 1. 三方各自的主张（原文立场，不加工）

| 议题 | ChatGPT | 豆包 Agent | 用户 |
| --- | --- | --- | --- |
| 产品形态 | Hybrid：桌面客户端 + 本地后台 Agent + 可选云 | 同意，现有双进程（GUI + 引擎）就是雏形 | 确认 Hybrid |
| 用户 | 普通用户 + 专业用户，双模式 | 同意，但 V1.0 只做一套 UI，用「三档权限」表达普通/专业 | 确认 Both |
| 商业 | 早期倾向「完全开源起步」，任务书里定为 **Commercial** | 按 **Commercial** 执行（后者覆盖前者，已记入本文档） | 确认 Commercial |
| 技术栈 | 不建议现在推倒 Tkinter 重写 | 同意，先解耦再谈换 UI | 确认保留 Python + Tkinter |
| 平台 | V1.0 只做 Windows | 同意 | 确认 |
| 顺序 | 先审计（Phase 0），再按 Phase 1→5 | 同意，但提出把「丢片窗口」提前 | 让 ChatGPT 裁定 |
| 新功能 | 内容指纹 / 健康度 / 图谱 / 预测 / 画质 / 字幕 / MCP | 更早给过 pHash、可学习匹配、离线语义、跨源竞速、源健康度 SLI | 明确否掉「基础功能」，要前沿差异化 |

ChatGPT 本轮裁定（原文要点）：**Q1 立即修、Q2 保留并补齐后独立提交、Q3 现在就修，另加一条「配置丢条目同样提前修」**，并新增 **Phase 0.1** 插在 Phase 1 之前。

---

## 2. 事实基线（As-Is，全部有代码依据）

见 `docs/PRODUCTIZATION_AUDIT.md`。此处只列与本阶段动作直接相关的五条，并**修正审计报告里两处过头描述**：

1. **替换窗口**：`merge_incremental` 原先「`final_path.unlink()` → `os.replace(building, final_path)`」，`finally` 还会删 `building`。
   - 审计原文写「整部剧成片消失」，**这个说法过重**：当 `final_path` 与 `old_file` 是同一个文件时，`gui.py`/`core` 会先改名为 `*_new.mp4`（`updater_core.py:2877` 附近的 `samefile` 分支），旧成片不会走到 `unlink`。
   - 准确表述：真正会丢的是「与目标同名的既存文件」（用户手动放进去的成片、上次崩溃留下的文件），而且一旦此时崩溃，`finally` 会把 `building` 一起清掉，两个都不剩。
   - 结论不变：`os.replace` 在 NTFS 上本身就是原子覆盖，多一次 `unlink` 只有风险没有收益 → **删除**。
2. **配置覆盖**：`save_config(keep_disk_settings=True)` 只护 `settings` 不护 `items`；当前不冲突靠界面层 `_guard_running` 自律，CLI/脚本/MCP 可绕过。
3. **断点续传三个缺口**：`segs` 不在 GC 白名单、无 TTL、`cache_key` 不含 `source_id`。
4. **未声明依赖**：`requests` 2.32.4、`pycryptodome` 3.23.0、`juhe.net`，全部函数内延迟导入。
5. **文档错误**：`ARCHITECTURE.md` 的 A1（自实现 AES）、A2（永不进回收站）、A3（GC 全清）、A4（poll 1 秒）与实际不符 —— 本阶段已全部改正。

---

## 3. 分歧与裁定

| # | 分歧 | 豆包原方案 | ChatGPT 裁定 | 最终执行 |
| --- | --- | --- | --- | --- |
| D1 | 怎么修替换 | 去掉 `unlink` + 两次 `os.replace`（先备份旧片） | **只去掉 `unlink`**。两次 `replace` 中间仍有「正式路径不存在」窗口，除非配状态机 + 启动恢复，否则负担更大 | 只去 `unlink`，备份与事务留给 Phase 3 |
| D2 | 断点续传改动 | 提交并补三个缺口 | 保留，补齐后独立提交；身份要含 `source_id`/集号/分片数，分片要原子改名、失败可退回全量 | 按此执行，另加「同集旧身份目录直接清掉」 |
| D3 | 文档错误 | 等 Phase 1 统一重写 | **现在就改**，且拆成 As-Is（`ARCHITECTURE.md`）与 To-Be（`docs/PRODUCT_ARCHITECTURE.md`） | 已按 As-Is / To-Be 拆分 |
| D4 | 守护范围 | 只修 R1 | 再加「配置写入保护」 | 加锁 + `rev` + 并集 + 降级告警 + `delete_item` |

---

## 4. 工作包与完成状态

| WP | 内容 | 交付物 | 状态 |
| --- | --- | --- | --- |
| WP1 | 合并替换去掉 `unlink`，失败保留旧片 | `updater_core.py` `merge_incremental` | ✅ 已完成 |
| WP2 | 清单写入保护：跨进程锁 + `rev` + 旧快照并集 + `delete_item` | `updater_core.py` `config_lock` / `save_config` / `delete_item`；`gui.py` 删除按钮 | ✅ 已完成 |
| WP3 | 断点续传补齐：身份指纹、manifest、大小校验、同集旧身份清理、GC 白名单、失败保留 | `updater_core.py` `seg_cache_dir` / `write_seg_manifest` / `_gc_seg_cache` / `hls_download_to` | ✅ 已完成 |
| WP4 | 真实文件级故障注入测试（不用 `py_compile` 冒充） | `tests/test_phase01.py`、`tests/test_seg_cache.py` | ✅ 已完成 |
| WP5 | 文档 As-Is 修正 + To-Be 新建 | `ARCHITECTURE.md`、`docs/PRODUCT_ARCHITECTURE.md`、本文件 | ✅ 已完成 |
| WP6 | 基线冻结：独立提交 + Git 标签 | `git tag v0.9.0-phase0.1` | ✅ 已完成：`e5c285c`（代码+测试）、`efdc1f8`（文档）、标签 `v0.9.0-phase0.1` |

---

## 5. 验收标准与实测结果

### 5.1 合并替换（`tests/test_phase01.py`，A 组）

| 场景 | 期望 | 实测 |
| --- | --- | --- |
| 构建失败（`run_merge` 返回 False） | 同名既存文件内容不变、旧片在、`building` 清掉、抛异常 | PASS |
| 自检不通过（`verify_output` False） | 同上 | PASS |
| `os.replace` 抛 `PermissionError`（播放器占用） | 同名文件保留、旧片在 | PASS |
| 替换前 `SystemExit`（模拟被杀） | 同名文件保留、旧片在 | PASS |
| 正常替换 | 同名文件变成新片、`building` 不残留 | PASS |

### 5.2 清单写入（同文件，B 组）

| 场景 | 期望 | 实测 |
| --- | --- | --- |
| 首次写入 | 落盘、`rev=1` | PASS |
| 旧快照写回 | 磁盘独有条目被并集保住 | PASS |
| `delete_item` | 只删指定 id | PASS |
| 持锁时第二次拿锁 | 抛 `ConfigBusy` | PASS |
| 拿不到锁写清单 | 降级写入不崩 + 告警落 `config-warnings.log` | PASS |
| 双线程 ×30 轮并发 | 落盘始终是合法 JSON | PASS |

### 5.3 分片续传（`tests/test_seg_cache.py`，全程离线）

| 场景 | 期望 | 实测 |
| --- | --- | --- |
| 6 片只成功 4 片 | 抛错、4 片 + manifest 留在 `segs` | PASS |
| 同身份重跑 | 只请求 2 个缺失分片（不是 6 个） | PASS |
| 换片源 | 提示身份不一致、旧身份目录清掉、重新下满 6 片 | PASS |
| 过期缓存 | GC 清掉，正在写的不动 | PASS |
| `segs` 清空 | 目录本身也回收 | PASS |

### 5.4 真机回归（真实 134 条清单）

- `python video_updater.py --status` 正常输出目录与上次结果。
- `python video_updater.py --check --item 1a2ae1b166c-78823`：**exit=0，6.1 秒**，日志 `[柚子短剧] 全部剧集 共 4 集…已是最新：本地第 4 集，站点第 4 集`，`=== 检查 1 部，更新 0 部 ===`。
- 清单核对：`items=134`（与备份完全一致，无增无减），新增字段 `rev=2`；`watchlist.json.lock` 未残留；无 `config-warnings.log`。
- 备份：`%TEMP%\watchlist.backup.20261227143036.json`（130,774 B）。

---

## 6. 明确不在本阶段范围

- SQLite 迁移、Repository/Service 分层、Provider 接口（Phase 1/2）
- 事务式合并状态机、崩溃恢复、操作审计（Phase 3）
- 安装版 / 便携版、授权模块、多用户（Phase 4/5）
- 任何新功能（内容指纹、健康度、图谱、预测、画质、字幕、MCP）
- 任何业务流程改动：不新增按钮、不删按钮、不改每日定时时间、不动任务栏入口

---

## 7. 与 ChatGPT 四层架构、四版本的对应关系

| ChatGPT 的层级 | 本阶段是否涉及 | 在代码里的落点 |
| --- | --- | --- |
| 发现层（搜索/来源/更新检测） | 否 | `check_catalog` / `check_telegram` |
| 判断层（匹配/集数/指纹/质量） | 否 | `smart_search` / `match_items` |
| 执行层（下载/合并/整理） | 是（只做安全，不扩能力） | `hls_download_to` / `merge_incremental` |
| 治理层（审计/回滚/健康度） | 部分（写入留痕、GC 白名单） | `config_note` / `gc_work_dir` |

版本路线（ChatGPT）：V1.0 专业追更管理器 → V1.5 智能媒体库 → V2.0 智能媒体资产 → V3.0 开放 Agent 平台。
本阶段对应 **V1.0 的第一块地基**：先保证「不会因为程序自身丢数据」。

---

## 8. 下一阶段入口（等确认后执行）

Phase 1 第一件事不是建库，而是**先把清单读写的边界画清**：`Repository` 只暴露 `load_items/patch_item/delete_item/add_item`，SQLite 落地前后 GUI 与引擎都只依赖这四个动作。这样迁移时上层不动。具体任务拆解与验收放到 `docs/PRODUCT_ARCHITECTURE.md` 的「Phase 1 实施清单」。
