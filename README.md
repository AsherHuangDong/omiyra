# 己间 OMIYRA

> 让数字，拥有自己的位置。A SPACE OF YOUR OWN.
>
> **当前版本 v1.15.14**（2027-01-02）。三分钟跑起来看下面「三种跑法」；日常怎么用看 `USER_GUIDE.md`，
> 开发看 `DEVELOPMENT.md`，架构看 `ARCHITECTURE.md`，变更历史看 `CHANGELOG.md`。

每天自动检查你追的短剧有没有新集，**下载新集后直接并回原来那个成片**——文件名、所在目录、集数顺序全部保持不变，不产生副本、不新建文件夹。

配套三个本地工具串起来用：聚合影库（找片源）、Telegram 下载器（拿文件）、VideoMerger（无损追加合并）。

- 界面：Tkinter 单窗口（八个标签：总览 / 追更清单 / 运行监控 / 运行历史 / 媒体库 / 来源 / 规则 / 任务）
- 引擎：`updater_core.py`（检查、下载、合并、垃圾回收）
- 入口：`app.py` → 打包成 `OMIYRA.exe`（单文件版直接双击；安装版是 onedir，装上就能用，都不要求装 Python）
- 数据：清单、索引库、备份、日志都在程序同一目录，不联网、不上传

---

## 它到底怎么工作

```
每日定时 / 点「开始追更」
        │
        ├─ 读清单（watchlist.json，每条剧：片源地址 + 本地已有第几集）
        │
        ├─ 并发检查各片源最新第几集（聚合影库多源 + Telegram 频道）
        │        └─ 同一部剧挂在多个源上时，谁集数新就用谁
        │
        ├─ 有更新 → 下载缺的那几集到素材目录
        │
        ├─ 调 VideoMerger 把新集无损拼到旧成片后面（-c copy，不重编码）
        │        └─ 新片自检（存在、非 0 字节、比旧片大）通过后才替换
        │        └─ 旧成片直接删除，不进回收站
        │
        └─ 收尾：清中间件、清过期日志、踢一下回收站清理任务
```

**位置不变的规则**：合并后的新文件写回 `merged_file` 原来的路径，名字沿用旧成片（比如 `我的体育老师妈妈1-10.mp4` → `我的体育老师妈妈1-20.mp4` 这种按集数命名规则由 VideoMerger 处理），不追加 `_new`、`_merged` 之类后缀。

---

## 功能

### 清单管理

- **一键添加**：只输一个剧名，选个资源库（默认聚合影库），自动搜出候选、自动认领本地已有的旧成片和集数。
- **查重**：同名同季已经在清单里就拦住，直接去追那一条，不会重复建；名字很像（相似度 0.5–0.92）只提示不拦。
- **资源库可选**：
  - `聚合影库（默认）`：在柚子、野果等所有已启用片源里搜；
  - `Telegram 频道`：只在你指定的频道里搜（填 `@用户名` / `t.me/xxx` / `-100…` 都行）；
  - `自动`：先影库，一条像的都没有再去清单里已追的频道兜底。
- **添加即开跑**：添加成功后不用再点「开始追更」，它自己就进检查→下载→合并链路。
- **从碟上认领**：`扫描成片库` 把成片目录里已有的剧全部收进清单，重新装机器也能接着追。
- **自动匹配片源**：只有剧名的条目可以一键匹配到片源地址（多源一起搜，一部剧只认一个主地址）。

### 检查与追更

- **并发检查**：默认 4 路（`settings.check_workers`），剧集页预读 12 路，130 部约 30 秒。
- **结果缓存**：检查结果 15 分钟内复用（`check_cache.json`），连点两次不会把整份清单重查一遍。
- **Telegram 检查走服务端搜索**：`messages.search` 按关键词筛，命中即停；多条搜索塞进同一个 `tgsearch` 进程并发跑（会话库是 bbolt 独占，不能多进程）。
- **片段防护**：某集时长明显短于同剧其它集（切片推广版）会被剔掉并写在日志里，不会把整部剧搞坏。
- **集数两列并排**：`本地` 到第几集、`源最新` 第几集分开显示，落后的标出来。

### 运行监控与历史

- 一张「本次运行」卡说清整轮状态：状态标题 + 一条 6px 圆头进度（末尾亮色段=当前在跑的那部），
  右端百分比；下面一行当前动作，再下面一排着色计数（更新=暖色、新增=品牌蓝）。
- 逐部结果表 + 实时日志（和 `logs\<日期>.log` 同一份）。
- 每轮结束写一条历史（`runs.json`），在「运行历史」里能翻。
- 追更是**独立进程**在跑：关掉窗口不会中断任务；下次打开还能看到它在做什么。

### 垃圾回收：全自动，没有按钮

1. 自己产生的东西直接删，不进回收站（换下的旧成片、合并完的素材）；守一道闸——新片不存在 / 0 字节 / 比旧片小，就留着旧片。
2. `.work` 里的临时件每轮开头和收尾各清一次，跑完不留。
3. 日志只留最近 30 天，回收站清理清单最多留 100 份。
4. 回收站由后台计划任务（**当前账号 + 最高权限**，每小时）自动清：非视频（json/pyc/缓存）一律删，**别的视频保留**，本工具自己换下来的旧片才删。

### 界面细节

- 所有弹窗居中于父窗口，不会跳到左上角。
- 任务栏身份固定（`HuangDong.VideoUpdater`），不会和别的 pythonw 程序并成一个图标。

---

## 三种跑法（选一种就行）

**环境要求**：Windows 10 / 11（64 位）。

| 跑法 | 需要什么 | 适合 |
| --- | --- | --- |
| A 下载 Release 的 exe | 什么都不用装 | 只想用 |
| B clone 源码跑 | Python 3.10+ | 想改代码 / 看日志调试 |
| C 自己打包 exe | Python 3.10+、pwsh 7、`pip` 能联网 | 想发给别人 / 做自己的 Release |

三种跑法都**不要求**预先装 ffmpeg 才能打开界面；只有「真下载 + 合并」那一刻需要（见各跑法末尾的 ffmpeg 说明）。

### A 下载 Release 的 exe，双击即用（推荐）

1. 打开 Releases：<https://github.com/AsherHuangDong/omiyra/releases>，在最新一条里下两个文件：
   `OMIYRA.exe`（单文件版）和 `OMIYRA.exe.sha256`。
2. 校验下载是否完整（可选，但建议做一次）：

   ```powershell
   Get-FileHash .\OMIYRA.exe -Algorithm SHA256
   Get-Content .\OMIYRA.exe.sha256        # 两行哈希应当一致
   ```

3. 把 `OMIYRA.exe` 放到一个**你自己新建的空目录**（例如 `D:\OMIYRA\`），双击运行。
   单文件版第一次启动会把内部资源解到临时目录，慢 3–8 秒，之后就正常了。
   **数据就写在这个 exe 旁边**（`watchlist.json`、`library.db`、`logs\`、`backups\`），
   所以不要放进 `C:\Program Files`（那里没写权限），也不要放桌面根目录——放自己的目录最干净。
4. 第一次打开会自动弹「环境检查」，逐项列出 ffmpeg / VideoMerger / 聚合影库 / tdl 在不在。
   **缺东西也能进主界面**，只是相关功能会报错；随时可重跑：

   ```powershell
   OMIYRA.exe --preflight      # 结果写 <exe 所在目录>\preflight.txt
   ```

**首次要不要自己配 ffmpeg 路径？** 一般情况下不用。程序按这个顺序找：设置里的
`ffmpeg` / `ffprobe` → `D:\ffmpeg-8.0.1-full_build\bin\` → `PATH`。
所以 **ffmpeg 已在 PATH 里，或者放在上面那个默认目录，就不用配**；否则在「设置 → 工具路径」
里把 ffmpeg 的 `bin` 目录指过去，或在启动前设环境变量 `VIDEO_UPDATER_FFMPEG`。
没有 ffmpeg 时界面、清单、只检查都能用，只是时长校验会被跳过，下载合并会失败。

### B clone 源码，装依赖后 `python` 启动

```powershell
git clone https://github.com/AsherHuangDong/omiyra.git
cd omiyra
python -m pip install -r requirements.txt      # requests + pycryptodome
python video_updater.py --status               # 命令行看清单（第一次会生成默认配置）
python gui.py                                  # 打开界面（窗口版用 pythonw gui.py）
```

- Python 3.10+（代码用了 `from __future__ import annotations`、`dataclass`）。
- `juhe.net` 不用装：它随「聚合影库」目录提供，在设置里指 `VIDEO_UPDATER_JUHE_DIR` 即可。
- 源码版的数据目录 = **仓库目录本身**（和 `gui.py` 同级）。想干净点，把仓库复制到
  `D:\tools\视频追更管家\` 这种自己定的目录再跑。
- ffmpeg 同上：PATH 里没有就在设置里指路径。

### C 自己打包成 exe

```powershell
python -m pip install -r requirements.txt pyinstaller
pwsh -ExecutionPolicy Bypass -File build_exe.ps1            # → dist\OMIYRA\（onedir，给安装器用）
pwsh -ExecutionPolicy Bypass -File build_exe.ps1 -OneFile   # → dist-onefile\OMIYRA.exe（单文件，发给别人/挂 Release）
pwsh -File packaging\install.ps1                            # 装到 %LOCALAPPDATA%\Programs\OMIYRA
```

两种产物用途不同：`-OneFile` 是「一个文件给出去」，冷启动慢几秒；
不带参数是 onedir，配合 `packaging\install.ps1` 装成正式安装版，启动快。
打包细节与踩过的坑见文末「打包与安装」。

---

## 数据目录与备份

**所有东西都在同一个目录**（源码版是仓库目录，exe 版是 exe 所在目录）：

| 文件 / 目录 | 内容 | 能不能删 |
| --- | --- | --- |
| `watchlist.json`（+ `.bak`） | 追更清单：每条剧、片源、本地第几集、启用状态 | 删了就重新扫描/添加；`.bak` 是上一版自动备份 |
| `state.json` / `progress.json` / `runs.json` / `check_cache.json` | 运行状态、进度、历史、检查缓存 | 可删，删了只是丢历史和缓存 |
| `library.db` | 媒体库索引（资产、文件、任务、受管清单） | 可删，删了需重新「扫描成片库」 |
| `logs\` | 每天一个日志 + 回收站清理清单 | 可以清旧的 |
| `backups\` | 索引库与清单的备份（留最近 10 份） | 可以清旧的 |
| `.work\` | 临时件（自动清） | 可以删 |

- **备份**：任务页右上「备份索引与清单」，或命令行 `python video_updater.py --backup`；
  恢复用「从备份恢复」或 `--list-backups` / `--restore <名字>`。恢复前会先把当前库另存一份。
- **备份里没有视频**：成片和素材几十 GB，位置由你定，请自己用资源管理器或同步盘备份。
- **换机器**：把整个数据目录拷过去（或整目录搬走 exe），打开即接上；清单里的本地集数会按磁盘重新对账。
- 卸载默认只删程序、**保留数据**。

---

## 依赖：Python 包 + 三个配套工具

**Python 侧并不是纯标准库**。三个包是函数内延迟导入，所以「只开界面/只改清单」不装也能跑，但一旦点检查或下载就会报 `ModuleNotFoundError`：

| 包 | 版本（实测） | 用在哪 |
| --- | --- | --- |
| `requests` | 2.32.4 | 所有 HTTP 抓取 |
| `pycryptodome`（`Crypto.Cipher.AES`） | 3.23.0 | HLS AES-128 分片解密 |
| `juhe.net` | 聚合影库内部模块 | 片源解析，随 `youzi-dl` 一起提供 |

装依赖：`python -m pip install -r requirements.txt`（等价于 `requests==2.32.4` + `pycryptodome==3.23.0`；`juhe.net` 不用装，指对 `youzi-dl` 目录即可）。外部工具与版本清单见 [`docs/DEPENDENCIES.md`](docs/DEPENDENCIES.md)。

**真正下载+合并**还要有下面这几个外部工具，缺哪个就在设置里指哪个。

| 工具 | 干什么 | 默认找的位置 | 环境变量覆盖 |
| --- | --- | --- | --- |
| ffmpeg / ffprobe | 探测时长、合并 | `D:\ffmpeg-8.0.1-full_build\bin\` → PATH | `settings.ffmpeg` / `settings.ffprobe` |
| 聚合影库（youzi-dl） | 多片源搜索、剧集页 | 同级 `youzi-dl\`、`D:\tools\youzi-dl` | `VIDEO_UPDATER_JUHE_DIR` |
| VideoMerger | 无损追加合并 | 同级 `VideoMerger\`、`D:\tools\VideoMerger` | `VIDEO_UPDATER_VIDEOMERGER_DIR` |
| Telegram 下载器 | 频道搜索 `tgsearch.exe` | 同级 `telegram-downloader\bin\` | `VIDEO_UPDATER_TGSEARCH_EXE` |
| tdl | 下载 Telegram 文件 | PATH、`C:\tdl\tdl.exe` | `VIDEO_UPDATER_TDL_EXE` |

**推荐的目录摆法**（这样零配置就能跑）：

```
D:\tools\
├─ 视频追更管家\         ← 本仓库 + exe
├─ youzi-dl\             ← 聚合影库
├─ VideoMerger\          ← 无损合并
└─ telegram-downloader\  ← Telegram 下载器
```

---

## 第一次使用（三步）

1. **填目录**：右上「设置」→「成片目录」= 你所有成片放哪儿（比如 `F:\girls`）；「素材目录」= 下载临时落哪儿。
2. **建清单**：点「扫描成片库」，它会把目录里已有的剧收进清单并识别到第几集；没有旧片就点「添加」输剧名。
3. **开定时**：右上「设置」→「每日检查」→「更改」，填 `09:00` 这种。之后每天自动检查、有新集自动下载合并。

---

## 界面说明

> v1.7 起主界面只回答"今天要做什么"：目录、每日定时这类**设一次就不用再管**的东西全部收进右上「设置」，
> 编辑与移除也不再占顶部工具栏，改成**选中一行后右键**（选中行有浅蓝底，一眼看得出选的是哪条）。
> v1.8 起版式按设计稿重排：品牌带双行、通栏白底图标工具栏、下划线标签栏带数量角标、
> 表头无底色、每页页脚索引条；来源与规则页的编辑/删除同样走行右键。

| 位置 | 作用 |
| --- | --- |
| 顶部品牌条 | 双行：名称 + 口号；右侧「● 每日 09:00 · 已启用」「● 空闲/运行中」「关于」「设置」——目录、每日检查都在「设置」里 |
| 工具栏 | 图标按钮：扫描成片库、自动匹配片源、添加｜开始追更、只检查、停止｜日志目录 |
| 标签栏 | 总览 — 追更清单 134 — 运行监控 — 运行历史 — 媒体库 — 来源 3 — 规则 1 — 任务；角标是真实条数 |
| 行右键菜单 | 追更清单：编辑… / 在资源管理器中显示 / 复制路径 / 从清单移除…（删除要二次确认，多一步防误触）。媒体库：打开文件 / 在资源管理器中显示 / 复制路径 / 加入追更清单。来源 / 规则：编辑… / 立即检查或测试 / 启用停用 / 删除…（内置的删不掉，项是灰的）。双击行 = 编辑（清单）或打开文件（媒体库） |
| 追更清单 | 每部剧：状态、名称、类型、片源、本地集数、源最新、开关 |
| 运行监控 | 总进度 + 当前条目 + 逐部结果（本地/源最新/新增集）+ 实时日志 |
| 运行历史 | 每轮的时间、摘要、成功/失败条目 |
| 媒体库 | 筛选行：搜索框（放大镜内嵌，有内容才出 ✕）+ 格式 / 状态 / 排序三个下拉；表格：剧名/季/本地/文件/时长/分辨率/状态/目录，点表头排序；"缺失文件""疑似重复"整行标色；页脚显示「索引 N 部 / M 个文件 · 缺失 K」与当前排序；双击打开、右键可打开所在目录或加入追更清单 |
| 来源 | 管理内容来源（内置柚子、野果、Telegram 三个，可停用不可删，也可新增）：名称/适配器/启用/状态/上次检查/说明/能力声明；「立即检查」按配置里的剧名或频道取一次内容，只写索引不动清单；**v1.6 起「检查历史」能看每次检查的流水**（时间/结果/取到/新增/手动或自动/说明，失败标红，只增不删） |
| 规则 | 规则列表 + 新建/编辑/启停/测试：条件为标题包含/不包含、扩展名、大小区间、来源，可 AND/OR；动作是建任务、目标目录、命名。内置"只输剧名自动找源"一条（无条件→全部匹配），不能删、只能停用，保证原有手感不变；**命名模板从 v0.5.0 起真正生效**（留空沿用原命名），输入框下方有即时校验提示；自定义规则目前只在「测试模式」验证，实际执行仍走原来的一轮追更 |
| 任务 | 每轮追更 = 一个「一轮」任务，每部剧 = 它下面的「条目」任务：状态/进度/开始时间/说明，失败红、需人工橙、完成绿；选中任一条可看「阶段事件」（检查中→下载→合并→完成，带序号）与「活动日志」（**v1.6 起可按级别/类型/关键词筛选，可导出、可清空**——清空前先自动导出留底）；「需要人工处理的文件」**v1.6 起是能动手的收尾对话框**：逐条给建议，确认完成后「一键落定」，需要把临时文件放回的必须你自己点；右上还有三个数据安全入口：「受管文件」「从备份恢复」「备份索引与清单」 |
| 底部状态栏 | 上次运行 · 已启用清单数 · 规则数 · 每日定时 · 进度文件 · 日志路径 |

---

## 命令行

源码运行时：

```powershell
python video_updater.py              # 检查并追更（计划任务跑的就是这条）
python video_updater.py --check      # 只检查有没有新集
python video_updater.py --item <id>  # 只处理某一条
python video_updater.py --init       # 扫描成片库生成清单
python video_updater.py --match      # 自动匹配片源
python video_updater.py --status     # 看清单和上次结果
python video_updater.py --purge-bin --check   # 只统计回收站能清多少
python video_updater.py --install-purge-task  # 注册每小时自动清回收站（需管理员一次）
python video_updater.py --backup     # 备份索引库与清单（不含媒体文件）
python video_updater.py --list-backups        # 列出已有备份
python video_updater.py --restore <备份文件>   # 从备份恢复索引库（先自动自保一份当前库）
python video_updater.py --managed    # 受管文件清单 + 磁盘对账（只列，不删文件）
python video_updater.py --forget-missing      # 把"文件已不在"的记录从清单摘掉
```

exe 版把命令挂在 `--engine` 后面，另有三条诊断命令：

```powershell
OMIYRA.exe --engine --status
OMIYRA.exe --engine --check
OMIYRA.exe --diag                    # 任务栏身份与各路径 → diag.txt
OMIYRA.exe --preflight               # 环境体检 → preflight.txt
OMIYRA.exe --inspect <目录>          # 数据摘要 → <目录>\inspect.json
```

---

## 目录结构

```
omiyra\
├─ app.py                  # 统一入口（GUI / --engine / --diag / --preflight / --inspect）
├─ gui.py                  # 界面 + 首启环境向导
├─ brand.py                # 品牌常量唯一来源
├─ updater_core.py         # 引擎：检查、下载、合并、垃圾回收
├─ video_updater.py        # 命令行入口
├─ engine\                 # fileops / verify / naming / paths / backup / managed / scheduler / rule_engine / preflight
├─ storage\  shared\  adapters\   # 索引库、契约、片源适配器
├─ assets\                 # omiyra.ico 与各尺寸图标（build_icon.py 生成）
├─ packaging\              # build_icon.py / version_info.txt / install.ps1 / uninstall.ps1 / brand_migrate.ps1
├─ tests\                  # 八套测试，287 项
├─ build_exe.ps1           # 一键打包（onedir，带版本资源）
├─ watchlist.json          # 追更清单（不进版本库）
├─ state.json / progress.json / runs.json / check_cache.json
├─ logs\                   # 每天一个日志 + 回收站清理清单
├─ backups\                # 索引库与清单的备份（最多 10 份，不进版本库）
├─ .work\                  # 临时件（自动清）
└─ dist\OMIYRA\            # 打包产物（OMIYRA.exe + _internal + assets）
```

---

## 文件安全（v0.5.0）

四条规矩，从 v0.5.0 起生效：

1. **不覆盖用户自己的文件**。程序维护一份「受管文件清单」（存索引库 `managed_file` 表），只有它自己写出或认领的文件才允许原地更新。目标同名但不在清单里 → 自动改名成 `剧名1-38_1.mp4` 并写日志，原文件一个字节都不动。
2. **下载/合并出来的文件都要过校验**。存在、非零、可读（头尾各读一块）、时长（合并两处、下载每集）、可选 SHA-256；结果写进 `file_record`。校验不过的下载直接报"第 N 集校验未通过"，不会当成成功。
3. **跨盘落位是"复制 → 校验 → 才删源"**。同盘仍是 `os.replace` 原子替换；跨盘先 `copyfile` 到 `.copying` 暂存、比大小、头尾读一遍，再替换、最后才删源文件，中途失败源文件保留。
4. **索引库能备份能恢复**。任务页右上「备份索引与清单」/「从备份恢复」，或 `--backup` / `--restore`。恢复前会把当前库另存一份。**注意：备份里没有媒体文件**——成片和素材几十 GB，位置由你定，请自己用资源管理器或同步盘处理。

命名的控制权在你手上：规则里的「命名模板」支持 `{source} {title} {filename} {date} {year} {month} {episodes}`，留空就沿用原来的命名（`剧名1-38.mp4`）。写错变量会有即时提示，不会静默失效。

---

## 常见问题

**Q：定时设了，重开又变回 9 点？**
v1.1 修了：以前引擎收尾写回配置时会把整份 `settings` 覆盖成进程启动时的旧值。现在引擎写回一律保留磁盘上的 `settings`（`save_config(keep_disk_settings=True)`）。
另外已有的每日任务是按最高权限建的，普通权限覆盖不了——现在设置时间失败会自动提权一次（弹一次 UAC），成功后就一直按新时间跑。
状态栏会同时显示「设置时间」和「任务实际时间」，两者不一致会直接写出来。

**Q：为什么回收站里还有东西？**
回收站受 Windows 保护，普通权限删不动。程序注册了一个「当前账号 + 最高权限」的后台任务每小时清一次非视频项；客户端启动和每轮结束也会踢它一下。**别的视频一律保留**，删除清单在 `logs\recycle_purge_*.log`。

**Q：Telegram 搜索只搜出一部？**
v1.2 修了：以前命中第一条就返回。现在按正文里的剧名分组，命中部剧就列多条候选，每条带集数区间和命中条数，自己挑。

**Q：合并后音画不同步？**
用 VideoMerger 的 concat 链路，两段时长基准要统一（见 VideoMerger 的 `ffmpeg-concat-avsync` 经验）；本工具只负责把「新集」喂给它并校验新片时长。

**Q：能追非短剧站吗？**
聚合影库里加片源即可（那边是声明式 spec）；本工具不用改。

**Q：数据会上传吗？**
不会。全部是本地 json + 本地文件。

**Q：任务页说「5 条失败待处理」，页脚又说「失败 8 行」，到底几个？**
两个口径都写在页脚里了：**一行 = 一次任务**，**一条 = 一个条目**。同一条目重试 2 次
就会多出几行，所以「8 行」去重后是「5 条」。总览卡、运行监控、任务页顶部报的都是
**条目数**（5 条），页脚右脚的「8 行」只描述历史任务行。

**Q：计划任务「上次结果」不是 0？**
- `0x3`（旧版本）：到了点发现**已经有一轮在跑**（比如你手动点了追更），于是跳过。
  这本来不算失败，旧版本却返回 3 让计划任务记成红叉；v1.14.2 起这种「并发跳过」
  按成功返回 0，日志里写「已有任务在跑…」。
- `0x1`：真的跑出错，打开 `logs\<日期>.log` 看「运行失败：」那一行。
- 任务本身是「当前账号 + 最高权限」，机器休眠/关机时不会补跑（计划任务默认如此）。

**Q：最大/最小成片字节数怎么填？**
「最小成片字节数」默认 5 MB，**下限 1 MB**（v1.14.2 起）：低于它的文件一律判坏片、
不替换旧成片，防止把半截损坏文件当成品。即使手改 `watchlist.json` 写回 1024，
运行时也会按 1 MB 兜底。

**Q：追更时开着 Telegram 下载器会不会失败？**
以前会（`open bolt: timeout`，会话库独占）。新版 `tgsearch.exe` 在会话库被占用时
自动改成只读快照继续搜（实测下载器开着时单条 5 秒左右），所以现在可以同时开。
真遇上失败，任务页说明列会写「Telegram 会话库被下载器占用（关掉下载器或稍后重试即可）」。

---

## 打包与安装

```powershell
pwsh -ExecutionPolicy Bypass -File build_exe.ps1        # 产物：dist\OMIYRA\（onedir，45 MB 上下）
pwsh -File packaging\install.ps1                        # 装到 %LOCALAPPDATA%\Programs\OMIYRA
```

打包要点（踩过的坑）：

- 用 `app.py` 作入口，`--engine` 转发到引擎；`--windowed` 无控制台，`stdout` 是 `None`，入口里接到 `devnull` 才不会 print 崩。
- **数据目录必须用 exe 所在目录**，不能用 `__file__`——打包后那是解包目录，写进去关掉就没了（`updater_core.FROZEN` / `TOOL_DIR`）。
- **onedir 不是 onefile**：onefile 每次启动都要解包，启动慢；onedir 的只读资源在 `core.RES_DIR`（`_internal`）。
- 子进程不能再用 `video_updater.py`，统一走 `core.engine_cmd()`：源码版 `pythonw video_updater.py …`，exe 版 `exe --engine …`；
  计划任务里写的是 `OMIYRA.exe --engine --quiet`（少了 `--engine` 会被当成"打开界面"，一跑就弹窗）。
- 每次 `build_exe.ps1` 都会重建 `dist\OMIYRA`，手工塞进去的数据会被清掉 → 安装器必须"先备份数据、装程序、再回填"。
- windowed exe 没有 stdout：诊断一律写文件（`diag.txt` / `preflight.txt` / `inspect.json`）。

---

## 装成 AI Agent 的 Skill

仓库根的 `SKILL.md` 是给 Agent（豆包 / Claude 等）看的操作手册：固定环境、常用命令表、代码结构要点、护栏（踩过的坑）、交付验证习惯。装上之后，你可以直接对 Agent 说「跑一次检查」「把这部加进追更」「改每天的追更时间」，它会照手册里的真实命令和约束去做。

两步装好：

1. 把 `SKILL.md` 放进 Agent 的 skills 目录，目录名用 `video-updater`：

   ```
   <Agent 配置目录>\.user_skills\video-updater\SKILL.md
   ```

   想让它同时带上工程代码（推荐），直接把整个仓库目录改名成 `video-updater` 放过去即可，`SKILL.md` 就在仓库根，两层合成一层。

2. 重开 Agent 客户端（skills 只在启动时加载），然后问一句「追更管家现在什么状态」验证。

**换机器必须先改 `SKILL.md` 的「固定环境」**：里面写的是当前这台机器的工程根、Python、`youzi-dl` / `VideoMerger` / `tgsearch` / `tdl` / ffmpeg 路径。改完再让 Agent 动手，否则它会照着旧路径找工具。

---

## 版本与发布

- 当前版本 **1.14.2**（`brand.py` 的 `VERSION` 是唯一来源，exe 资源里的
  `FileVersion` / `ProductVersion` 在 `packaging\version_info.txt`，两处一起改）。
- 版本线：`1.x.0` 是功能迭代，`1.x.y`（y>0）是只修口径/文案/护栏的补丁版。
- 每个版本一条 `CHANGELOG.md` 条目 + 一个 git tag（`v1.14.2`、`v1.14.0-list-trust` 这种语义 tag），
  Release 页面对应一条发布说明。
- Release 里固定挂两个资产：`OMIYRA.exe`（单文件版）和 `OMIYRA.exe.sha256`。
  校验：

  ```powershell
  Get-FileHash .\OMIYRA.exe -Algorithm SHA256 | Format-List
  Get-Content .\OMIYRA.exe.sha256
  ```

- 从源码复现这个版本：`git checkout v1.14.2` 后按「方式 C」打包，或按「方式 B」直接跑。

---

## 许可

个人自用作品，保留所有权利（见 `LICENSE.txt`）；随包与外部依赖的许可分别见
`THIRD_PARTY_LICENSES.md`。片源、下载内容请自行确认合法性。
