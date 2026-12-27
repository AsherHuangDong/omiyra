# 视频追更管家 · 目标架构（To-Be）

> 本文只描述**未来应该长成什么样**，与当前代码无关。
> 现状与真实实现见 `ARCHITECTURE.md`（As-Is）和 `docs/PRODUCTIZATION_AUDIT.md`（审计）。
> 把两者混在一起是上一版文档出错的原因（A1–A4），所以从此**强制分离**。

---

## 1. 产品定位（三方已定）

- 形态：Hybrid（桌面客户端 + 本地后台 Agent + 可选云）
- 用户：普通用户 + 专业用户（同一套内核，三档权限表达差异）
- 商业：Commercial
- V1.0 平台：Windows
- 技术栈：Python + 现有 Tkinter（不重写，先解耦）
- 验证库：本机 133/134 部真实剧集

一句话定位（ChatGPT 原话）：**不是「追更脚本」，是「持续维护用户已经拥有的视频资产」的智能媒体库代理。**

---

## 2. 六个核心模块

```
Desktop Application      界面、媒体库视图、任务管理、设置、通知
Media Library            索引、集数、指纹、健康度
Update Engine            追更、调度、下载、合并
Source Providers         网站 / Telegram / 未来来源（可插拔）
Intelligence Engine      匹配、内容识别、来源评分
Storage & Infrastructure SQLite、文件系统、任务日志、备份、配置
```

约束：新增一个来源，**不允许**改 Update Engine、匹配算法和 GUI。

---

## 3. 四层架构与「谁可以动视频」

| 层级 | 职责 | 是否允许修改视频文件 |
| --- | --- | --- |
| 发现层 | 搜索、来源、更新检测 | 否 |
| 判断层 | 匹配、集数识别、指纹、质量评估 | 否 |
| 执行层 | 下载、合并、整理 | 是，且必须过安全闸 |
| 治理层 | 审计、回滚、健康度、清理 | 仅在用户授权下 |

铁律：**任何智能判断都不能绕过文件安全闸。** AI 只能提高"选哪一集"的准确率，不能替代"写文件前先验证"。

---

## 4. Provider 接口（草案，落地时按真实能力裁剪）

```python
class SourceProvider:
    id: str                     # 稳定标识，写进数据库
    display_name: str
    capabilities: set[str]      # search / detail / episodes / download / status

    def search_series(self, keyword: str) -> list[SeriesHit]: ...
    def get_series_detail(self, series_id: str) -> SeriesDetail: ...
    def get_episodes(self, series_id: str, season: int) -> list[EpisodeRef]: ...
    def download_episode(self, episode: EpisodeRef, dest: Path) -> Path: ...
    def get_source_status(self) -> SourceStatus: ...
```

**专有能力不塞进接口**：Telegram 的消息搜索与相册配对、聚合影库的 HLS 多码率选择，作为各自 Provider 的私有方法 + 能力声明，调用方通过 `capabilities` 判断能不能用。这是为了不把抽象做成"最小公分母"。

---

## 5. 数据层（SQLite，Phase 1）

### 5.1 表

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `series` | id, name, season, kind, enabled, created_at, rev | 一条 = 一部剧的一季（对应现在 `items[]`） |
| `series_sources` | id, series_id, provider_id, url, latest, checked_at, status | 现在的 `sources[]` 拆表 |
| `media_assets` | id, series_id, path, start_ep, end_ep, size, mtime, duration, state | 磁盘上的成片（可能是多份：主片 + 回滚备份） |
| `episodes` | id, series_id, index, title, provider_id, url, local_path, fingerprint | 单集级索引，健康度与指纹的落点 |
| `check_cache` | series_id, provider_id, payload, fresh_until | 现在的 `check_cache.json` |
| `tasks` | id, kind, series_id, state, started_at, finished_at | 运行历史（收敛 runs.json） |
| `task_events` | id, task_id, ts, level, message | 结构化日志，界面可查 |
| `merge_operations` | id, series_id, state, src_paths, tmp_path, final_path, backup_path, verify_json, ts | 事务式合并的核心表 |
| `settings` | key, value, updated_at | 替代 `settings` 段 |
| `schema_migrations` | version, applied_at | 升级与回滚依据 |

### 5.2 迁移原则

- 主键：`series.id` 沿用现有 `items[].id`（`hex-ms-5位`），保证 `--item` 与外部脚本不失效。
- 133 部剧零丢失：迁移脚本先 `watchlist.json.bak`，逐条 `INSERT` 后比对条数与 id 集合，不一致就整体回滚。
- 并发：WAL 模式，一写多读；写操作统一走 Repository，短事务。
- 回滚：保留 `schema_migrations.version`，任一阶段可回退到 JSON 读取器（迁移期内两套读写并存一个版本）。

---

## 6. Repository / Service 边界（Phase 1 第一批）

```
Repository（唯一碰存储的地方）
  load_items() / get_item(id) / add_item(item) / patch_item(id, fields) / delete_item(id)
  load_settings() / save_settings(patch)
  append_task_event(task_id, level, message)

Service（只做业务，不碰 SQL）
  CheckService     多源检查、取最新
  MatchService     搜索打分、候选归属
  DownloadService  分片、断点、重试
  MergeService     安全闸、事务、自检
  GcService        中间件与回收站
```

迁移期约束：**GUI 与引擎都不允许直接读写 `watchlist.json`**，只能经过 Repository。这样 SQLite 换上去时上层一行不改。

---

## 7. 事务式合并（Phase 3）

```
PENDING → BUILDING → VERIFIED → BACKED_UP → COMMITTED → CLEANED
                     ↘ FAILED（保留旧片 + 记录原因）
```

- `merge_operations` 每步落库，进程重启后按状态续跑或回滚。
- 备份有效期：保留下一次成功合并或 7 天，二者先到。
- 验证不只比体积：必须比时长、集数区间、可解码帧数；体积只能作为辅助。

---

## 8. 三档用户权限（对应「普通 + 专业」）

| 档位 | 行为 |
| --- | --- |
| 只监控 | 只检查、只报告，不下载 |
| 自动追更 | 自动下载，合并前验证，合并后通知 |
| 自动维护 | 在用户配置的安全策略内自动合并、治理、清理 |

默认「自动追更」。任何永久删除都必须有可审计规则与日志（`task_events` 可查）。

---

## 9. 商业交付（Phase 4/5）

- 双形态：安装版（`Program Files` + `%LOCALAPPDATA%\VideoLibraryAgent\data`）、便携版（数据在 exe 旁，当前行为）。
- 授权模块接入点：`Service` 启动前的 `LicenseGate`，**不侵入** Repository 与 MergeService；离线宽限期 + 签名校验，不联网也能用基础功能。
- 日志隐私：路径脱敏（用户名替换为 `%USER%`）、URL 去掉签名参数后再落库。
- 可观测性：回答「为什么没发现新集 / 为什么选这个源 / 为什么拒收 / 为什么合并失败 / 为什么保留旧文件」——每问对应一条 `task_events` 记录。

---

## 10. 版本路线

| 版本 | 目标 | 内容 |
| --- | --- | --- |
| V1.0 专业追更管理器 | 稳定、可安装、可迁移 | Provider 接口、SQLite、媒体库扫描、任务历史、合并事务、安装/便携双形态 |
| V1.5 智能媒体库 | 形成差异化 | 内容指纹、错集/重复集识别、健康度、来源可靠性、匹配反馈学习 |
| V2.0 智能媒体资产 | 从追更到治理 | 智能选源、更新预测、画质比较、字幕管理、自动修复建议 |
| V3.0 开放平台 | 生态化 | MCP Server、第三方 Provider、Agent API、多设备 |

---

## 11. Phase 1 实施清单（下一步，尚未开始）

1. `storage/repository.py`：先做 **JSON 后端**，接口就是第 6 节的五个方法，GUI/引擎改调它（行为不变，纯抽层）。
2. `storage/sqlite_repository.py`：同样接口，WAL；`migrate.py` 做 JSON → SQLite 并比对。
3. 灰度：`settings.storage = "json" | "sqlite"`，默认 json；两条路径各有测试。
4. `providers/base.py` + `providers/juhe.py` + `providers/telegram.py`：先只搬检查与下载入口，不动匹配算法。
5. 进程通信规范化：引擎只写 `progress.json`/`runs.json`/事件表，GUI 只读。

验收（Phase 1）：
- 134 条清单在 json/sqlite 两种后端下 `--status` 输出一致；
- 迁移脚本跑 3 次结果一致（幂等）；
- 并发：GUI 改一条 + 引擎写另一条，两边都不丢；
- 故障注入：迁移中途 kill，重启后数据完整。

---

## 12. 明确不做（To-Be 里也不做）

- 不重造 Sonarr/Plex/播放器；
- 不做云端转码与分发（版权与成本都不成立）；
- 不把「AI 功能数量」当卖点——V1.0 的卖点是「用户敢把媒体库交给它」。
