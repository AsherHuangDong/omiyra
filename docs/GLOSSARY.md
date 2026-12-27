# 己间 OMIYRA 术语表

一次对齐"文档里的词"和"代码里的东西"。凡两者不一致，以本表为准，并在代码或文档中修正另一端。

状态标记沿用 `00-文档索引与项目基线.md` §4（已确认 / 建议 / 待验证 / 暂不实施 / 已实现 / 已验收）。

## 1. 产品与品牌

| 中文 | 英文 / 代码 | 含义 | 状态 |
|---|---|---|---|
| 己间 | OMIYRA | 品牌名。中文"己间"，英文"OMIYRA"，组合写作"己间 OMIYRA" | 已确认 |
| 己间 OMIYRA | — | 产品名。仓库名 `omiyra`、产品名 `己间 OMIYRA`，**一律不带 `desktop`**（用户 2026-12-27 明确） | 已确认 |
| 视频追更管家 | `APP_TITLE` / `TASK_NAME` | 旧品牌，当前代码与计划任务仍在用；品牌替换放到 P6，**P1–P5 不改名、不改计划任务** | 已确认 |

## 2. 架构

| 中文 | 英文 / 代码 | 含义 | 现状 |
|---|---|---|---|
| 引擎 | Engine → `updater_core.py` | 检查、匹配、下载、合并的全部业务逻辑，无 GUI 依赖 | 已实现 |
| 界面 | GUI → `gui.py` | Tkinter 主窗口与对话框，只调引擎与仓库 | 已实现 |
| 入口 | `video_updater.py` / `app.py` | 命令行入口（`--status` / `--check` / `--run`）与启动引导 | 已实现 |
| 仓库 | Repository → `storage/repository.py` | 数据读写的唯一出口。GUI 不得直接摸 `watchlist.json` | 已实现（P1 引入） |
| 共享契约 | Shared → `shared/` | 错误码（`errors.py`）与进度结构（`schema.py`），GUI 与引擎共用 | 已实现（P1 引入） |
| 适配器 | Adapter | 隔离每个内容来源差异的模块 | **待实现**。现状是引擎内按 `kind` 分支，尚无独立适配器抽象，目标形态见 `07-来源适配器与下载执行器规范.md` |
| 进度板 | ProgressBoard → `updater_core.ProgressBoard` | 把一次运行写进 `progress.json` 的对象，带 `schema_version` | 已实现 |

## 3. 数据实体

| 中文 | 英文 / 代码 | 含义 | 现状 |
|---|---|---|---|
| 媒体资产 | Asset | 用户管理的内容实体 | **部分实现**。现以 `watchlist.json` 的 `items[]` 一条近似一个 Asset；无独立资产表 |
| 条目 | Item | 追更清单里的一行：`id` / `name` / `kind` / `sources` / `have_upto` / `enabled` | 已实现 |
| 内容来源 | Source | 能检查出新内容的外部来源 | 部分实现：`item.sources[]`（聚合影库的站点）与 `item.chat`（Telegram 频道） |
| 来源类型 | `kind` | 只有两个取值：`youzi`（走聚合影库，含各短剧站点）、`telegram`（走 tdl/tgsearch） | 已实现 |
| 已发现内容 | DiscoveredItem | 来源返回的单集候选 | 部分实现：落在 `check_cache.json` 与运行结果里，无独立实体 |
| 自动规则 | Rule | 用户定义的匹配与执行条件 | **未实现**。现状是"条目 + 启用开关 + 源优先级"，无独立规则引擎 |
| 任务 | Task | 一次具体获取/处理 | 部分实现：一次运行对应 `runs.json` 的一条 + `progress.json` 的实时快照 |
| 任务事件 | TaskEvent | 任务状态变化的时间线 | 部分实现：运行日志与逐部结果 |
| 文件记录 | FileRecord | 磁盘文件的路径、大小、校验 | 部分实现：素材与成片路径散在条目与状态里 |
| 受管文件 | Managed File | 本程序创建或显式登记的文件，允许原子替换与清理；其余文件永不覆盖删除 | 已确认（规则见 `06` §6.1）；审计表待实现 |

## 4. 运行态名词

| 名词 | 代码 | 含义 |
|---|---|---|
| 追更 / 检查 | `--run` / `--check` | 追更=检查+下载+合并；检查=只读，不下载 |
| 逐部结果 | `progress.json` 的 `items[]` | 每部剧的状态、本地集数、源最新集数、说明、错误码 `code` |
| 本地集数 / 源最新集数 | `have` / `latest` | 界面上必须并列两列，不能只写"已是最新" |
| 命名守卫 | `safe_name` | 生成文件名前的清洗与长度限制，保证同一剧名始终得到同一文件名 |
| 名称相似度 | `name_similarity` | 剧名匹配打分（含副标题互认、季号保护） |
| 季号 | `season_from_name` | 从标题解析季号，防止把第 2 季并进第 1 季 |
| 分片缓存 | `seg_cache_dir` / `seg_manifest_matches` / `write_seg_manifest` | HLS 分片的断点续传目录；带身份指纹，指纹不符即整目录作废 |
| 清单锁 | `config_lock` / `CONFIG_LOCK` | 跨进程写 `watchlist.json` 的互斥锁，带超时降级与告警日志 |
| 修订号 | `rev` | 清单版本号，每次写入自增；用于识别"我用的是旧快照" |
| 运行锁 | `RunLock` | 保证同一时刻只有一个引擎在跑 |
| 结果缓存 | `check_cache.json` / `cached_check_result` | 检查结果的短期复用，避免连点两次把整份清单重查 |
| 回收站清理 | `_gc_seg_cache` / 回收站任务 | 只清本程序产生的中间件；计划任务名 `视频追更管家-回收站自动清理` |

## 5. 错误码

八个码定义在 `shared/errors.py`，写进 `progress.json` 每部结果的 `code` 字段：

| 码 | 中文 | 什么时候出现 |
|---|---|---|
| `NO_UPDATE` | 源无更新 | 成功，但源上没有比本地更新的集 |
| `SOURCE_UNAVAILABLE` | 来源不可用 | 网络失败、站点 5xx、候选全部失效 |
| `SOURCE_PARSE_FAILED` | 来源解析失败 | 页面结构变了，抓不到播放列表/分集 |
| `MATCH_UNRESOLVED` | 匹配不到归属 | 搜到剧但无法确认是同一部（季号/名称冲突） |
| `DOWNLOAD_FAILED` | 下载失败 | HTTP 4xx/5xx、分片校验不过 |
| `MERGE_REJECTED` | 合并被拒 | 自检不通过（新片比旧片短/规格不一致） |
| `DISK_OR_PERMISSION` | 磁盘或权限问题 | 空间不足、拒绝访问、磁盘满 |
| `UNKNOWN` | 其他失败 | 未归类异常 |

成功且有新集时 `code` 为空串（不是错误）。
