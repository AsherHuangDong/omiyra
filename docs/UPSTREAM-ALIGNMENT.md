# 上游对齐：tgsearch / tdl 契约与实测口径

- 文档版本：V1.0
- 首次建立：2027-01-03
- 适用：OMIYRA 追更管家的**搜索与下载能力全部来自 telegram-downloader（tgsearch / tdl）**，
  本文说的是「我们怎么证明自己跟上游对齐了」，不是「我们猜上游会这么干」。

## 1. 为什么要有这份文档

v1.15.18 及以前，我们对 tgsearch 输出格式的理解全靠**我方侧行为断言**：测试里自己拼一段
`{"hits": [...]}`、自己造游标字符串、自己填 `hasMore`。这种测法的毛病是：上游把键改名、
把游标换成三段、把 `hasMore` 只放在头区——我们的测试照样全绿，生产照样搜不到，
而且查起来会怀疑到自己代码身上。

从 v1.15.19 起改成两条腿：

1. **真机样本**：用真实账号会话跑上游真服务端，把快照原样落盘（只在本地，不入库），
   再洗成脱敏夹具进仓库，测试对**真样本的结构**断言；
2. **当天补测**：上游每发一版，当天跑一遍 `tools/probe_upstream.py`，把不变量重新证一遍，
   有变化当天就红。

## 2. 上游真实输出长什么样（v0.5.2 首测，v0.6.0 复核）

落盘格式（由 `internal/evidence/snapshot.go` 决定，不是我们约定的）：

```
# tgsearch-evidence v1        ← 固定首行
{"tool":…,"version":"0.6.0",…,"size":…,"sha256":…}   ← meta 单行 JSON（SUCCESS 时不写 errorCode）
                              ← 一个空行
{"chatId":…,"hits":[…],"pages":2,"nextCursor":"1798753315|3918995486|channel|47030","hasMore":true,…}
```

要点（本轮逐条实测）：

- 正文 payload 的键集：`chatId / chatTitle / query / kind / total / scanned / hasMore / pages / nextCursor / hits / meta`——**只加不改**；
- 单条 hit：`id / chatId / chatKind / chatTitle / chatUsername / date / groupedId / text / album`，
  `album` 元素：`id / kind / ext / file / size / duration / width / height / text`；
  我们判「这条是视频」靠 `kind` + `ext`/`file`，判「同一作品多集」靠 `album`；
- 游标四段：全局 `1798753315|3918995486|channel|47030`，会话内 `0|3918995486|chat|44852`；
- 头区的 `size` / `sha256` 是**正文**的字节数与哈希，可用来自证快照没被截断；
- 头区 `errorCode`（0.6.0 起）：**`SUCCESS` 时这个键不存在**，`PARTIAL_SUCCESS` 时写 `"PARTIAL_SUCCESS"`
  （与 `status` 同值）；正文 `meta.errorCode` 在 `SUCCESS` 为 `null`。我方**按缺失容错读，判成败只看 `status`**；
- 两种模式（`-global` 与 `-chat`）**都认** `-pages` 与 `-cursor`；
- 批量模式走 `-batch` + `-jobs`，输出是数组，我方仍按「多段 JSON 容错」读。

## 3. 契约不变量（违反即我方失败，不是上游失败）

取自 `D:\tools\manager\contracts\TG-CLI-CONTRACT-v1.md`（A-001）并要求上游实测兜住：

| 不变量 | 含义 | 我们怎么用 |
|---|---|---|
| `hasMore=true ⇒ nextCursor 非空` | 还有下一页就一定给游标 | 有游标才续翻 |
| `hasMore=false ⇒ nextCursor == ""` | 到底了游标必须是空串 | 到底即停，**绝不拿空游标再打一次** |
| 旧版（≤0.3.0）没有 `hasMore` | 只有游标 | 有游标就当作还能翻（向下兼容） |
| 只读 payload 段，跳 `#` 行 | 头区是证据，不是数据 | 解析先按 `magic\n meta \n\n body` 拆 |
| 游标原样回传 | 不做任何拼接/裁切 | 直接回传给 `-cursor` |
| 头区 `errorCode` 可缺失 | 0.6.0 只在非成功时写；`SUCCESS` 根本没有这个键 | 只记账、不判成败（缺失 / null / 空串 / 异值都吃） |
| `PARTIAL_SUCCESS` 是可用非失败 | 结果来自只读快照，命中照样有效 | 照常取命中，`warnings` 透出给界面提示 |

## 4. 今天（2027-01-03）的实测记录

真机、真实账号、真服务端，五条命令 rc 全 0（原始快照在 `C:\Users\Public\omiyra-11519-upstream\raw`，
**只在本机**；洗后的夹具在 `tests/fixtures/upstream/tgsearch-0.5.2/`）：

| # | 场景 | 命令要点 | 秒 | 命中/页 | hasMore | 游标形态 | 正文 sha256 前 8 位 |
|---|---|---|---|---|---|---|---|
| 1 | 全局翻两页 | `-global -q 妈妈 -kind media -limit 50 -pages 2` | 29.2 | 100 / 2 | true | `N\|N\|channel\|N` | `dcf9c058…` |
| 2 | 单频道翻两页 | `-chat t.me/示例频道 -q 妈妈 -limit 50 -pages 2` | 20.8 | 100 / 2 | true | `0\|N\|chat\|N` | `ee649453…` |
| 3 | 到底页 | `-global -q 琼明神女录道主篇 -limit 100 -pages 3` | 3.1 | 1 / 1 | **false** | **空串** | `da022030…` |
| 4 | 会话首页 | `-chat … -limit 20 -pages 1` | 9.3 | 20 / 1 | true | `0\|N\|chat\|N` | — |
| 5 | 带游标续翻 | 拿 #2 的游标再跑 `-pages 1 -cursor …` | 11.3 | 50 / 1 | true | `0\|N\|chat\|N` | — |

**#5 是本轮最要紧的一条**：续翻回来的 50 条与 #2 的 100 条**消息 ID 零重合**——
这直接证明「带游标真的往下走」，也正是 v1.15.18 以前单频道拿不到第 3 集及以后的根因。

### 4.1 v0.6.0 补测（2027-01-03 02:10，`tools/probe_upstream.py` rc=0）

上游同一天又发到 v0.6.0（tag `v0.6.0` / commit `589946d`，`bin\tgsearch.exe` 19,873,280 B /
sha256 `f3186c8f…cbe8e2`），契约标识写成 `TG-CLI-CONTRACT v1`，头区多了 `errorCode`。当天补测四条：

| # | 场景 | 秒 | 命中/页 | hasMore | 游标形态 | 头区 errorCode |
|---|---|---|---|---|---|---|
| 1 | `-global -q <词> -kind media -limit 50 -pages 2` | 24.4 | 100 / 2 | true | `N\|N\|channel\|N` | **键不存在** |
| 2 | `-chat <会话> -q <词> -limit 50 -pages 2` | 19.1 | 100 / 2 | true | `N\|N\|chat\|N` | **键不存在** |
| 3 | `-global -q <生僻词> -kind media -limit 50 -pages 2` | 2.5 | 1 / 1 | **false** | **空串** | **键不存在** |
| 4 | 带 `-cursor`（取自 #1）`-pages 1` | 11.2 | 50 / 1 | true | `N\|N\|channel\|N` | **键不存在** |

- 四条快照的 `size` / `sha256` 自校验全 OK；#4 的 50 条与 #1 的 100 条消息 ID 零重合；
- 报告：`C:\Users\Public\omiyra-060-probe\probe-0_6_0.md`（原始快照只留本机，不上传）；
- 上游另给四份**官方脱敏样本**（`D:\tools\telegram-downloader\docs\contracts\samples\v0.6.0\`），
  我们洗掉仍真实的 `chatId` 后入库到 `tests/fixtures/upstream/tgsearch-0.6.0/`，
  **命中 ID 与游标按上游合成值原样保留**（所以「零重合」是这个夹具本身的可复核事实）；
- 断言套 `tests\test_v11520_tg_contract_060.py`：44 项断言、0 失败、rc=0，其中专门用三种形态
  （缺键 / null / 异值）反证「`errorCode` 不影响判读」。

## 5. 我们侧因此改了什么（v1.15.19）

都只改自己仓库 `updater_core.py`，不碰上游一行代码、不改上游契约：

| 改动 | 解决什么 |
|---|---|
| `_tg_read_snapshot(path) -> (meta, payload)` | 按真格式 `magic / meta / 空行 / body` 拆；头区坏了也不影响正文；老版裸 JSON 与批量数组仍能读 |
| `_tg_read_out()` 退化为取 body | 所有老调用点（批量、缓存）行为不变 |
| `_tg_page_next(page) -> (cursor, more)` | 把「还能不能翻」的判定收敛到一处：`hasMore=false` 或游标空 → 停；缺 `hasMore` → 有游标就翻 |
| `_tg_search_cmd(...)` | 单一出处拼命令行：两种模式都追加 `-pages`（>1）与 `-cursor`（非空）；默认参数下与旧版**逐字一致** |
| `_tg_search_once` 挂 `_evidence` | payload 上多一个只读的诊断块（tool/version/status/readMode/sha256/size…），只增不改，业务字段一个没动 |
| `_tg_probe_channels` 加轮次续翻 | 首屏没认出剧名时，才带游标补一页（默认最多 2 轮，`telegram_search_pages` 可调）；续翻不进 `(频道,关键词)` 内存缓存；续翻失败只提示、已有结果照用 |

### 5.1 续翻开销实测（2027-01-03，产品方批准「默认 2 页保留」的前提数据）

问题：默认 2 页会不会「每次搜索都多打一次请求、把搜索拖慢」。分开进程各跑一次（避免内存缓存污染），
统计真起的 `tgsearch` 进程数与墙钟：

| 场景 | `telegram_search_pages=1` | `=2` | 多打请求 | 墙钟差 |
|---|---|---|---|---|
| 首屏**命中**（真实条目「50元买断人妻」@ `t.me/mtdjai8`，四跑） | 1 次进程 / 7.01 s、6.91 s | 1 次进程 / 6.96 s、6.93 s | **0** | **0.02–0.05 s** |
| 首屏**没认出**、上游也没给游标（生僻词） | 1 次进程 / 6.17 s | 1 次进程 / 5.81 s | **0** | −0.36 s（噪声） |
| 首屏没认出、上游给了游标 | — | 2 次进程（首屏 + 带游标续翻） | **+1** | 约等于一次搜索（本机单次 5.8–10.4 s） |

结论：**首屏命中的常规路径一次请求都不多发，时延增量 ≤0.05 s（阈值 1.5 s 的 3%）**，
所以「默认 2 页」保留。第三个场景是设计内代价：只有「首屏确实没有这部剧、且上游给了游标」才会多打一次，
而这一条路径的真实性由真机快照夹具断言（`test_v11519_tg_upstream_align.py` 第 8 组：首屏没认出 → 续翻拿到第 3 集）。

测试：`tests/test_v11519_tg_upstream_align.py`，9 组 34 个断言，**rc=0 全部通过**。
其中第 7 组用夹具冒充 `subprocess` 输出跑 `_tg_search_once`，断言 `_evidence.version == 0.5.2`——
这就是「我方行为断言 → 上游真样本实测」的落地位置。

**0.6.0 对齐没有再动运行代码**：只新增夹具 `tests/fixtures/upstream/tgsearch-0.6.0/` 与断言套
`tests/test_v11520_tg_contract_060.py`（44 项）。原因很实际——我方本来就不拿 `errorCode` 判成败，
多一个键天然被忽略；这次要做的是**把这个「天然忽略」变成可反证的测试**，而不是改代码。

## 6. 上游发新版的当天，照这个顺序补一轮

```powershell
# 1) 先确认上游到底有没有新版（先看远端 tag，再看本地 bin 是否跟上）
git -C D:\tools\telegram-downloader fetch --tags
git -C D:\tools\telegram-downloader describe --tags --always

# 2) 跑探针（四种真实调用 + 不变量断言，rc=1 表示有不变量被破坏），顺带把夹具洗进仓库
& py -3.12 tools\probe_upstream.py --chat t.me/<示例频道> --out-dir C:\Users\Public\omiyra-probe --sanitize

# 3) 夹具更新后跑对齐套件与全量回归
& py -3.12 tests\test_v11519_tg_upstream_align.py
pwsh -NoProfile -File .work\run_all_192.ps1
```

探针做什么、断什么，写在脚本头注释里；报告落在 `--out-dir` 的 `probe-<版本>.md`（只写条数、页数、
游标形态打码成 `N`、sha256，不写正文）。**原始快照永远只在本地目录**，接口红线：抓取数据只本地不上传。

夹具命名：`tgsearch-0.5.2/` 这一批沿用早期命名（`s1-global-2pages` 等，manifest 里已按实测记账）；
后续版本由 `tools/probe_sanitize.py` 统一生成 `s1-global-2pages / s2-chat-2pages / s3-tail-nocursor /
s5-global-cursor-continued / s6-snapshot-partial`。

**0.6.0 这批不是探针产的，是上游官方样本洗的**：`probe_sanitize.py` 的 `u*` 通道读
`C:\Users\Public\omiyra-060\raw\u*-*.txt`（源自你方 `docs/contracts/samples/v0.6.0/`），
只把仍真实的 `chatId` 换成 `9000000001`，**命中 ID 与游标原样保留**（`idsKeptAsUpstream: true`），
以便「续翻与首页零重合」这个断言有真实事实可依。所以别拿 `--sanitize` 去覆盖这批：
探针自己产的 `p*` 样本会走「重编 ID」那条路，覆盖了反而丢掉上游的合成值。

## 7. 边界

- **不复制上游解析逻辑**：我们只按契约读它给的 JSON，不重写它的搜索/翻页/登录实现；
- **不要求上游为我改契约**：要新能力就按「我提出 → 登记 → 上游确认兼容」走；
- **跨工具问题按「下游容错、上游扩能力」各自解决**：上游若某天真的改了键，先在我方读取层容错，
  再提契约变更，不直接去改它的仓库；
- **契约文本版本已跟进**：`D:\tools\manager\contracts\TG-CLI-CONTRACT-v1.md` 2027-01-03 登记 **r3**
  （目标版本 v0.3.1 → v0.5.2 → **v0.6.0**，含头区 `errorCode` 缺失容错口径与官方样本引用），
  并出具书面兼容确认 `contracts\CONFIRM-TG-CONTRACT-v0.6.0-TM03.md` 给 telegram-downloader 技术方；
  对方回 `TG-CLI-CONTRACT-r3-ACK-TM02.md` 之前，我方按事实消费 v0.6.0，但不把它当已双向确认的契约对外引用。
