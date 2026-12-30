# 视频追更管家 · 架构与实现

> 给接手这个项目的 Agent 读的完整说明。`SKILL.md` 是速查卡，本文是内里。读完这份，你应该能不读代码就判断"改动会碰到哪一层、有什么坑"。

---

## 0. 三十秒速览

一个 Tkinter 单窗口客户端 + 一个无界面引擎，把三个本地工具串成"每天自动追剧"的流水线：

```
计划任务(每日) → video_updater.py → run_all()
  → 对账(磁盘 vs 清单) → 并发检查各源最新集 → 有新集才下载
  → VideoMerger 把新集**并进**旧成片 → 自检 → 原位替换 → 删旧片与素材 → 清中间件
```

它和市面上所有"追剧工具"的根本差别：**不产生第二份文件**。新集是并进原来那个 `剧名.mp4` 里的，路径不变、命名不变、点开还是那个文件。所以它不是下载器，是**本地视频库的增量维护器**。

---

## 1. 设计契约（改动前必须守住）

| 不变量 | 落点 | 破坏后果 |
| --- | --- | --- |
| 成片位置与命名不变 | `merge_incremental` → `item_output_dir` | 用户的库被打乱，播放器里的记录全失效 |
| 绝不覆盖更大的旧片 | 合并安全闸（新片不存在/0 字节/比旧片小 → 保留旧片） | 一次网络抽风，整部剧换成半集 |
| 不碰用户自己的视频 | `_own_output_dirs` / `cleanup_downloaded` 白名单 | 误删用户收藏 |
| 没有手动清理按钮 | GUI 无"清理垃圾"入口，`_silent_gc` 启动即跑 | 用户明确否过三次 |
| 弹窗一律居中 | `center_window(win, w, h, parent)` | 用户明确否过 |
| 引擎写配置不得盖掉界面设置 | `save_config(cfg, keep_disk_settings=True)` | 定时时间被旧值覆写 |
| 数据只写 exe 旁边 | `TOOL_DIR`（非 `__file__`） | 打包版关掉就丢配置 |

---

## 2. 进程与文件

```
app.py ──┬─ 无 --engine → gui.main()            界面进程（pythonw / exe）
         └─ 有 --engine → video_updater.main()  引擎进程（子进程，同一 exe）
```

- 界面和引擎**永远是两个进程**。界面点"开始追更"→ `core.engine_cmd("--check"|...)` → `subprocess.Popen`。
- 好处：关窗口不中断追更；引擎崩了界面还在，能读日志报错。
- 两个进程通过**文件**通信：`progress.json`（引擎写、界面读）、`logs\<日期>.log`（引擎写、界面 tail）、`.running.lock`（`RunLock` + `pid_alive` 判活）。
- GUI 每 **800 毫秒**（`gui.py:894` 的 `after(800, self.poll)`）`poll()`：读 progress → 刷新进度条/当前条目 → tail 日志 → `_reload_if_changed()`（watchlist 被引擎改了就重载表格）。

| 文件 | 谁写 | 内容 |
| --- | --- | --- |
| `watchlist.json` | 界面 + 引擎（引擎侧必须 `keep_disk_settings=True`） | `{version, settings, items[]}` |
| `state.json` | 引擎 | `last_run`、`last_summary` |
| `progress.json` | 引擎（`ProgressBoard`，原子替换，0.4s 节流） | pid/mode/dry_run/total/index/done/global_pct/current/stats/items/finished/summary |
| `runs.json` | 引擎（`append_run_record`） | 每次运行的记录数组，历史页读它 |
| `check_cache.json` | 引擎 | 每条的 `CheckResult` 快照 + 时间戳，`reuse_check_minutes`（默认 20）内复用 |
| `.running.lock` | 引擎 | RunLock 的 pid 文件 |
| `logs\YYYY-MM-DD.log` | `Logger` | 人可读流水；GUI 靠正则从里面解析进度 |
| `.work\` | 引擎 | 下载分片、临时 ts、合并中间文件、验证脚本 |

---

## 3. 数据模型

### 3.1 `items[]`（一条 = 一部剧的一季）

```python
{
 "id": "hex-ms-5位",           # 稳定标识，CLI --item 用它
 "name": "剧名",                # 也是成片文件名的主体
 "kind": "youzi" | "telegram", # 走哪条下载/检查链路
 "enabled": True,              # 只有 enabled 的会被每日任务处理
 "url": "剧集页地址",           # youzi：站内剧集页（规范化后）
 "source_id": "站源 id",        # youzi：来自 juhe 目录的站源标识
 "sources": [{"source_id","url","latest","at"}],  # 同一部剧在其他站源的地址，7 天刷新
 "season": 1,
 "merged_file": "D:\\...\\剧名.mp4",  # 当前成片（唯一权威）
 "have_upto": 42,               # 本地已到第几集（合并后回写）
 "material_dir": "",            # 素材落点，空则用全局
 "output_dir": "",              # 成片落点，空则用 merged_file 所在目录
 "auto_merge": True,            # False 则只下载不合并
 "match": "",                   # 匹配痕迹/备注
 "telegram_chat": "@channel",   # kind=telegram 时的频道
 "last_message_id": 0,          # 频道消息基线（不是集数！）
 "last_check": "", "last_result": "", "note": ""
}
```

### 3.2 `CheckResult`（检查层的统一返回）

```python
latest:int            # 源上最新集号
episodes:[EpisodeRef] # index/name/url/locked/episode_id/duration
title, note, error
new_messages          # 频道类：本轮新增消息
latest_msg            # 频道类：最新消息 ID（基线）
source_id/url/title   # 多源里**本次选中**的那个
others:[{source_id,latest}]  # 落选的源及其集数
```

### 3.3 进度语义

`global_pct = (index-1 + current.pct) / total`。`stats` 五桶：`ok / updated / failed / skipped / new_episodes`。界面显示的"第几/共几"全部来自这里，不自己算。

### 3.4 清单写入（Phase 0.1 起）

`watchlist.json` 是唯一真相，写入规则：

- **跨进程锁**：`watchlist.json.lock`（独占创建，进程崩溃留下的陈旧锁超过 90 秒自动接管）。GUI 与引擎同时写不会互相覆盖。
- **修订号** `rev`：每次写入自增。界面整份写回时若发现内存里的 `_rev` 落后于磁盘 `rev`，先按 `id` 做并集（磁盘独有的条目保住），并往 `logs/config-warnings.log` 记一条，不再静默覆盖。
- **原子落盘**：`write_json` 一直是「写 `.tmp` → `os.replace`」。
- **删除走 `delete_item(id)`**：只从磁盘摘掉这一条，不整份覆盖；界面「删除」按钮走的就是它。
- 拿不到锁时降级为无锁写入（仍是原子写），并记一条告警——宁可留下痕迹，也不让界面卡死。

---

## 4. 一次追更的完整时序

`run_all()` 的顺序不能随便改，每一步都在防一类事故：

1. **抢锁**：`RunLock(.running.lock)`，已有活进程直接拒绝（返回码 3）。
2. **清中间件**：`gc_work_dir(cfg, max_age_hours=0)`——上一轮异常退出留下的分片先清掉。
3. **磁盘对账**：`dedupe_items` + `reconcile_items`。用户在资源管理器里改名/移动过成片，这里按 `parse_merged_file` 重新解析剧名集数，把清单拉回真实文件。改动后用 `keep_disk_settings=True` 落盘。
4. **挑活**：只取 `enabled`（或 `--item` 指定）。
5. **检查缓存分流**：`cached_check_result` 命中（20 分钟内）的直接跳过重查。
6. **候选源补齐**：`_sources_stale`（>7 天）的条目跑 `refresh_sources`，线程池 `detail_workers` 并发。这是"多源取最新"的数据来源。
7. **剧集页预读**：条目 ≥4 且 workers>1 时，`prefetch_details` 用 12 路把每条的所有候选剧集页一次性拉进 `_DETAIL_TTL` 缓存，后面检查就是纯内存比对。
8. **Telegram 批量预搜**：`tg_prefetch_searches`——bbolt 会话库独占，**绝对不能多进程**，只能一个 `tgsearch` 进程内 `-batch -jobs 3` 并发搜完，逐条处理时命中内存缓存（`_TG_SEARCH_MEM`）。
9. **逐条 `run_item`**（串行，进度可控）：
   ```
   检查(缓存/现查) → 判"已是最新" → 算 targets
   → 试运行(dry_run)则到此为止
   → 下载(download_catalog / download_telegram)
   → 合并(merge_incremental) → 安全闸 → 自检 → 原位替换
   → 回写 have_upto / merged_file → 删旧片(delete_forever) → 删素材
   ```
10. **收尾**：`ProgressBoard.finish`、`append_run_record`、`save_state`、`save_config(keep_disk_settings=True)`、`gc_work_dir`。

`run_item` 的关键日志（对应分支，排查时按这几句 grep）：

```
 ✗ {check.error}                     检查失败
 改用 {label}（第 N 集最全）          多源切换
 首次检查：已记录基线，不补下历史文件  频道首次
 第 N 集频道里没有，本次先补到第 M 集   链断
 本次先补 N 集（telegram_max_per_run） 限流
 试运行：发现 N 个新视频                dry-run
 已是最新：本地第 X 集，站点第 Y 集
 新集处于锁定状态，跳过
 发现 N 个新集：第 A–B 集
 原成片不在了，改用同目录的 X 作为底片
 合并：旧成片 + N 个新集
 旧成片先留着（{why}），确认没问题再删
 ✓ 完成：{path}（{size}）
```

---

## 5. 检查层

### 5.1 聚合影库（kind=youzi）

- `juhe_catalog()`：把 `D:\tools\youzi-dl` 加进 `sys.path`，拿到站源目录（声明式 spec）。
- `_cached_detail(catalog, source_id, url)`：读剧集详情，`_DETAIL_TTL` 内缓存。
- `pick_season` / `_season_ok` / `_episodes_of`：季号必须对上，防止把第二季当第一季续。
- `_sources_stale` / `candidates_of` / `series_targets`：一部的全部候选（主 url + sources[]）。
- `check_catalog`：在所有候选里挑 `latest` 最大的，其余记进 `others`——这就是"多源取最新"。
- 判定"有新集"：`latest > have_upto`。锁定集（`locked`）不算。

### 5.2 Telegram（kind=telegram）

- `normalize_chat_ref`：把 `https://t.me/xxx`、`@xxx`、`xxx` 统一成 `@xxx`。
- 两条路子：`_check_telegram_search`（按剧名 `messages.search` 服务端筛，快）与 `_check_telegram_scan`（拉频道消息自己扫，稳）。
- `_tg_queries(name)`：把剧名拆成多查询（全名 / 去修饰 / 主标题），提高召回。
- `_tg_group_hits`：**按正文剧名分组**，同一部剧的多条消息归一组（一个相册/一次连载），不同剧名各自成组 → 这是"多候选"的基础。
- `_tg_same` / `_tg_subseq` / `_tg_span_match`（v1.15.3）：条目名跟正文剧名怎么算同一部——
  互相包含 / 前 5 字相同 / 相似度 ≥0.88 之外，再认**逐字子序列**（`琼明暗黑版` ↔ `琼明神女录暗黑版`，
  短名 ≥4 字、多插 ≤6 字）；正文不写书名号时用 `_tg_span_match` 把这一段从正文里抠出来当剧名。
- `_tg_locate_chat(hint=...)`：频道留空时跨会话定位，认不出会往 `hint` 回填"正文里的剧名 + 所在频道"，
  由 `check_telegram` 拼进错误说明（别让用户只看到一句"没认出"）。
- `_tg_parse_hits`：单组内把消息解析成 `{集号: 视频}`。
- `_tg_put_ep`：同集多条时择优（精确命中优先、时长/大小更合理者优先）。
- `_tg_drop_clips`：剔掉"切片/预告/合集"这类不是正片的消息。
- `_tg_chain_ok`：集号链是否连续，断链就只补到断点前。
- `_tg_locate` + `_tg_duration` + `_tg_dur_ok`：下载前定位消息，下载后用 ffprobe 时长 ±10% 兜底校验，防下到错集。

### 5.3 缓存分层（性能全靠这层）

| 缓存 | 位置 | 失效 |
| --- | --- | --- |
| 剧集详情 | 进程内 `_DETAIL_TTL` | 每轮 `clear_detail_cache()` |
| 频道搜索结果 | 进程内 `_TG_SEARCH_MEM` | 每轮开跑 `_TG_CHECK_MEM.clear()` |
| 检查结论 | `check_cache.json` | 20 分钟（`reuse_check_minutes`） |

---

## 6. 匹配算法（决定"搜不搜得到、连不连得上"）

```
normalize_title      全角/空白/符号归一，去掉「第X季」「合集」等噪声
split_title_tag      拆出「主标题 + 副标题/标签」
_same_series_score   同一部剧的字面分（主副标题互认、分卷保护）
name_similarity      通用相似度（loose 模式放宽）
score_title          站内候选打分（needle vs hay）
match_queries        生成搜索用的多组关键词
```

纪律：**季号必须一致**；主标题一致但季号不同 → 判为不同条目；`loose` 只用于"找漏掉的重复条目"，从不用于"决定下载哪一集"。这些规则是为了防两类真实事故：把第二季并进第一季、把"XXX 之 YYY"当成另一部剧。

---

## 7. 下载层

| 链路 | 入口 | 机制 |
| --- | --- | --- |
| 聚合影库 | `download_catalog` → `download_by_spec` | 站源 spec 描述直链/HLS，`hls_download_to` 拉流：分片并发 `episode_jobs`、AES-128 分片解密、失败重试 `_http_get(tries=4)`、进度按 `_scaled_progress` 映射到全局。**实际依赖**：`requests` 2.32.4（`_http_get`）、`pycryptodome` 3.23.0（`from Crypto.Cipher import AES`，PKCS#7 去填充由本文件 `_unpad_aes` 做）、聚合影库内部模块 `juhe.net`（`parse_playlist`/`pick_variant`）——三者都是**函数内延迟导入**，不是自实现 |
| 野果/直链 | `download_youzi` | 直链下载 + 重试 |
| Telegram | `download_telegram` → `tdl` 子进程 | `_tg_locate` 取到消息 → `run_tdl` 下载 → 时长校验 → 重建为「剧名-集数」命名 |

下载产物一律先落 `.work\` 或素材目录，校验通过才参与合并；合并完 `cleanup_downloaded` 清理。

### 7.1 HLS 分片断点续传（Phase 0.1 起）

- 目录：`.work\segs\<剧名-集数>-<身份指纹8位>\`，指纹 = `provider + source_id + 集号 + 分片总数`（不含会过期的 URL/token，所以 CDN 换 token 不影响续传）。
- `manifest.json` 记 `identity`、`updated_at`、每个已完成分片的真实大小 `sizes`。
- 复用前先比对 `identity`：对不上（换源、站点改了分片数）就清空重下；同一「剧名-集数」下别的身份目录一并清掉，避免越积越多。
- 分片先写 `.part` 再 `os.replace` 原子改名；复用时还要求文件大小与 `sizes` 一致，写坏的会被删掉重下。
- 整集成功 → 目录删掉；整集失败 → 目录保留、manifest 更新，下一轮只补缺的（最多 3 轮）。
- GC 按「每集目录内最新 mtime」判断，超过 `gc_keep_hours` 才清；正在下载的目录 mtime 一直在动，不会被误删。

---

## 8. 合并层（最危险的一段）

`merge_incremental(old_file, new_files, item, ...)`：

1. 定底片：`merged_file` 存在就用它；不存在则 `_old_movie_really_superseded` 在同目录找可替代的底片；都没有就是纯新建。
2. 生成顺序：旧片在前，新集按集号升序在后；`VideoMerger` 的 `merge_core` 负责无损拼接（`ffmpeg concat` + 统一宽高比/编码参数）。
3. **安全闸**（顺序即优先级）：
   - 新文件不存在 / 0 字节 → 放弃，保留旧片；
   - 新成片体积 < 旧片 → 放弃并记日志（`_old_movie_really_superseded` 会给出 `why`）；
   - 通过后才原子替换到 `item_output_dir`。
4. 自检：时长 ≈ 旧 + 新（容差内），集数 = `have_upto + len(new)`。
5. 收尾：`_drop_old_files`（`trash_mode=delete` → `delete_forever`，**正常路径不进回收站**；但 `delete_forever` 失败时会用 `merge_core().delete_files_to_recycle_bin` 兜底，所以"永不进回收站"这句话不成立）、`cleanup_downloaded`。

**替换语义（Phase 0.1 修正）**：`merge_incremental` 现在是「自检通过 → 直接 `os.replace(building, final_path)`」，不再先 `final_path.unlink()`。旧的"先删后替换"会开出「旧文件已删、新文件未落位」的窗口，此刻崩溃/断电就只剩 building，而 `finally` 还会把 building 一起清掉。注意 `os.replace` 本身在 NTFS 上是原子覆盖，多一次 `unlink` 没有任何收益。

### 8.1 集级账本（v1.10.0 · `engine/episodes.py`）

`have_upto` 是水位，"追到第 15 集"不等于"1–15 都在、中间没有缺号"。账本是 `episode` 表
（schema v7，**只增不改**，不挂外键——清单里存在 `asset` 表还没有的 id），一行 = 一集：
`episode_no / start_sec / end_sec / duration / source / verified / note / file_path`，
唯一索引 `(asset_id, episode_no)`。

三级证据（写进 `source`，界面据此标浅色）：

| source | 怎么来的 | verified | 可信度 |
| --- | --- | --- | --- |
| `merge` | `merge_incremental` 收尾时逐段落账（时长取每段自己的 ffprobe） | 1 | 最高 |
| `log` | `rebuild_from_logs` 解 `logs/*.log` 的段行回溯（新段精确，旧成片按集数均分） | 0 | 估算 |
| `estimate` | `estimate_from_duration` 拿成片总时长按集数均分 | 0 | 只说明有几集 |

回溯算法的要点：每轮段列表第一个通常是**旧成片**（解析出的集号即旧成片集数）——
首轮没有账本只能均分占位，之后各轮沿用已有账本、只追加新段；每轮顺手做一次对账
（账本累计时长 vs 该轮旧成片时长，偏差 >3% 记 `drift`）。实测 36 条 505 行、漂移 0 条。

消费方：清单页右键「看集表…」（`EpisodeLedgerDialog`，含「按集数估算…」）与
`engine/audit.py` 的「集表缺集」检查——缺号在账本末集之前 → 硬性 warn；缺号都在末集之后
→ info（多半最后一轮日志没记全）。`tools/audit_library.py --rebuild-ledger` 可先回填再体检。

### 8.2 版本族谱（v1.11.0 · `engine/family.py`）

同一部剧会以多种写法同时出现在清单里：`韵母攻略`、`韵母攻略2048版`、`韵母攻略黄果版`、
`韵母攻略2048版第二季`。它们**必须各自是独立的一条**（版本/季不同 = 内容不同 = 集数各算），
但"它们其实是同一部"这件事需要有据可查，否则查重、旧成片认领、相似提示都只能靠字面相似度猜
（历史事故：`韵母攻略黄果版` 被判成 `韵母攻略2048版` 的同一版）。

切成三段（全部复用 `updater_core` 既有函数，不另立规则）：

| 段 | 怎么来 | 例 |
| --- | --- | --- |
| 基名 `base_key` | `normalize_title(strip_season(split_title_tag(name)[0]))` | `韵母攻略` |
| 版本标记 `tag` | `split_title_tag` 的第二返回值（括号版 / 文字版名） | `2048版`、`黄果版` |
| 季 `season` | 条目 `season` 字段优先，没写则 `season_from_name` | `2` |

`split_title_tag` 的两个口径要点（改这里等于改全局判断，务必跑 `tests/test_family_tree.py`）：
- 文字版名**只认末尾 1–2 个字 + 「版」**。往左多取会把剧名吃掉（`韵母攻略黄果版` 曾切成
  `('韵母','攻略黄果版')`）；只剩 1–2 个字可切时不拆（`花魁版` 保持 `('花魁版','')`）。
- `_EDITION_IGNORE`（`完整 / 未删减 / 导演剪辑 / 高清 / 超清 / 蓝光 / 国语 / 中字 / 原声`）
  不算另一版，直接归回族里——它们是画质/剪辑修饰，不是不同内容。

族内判定"同族重复"（要用户核对是不是建了两条）需同时满足：同基名 + 同季 + 同版本标记，
两条以上指向**不同成片**，且其中至少两条 `enabled`。刻意停用或指向同一个文件的都不报。

消费方：
- 清单页右键「看族谱…」（`FamilyDialog`）：列季 / 版本标记 / 本地集数 / 成片 / 启用，
  当前条 `◀ 这条` + 品牌浅底高亮；头部写"同族 N 条 · 季：… · 版本：…"，有重复时补一句警告。
- `engine/audit.py`：ORDER/TITLES 增「同族重复」（硬性），返回 dict 带 `family` 统计
  `{keys, multi, largest, largest_base}`，报告头 `_family_line` 写「版本族谱：N 个基名，
  其中 M 个多版本族，最大一族 K 条」，`summary_text` 追加「同族重复 N 条」。
- `find_similar_item`（"清单里有相近的"）：同基名沿用 `floor=0.5`，**跨基名要求 0.75**
  ——字面碰巧像的两部剧（`母姐攻略完整版` vs `韵母攻略黄果版` = 0.57）不再误报，
  真写错一个字（`母姐攻掠`）仍会提示。
- 条目没写 `season` 的老数据：`find_same_item` / `find_similar_item` 用 `season_from_name`
  兜底，避免同名同季两条判不出是同一部。

---

## 9. 垃圾回收层（用户最在意的一块）

| 函数 | 干什么 | 触发 |
| --- | --- | --- |
| `gc_work_dir(max_age_hours)` | 清 `.work\` 里超龄中间件。**不是无差别全清**：保留 `_GC_KEEP_SUFFIX`（`.py/.png/.bat/.ps1/.ico`）、`_GC_KEEP_PREFIX`（`watchlist`）与所有非 `hls_/vmerge_/tmp` 开头的目录；`segs`（断点续传分片）按"每集目录各自的最新 mtime"判断，下载中的不会被清；`max_age_hours=0` 只表示"阈值为 0（本轮之外的都算超龄）"，白名单依旧生效 | 每轮开跑 / 收尾 / 界面启动 |
| `gc_logs` | 日志保留 `log_keep_days`（30）天；回收站清单只留 100 份 | 每轮 |
| `delete_forever` | 直接永久删（`shutil.rmtree`/`unlink`），失败降级只读重试 | 删旧片、删素材 |
| `scan_recycle_bin` | 遍历各盘 `$Recycle.Bin`，读 `$I` 元数据拿原始路径；**保留视频扩展名**，其余列出；`purge_own_videos=True` 时连"自己产物目录里的视频"一起删 | 每次清理 |
| `purge_recycle_bin(dry_run)` | 按上面的清单执行删除；普通权限删不动会 `PermissionError` | `--purge-bin` |
| `purge_task_exists` | `schtasks /Query /FO CSV /NH` **全表**找名字（不能按 `/TN` 点名查，SYSTEM 任务会"拒绝访问"误判不存在），结果进程内缓存 60s | 判断要不要注册 |
| `run_purge_task` | `schtasks /Run /TN`，`min_gap` 防抖 300s | 界面每次静默清理时顺手踢一脚 |
| `register_purge_task` | 注册每小时任务，**当前账号 + `/RL HIGHEST`**（不是 SYSTEM），这样任务提权运行、普通进程也能 Run | `--install-purge-task` |

为什么必须提权：`$Recycle.Bin` 下条目的 DACL 只给属主/管理员，普通进程删会假成功或 `PermissionError`。所以"清回收站"这件事永远交给最高权限后台任务，程序自己只做统计和触发。

---

## 10. 并发模型

| 位置 | 并发度 | 约束 |
| --- | --- | --- |
| 剧集页预读 `prefetch_details` | `detail_workers`=12 | 只在条目 ≥4 时开，纯 HTTP |
| 候选源补齐 `refresh_sources` | `detail_workers` | 同上 |
| 分片下载 `hls_download_to` | `episode_jobs`=8 | 按分片 |
| 条目级检查 | 实际串行 | 要进度可读、要写同一份 config |
| Telegram 搜索 | 进程内 `-batch -jobs 3` | **不可多进程**（bbolt 独占） |

为什么条目级不并行：每条都要回写 `have_upto`/`merged_file` 到同一份 `watchlist.json`，并发生成写冲突；而且下载带宽是共享的，多开只增加失败率。真正的加速手段是**缓存 + 预读**（130 部从 72s 降到 ~30s 就是这么来的），不是多线程堆并发。

### 10.1 待跑队列（v1.12.0 · `engine/pending.py`）

任务在跑的时候用户还想继续添加，但**不能起第二个 worker**：两个 worker 会抢同一份
`.work` 中间件、同一份日志与同一批下载分片。所以"能继续加"做成排队：

1. `add_item` 不再被 `_guard_running()` 拦住；新条目先 `repo.save_config` 落盘
   （写盘有跨进程锁 + rev 并集，worker 收尾写回不会把它抹掉）。
2. `_start_or_queue(item_id, name)`：`core.running_pid()` 为 0 就直接 `start_task`；
   不为 0 就把 id 放进 `self.pending_ids`（内存列表，纯函数 `pending.add` 去重）。
3. `_refresh_monitor` 每 800ms 轮询，检测到 `_was_running and not running` 且队列非空 →
   `_run_next_pending()`：出队首 → 条目已被删/已停用则跳过 → `start_task(only_id=…)`；
   起不来（worker 还没退干净）就把 id 放回队首，下一轮再试。
4. 可见性：清单「上次结果」列写「排队中（第 N 位）」+ `queued` tag 浅蓝底；
   状态栏由 `_update_status_bar` 拼「排队 N 条：…」；实时日志 `_ui_note` 补一行。
5. 语义边界：`stop_task` 主动停止会 `pending.clear()`（停完不该自己又开跑）；
   `delete_item` 会用 `pending.drop` 把该 id 从队列里摘掉；队列不落盘，
   界面关掉即失效，清单本身不受影响。

### 10.2 存储安全（v1.13.0）

三个机制，全部围绕"清单绝不能被空配置覆盖"：

| 机制 | 位置 | 作用 |
| --- | --- | --- |
| `read_json_checked` + `CONFIG_STATUS` | `updater_core` | 区分「文件不存在 / 正常 / 损坏」；损坏时 `config_status()` 报 `recovered` 或 `broken` |
| `_salvage_config` / `_stash_broken_config` | `updater_core` | 损坏先复制 `watchlist.broken-<时间>-<原由>.json` 留证；有 `.bak` 就顶上恢复，没有就只读运行、一个字节都不写 |
| `write_json(durable=, keep_bak=)` | `updater_core` | 配置/状态 `flush+fsync` 后替换（+1.95 ms），并保留上一版 `<name>.bak` |

写清单的所有入口（`save_config` / `delete_item`）都在写前检查磁盘是否已损坏，
损坏则先留证；`load_config` 不再有"读失败就写默认值"的分支。

自动备份：`video_updater.auto_backup()` 每轮开跑前调 `engine/backup.py`
（库用 SQLite Backup API 一致性快照，清单直接复制），保留 10 份、
十分钟内跳过、失败只记一行不阻断。开关是 `settings.auto_backup`（默认 true）。

### 10.3 条目状态与失败口径（v1.14.0 · `engine/status.py`）

同一件事（"昨天是不是有失败、有几条"）以前在三处各算一次，三种口径：总览按 `task`
表状态累计、任务页按最近 200 行的状态分布、监控页读本轮 `progress.json` 统计。
结果是 18 / 8 / 5 三个数字同屏。现在只有一个函数：`failure_summary(conn, cfg)`。

| 概念 | 规则 |
| --- | --- |
| 失败待处理 | 每个条目取**最近一条** item 任务（`task_type='item'`，按 id 倒序）的状态，落在 `FAILED / NEEDS_ATTENTION / NEEDS_RECOVERY` 记一条；同一条目多源失败只算一条 |
| 没有任务记录 | 回落 `item.last_result` 的失败前缀（`失败：` / `检查失败` / `频道搜索失败` / `下载失败` / `合并失败`） |
| 逐集对齐 | 源 > 本地 = 待更新；源 = 本地 = 已是最新；**本地 > 源 = 「本地领先 N 集（源只到第 N 集）」**（`ahead_text`） |
| 界面文案 | `display_note(item)` 按当下两个数字重算，本地领先时不允许再显示"已是最新"；技术串经 `humanize_note` 换人话，原文仍在日志 |
| 清单筛选 | `filter_items(items, keyword, state)`，关键词匹配剧名/片源/频道/地址，状态四档 `STATE_FILTERS` |

三个界面（总览卡、任务页页脚、运行监控统计）全部调这一个模块；`ProgressBoard` 里
本地领先单独记 `ahead` 桶，不并进 `ok`。

危险默认值的一次性抬升也在这里配：`DEFAULT_ITEM_RETRIES=2`、
`DEFAULT_MIN_OUTPUT_BYTES=5MB`，由 `updater_core._upgrade_settings` 只在
"值仍等于旧默认值"时抬一次并记 `settings_rev=1`。

---

## 11. 定时任务

- 每日：`install_daily_task.ps1` / `gui.register_task`（`schtasks /Create`，`/RL HIGHEST`，命令走 `engine_cmd()`）。
- 覆盖失败（已有任务权限更高）→ `_register_task_elevated`：写 `.work\set_daily_time.ps1`，`Start-Process pwsh -Verb RunAs` 提权重建。
- 读回：`query_task_time` 解析 `schtasks /Query /TN ... /FO LIST /V` 的「开始时间」，`setup_daily` 成功后必须回读确认，不一致弹警告；状态栏 `_update_status_bar` 会同时显示"设定值 / 任务实际值"。
- 历史 bug：引擎收尾整份写回 `settings` 把界面刚改的时间盖回 09:00 —— 已用 `keep_disk_settings=True` 根治，别改回去。
- **开跑前预检（v1.15.4+）**：`run_guarded` 在 `sync_library_from_watchlist` / `core.run_all` **之前**
  调 `engine\precheck.py: run()`（只读体检 `probe=False`，不弹窗、不阻塞）。判定口径写死：
  硬性问题（`level != info`）或没人认领的成片 > 0 即异常；结论落 `<数据目录>\precheck.json`
  （引擎子进程写、界面读，跨进程不靠内存），任务日志留一行 `⚠ 开跑前预检：体检异常 …`，
  总览「任务一句话」后标 `体检异常` 并转红。60 秒内沿用上次结论；预检自身异常只落 `skipped`，
  **绝不挡追更**。`precheck.json` 由 `.gitignore` 排除。

---

## 12. 打包与可迁移

```python
FROZEN   = bool(getattr(sys, "frozen", False))
APP_EXE  = exe 路径（frozen）
TOOL_DIR = exe 所在目录（frozen）/ 脚本目录（源码）   # 一切数据写这里
RES_DIR  = _MEIPASS（frozen）/ TOOL_DIR               # 只读资源（icon）
```

- `engine_cmd(*args)`：frozen → `[exe, "--engine", *args]`；源码 → `[pythonw, video_updater.py, *args]`（找不到 pythonw 退回 python）。
- `_first_existing(candidates, env_key)` / `_which(name)`：按「环境变量 → 同级 → vendor → 常见盘 → 原机路径」探测四个外部依赖。
  - `VIDEO_UPDATER_JUHE_DIR`、`VIDEO_UPDATER_VIDEOMERGER_DIR`、`VIDEO_UPDATER_TDL_EXE`、`VIDEO_UPDATER_TGSEARCH_EXE`、`VIDEO_UPDATER_PYTHON`
- 打包：`build_exe.ps1`，`--onefile --windowed --icon <绝对路径> --add-data "<绝对路径>;."`。**必须用 `pwsh` 跑**（powershell 5.1 读 UTF-8 中文会语法错）。
- onefile 会 fork 引导进程：`Start-Process` 拿到的进程 `MainWindowHandle=0`，真实窗口在子进程里，按进程名枚举。

### 12.1 运行时依赖（As-Is，实测）

只写标准库是不成立的，真实情况是三条外部依赖 + 四个外部可执行文件：

| 依赖 | 版本/位置 | 用在哪 | 是否进包 |
| --- | --- | --- | --- |
| `requests` | 2.32.4 | `_http_get` / `_http_bytes` / `_http_text`（影库与 HLS 全部走它） | 已进包（实测 exe 跑 `--engine --check` 成功） |
| `pycryptodome` | 3.23.0 | `from Crypto.Cipher import AES`（HLS AES-128 分片解密） | 包内可见 42 个 Crypto `.pyd`；**解密路径尚未端到端实测** |
| `juhe.net` | `D:\tools\youzi-dl\juhe\net.py` | `parse_playlist` / `pick_variant` | 随聚合影库目录提供，靠 `sys.path` 注入 |
| `VideoMerger.merge_core` | `D:\tools\VideoMerger` | 探测、拼接、时基统一、自检 | 同上 |
| `ffmpeg` / `ffprobe` | `D:\ffmpeg-8.0.1-full_build\bin` | 合并与探测 | 外部 |
| `tdl.exe` / `tgsearch.exe` | `C:\tdl`、`D:\tools\telegram-downloader\bin` | Telegram 下载与频道搜索 | 外部 |

因此「界面和清单管理不依赖任何东西」只对**纯清单操作**成立；一旦检查或下载，`requests` 与 `juhe.net` 就是硬依赖。

---

## 13. 已知边界

- 只认「剧名 + 集数区间」这种成片命名（`parse_merged_file`）；命名被改成别的格式就靠 `note` 手动维护。
- 不处理付费/会员内容，站源失效只能换源。
- 单机单用户，无账号体系；`watchlist.json` 是唯一真相，没有数据库。
- Telegram 会话库单实例，同时开两个下载器会互相超时。
- 回收站清理依赖后台任务；任务被用户在任务计划程序里删掉就退回"只能统计"。

---

## 14. 调试手法

- 只查不动：`--check --item <id>`；看日志里那几句关键行（见 §4）。
- 验配置没被盖：`.work\test_daily_time.py` 那套思路——带旧 cfg 写回，读回磁盘比对。
- 验 Telegram 命中：`.work\probe_tg.py` 直接调 `tgsearch -out json` 存盘看原始命中。
- 截图：Tk 驱动 + `ImageGrab` 抓指定窗口，存 `.work\shot_*.png`。
- 改完必做：`python -m py_compile updater_core.py gui.py app.py video_updater.py`，重启客户端（杀 `pythonw.exe` 里含 `gui.py` 的进程）。

---

## 15. 关键常量

| 常量 | 默认 | 含义 |
| --- | --- | --- |
| `check_workers` | 4 | 检查层并发 |
| `detail_workers` | 12 | 剧集页预读并发 |
| `episode_jobs` | 8 | 分片下载并发 |
| `reuse_check_minutes` | 20 | 检查结论复用窗口 |
| `telegram_max_per_run` | 5 | 单次最多补几集（限流） |
| `telegram_search_limit` / `timeout` | 100 / 60s | 搜索深度与超时 |
| `gc_keep_hours` | 2 | `.work` 保留时长 |
| `log_keep_days` | 30 | 日志保留 |
| `trash_mode` | `delete` | 旧片直接永久删，不进回收站 |
| `purge_recycle_bin` | True | 是否参与回收站清理 |
