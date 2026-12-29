# 追更行为取证（可照做复跑）

> 目的：回答「追更真的对齐了季/集吗」，而不是只回答「命令能跑」。
> 做法：先按源站把预期冻死，再跑，再对，再跑第二轮看会不会重下。

## 0. 用什么跑

| 项 | 值 |
|---|---|
| 程序 | 装机版 `%LOCALAPPDATA%\Programs\OMIYRA\OMIYRA.exe`（与 Release 单文件同源） |
| 版本 | 1.14.3（2026-12-29 取证那轮） |
| exe SHA-256 | `44cf68f6730e42d32a0817beb3743e61ef7d99d0abd81704ac8d5bb07eca890c`（6,208,761 B，onedir） |
| Release 单文件 | `OMIYRA.exe` 22,662,542 B，SHA-256 `743a457cd1447e4aee13f085f12e696ffd126f90cc118c41a86883cbfb0b1cb4` |
| 命令 | `& "<装机的 OMIYRA.exe>" --engine --quiet`（与计划任务完全一致） |

## 1. 冻结预期（跑之前做，避免事后找理由）

源站事实**不经过 App**：直接抓 `https://youzidj.com/dramas/<slug>/season-N/`，
统计页面里 `season-N/episode-K/` 链接的去重集号（1..K 连续无缺号即视为该季有 K 集）。

```powershell
$r = Invoke-WebRequest -Uri "https://youzidj.com/dramas/the-director-s-carriage/season-2/" `
       -UseBasicParsing -TimeoutSec 40 -Headers @{ 'User-Agent'='Mozilla/5.0' }
$eps = [regex]::Matches($r.Content,"season-2/episode-(\d+)/") |
       ForEach-Object { [int]$_.Groups[1].Value } | Sort-Object -Unique
"$($eps.Count) 集，序列 $($eps -join ',')"
```

本轮取到的事实（2026-12-29 12:20 前后）：

| 剧名 | 季 | slug | 源站集数 |
|---|---|---|---|
| 导演的车厢 | 第1季 | the-director-s-carriage | 11 |
| 导演的车厢 | 第2季 | the-director-s-carriage | 19 |
| 导演的车厢 | 第3季 | the-director-s-carriage | 13 |
| 韵母攻略 | 第1季 | the-yunmu-strategy | 8 |
| 韵母攻略 | 第2季 | the-yunmu-strategy | 8 |
| 韵母攻略2048版 | 第1季 | vowel-conquest | 15 |
| 韵母攻略2048版 | 第2季 | vowel-conquest | 12 |

把上面每一项展开成 `剧名-季-集` 的逐行清单（共 86 行），写进取证目录的
`01-冻结预期.md`，并把判定口径一起写死：每行各出现且只出现一次、同一季只允许一份成片、
重复条目必须 0、汇总条数等于去重后条数、第二轮不许新增条目也不许重下。

> 取「导演的车厢」是因为它三季齐全（11/19/13），能验「多季不串号」；
> 取「韵母攻略」是因为它有 5 个同剧条目（第1季/第2季/2048版/2048版第二季/黄果版），
> 能验「多片、多版本各归各季，不互相抢集」。

## 2. 跑之前先给盘上清单留底

```powershell
Get-ChildItem -LiteralPath 'F:\girls\导演的车厢','F:\girls\韵母攻略' -File -Recurse |
  ForEach-Object {
    [pscustomobject]@{
      name=$_.Name; bytes=$_.Length
      sha256=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLower()
      last_write=$_.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')
    }
  } | Export-Csv '02-盘上清单-跑前.csv' -NoTypeInformation -Encoding utf8
```

本轮 8 个成片、合计 21.4 GB，哈希耗时约 218 秒。

## 3. 跑一轮、再跑第二轮

```powershell
$exe = "$env:LOCALAPPDATA\Programs\OMIYRA\OMIYRA.exe"
$t0 = Get-Date
$p1 = Start-Process -FilePath $exe -ArgumentList '--engine','--quiet' -Wait -PassThru
"第一轮 ExitCode=$($p1.ExitCode) 耗时=$([int]((Get-Date)-$t0).TotalSeconds)s"

$t0 = Get-Date
$p2 = Start-Process -FilePath $exe -ArgumentList '--engine','--quiet' -Wait -PassThru
"第二轮 ExitCode=$($p2.ExitCode) 耗时=$([int]((Get-Date)-$t0).TotalSeconds)s"
```

## 4. 本轮实测结果（1.14.3，2026-12-29 12:32–12:35）

- 第一轮：ExitCode **0**，70 秒，554 行日志，末行
  `[12:33:48] === 检查 134 部，更新 0 部，本地领先 5 部 ===`，全程没有下载/合并行。
- ① 预期季集：86 行**全部出现且只出现一次**（缺失 0、重复 0）。
  七条条目的「成片名跨度 / 源站集数」逐条相等：11/11、19/19、13/13、8/8、8/8、15/15、12/12。
- ② 同一部同一季只有一份成片：7 个「剧名+季」各 1 条条目、各 1 个成片文件，全部存在。
- ③ 重复条目：**0 条**（134 条归一化键 = 134 种）。
- ④ 汇总 134 == 去重后 134。
- 第二轮：ExitCode **0**，42 秒，681 行日志（`沿用刚查过的结果：129 条不必重新查`），
  **新增条目 0**；8 个成片的 SHA-256 与字节数、最后修改时间**全部与跑前一致** → 没有重下。
- 「本地领先 5 部」逐条核对本地集数 == 成片名跨度：人妻猎人51版 6、媳妇帮我操幼师 10、
  岳母私教课 7、校花的贴身高手 3、釜山裸行 10，均为真领先，不是误判。

## 5. 取证时暴露的两个口径问题（1.14.4 修掉第一个）

1. **清单与索引库两套集数**：134 条里 10 条不一致（例：`乡下小子的姐姐们` 清单 16 / 库 15，
   `走到尽头` 16 / 13），另有 2 条清单条目在索引库里没有资产。根因是扫描入库用
   `MAX(have_upto, ?)` 只升不降，而清单会往下修。1.14.4 起由
   `storage/library.py: sync_assets_from_watchlist()` 在每轮跑前/跑后按清单整条覆盖。
2. **集级账本覆盖 43/134**：91 条成片还没有 `episode` 账本（`导演的车厢`、`韵母攻略` 全家都在里面）。
   对这些条目，「逐集对齐」实际只能核到成片名跨度；仓库里已有
   `tools/audit_library.py --rebuild-ledger`（从合并日志回填）与集表里的「按集数估算」，
   但装机库从没跑过。要不要接成一键/启动自动回填，等拍板。

> 另：`有五个姐姐的我第一二季` 名称写着第一二季，成片只含第 1 季 10 集（源站第 2 季另有
> 10 集，既无条目也无文件），界面显示「已是最新」。改名或拆条目都要动用户盘上的文件，未擅自处理。
