# 己间 OMIYRA · 安装目录快速上手

你现在看到的这个目录，就是程序本身，也是你的数据目录。

## 打开

双击 `OMIYRA.exe`（桌面与开始菜单里也有「己间 OMIYRA」）。

## 第一次打开

会先弹「环境检查」，把要用的程序列一遍：
- 绿字「已找到」= 就绪
- 红字「缺（必需）」= 缺它追更跑不起来，行尾「←」后有补法
- 「缺（可选）」= 只有用 Telegram 片源才需要

缺东西也不耽误进主界面。随时可以重新体检：

```
OMIYRA.exe --preflight      → 生成 preflight.txt
```

## 数据都在这个目录里

`watchlist.json`（追更清单）、`library.db`（索引库）、`backups\`（备份）、`logs\`（日志）。
拷走整个目录等于换机迁移；卸载默认保留这些文件。

## 每天自动检查

计划任务「OMIYRA」在设定时间跑一次（默认 09:00），「OMIYRA-回收站自动清理」每小时清理
回收站里的视频。两条任务都需要管理员权限，改动时请以管理员运行：

```
<安装目录>\packaging\brand_migrate.ps1 -Launcher "<安装目录>\OMIYRA.exe"
```

## 卸载

应用和功能 → 己间 OMIYRA，或 `<安装目录>\packaging\uninstall.ps1`。
加 `-PurgeData` 才会连清单和索引一起删。

## 出问题带上三样

`diag.txt`（`OMIYRA.exe --diag`）、`preflight.txt`、`logs\` 里当次日志。

详细说明见 `USER_GUIDE.md`，开发相关见 `DEVELOPMENT.md`，许可见
`LICENSE.txt` / `THIRD_PARTY_LICENSES.md`。
