# -*- coding: utf-8 -*-
"""己间 OMIYRA · 命令行入口

用法：
    python video_updater.py                # 检查并追更（计划任务用的就是这条）
    python video_updater.py --check        # 只检查有没有新集，不下载不合并
    python video_updater.py --init         # 扫描成片库生成追更清单
    python video_updater.py --match        # 把清单里的剧名自动匹配到柚子短剧
    python video_updater.py --status       # 看清单和上次结果
    python video_updater.py --item <id>    # 只处理某一条
    python video_updater.py --backup       # 备份索引库与清单（不含媒体文件）
    python video_updater.py --list-backups # 列出已有备份
    python video_updater.py --restore <文件>  # 从备份恢复索引库（先自保一份当前库）
    python video_updater.py --managed      # 受管文件清单 + 磁盘对账（不删文件）
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

import updater_core as core

# 自动备份的最小间隔（秒）：十分钟内已备过就跳过。
# 连点十次「只检查」不该刷出十份一模一样的库。
AUTO_BACKUP_GAP_SEC = 600


def auto_backup(log) -> None:
    """每轮任务开跑前快照一次（索引库 + 清单），最多留 KEEP_BACKUPS 份。

    备份失败只记一句，绝不阻断这次追更——备份是保险，不是前置条件。
    """
    try:
        from engine import backup as bk
        folder = bk.backup_dir(core.TOOL_DIR)
        if folder.exists():
            # 任何一份备份（库或清单）都算"刚备过"——只拿 library-*.db 判断时，
            # 还没有索引库的阶段会一直备下去
            recent = [p.stat().st_mtime for p in folder.iterdir() if p.is_file()]
            if recent and (time.time() - max(recent)) < AUTO_BACKUP_GAP_SEC:
                return
        info = bk.backup_database(core.TOOL_DIR / "library.db", core.TOOL_DIR)
        files = bk.backup_json(core.TOOL_DIR)
        if info.get("path"):
            log(f"已自动备份：库 {info['bytes'] / 1024 / 1024:.2f} MB、清单 {len(files)} 个文件；"
                f"现有 {info.get('kept', 0)} 份（清理旧备份 {info.get('pruned', 0)} 份）")
        elif files:
            log(f"已自动备份清单 {len(files)} 个文件（还没有索引库，库建好后再一起备）")
    except Exception as exc:  # noqa: BLE001
        log(f"自动备份没做成（不影响这次追更）：{exc}")


def cmd_init(cfg: dict, log) -> int:
    settings = cfg["settings"]
    library = Path(settings["library_dir"])
    if not library.exists():
        log(f"成片目录不存在：{library}")
        return 2
    found = core.scan_library(library)
    if not found:
        log("没有在成片目录里找到「剧名1-N.mp4」这种带集数区间的成片。")
        return 1
    existing = {(i["name"], int(i.get("season") or 1)): i for i in cfg["items"]}
    added = 0
    for row in found:
        key = (row["name"], row["season"])
        item = existing.get(key)
        if item:
            item["merged_file"] = row["path"]
            item["have_upto"] = max(int(item.get("have_upto") or 0), row["end"])
            item["output_dir"] = item.get("output_dir") or str(Path(row["path"]).parent)
            continue
        item = core.new_item(
            row["name"],
            merged_file=row["path"],
            have_upto=row["end"],
            output_dir=str(Path(row["path"]).parent),
            season=row["season"],
            note="从成片库扫描生成",
        )
        cfg["items"].append(item)
        existing[key] = item
        added += 1
    core.save_config(cfg)
    log(f"扫描到 {len(found)} 部成片，新增 {added} 条追更条目，共 {len(cfg['items'])} 条。")
    log("下一步：python video_updater.py --match 自动匹配片源，或在界面里逐条填写。")
    return 0


def cmd_match(cfg: dict, log) -> int:
    if not cfg["items"]:
        log("追更清单是空的，先跑 --init。")
        return 1
    matched = core.match_items(cfg, log)
    log(f"自动匹配完成：成功 {matched} 条。未匹配的条目请在界面里手动填剧集页链接。")
    return 0


def cmd_status(cfg: dict, log) -> int:
    state = core.load_state()
    log(f"素材目录：{cfg['settings']['material_dir']}")
    log(f"成片目录：{cfg['settings']['library_dir']}")
    log(f"上次运行：{state.get('last_run') or '从未运行'}")
    log(f"上次结果：{state.get('last_summary') or '-'}")
    log("")
    if not cfg["items"]:
        log("清单为空。")
        return 0
    log(f"{'启用':<4} {'类型':<9} {'已收录':<6} {'名称'}")
    for item in cfg["items"]:
        log(f"{'是' if item.get('enabled') else '否':<4} "
            f"{item.get('kind', ''):<9} "
            f"{str(item.get('have_upto') or 0):<6} "
            f"{item.get('name')}  {item.get('last_result') or ''}")
    return 0


def cmd_backup(log) -> int:
    """备份索引库与清单（P5 / T5.5）。媒体文件不备份。"""
    from engine import backup as bk
    info = bk.backup_database(core.TOOL_DIR / "library.db", core.TOOL_DIR)
    files = bk.backup_json(core.TOOL_DIR)
    if not info.get("path"):
        log(info.get("skipped") or "没有可备份的索引库。")
        return 0
    log(f"索引库已备份：{info['path']}（{info['bytes'] / 1024 / 1024:.2f} MB，"
        f"用时 {info['seconds']}s，现有 {info['kept']} 份，清理 {info['pruned']} 份）")
    log(f"清单与状态已备份 {len(files)} 个文件")
    log(bk.describe_policy(core.TOOL_DIR))
    return 0


def cmd_restore(path_text: str, log) -> int:
    """从备份恢复索引库。恢复前会把当前库另存一份。"""
    from engine import backup as bk
    try:
        out = bk.restore_database(path_text, core.TOOL_DIR / "library.db", core.TOOL_DIR)
    except Exception as exc:  # noqa: BLE001
        log(f"恢复失败：{exc}")
        return 1
    log(f"已恢复，schema v{out['schema_version']}")
    if out.get("safety_copy"):
        log(f"恢复前的当前库另存为：{out['safety_copy']}")
    return 0


def cmd_restore_list(log) -> int:
    from engine import backup as bk
    rows = bk.list_backups(core.TOOL_DIR)
    if not rows:
        log("还没有备份。先跑 --backup。")
        return 0
    for row in rows:
        log(f"{Path(row['path']).name}  {row['mtime']}  {row['bytes'] / 1024:.0f} KB")
    return 0


def cmd_managed(log, forget: bool = False) -> int:
    """列出受管文件清单并做磁盘对账（P5 / T5.6）。不删任何文件。"""
    from engine import managed as managed_mod
    info = managed_mod.audit()
    if not info["total"]:
        log("受管清单还是空的（本程序还没登记过自己写出的文件）。")
        log(managed_mod.describe_policy())
        return 0
    kinds = "、".join(f"{k} {v}" for k, v in sorted(info["by_kind"].items()))
    log(f"受管文件 {info['total']} 条：{kinds}")
    for row in info["rows"]:
        gone = "  [文件已不在]" if row in info["missing"] else ""
        log(f"  [{row.get('kind')}] {row.get('file_path')}{gone}")
    plan = managed_mod.plan_cleanup()
    log(f"清理候选：临时件超时 {len(plan['stale_temp'])} 条，失效记录 {len(plan['missing'])} 条"
        f"（成片与素材不在清理范围）")
    if forget and plan["missing"]:
        log(f"已从清单摘掉 {managed_mod.forget_missing()} 条失效记录")
    log(managed_mod.describe_policy())
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="己间 OMIYRA：每天检查新集，下载并合并回原目录")
    parser.add_argument("--check", action="store_true", help="只检查，不下载不合并")
    parser.add_argument("--init", action="store_true", help="扫描成片库生成追更清单")
    parser.add_argument("--match", action="store_true", help="自动匹配剧集页链接")
    parser.add_argument("--status", action="store_true", help="显示清单与上次结果")
    parser.add_argument("--item", default="", help="只处理指定条目 ID")
    parser.add_argument("--backup", action="store_true",
                        help="备份索引库与清单（不含媒体文件）")
    parser.add_argument("--restore", default="",
                        help="从指定备份文件恢复索引库（恢复前自动另存当前库）")
    parser.add_argument("--list-backups", action="store_true", help="列出已有备份")
    parser.add_argument("--managed", action="store_true", help="列出受管文件清单并做磁盘对账")
    parser.add_argument("--forget-missing", action="store_true",
                        help="配合 --managed：把文件已不在的记录从清单摘掉")
    parser.add_argument("--purge-bin", action="store_true",
                        help="清理回收站：视频保留，其余彻底删除（--check 时只统计）")
    parser.add_argument("--install-purge-task", action="store_true",
                        help="注册每小时自动清回收站的后台任务（SYSTEM，创建时需要管理员）")
    parser.add_argument("--quiet", action="store_true", help="减少控制台输出")
    parser.add_argument("--bind-alt", action="store_true",
                        help="给存量条目补绑「另一侧」身份（影库<->Telegram），默认只预览不写清单")
    parser.add_argument("--apply", action="store_true",
                        help="配合 --bind-alt：把认出来的对面身份写进清单（写前自动备份）")
    parser.add_argument("--side", default="", choices=["", "catalog", "telegram"],
                        help="配合 --bind-alt：只认指定这一侧（默认认条目当前没用的那一侧）")
    parser.add_argument("--limit", type=int, default=0,
                        help="配合 --bind-alt：这次最多认几条（0=全部；中途可停可续）")
    parser.add_argument("--force", action="store_true",
                        help="配合 --bind-alt：忽略「已绑」和退避，重新认一遍")
    parser.add_argument("--sleep", dest="sleep_s", type=float, default=1.0,
                        help="配合 --bind-alt：两条之间歇几秒（默认 1）")
    args = parser.parse_args(argv)

    log = core.Logger()

    # 备份/恢复不需要清单，先处理，避免"清单为空"把它拦掉
    if args.list_backups:
        return cmd_restore_list(log)
    if args.backup:
        return cmd_backup(log)
    if args.restore:
        return cmd_restore(args.restore, log)
    if args.managed or args.forget_missing:
        return cmd_managed(log, forget=args.forget_missing)

    cfg = core.load_config()

    # 记得住的老坑：第 2 季条目被错绑到第 1 季成片，集数虚高后永远「已最新」。
    # 界面启动会修一次；这里再兜一次，保证无人值守（计划任务 --engine）也不会带着脏数据跑。
    if core.detach_wrong_season_items(cfg, log=log):
        core.save_config(cfg, keep_disk_settings=True)
        log("季号对不上的旧成片已断开，相关条目从第 0 集重新追。")

    if args.bind_alt:
        # v1.15.16：存量条目只绑了一侧，这里顺着清单去对面认（默认只预览，--apply 才写）
        info = core.bind_alt_batch(cfg, log, side=args.side, apply=args.apply,
                                   limit=args.limit, force=args.force,
                                   sleep_s=args.sleep_s)
        if info.get("apply_error"):
            return 1
        return 0

    if args.install_purge_task:
        ok, message = core.register_purge_task()
        log(message)
        return 0 if ok else 1
    if args.purge_bin:
        # 本工具追更换下来的旧成片也一起清（内容已并进新成片），别人的视频不动
        own = (core._own_output_dirs(cfg)
               if cfg["settings"].get("purge_own_videos", True) else None)
        info = core.purge_recycle_bin(log, dry_run=args.check, own_dirs=own)
        if not info["deleted"] and not info["kept"]:
            log("回收站里没有可处理的项目。")
        return 0
    if args.init:
        return cmd_init(cfg, log)
    if args.match:
        return cmd_match(cfg, log)
    if args.status:
        return cmd_status(cfg, log)

    if not cfg["items"]:
        log("追更清单为空：先执行 python video_updater.py --init 生成清单。")
        return 1

    if cfg["settings"].get("auto_backup", True):
        auto_backup(log)

    try:
        # P4：走调度器闸门——进程内互斥 + 跨进程 RunLock，并在库里留下任务记录
        from engine import scheduler as sched
        got = sched.run_guarded(cfg, core.load_state(), log,
                               dry_run=args.check, only_id=args.item)
        if not got.get("started"):
            log(got.get("reason") or "已有任务在跑，本次退出")
            # 计划任务靠退出码判成败：上一轮还在跑（比如用户手动点了追更）时到点跳过
            # 属正常并发保护，不该记成失败——原来这里统一 return 3，
            # 计划任务里就长期显示成红色的「上次结果 0x3」。
            return _engine_exit_code(got)
        if got.get("error"):
            log(f"运行失败：{got['error']}")
            return 1
        return 0
    except Exception as exc:  # noqa: BLE001
        log(f"运行失败：{exc}")
        log(traceback.format_exc())
        return 1


def _engine_exit_code(got: dict) -> int:
    """把 `run_guarded` 的答复翻成进程退出码（计划任务读这个）。

    0 = 成功或"本轮跳过"（已经有一轮在跑，属正常并发保护，不是失败）
    1 = 真的跑出错
    3 = 抢不到闸门的其它原因（保留给排查用，正常不会被计划任务看到）
    """
    if got.get("started"):
        return 1 if got.get("error") else 0
    if "已有任务在跑" in str(got.get("reason") or ""):
        return 0
    return 3


if __name__ == "__main__":
    sys.exit(main())
