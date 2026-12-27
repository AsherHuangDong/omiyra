# -*- coding: utf-8 -*-
"""库体检的命令行壳。真正的检查逻辑在 `engine/audit.py`（界面上的按钮也调它）。

用法：
    python tools\\audit_library.py                  # 体检已安装的那份数据
    python tools\\audit_library.py --root <目录>     # 体检指定数据目录
    python tools\\audit_library.py --out 报告.md     # 指定输出
    python tools\\audit_library.py --no-probe        # 跳过 ffprobe 时长体检
只读：不改清单、不动视频、不写库。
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


def load_cfg(root: Path) -> dict:
    cfg_file = root / "watchlist.json"
    if not cfg_file.exists():
        raise SystemExit(f"找不到清单：{cfg_file}")
    return json.loads(cfg_file.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="追更库体检（只读）")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="数据目录（默认是已安装的那份）")
    ap.add_argument("--out", default="", help="报告输出路径（默认 tools/library-audit-日期.md）")
    ap.add_argument("--no-probe", action="store_true", help="跳过 ffprobe 时长体检（快，但看不出缺段）")
    args = ap.parse_args(argv)

    root = Path(args.root)
    res = audit_mod.audit(load_cfg(root), probe=not args.no_probe, label=str(root))
    text = audit_mod.render(res)
    out = Path(args.out) if args.out else (
        ROOT / "tools" / f"library-audit-{datetime.now():%Y%m%d-%H%M}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n报告已写入：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
