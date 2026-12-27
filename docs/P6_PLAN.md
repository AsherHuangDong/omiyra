# P6 发布方案（待拍板）

版本：V1.0（草案）  
日期：2026-12-27  
状态：**方案，未执行**。本文件只回答"怎么做、为什么、怎么验证"，不改任何代码。  
对应文档：`IMPLEMENTATION_PLAN` §7（T6.1–T6.5）、`08` §4（发布门槛八条）、`01`（品牌规范）。

---

## 0. 你只需要回三个选择

| 编号 | 决策点 | 我的推荐 | 代价 |
|---|---|---|---|
| A | 品牌替换范围 | **A-1**：可见名称全改 OMIYRA，任务栏身份（AUMID）不动 | 任务栏固定项、每日计划任务都不丢 |
| B | 安装包形态 | **B-1**：PyInstaller onedir + 自写安装器（免管理员） | 无新依赖；不是"标准 setup.exe 向导" |
| C | 数据目录 | **C-1**：程序与数据同目录，装到 `%LOCALAPPDATA%\Programs\OMIYRA` | 代码零改动、无需迁移 |

三者可以独立选。若全按推荐，P6 分 7 个工作包、预计一次交付；若选 A-2 / B-2 / C-2，各自多一天且需要你做 1 次手动操作（见各节"需要你做什么"）。

---

## 1. 实测现状（本轮只读核查，未改任何文件）

| 事实 | 证据 |
|---|---|
| 旧名在源码里共 **22 处 / 7 个文件** | `app.py` 3、`build_exe.ps1` 2、`scheduler.py` 1、`gui.py` 5、`install_daily_task.ps1` 6、`updater_core.py` 3、`video_updater.py` 2 |
| 品牌常量两处 | `gui.py:39 APP_TITLE`、`gui.py:40 TASK_NAME`（都等于"视频追更管家"） |
| 计划任务两条，均在册 | `视频追更管家`（每日 09:00，Ready）、`视频追更管家-回收站自动清理`（每小时，Ready）；清理任务名硬编码在 `updater_core.py:3619 PURGE_TASK_NAME` |
| 任务栏**已固定**，桌面快捷方式已存在 | `%APPDATA%\...\User Pinned\TaskBar\视频追更管家.lnk` 实测存在；桌面 `视频追更管家.lnk` 存在；开始菜单项不存在 |
| 任务栏身份 AUMID = `HuangDong.VideoUpdater` | `install_daily_task.ps1` 第 16 行；由 `set_shortcut_aumid.py` 写入 .lnk |
| **当前真机跑的是源码，不是 exe** | 计划任务动作 = `pythonw.exe "video_updater.py" --quiet` |
| exe 版数据写在 exe 旁边 | `TOOL_DIR`（`updater_core.py:237`）= 冻结时 exe 目录 / 否则脚本目录；`dist\` 里已有一份 1 KB 的 `watchlist.json` |
| **`icon.ico` 其实是 PNG** | 文件头 `89 50 4E 47`，Pillow 读出 `PNG 1254×1254 RGB`（无 alpha）。真正 ICO 头应为 `00 00 01 00` |
| 图标来源不合规 | `01` §6 明确要求"不应将带白色展示背景的效果图直接当作透明图标源文件"，而这张 1254 方图正是无透明通道的效果图 |
| Inno Setup **未安装** | `C:\Program Files (x86)\Inno Setup 6\ISCC.exe`、`C:\Program Files\Inno Setup 6\ISCC.exe` 均 False；PATH 无 `iscc` |
| MSIX 打包器**在**，但没有签名条件 | Windows SDK 10.0.26100 有 `makeappx.exe`（x64/arm64/x86）；`signtool` 不在 PATH；`Cert:\CurrentUser\My` 下**没有任何代码签名证书** |
| PyInstaller 可用 | `6.18.0`；`dist\视频追更管家.exe` 21.4 MB 曾成功产出 |
| Pillow 可用 | `from PIL import Image` 正常，能直接生成多尺寸 ICO，不必新增依赖 |

结论：品牌替换是"小改动、大可见"；安装包是"真需要选型"；数据目录是"现在正好能零成本解决"。

---

## 2. 决策点 A：品牌替换范围

### 2.1 三个选项

| | A-1（推荐） | A-2 | A-3 |
|---|---|---|---|
| 窗口标题 / 关于页 / 任务页文案 | 改 OMIYRA | 改 | 改 |
| exe 文件名、安装目录、开始菜单、桌面快捷方式 | 改 OMIYRA | 改 | 不改 |
| 计划任务名 | 改 `OMIYRA` + `OMIYRA-回收站自动清理` | 改 | 不改 |
| AUMID | **保留 `HuangDong.VideoUpdater`** | 改 `OMIYRA.Desktop` | 不改 |
| 旧的 `视频追更管家.lnk`（桌面 + 任务栏） | 原地升级：文件名保留、目标换成新 exe、图标换新 | 新建 `OMIYRA.lnk`，旧的删掉 | 不动 |
| 用户要重新固定任务栏？ | **不用** | **要，手动**（Windows 的 pin 信息加密存储，脚本无法重建） | 不用 |
| 固定项标签显示旧名？ | 会（锁定时记的名字不会自动刷新） | 不会 | 会 |

**为什么推荐 A-1**：AUMID 是用户永远看不见的内部字符串，改它唯一收益是"代码干净"，代价却是你必须手动把任务栏图标取消固定再重新固定——而这一条正是你在 P1–P5 反复交代"不能因代码修改而改动入口"。计划任务名照改（迁移脚本删旧建新，成本低、可回滚）。

如果你更在意"彻底干净、标签也是新名"，那就选 A-2，我接受"你需要点三下鼠标重固定"这件事。

### 2.2 替换清单（A-1 口径）

| 位置 | 现状 | 改为 | 说明 |
|---|---|---|---|
| `gui.py:39` `APP_TITLE` | 视频追更管家 | `己间 OMIYRA` | 窗口标题、关于页取这一处 |
| `gui.py:40` `TASK_NAME` | 视频追更管家 | `OMIYRA` | 每日任务名 |
| `updater_core.py:3619` `PURGE_TASK_NAME` | 视频追更管家-回收站自动清理 | `OMIYRA-回收站自动清理` | 每小时任务名 |
| `app.py` ×3、`scheduler.py` ×1、`video_updater.py` ×2 | 文案/日志里的旧名 | 己间 OMIYRA / OMIYRA | 只改人对外的字符串，不动函数名 |
| `build_exe.ps1` ×2 | `--name 视频追更管家`、`dist\视频追更管家.exe` | `OMIYRA` | 同时改为 **onedir + 版本信息**（见 B-1） |
| `install_daily_task.ps1` ×6 | lnk 名、任务名、描述 | 新名 | 该脚本由安装器调用或整体被取代 |
| `set_shortcut_aumid.py` | AUMID 常量 | 不改 | A-1 的核心 |
| `icon.ico` | PNG 冒充 | 重新生成的多尺寸 ICO | 见 W2 |
| `README.md` | 旧名 | 加"已更名"说明 + 新名 | 历史文档不改写，只加注 |

不改：`docs/` 历史记录里的旧名（那是变更史，改了反而失真）、代码里的函数名/变量名、`library.db` 里的数据。

### 2.3 迁移脚本要满足的四条

1. 先 `schtasks /Query /TN OMIYRA` 判断新任务是否已存在，存在就不重复建；
2. 建新任务成功后才删旧任务；删失败则**保留旧任务**并提示（宁可重复不可丢失），重复运行由 `.running.lock` 兜底；
3. 桌面/任务栏快捷方式**原地改属性**（`WScript.Shell` 打开 .lnk 改 TargetPath/IconLocation/Description 再 Save），不删文件；
4. 全程打印做了什么，可 `-WhatIf` 干跑。

---

## 3. 决策点 B：安装包形态

### 3.1 三个选项

| | B-1（推荐） | B-2 | B-3 |
|---|---|---|---|
| 形态 | PyInstaller **onedir** + 自写 `install.ps1` / `uninstall.ps1` | Inno Setup 6 产出 `OMIYRA-Setup-x.y.z.exe` | MSIX 包（`makeappx` + `signtool`） |
| 新依赖 | 无 | 需装 Inno Setup 6（联网 + 管理员 1 次） | 需代码签名证书（没有） |
| 安装权限 | 用户级，**免管理员** | 通常需管理员（写 Program Files） | 需签名证书受信 |
| 控制面板卸载 | 写 `HKCU\...\Uninstall\OMIYRA` 即显示 | 原生 | 原生 |
| 升级 | 覆盖式（先停进程、后替换） | 原生 | 原生 |
| 卸载残留 | 自己保证（数据目录保留策略写在脚本里） | 自己保证 | 包内文件只读 → **数据必须外置**，与 C-1 冲突 |
| 风险 | 没有"标准安装向导"观感 | 污染系统较少，但多一个工具链 | 自签名证书在用户机器上会弹"不受信任"，安装体验最差 |

**为什么推荐 B-1**：三件事都成立——零新依赖（离线可重建）、免管理员（不用你每次以管理员身份跑）、和现有 `build_exe.ps1` 同源（差异只有一会话的工作量）。B-2 的价值主要是"看起来正式"，可以在 B-1 稳定后再包一层 Inno，代码不用再动。

**为什么否决 B-3**：本机无签名证书；MSIX 要求包内文件只读，而当前数据模型是"数据写在程序旁边"（`TOOL_DIR`），要上 MSIX 就必须先做 C-2，等于为选型付出两倍改造。

选 B-1 时我会顺带做两件小事，它们决定"像不像正式软件"：
- `--version-file`：exe 属性里写产品名/版本/公司/版权，任务管理器与属性页能看到；
- 目录内附带 `LICENSE.txt`、`CHANGELOG.md`、`README.txt`（T6.4 的产物）。

### 3.2 最小实验（选定后第一步就做，30 分钟）

| 实验 | 通过标准 |
|---|---|
| E1 onedir 构建 | `dist\OMIYRA\OMIYRA.exe` 产出；双击能开窗口；冷启动 ≤ 3 s（onefile 版是 21 MB 自解包，通常 3–8 s） |
| E2 数据落位 | exe 运行后在**自身目录**生成/读取 `watchlist.json`，不写进 `_MEIPASS` |
| E3 计划任务 | 以 `OMIYRA.exe --quiet` 注册任务能跑完一轮，退出码 0，日志有落 |
| E4 免管理员卸载 | 卸载后目录里只剩数据文件，注册表项清掉 |
| （仅 B-2）E5 | `ISCC.exe` 能编出 setup.exe，装到干净用户目录后能启动 |

E1 若不达标（onedir 仍慢），退回 onefile，其余不变。

---

## 4. 决策点 C：数据目录

### 4.1 三个选项

| | C-1（推荐） | C-2 | C-3 |
|---|---|---|---|
| 程序 | `%LOCALAPPDATA%\Programs\OMIYRA` | 同上 | 用户自选便携目录 |
| 数据（`watchlist.json`/`state.json`/`logs`/`library.db`/`backups`） | 与程序同目录 | `%LOCALAPPDATA%\OMIYRA` | 与程序同目录 |
| 代码改动 | **0 行**（`TOOL_DIR` 已是"exe 旁边"） | `updater_core.py` 加 `OMIYRA_HOME` 解析 + 安装器注入，约 20 行 + 测试 | 0 行 |
| 备份/迁移 | 无需（安装器把旧数据复制进来） | 需一次性迁移 + 校验 | 无需 |
| 卸载 | 卸载**保留**数据目录，需要时才 `-PurgeData` | 天然分离 | 保留 |
| 风险 | 用户看不到数据在哪（文档要写清路径） | 两处路径，排查时容易找错地方 | 无更新机制 |

**为什么推荐 C-1**：`%LOCALAPPDATA%\Programs` 是用户可写目录，与现有"数据写在程序旁边"的模型完全兼容，一行代码都不用改；同时它是标准的用户级安装位置，卸载/升级都在一个可控目录里。C-2 是"更专业"的做法，但会引入"程序和数据分居 + 迁移脚本 + 找不到文件"三类新问题，在只有一个用户（你）的软件上收益不明显。

无论选哪个，**安装器第一次运行必须做这件事**：探测旧数据并"复制导入"而不是"搬移"。
- 探测点：`<仓库目录>\watchlist.json`、`dist\watchlist.json`、`%LOCALAPPDATA%\Programs\OMIYRA\watchlist.json`（已存在则视为升级，跳过导入）；
- 导入内容：`watchlist.json`、`state.json`、`library.db`、`backups\`；**不复制任何媒体文件**；
- 导入后校验：条目数、`rev` 值、`library.db` 的 `schema_version` 三者与源一致才报成功；不一致就保留源文件并报错，不硬覆盖。

---

## 5. P6 工作包（每包一次提交 + 一次汇报）

| 包 | 内容 | 主要文件 | 验证 |
|---|---|---|---|
| **W1 品牌常量与文案** | A 节清单里的源码 22 处 + 常量；迁移脚本 `migrate_brand.ps1` | `gui.py`、`app.py`、`scheduler.py`、`updater_core.py`、`video_updater.py`、`install_daily_task.ps1` | 八套测试全过；`--tab` 各页标题截图；`schtasks /Query` 只剩新名 |
| **W2 图标** | 用 Pillow 从现有 1254 方图生成多尺寸 ICO（16/24/32/48/64/128/256），去白底转 alpha；命名 `omiyra.ico` | 新增 `assets\omiyra.ico`、`build_icon.py` | ICO 头校验 `00 00 01 00`、7 档尺寸齐全；资源管理器"大图标/小图标"两档肉眼可辨；快捷方式图标不再空白 |
| **W3 构建脚本** | `build_exe.ps1` 改 onedir + `--version-file` + 复制 `assets/` | `build_exe.ps1`、新增 `version_info.txt` | E1–E2 通过；exe 属性页显示产品名/版本 |
| **W4 安装器** | `install.ps1`（用户级、快捷方式、卸载注册表、旧数据导入、计划任务）与 `uninstall.ps1`（默认保留数据） | 新增 `packaging\install.ps1`、`packaging\uninstall.ps1` | 干净目录首装→启动→卸载→残留检查 |
| **W5 首次启动向导**（T6.3） | 成片目录、素材目录、外部工具三路自检（ffmpeg/ffprobe、tdl、tgsearch、youzi、VideoMerger）；缺哪个就指路，不阻断启动 | `gui.py` 新增向导页、`engine/preflight.py`（新） | 故意改错一个工具路径 → 向导报"缺 X"且主界面仍能开 |
| **W6 文档**（T6.4） | `USER_GUIDE.md`、`DEVELOPMENT.md`、`CHANGELOG.md`、`THIRD_PARTY_LICENSES.md`（PyInstaller/Pillow 及运行时依赖）+ `LICENSE.txt` | `docs/` + 仓库根 | 文档里每条命令都能照抄跑通 |
| **W7 发布检查**（T6.5） | 08 §4 八条逐条取证据，写成 `docs/RELEASE_CHECKLIST.md` | `docs/` | 见下节 |

依赖顺序：W1→W2 可并行；W3 依赖 W2；W4 依赖 W3；W5 独立（但要 W3 才能测 exe）；W6/W7 最后。

### 5.1 08 §4 八条的取证方式

| 门槛 | 证据 |
|---|---|
| P0 验收用例通过 | 八套测试逐条输出（287 项） |
| 无高危文件丢失/覆盖 | P5 的 U/M/X 组 + 真机四次合并记录复用 |
| 无阻断启动缺陷 | 干净目录安装后三次冷启动成功 |
| 迁移与备份恢复已测 | 安装器导入前后条目数/rev/schema 三值比对 + `--restore` 实跑 |
| 关键路径有自动化测试 | 测试清单映射表（08 §3） |
| Windows 干净环境安装启动通过 | **需一台干净环境**：可选（a）新建 Windows 沙盒/虚拟机；（b）新建一个本地用户账号安装。两者都要你配合，我会写清步骤 |
| 第三方依赖许可证清单 | `THIRD_PARTY_LICENSES.md` 逐包列出 |
| 用户文档与功能一致 | 手册里每条操作对着实机点一遍并截图 |

"干净环境"这条我无法自己造（没有虚拟机管理权限，也不该动你的系统账号），到 W7 时会给你一份 10 步操作单，你在沙盒里点一遍即可。

---

## 6. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 计划任务删旧建新失败 | 两条都跑 / 都不跑 | 先建后删；失败保留旧的；`.running.lock` 防并发；迁移脚本可 `-WhatIf` |
| 任务栏固定项失效 | 你要手动重固定 | A-1 不动 AUMID，只原地改 .lnk 属性 |
| 安装后找不到旧数据 | 追更清单"消失" | 安装器复制导入 + 三值校验；失败保留源；`--import-from` 可手动重跑 |
| 用户级安装无法注册 `/RL HIGHEST` 任务 | 回收站清理静默失效 | 安装器检测是否管理员：非管理员则注册普通任务并**明确提示**"回收站清理需管理员重跑一次 install-task.ps1"；不假装成功 |
| exe 被杀软误报 | 无法启动 | onedir 比 onefile 误报率低；不打包 UPX；文档给排除指引 |
| 图标仍不达标 | 品牌交付不合格 | W2 用真 ICO + 7 档校验；若现有 1254 方图不适合，就退回"纯几何符号"重画，不硬用效果图 |

---

## 7. 需要你拍板的 5 项

1. **A 选哪个**（推荐 A-1）。
2. **B 选哪个**（推荐 B-1）。若选 B-2，请允许我联网下载并静默安装 Inno Setup 6（需管理员一次）。
3. **C 选哪个**（推荐 C-1）。
4. **版本号**：P6 交付打 `v0.6.0`（延续现有节奏）还是 `v1.0.0`（首个对外版本，我倾向这个）。
5. **W7 干净环境**：用 Windows 沙盒，还是新建一个本地测试账号？（两者都需你操作，我出步骤单）

回一句话就行，例如"全按推荐，版本 1.0.0，沙盒"。收到后我从 W1 开始，按现有纪律一包一汇报。
