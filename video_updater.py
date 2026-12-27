# -*- coding: utf-8 -*-
"""视频追更管家 · 命令行入口

用法：
    python video_updater.py                # 检查并追更（计划任务用的就是这条）
    python video_updater.py --check        # 只检查有没有新集，不下载不合并
    python video_updater.py --init         # 扫描成片库生成追更清单
    python video_updater.py --match        # 把清单里的剧名自动匹配到柚子短剧
    python video_updater.py --status       # 看清单和上次结果
    python video_updater.py --item <id>    # 只处理某一条
"""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

import updater_core as core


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="视频追更管家：每天检查新集，下载并合并回原目录")
    parser.add_argument("--check", action="store_true", help="只检查，不下载不合并")
    parser.add_argument("--init", action="store_true", help="扫描成片库生成追更清单")
    parser.add_argument("--match", action="store_true", help="自动匹配剧集页链接")
    parser.add_argument("--status", action="store_true", help="显示清单与上次结果")
    parser.add_argument("--item", default="", help="只处理指定条目 ID")
    parser.add_argument("--purge-bin", action="store_true",
                        help="清理回收站：视频保留，其余彻底删除（--check 时只统计）")
    parser.add_argument("--install-purge-task", action="store_true",
                        help="注册每小时自动清回收站的后台任务（SYSTEM，创建时需要管理员）")
    parser.add_argument("--quiet", action="store_true", help="减少控制台输出")
    args = parser.parse_args(argv)

    log = core.Logger()
    cfg = core.load_config()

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

    try:
        # P4：走调度器闸门——进程内互斥 + 跨进程 RunLock，并在库里留下任务记录
        from engine import scheduler as sched
        got = sched.run_guarded(cfg, core.load_state(), log,
                               dry_run=args.check, only_id=args.item)
        if not got.get("started"):
            log(got.get("reason") or "已有任务在跑，本次退出")
            return 3
        if got.get("error"):
            log(f"运行失败：{got['error']}")
            return 1
        return 0
    except Exception as exc:  # noqa: BLE001
        log(f"运行失败：{exc}")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
