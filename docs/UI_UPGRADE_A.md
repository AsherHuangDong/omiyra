# UI 升级 A 方案 · 渐进式换皮（v1.2.0-ui）

> 本文是「保留现有结构、只换样式层」这一路线的正式方案与落地记录。
> 对应 PRD §11「界面与交互」与 `04-UX与界面设计规范.md` 的视觉口径。
> 读者：后续接手界面的开发 Agent / 评审人。

> **注意：v1.8.0 起，本文第二节的视觉口径已过期。**
> 颜色令牌整体改为简约深蓝（`DEEP #17233B`、`BRAND #2A4C86`、`CANVAS #EEF1F6`、
> `OK #3C6188`＝蓝即正常），版式也按设计稿重排：品牌带双行 + 右侧每日/状态/关于/设置、
> 通栏白底图标工具栏、**自绘**下划线标签栏 + 数量角标（`ui/tabs.py`，不再用 ttk.Notebook 的块状标签）、
> 表头无底色、每页页脚索引条、媒体库独立筛选行。
> 现行令牌以 `ui/theme.py` 为唯一来源，逐版本改动见 `CHANGELOG.md` 的 v1.7.0 / v1.8.0。
> 本文其余章节（路线选择、红线、必须保留项、验收纪律）仍然有效。

## 一、方向与边界

用户已确认的口径：

- 品牌：**己间 OMIYRA**；口号「让数字，拥有自己的位置。」（英文辅助 `A SPACE OF YOUR OWN.`）
- 风格：极简、现代、克制、清晰、有秩序；主色深绿，背景暖灰/米白；中文优先、英文辅助。
- 路线 **A：渐进式换皮** —— 不推倒重做，保留功能、交互习惯与技术架构，只换样式层。

必须保留（红线）：

| 保留项 | 说明 |
| --- | --- |
| 顶部标签导航 | 七页：追更清单 / 运行监控 / 运行历史 / 媒体库 / 来源 / 规则 / 任务；**禁止改左侧导航、禁止增删或调序**（`poll` 里有 `nb.index("current") == 2` 的硬编码） |
| 目录配置方式 | 成片目录、素材目录两个输入框 + 「选择」 |
| 媒体库操作 | 扫描成片库、自动匹配片源、添加、编辑、删除 |
| 追更执行 | 开始追更、只检查、停止 |
| 系统工具 | 日志目录、每日定时、设置、关于 |
| 主区域 | 逐部结果表、实时日志、底部状态栏 |
| 业务层 | 数据库结构、下载执行器、调度机制、规则引擎一律不动 |

不做（本轮明确排除）：换 GUI 框架、重写业务逻辑、改数据库、删功能、虚构未实现功能、
改定时检查机制、顺手做来源级周期检查/自动更新、引入新依赖。

## 二、设计令牌（`ui/theme.py`）

颜色

| 令牌 | 值 | 用途 |
| --- | --- | --- |
| `BRAND` | `#1F3A32` | 主色：主按钮、选中标签文字、进度条填充 |
| `BRAND_HOVER` / `BRAND_PRESS` | `#2A4E42` / `#17302A` | 主按钮悬停/按下 |
| `BRAND_SOFT` | `#E7EDE8` | 表格选中行、无边框按钮悬停底 |
| `CANVAS` | `#F7F6F2` | 页面底（暖灰） |
| `SURFACE` | `#FFFFFF` | 卡片、表格、文本区 |
| `SURFACE_ALT` | `#F4F2EC` | 表头 |
| `STATUS_BAR` | `#F1EFE9` | 底部状态栏 |
| `LINE` / `LINE_STRONG` | `#E3E1DA` / `#CFCCC3` | 分隔线、卡片边框、输入框边 |
| `INK` / `INK_MID` / `INK_DIM` | `#1B1D1B` / `#5A605A` / `#767B74` | 正文 / 次级 / 提示 |
| `OK` / `WARN` / `DANGER` | `#2F6B4F` / `#B26B14` / `#A33A32` | 状态语义色 |

字号（pt）：H1 15 / H2 11 / BODY 10 / SMALL 9。
度量：`page_pad=16`、`gap=12`、`gap_inline=8`、`row_h=28`（表格行高）、`field_h=26`。

尺寸统一走 `px(parent, n)`：按当前 Tk 缩放比把逻辑像素换算成物理像素，
本机 96dpi 下 `tk scaling=1.3333`，即 1 逻辑像素 ≈ 1.33 物理像素。

样式名（`apply()` 一次配好，业务代码只引用名字）：

- 文本：`Title` / `Sub` / `Hint` / `Meta` / `Badge` / `Name`（H2 加粗）
- 按钮：`TButton`（默认＝次按钮：白底 1px 边框）、`Accent.TButton`（主操作，深绿）、
  `Stop.TButton`（白底红字红边）、`Ghost.TButton`（透明底）、`HeadG.TButton`（白底无边框，品牌条专用）
- 输入：`TEntry`、`TCombobox`（含下拉面板配色）、`TSpinbox`
- 容器：`Treeview`（rowheight 28、选中 `BRAND_SOFT`）、`Treeview.Heading`（`SURFACE_ALT`、9pt 加粗）、
  `TNotebook` + `Tab`（未选 `#EAE7DE` / 选中 `CANVAS` + `BRAND` 文字加粗）、
  `TScrollbar`（细杆 arrowsize=13、width=11）
- 进度条：`Brand.Horizontal.TProgressbar`（thickness=10）、`Thin.Horizontal.TProgressbar`（thickness=8）

主题：**vista → clam**。vista 由系统原生绘制，`configure(background=…)` 对按钮/进度条/表头无效，
深绿根本画不出来；clam 全部可着色，代价是滚动条是方块外观（已手调细杆）与
`ttk.LabelFrame` 标题压边框（改用自绘 `section()`）。

## 三、可复用组件（`ui/widgets.py`）

| API | 用途 |
| --- | --- |
| `section(parent, title=None, padding=None) -> (box, body)` | 带 1px 暖灰边的区块；`title=None` 时只留边框（整页只有一张表用，避免标题重复） |
| `hairline(parent, pady)` | 1px 分割线（ttk Separator 在 clam 下高度不可控） |
| `group_sep(parent, padx)` | 工具栏功能组之间的竖线 |
| `empty_state(parent, title, subtitle, icon, height, bg)` | 空状态：品牌角线 + 一句主文案 + 一句次文案；`bg` 用来贴合所在容器底色 |
| `brand_label(parent, size)` | 品牌 PNG 缩放标记（素材缺失返回 None，不报错） |
| `paint_tree_tags(tree)` | 按 `STATUS_BG` / `STATUS_FG` 配好 `ok/warn/bad/skip_row` 等行 tag |
| `configure_columns(tree, spec, stretch)` | 批量设列宽与拉伸 |

## 四、主窗口五区布局

```
┌ head（通栏白底 + 下 1px LINE）────────────────────────────────┐
│ [Logo32] 己间 OMIYRA  让数字，拥有自己的位置。 A SPACE OF YOUR OWN.   ○ 空闲  关于 设置 │
├ paths（两列等宽 uniform）─────────────────────────────────────┤
│ （v1.7 起这条目录行已撤掉：目录与每日检查收进右上「设置」）          │
├ toolbar（三组，竖线分隔；低频两个靠右）───────────────────────┤
│ 扫描成片库 自动匹配片源 │ 添加 │ 开始追更 只检查   日志目录          │
├ nb（七标签）──────────────────────────────────────────────────┤
│ [追更清单][运行监控][运行历史][媒体库][来源][规则][任务]            │
│   └ 页面内容：卡片 section + 表格 + 空态浮层                      │
├ statusbar（通栏暖灰，左右两段）────────────────────────────────┤
│ 上次 2026-12-27 18:54 · 检查 8 部，更新 0 部  清单 8/8 · 规则 1 …  日志 C:\…\logs │
└──────────────────────────────────────────────────────────────┘
```

窗口 1180×820、最小 1000×660（逻辑像素），启动居中到屏幕。

## 五、五个改造包与落地记录

| 包 | 范围 | 提交 | 验证 |
| --- | --- | --- | --- |
| T1 | 主题地基 + 主窗口五区骨架 + 状态栏两段 | `9641b31` | `.work/test_t1_ui.py` 6 项 |
| T2 | 运行监控页：卡片、空态、行着色、日志行距、进度条厚度 | `b4f43df` | `.work/test_t2_ui.py` 8 项 |
| T3 | 其余六页：表格进 section、空态、tag 换令牌、页脚可见性 | `b916ba0` | `.work/test_t3_ui.py` 8 项 |
| T4 | 九个对话框：底色、主次按钮、卡片、空态、裁切修复 | `6c801d2` | `.work/test_t4_ui.py` 25 项 |
| T5 | 收口：全量测试、重打包、安装版验证、文档与版本 | （本包） | 九套 294 项 + 四套契约 |

### T1 要点
`_build_style` 收敛成 4 行委托 `ui_theme.apply()`；`_build_ui` 重排五区；
品牌条「关于/设置」用 `HeadG.TButton`（白底无边框），因为 `Ghost` 在半透明底上会露灰斑；
运行监控页三个 `LabelFrame` 换 `section()`。状态栏文案压到一行放得下（9pt 下过长会被截）。

### T2 要点
`_toggle_overlay(widget, show)` 用 `place` 把空态叠在表格/日志上，先查 `place_info()` 保证幂等
（800ms 轮询会反复调用，不幂等会闪）。结果区行着色改为「底色表状态、文字保持 INK」：
已更新浅绿、有新集浅橙、失败红字、跳过浅黄；**`ok`（已最新）不挂 tag**，免得整屏染色。
`Thin.Horizontal.TProgressbar` 厚度 6→8：clam 在 6 时 bar 元素被压成 0 高，
"已完成"状态只剩灰槽（用 `.work/probe_pb.py` 做了 A/B/C/D 四组对照取证）。

### T3 要点
六页统一「整页只有一张表用无标题 section」；tag 色全部换令牌；八处空态浮层由各页刷新函数显隐；
任务页「取消这轮」用 `Stop.TButton`；历史页明细从 `LabelFrame + 手写 #fbfbfd` 换 `section + text_widget`。
修掉两个真实问题：① 任务/媒体库/来源/规则四页的页脚提示被压成 1px（在 expand 容器之后 pack），
改 `side="bottom"` 且放在 expand 之前，实测恢复 21px；② 任务页「已完成」整屏染绿看不出待处理项，删掉该 tag。

### T4 要点
`ui_theme.style_dialog(win)` 给九个 Toplevel 套 CANVAS 底；ttk 控件早已跟随 `apply()`，
图标交给 `transient()` 继承父窗口。主操作一律 `Accent.TButton` 且贴最右、取消在其左。
`SettingsDialog` 两个 LabelFrame 换 `section()`，错误提示改 `DANGER`；`WelcomeWizard` 缺失项用 `DANGER`、
去掉整屏绿字；`RuleTestDialog` 输出区换 `text_widget`，窗口 720→820 宽（来源下拉原被切到窗口外）。
`SmartAddDialog` 空表格加空态（叠在表格上，`bg=SURFACE`，搜索开始即隐藏）。
顺手修三个裁切 bug：ItemDialog（580 高装不下 16 行，footer 被裁）、RuleDialog（同）、
SmartAddDialog（表格 expand 先 pack，footer 拿 0 像素）——footer 一律移到底部先 pack。

## 六、踩过的坑（后续接手必读）

1. **Tk pack 顺序**：先 pack 的 `fill=both / expand=True` 容器吃掉整个 cavity，后 pack 的兄弟拿 0 像素。
   规则：固定侧（right/bottom）先 pack，弹性侧后 pack；底部页脚/状态栏一律 `side="bottom"` 且在 expand 之前。
   这个坑在 T1、T3、T4 各踩一次（工具栏右侧按钮 1px、状态栏右侧消失、页脚 1px、对话框 footer 被裁）。
2. **ttk 不支持圆角**；clam 滚动条是方块外观（已调细杆，不做图片方案）。
3. **`ttk.LabelFrame` 在 clam 下标题压边框**，`labelmargins` 不可靠 —— 一律用 `section()`。
4. **`configure(background=…)` 对 vista 按钮/进度条/表头无效** —— 这是切 clam 的唯一原因。
5. **`tk.PhotoImage` 只能读 GIF/PNG/PPM**，缩放只有整数倍 `subsample()`；本机无 PIL 运行依赖，
   品牌图标走 1024 PNG + `subsample` 到目标尺寸。
6. **pythonw 跑自写诊断脚本会静默失败**（不落日志）—— 诊断一律用 `python.exe`。
7. **截图只能用 PrintWindow**（`.work/shot_window.py`），本机 CU 绑不上 pythonw 窗口；
   PrintWindow 的选中行高亮偶尔看起来像覆盖两行，`bbox` 实测每行 28px、selection 仅一条，属截图伪影。

## 七、验证方式（可复跑）

```powershell
$py='C:\Users\黄东\AppData\Local\Programs\Python\Python312\python.exe'
& $py .work\test_t1_ui.py     # 6 项
& $py .work\test_t2_ui.py     # 8 项
& $py .work\test_t3_ui.py     # 8 项
& $py .work\test_t4_ui.py     # 25 项
& $py .work\test_p7_ui.py     # 10 项（P7 既有关）
Get-ChildItem tests\*.py | ForEach-Object { & $py $_.FullName }   # 九套 294 项
```

截图（改完必看真图，不能只看断言）：

```powershell
Start-Process pythonw -ArgumentList @('gui.py','--tab','monitor') -WorkingDirectory $root
Start-Sleep 8
& $py .work\shot_window.py "己间 OMIYRA" .work\shot.png
# 对话框：gui.py --settings / --about / --wizard
# 其余：python .work\probe_item.py <item|source|rule|ruletest|ask|smartadd>
```

## 八、仍未做（下一轮，需用户确认）

UI 之外的功能缺口（见 `GAP_ANALYSIS.md` 与 PRD 差异清单）：总览页、来源级周期检查
`check_interval_seconds`、来源检查历史只留最近一次、规则「匹配即创建任务」未接执行链、
活动日志过滤、媒体库列头排序、媒体库单扫描目录、任务记录清理入口、任务「打开保存目录」、
任务表速度/大小列、设置页「日志/数据」组、版本更新机制、品牌启动页。

视觉上仍可继续打磨（本轮刻意不做，避免超出「主窗口视觉升级」的交付边界）：
表格斑马纹、状态栏分色、标签页图标、深色模式。
