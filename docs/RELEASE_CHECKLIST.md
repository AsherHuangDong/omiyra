# 发布门槛检查（v1.0.0）

依据 `docs/08-测试计划与验收标准.md` §4 的八条门槛逐条取证。**只有本表全部为"通过"才算可发布**；
任何一条"未验"都必须写明原因和补验方式，不允许用"应该没问题"替代。

取证环境：Windows 11（本机 `DESKTOP-A5EM7D2`），Python 3.12，v1.0.0 构建（`dist\OMIYRA\`，45.5 MB）。
检查日期：2026-12-27。

| # | 门槛 | 结论 | 证据 |
| --- | --- | --- | --- |
| 1 | P0 用例全部通过 | 通过 | 八套测试共 287 项、失败 0（命令与输出见 §1） |
| 2 | 无高危文件丢失 | 通过 | 安装/卸载全程只用复制与显式删除；卸载默认保留清单、索引、备份、日志（§3 实测目录清单）；`D:\tools\moltbot\tmp\omiyra-data-*` 为安装前快照 |
| 3 | 无阻断启动的问题 | 通过 | 源码版与 exe 版均能开窗（标题「己间 OMIYRA」）；缺 ffmpeg 时向导标红但主界面照常开（§2 截图） |
| 4 | 数据迁移与备份恢复已测 | 通过 | 首装导入 134 条 + `--inspect` 三值比对一致（items 134 / rev 8 / schema 4）；覆盖安装走"备份→装程序→回填"并在 §3 复验条目数不变 |
| 5 | 关键路径有自动化测试 | 通过 | 合并写回（P0/P4 套）、文件替换与校验（P5 套 81 项）、任务状态机（P4 套 51 项）、迁移（P2 套 25 项） |
| 6 | 干净 Windows 上可安装并启动 | **部分通过（需真机复核）** | 本机以全新目录 + 零数据模拟干净机：`-InstallDir <空目录> -NoImport -SkipTasks -SkipShortcuts` → 启动即弹环境检查，8 项全绿，写 `watchlist.json`（§2）。**真·另一台 Windows（沙盒或新本地账号）仍需用户按 §5 操作单验一遍** |
| 7 | 许可证清单完整 | 通过 | `THIRD_PARTY_LICENSES.md` 覆盖随包内容（Python / Tcl-Tk / PyInstaller bootloader / 本项目）；外部工具（ffmpeg、tdl、VideoMerger、聚合影库）明确"不随包分发、许可见各自声明" |
| 8 | 文档与功能一致 | 通过 | `USER_GUIDE.md`、`DEVELOPMENT.md`、`README.txt`、`CHANGELOG.md` 与本版实际行为逐条核对；CLI 六个分支（`--engine/--diag/--preflight/--inspect/--set-aumid/--wizard`）在文档中均有说明 |

## 1. 测试（八套 / 287 项）

```
python tests\test_phase01.py          共 27 项，失败 0 项 / 全部通过
python tests\test_seg_cache.py        共 15 项，失败 0 项
python tests\test_repository.py       共 31 项，失败 0 项 / 全部通过
python tests\test_p2_migration.py     共 25 项，失败 0 项 / 全部通过
python tests\test_p3_sources_rules.py 共 53 项，失败 0 项 / 全部通过
python tests\test_p4_tasks.py         共 51 项，失败 0 项
python tests\test_p4_engine_wiring.py 共  4 项，失败 0 项
python tests\test_p5_files.py         共 81 项，失败 0 项
```

## 2. 启动与向导

- exe 冷启动约 0.7 s，窗口标题 `己间 OMIYRA`，七个标签齐全（截图 `.work\shot_p6_installed.png`）。
- 把 `settings.ffmpeg` 指到一个不存在的路径后重开：向导该行红字「缺（必需）」+ 行尾"在「设置」里填 ffmpeg.exe 的完整路径"，
  底部结论「环境检查：1 项没找到 —— ffmpeg（其中必需项缺失，追更会跑不起来）」；**主界面仍正常打开**
  （截图 `.work\shot_p6_wizard_bad.png` / `.work\shot_p6_main_bad.png`）。验证后配置已还原（items 134 / rev 8）。
- 干净目录（零数据）启动：向导 8 项全绿，成片目录默认 `%USERPROFILE%\Videos`、素材目录 `%USERPROFILE%\Downloads`
  （截图 `.work\shot_p6_clean_wizard.png`）。默认值已不再写死开发机上的 `F:\girls`。

## 3. 安装 / 卸载 / 覆盖安装

安装到 `%LOCALAPPDATA%\Programs\OMIYRA`（免管理员）：

- 数据保护：先把 `watchlist.json / state.json / library.db / backups / logs` 备份到
  `%TEMP%\omiyra-data-<时间戳>`，装完程序再回填。
- 首装导入 + 三值比对：`导入校验通过：条目 134 条 · rev 8 · 库版本 4`。
- 快捷方式：桌面与开始菜单均建 `OMIYRA.lnk`（Target 为 `OMIYRA.exe`，描述「己间 OMIYRA：查看追更进度和结果」）。
- 计划任务（提权后实测）：`\OMIYRA` 每日 09:00、`\OMIYRA-回收站自动清理` 每小时，
  两者 `RunLevel=HighestAvailable`，动作均为 `"<安装目录>\OMIYRA.exe" --engine --quiet`
  （清理任务多加 `--purge-bin`）。
- 卸载（普通权限实测）：删快捷方式、删 `OMIYRA` 任务、删程序文件（exe / _internal / assets / packaging）、
  删卸载登记；**目录里只剩** `watchlist.json`、`state.json`、`library.db`、`backups\`、`logs\`。
  `OMIYRA-回收站自动清理` 因是最高权限任务，普通权限删不掉 → 脚本黄字提示以管理员重跑（已实测确认提示出现）。
- 卸载器护栏：在源码根目录误跑 `uninstall.ps1` 会直接 throw「这不是安装目录（找不到 OMIYRA.exe）」，
  不会递归删源码或用户数据（本版新增，实测触发）。
- 覆盖安装：重装后再 `--inspect`，条目 134 / rev 8 与安装前一致。

## 4. 已知未验 / 已知限制

1. **真·另一台 Windows 安装启动**：见 §5 操作单，需用户执行（本机模拟已通过）。
2. **代码签名**：无证书（`Cert:\CurrentUser\My` 为空），exe 未签名 → 首次运行会触发 SmartScreen"更多信息 → 仍要运行"。
3. **任务栏固定项**：`brand_migrate.ps1` 只做"原地改属性"不改文件名，但卸载阶段删掉程序后 Windows 会清理失效的固定项；
   本次完整"卸→装"循环后端到端实测固定项已消失，需手动重新固定一次（右键 `OMIYRA.exe` →「固定到任务栏」）。
   AUMID 未变，重新固定的分组与图标即旧位置。
4. **`--check`（只检查）会使清单 `rev` 递增**：既有行为，P6 未改（属 P5 遗留项，见 IMPLEMENTATION_PLAN §7）。
5. **最高权限任务**的创建与删除仍需管理员；安装器已如实提示，不假装成功。

## 5. 干净机验证操作单（请用户执行，约 5 分钟）

1. 打开 **Windows 沙盒**（开始菜单搜 "Windows Sandbox"）或新建一个本地测试账号登录。
2. 把这两样拷进去：`dist\OMIYRA\` 整个目录、`packaging\install.ps1`（或整个仓库）。
3. 在沙盒里开 PowerShell，执行：
   `pwsh -File <路径>\packaging\install.ps1 -InstallDir "$env:LOCALAPPDATA\Programs\OMIYRA"`
4. 确认输出里出现「导入校验通过」或「没找到可导入的旧清单」（沙盒里应该是后者）。
5. 双击桌面的「己间 OMIYRA」→ 应弹出「环境检查」。
6. 预期：ffmpeg/ffprobe/VideoMerger/聚合影库 会显示「缺（必需）」（沙盒里没有这些程序），
   **主界面仍然打开**，七个标签可点。这一步就是在验"缺依赖不阻断启动"。
7. 按表里每行的说明放一个 ffmpeg（或直接跳过），点「重新检查」看状态变化，点「完成」。
8. 关掉窗口，再双击一次 → 这次**不应**再弹向导（`wizard_done` 已记）。
9. 应用和功能里能看到「己间 OMIYRA 1.0.0」；点卸载 → 程序消失、数据（`watchlist.json`）保留。
10. 把结果告我：哪一步和预期不符，或"全部符合"。

## 6. 回归检查清单（每次发版前必跑）

- [x] 八套测试全过（287 项）
- [x] `compileall` 全部通过（`app.py gui.py updater_core.py brand.py engine\preflight.py`）
- [x] `--diag` 的 `AUMID` 与快捷方式一致
- [x] `--preflight` 全部就绪（本机 8/8）
- [x] `--inspect` 三值与安装前一致
- [x] 安装 → 启动 → 卸载 → 再安装，数据条目数不变
- [ ] 真·干净机安装启动（待用户，见 §5）
