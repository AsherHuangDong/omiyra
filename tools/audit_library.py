# -*- coding: utf-8 -*-
"""库体检的命令行壳。真正的检查逻辑在 `engine/audit.py`（界面上的按钮也调它）。

用法：
    python tools\\audit_library.py                  # 体检已安装的那份数据
    python tools\\audit_library.py --root <目录>     # 体检指定数据目录
    python tools\\audit_library.py --out 报告.md     # 指定输出
    python tools\\audit_library.py --no-probe        # 跳过 ffprobe 时长体检
    python tools\\audit_library.py --rebuild-ledger  # 先用合并日志回填集级账本，再体检
    python tools\\audit_library.py --diff            # 加一节「账本 ↔ 磁盘双向差集」（只读）
    python tools\\audit_library.py --checksum-missing            # 补 10 条（默认分批）
    python tools\\audit_library.py --checksum-missing --batch 3   # 本次补 3 条
    python tools\\audit_library.py --checksum-missing --dry-run   # 只报数不算
    python tools\\audit_library.py --json            # 机读报告（默认 tools/library-audit-*.json）
    python tools\\audit_library.py --json -          # 机读报告打印到 stdout
    python tools\\audit_library.py --diff --evidence-out evidence.json

只读：不改清单、不动视频、不写装机库（`--rebuild-ledger` 只写 `episode` 表，
`--checksum-missing` 只写工作副本里 `file_record` 的 checksum 空值 + 副本旁的
`progress.json` 进度文件，两处都要显式加参数才会执行）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import audit as audit_mod  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OMIYRA"
DEFAULT_BATCH = 10


def load_cfg(root: Path) -> dict:
    cfg_file = root / "watchlist.json"
    if not cfg_file.exists():
        raise SystemExit(f"找不到清单：{cfg_file}")
    return json.loads(cfg_file.read_text(encoding="utf-8"))


def build_json(res: dict, diff_res: dict | None, fill: dict | None,
               tool_version: str, root: Path) -> dict:
    """把这次跑的结论拼成一份机读报告。

    **与 markdown 报告同源**：两边都从 `engine.audit.audit()` 的 `res` 和
    `engine.ledger_diff.build_diff()` 的 `diff_res` 取数，不另算一遍，
    所以「报告里写的数字」和「JSON 里的数字」不可能对不上。

    `metadata` 里有 `generated_at`（瞬时字段，按 schema 约定不参与两次对账），
    其余部分（layers / evidence / diff / status_codes / audit）都是稳定输出。
    """
    problems = res.get("problems") or []
    kinds: dict[str, int] = {}
    for p in problems:
        key = str(p.get("kind") or "")
        kinds[key] = kinds.get(key, 0) + 1
    hard = sum(1 for p in problems if p.get("level") != "info")
    payload: dict = {
        "metadata": {
            "schema_version": "1.0",
            "tool": "omiyra-audit",
            "tool_version": tool_version,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "root": str(root),
            "probe": bool(res.get("probed")),
            "report": "json",
        },
        "audit": {
            "total": int(res.get("total") or 0),
            "enabled": int(res.get("enabled") or 0),
            "with_file": int(res.get("with_file") or 0),
            "problems": len(problems),
            "hard": hard,
            "info": len(problems) - hard,
            "kinds": dict(sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))),
            "orphans": len(res.get("orphans") or []),
            "ledger": res.get("ledger") or {},
            "family": res.get("family") or {},
            "summary": audit_mod.summary_text(res),
        },
    }
    if diff_res is not None:
        layers = diff_res.get("layers") or {}
        payload["layers"] = layers
        payload["diff"] = {
            "verified_vs_disk": diff_res.get("verified_vs_disk") or {},
            "record_vs_disk": diff_res.get("record_vs_disk") or {},
            "estimate_only_paths": diff_res.get("estimate_only_paths") or [],
            "disk": {"count": diff_res["disk"]["count"], "bytes": diff_res["disk"]["bytes"],
                     "unreadable_dirs": diff_res["disk"].get("unreadable_dirs") or []},
        }
        payload["checksum"] = diff_res.get("checksum") or {}
        payload["evidence"] = diff_res.get("evidence") or []
        # 状态码总览：每条证据一个 code，按层分组计数（与 evidence-schema 的枚举同源）
        from engine import ledger_diff as ld
        counts: dict[str, int] = {}
        for e in payload["evidence"]:
            counts[str(e["code"])] = counts.get(str(e["code"]), 0) + 1
        payload["status_codes"] = {
            "counts": dict(sorted(counts.items())),
            "enum": {layer: list(codes) for layer, codes in ld.LAYER_CODES.items()},
        }
    if fill is not None:
        payload["checksum_fill"] = {
            "dry_run": bool(fill.get("dry_run")),
            "total": fill.get("total"), "already_done": fill.get("already_done"),
            "updated": fill.get("updated"), "reused": fill.get("reused"),
            "remaining": fill.get("remaining"), "plan": fill.get("plan"),
            "skipped_missing": fill.get("skipped_missing"),
            "skipped_changed": fill.get("skipped_changed"),
            "skipped_error": fill.get("skipped_error"),
            "work_copy": fill.get("work_copy"), "progress": fill.get("progress"),
        }
    return payload


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="追更库体检（只读）")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="数据目录（默认是已安装的那份）")
    ap.add_argument("--out", default="", help="报告输出路径（默认 tools/library-audit-日期.md）")
    ap.add_argument("--no-probe", action="store_true", help="跳过 ffprobe 时长体检（快，但看不出缺段）")
    ap.add_argument("--rebuild-ledger", action="store_true",
                    help="先用这个数据目录里的 logs\\ 回填集级账本，再体检")
    ap.add_argument("--diff", action="store_true",
                    help="加一节「账本 ↔ 磁盘双向差集」（只读，三层证据口径）")
    ap.add_argument("--checksum-missing", action="store_true",
                    help="给 checksum 为空的 file_record 补算 SHA-256（写工作副本，不写装机库）")
    ap.add_argument("--limit", type=int, default=0,
                    help="--checksum-missing 最多补几条（0 = 用 --batch 的默认值；兼容旧参数）")
    ap.add_argument("--batch", type=int, default=0,
                    help=f"--checksum-missing 本次最多补几条（默认 {DEFAULT_BATCH}；"
                         "分批 + 断点续跑；-1 = 不限）")
    ap.add_argument("--dry-run", action="store_true",
                    help="--checksum-missing 只报数不算（不建工作副本、不写任何文件）")
    ap.add_argument("--fresh-copy", action="store_true",
                    help="补算前重新从装机库 backup 一份工作副本（默认沿用已有副本续跑）")
    ap.add_argument("--evidence-out", default="",
                    help="把 L1/L2/L3 三层证据写成 JSON（不含账本改动）")
    ap.add_argument("--json", nargs="?", const="__default__", default="",
                    help="写机读报告 JSON（与 markdown 同源）；不带路径 = 另存一份 .json，"
                         "`--json -` = 打印到 stdout")
    args = ap.parse_args(argv)

    root = Path(args.root)
    # 账本在索引库里；`--root` 指哪份数据，就只读/只写哪份库。
    # 这一行以前只在 --rebuild-ledger 时设置，导致「不带 --rebuild-ledger 的体检」
    # 悄悄读了源码目录那份 library.db（装好的库 134/134，报告却写 32/134）。
    os.environ["OMIYRA_DB"] = str(root / "library.db")
    if args.rebuild_ledger:
        cfg0 = load_cfg(root)
        names = {str(i.get("name")): str(i.get("id")) for i in (cfg0.get("items") or []) if i.get("id")}
        from engine import episodes as ep_mod
        res_led = ep_mod.rebuild_from_logs(root / "logs", names)
        print(f"集级账本回填：{res_led['items']} 条，共 {res_led['episodes']} 行"
              + (f"，时长对不上 {len(res_led['drift'])} 条" if res_led.get("drift") else ""))
        for line in (res_led.get("drift") or [])[:5]:
            print(f"  ! {line}")
        print()

    tool_version = ""
    try:
        import brand
        tool_version = brand.VERSION
    except Exception:      # noqa: BLE001
        pass

    res = audit_mod.audit(load_cfg(root), probe=not args.no_probe, label=str(root))
    text = audit_mod.render(res)

    fill = None
    diff_res = None
    if args.checksum_missing:
        from engine import ledger_diff
        if args.dry_run:
            print("补算缺失 checksum —— dry-run（只报数，不算、不建副本）……")
        else:
            print("补算缺失 checksum（只补空值，已算过的绝不动；写入走 backup 工作副本）……")
        fill = ledger_diff.fill_missing_checksums(
            root, limit=args.limit, batch=args.batch, fresh_copy=args.fresh_copy,
            dry_run=args.dry_run)

    # --json 需要三层证据，所以用它就顺带算一次 --diff（同源、只读）
    if args.diff or args.json:
        from engine import ledger_diff
        diff_res = ledger_diff.build_diff(root, load_cfg(root),
                                          probe=not args.no_probe,
                                          tool_version=tool_version)
        if args.diff:
            text = text + "\n" + ledger_diff.render_diff(diff_res)

    if fill is not None and not fill.get("dry_run"):
        head = (
            "## checksum 补算（SHA-256 · 工作副本）\n\n"
            f"- 进度：已完成 {fill['already_done']}/{fill['total']}，本次补 {fill['updated']} 条"
            f"（复用已算 {fill.get('reused', 0)} 条，没再读文件），共 {fill['bytes']/2**30:.2f} GB，"
            f"用时 {fill['elapsed_sec']} s；副本剩余空值 {fill['remaining']} 条\n"
            f"- 工作副本：`{fill['work_copy']}`（装机库 library.db 未被写入）\n"
            f"- 进度文件：`{fill.get('progress', '')}`（已算过的行绝不重算）\n"
            f"- 跳过：文件不存在 {fill['skipped_missing']}、大小异常/变动 {fill['skipped_changed']}、"
            f"读失败 {fill['skipped_error']}\n"
        )
        text = text + "\n" + head
    elif fill is not None:
        head = (
            "## checksum 补算（dry-run · 只报数不算）\n\n"
            f"- 总 {fill['total']} 条：已算 {fill['already_done']} 条、待算 {fill['pending']} 条；"
            f"按当前参数本次会补 {fill['plan']} 条\n"
            "- 没有建工作副本、没有写任何文件，装机库 checksum 一条都没动\n"
        )
        text = text + "\n" + head

    if args.evidence_out and diff_res is not None:
        evidence = {
            "metadata": diff_res["metadata"],
            "layers": diff_res["layers"],
            "evidence": diff_res["evidence"],
        }
        ev_path = Path(args.evidence_out)
        ev_path.parent.mkdir(parents=True, exist_ok=True)
        ev_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        text += f"\n- 机读证据 JSON：`{ev_path}`\n"

    out = Path(args.out) if args.out else (
        ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入：{out}")

    if args.json:
        payload = build_json(res, diff_res, fill, tool_version, root)
        blob = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False)
        if args.json == "-":
            print(blob)
        else:
            if args.json == "__default__":
                # 秒级时间戳：同一分钟连跑两次也各自一份，"两次 --json 差异为 0" 才有得比
                js_path = ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M%S}.json"
            else:
                js_path = Path(args.json)
                if js_path.suffix.lower() != ".json":
                    js_path = js_path.with_suffix(".json")
            js_path.parent.mkdir(parents=True, exist_ok=True)
            js_path.write_text(blob + "\n", encoding="utf-8")
            print(f"机读报告已写入：{js_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
