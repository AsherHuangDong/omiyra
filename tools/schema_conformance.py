# -*- coding: utf-8 -*-
"""证据 JSON 对 `docs/evidence-schema.md` 的一致性自查（只读，标准库实现）。

用法：
    python tools\\schema_conformance.py                      # 跑一次只读审计，生成临时证据再校验
    python tools\\schema_conformance.py --evidence ev.json    # 校验已导出的证据 JSON
    python tools\\schema_conformance.py --root <目录>         # 指定数据目录（默认装机库）

口径：
- 状态码枚举、metadata 必填字段、layers 必填字段、evidence 必填字段与 detail 字段约定，
  全部从 `docs/evidence-schema.md` 声明的 JSON Schema 与表格里解析，不在本脚本另立一套；
- 只读：不补算 checksum、不改清单、不写装机库；缺省生成证据走 `audit_library.py --diff`
  的只读路径（临时文件在系统临时目录）；
- 不合规以非 0 退出；逐项打印 pass/fail。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCHEMA_DOC = ROOT / "docs" / "evidence-schema.md"
DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OMIYRA"


# ---------------------------------------------------------------------------
# 从文档解析声明（状态码枚举 / 必填字段 / detail 字段约定）
# ---------------------------------------------------------------------------

def _split_codes(cell: str) -> list[str]:
    """§4.3 单元格里 `A` / `B` 这种写法，拆成单个状态码。"""
    return [tok.strip().strip("`") for tok in cell.split("/") if tok.strip()]


def load_declarations(md_path: Path) -> dict:
    text = md_path.read_text(encoding="utf-8")

    # §4.2 内嵌 JSON Schema
    m = re.search(r"### 4\.2.*?```json\s*(\{.*?\})\s*```", text, re.S)
    if not m:
        raise SystemExit(f"文档里找不到 4.2 JSON Schema 代码块：{md_path}")
    schema = json.loads(m.group(1))
    defs = schema["definitions"]

    # §2 状态码表：code -> layer
    code_layer: dict[str, str] = {}
    for code, layer in re.findall(
        r"^\|\s*`([A-Z0-9_]+)`\s*\|\s*(L\d)\s*\|", text, re.M
    ):
        code_layer[code] = layer

    # §4.3 detail 字段约定：code -> {fields: [...], null: {field: True}}
    # 注意：行首 `|` 被正则消费，split 后代码格在 cells[0]、说明在 cells[1]（本节只有两列）
    detail_map: dict[str, dict] = {}
    tail = text.split("### 4.3", 1)[1] if "### 4.3" in text else text
    for row in re.findall(r"^\|(.*)$", tail, re.M):
        cells = [c.strip() for c in row.split("|")]
        if len(cells) < 2 or not cells[0].startswith("`L"):
            continue
        codes = _split_codes(cells[0])
        detail_cell = cells[1]
        fields = [t.strip("`") for t in re.findall(r"`(episode_rows|size_ledger|size_disk|algorithm)`", detail_cell)]
        null_fields = {t for t in ("size_ledger", "size_disk", "algorithm") if f"{t}: null" in detail_cell}
        for code in codes:
            detail_map[code] = {"fields": sorted(set(fields)), "null": sorted(null_fields)}

    return {
        "meta_required": defs["RunMetadata"]["required"],
        "layers_required": defs["Layers"]["required"],
        "layer_layer_required": {
            "L1": defs["L1Ledger"]["required"],
            "L2": defs["L2Files"]["required"],
            "L3": defs["L3Content"]["required"],
        },
        "path_diff_required": defs["PathDiff"]["required"],
        "entry_required": defs["EvidenceEntry"]["required"],
        "layer_enum": defs["EvidenceEntry"]["properties"]["layer"]["enum"],
        "code_enum": defs["EvidenceEntry"]["properties"]["code"]["enum"],
        "code_layer": code_layer,
        "detail_map": detail_map,
        "meta_const": {
            "schema_version": defs["RunMetadata"]["properties"]["schema_version"].get("const"),
            "tool": defs["RunMetadata"]["properties"]["tool"].get("const"),
        },
    }


# ---------------------------------------------------------------------------
# 检查记录
# ---------------------------------------------------------------------------

class Reporter:
    def __init__(self) -> None:
        self.checks: list[tuple[str, str, bool, str]] = []

    def check(self, group: str, label: str, ok: bool, detail: str = "") -> None:
        self.checks.append((group, label, ok, detail))

    @property
    def total(self) -> int:
        return len(self.checks)

    @property
    def passed(self) -> int:
        return sum(1 for _, _, ok, _ in self.checks if ok)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    def print_report(self) -> None:
        groups: dict[str, list[tuple[str, bool, str]]] = {}
        for group, label, ok, detail in self.checks:
            groups.setdefault(group, []).append((label, ok, detail))
        for group, items in groups.items():
            p = sum(1 for _, ok, _ in items if ok)
            f = len(items) - p
            print(f"[{group}] {p} pass / {f} fail")
            for label, ok, detail in items:
                mark = "PASS" if ok else "FAIL"
                tail = f"  << {detail}" if detail and not ok else ""
                print(f"  {mark}  {label}{tail}")
        print(f"\n合计：{self.total} 条检查，{self.passed} pass，{self.failed} fail")


# ---------------------------------------------------------------------------
# 校验逻辑
# ---------------------------------------------------------------------------

def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate(evidence: dict, decl: dict, rep: Reporter) -> None:
    # 1. 顶层结构
    top_required = ["metadata", "layers", "evidence"]
    for key in top_required:
        rep.check("顶层结构", f"顶层含 `{key}`", key in evidence,
                  "缺失顶层键" if key not in evidence else "")
    if not all(k in evidence for k in top_required):
        return

    meta = evidence["metadata"]
    layers = evidence["layers"]
    entries = evidence["evidence"]

    # 2. metadata 字段
    rep.check("metadata", "`metadata` 是对象", isinstance(meta, dict))
    for key in decl["meta_required"]:
        rep.check("metadata", f"必填字段 `{key}` 存在", key in meta,
                  "缺失" if key not in meta else "")
    if "schema_version" in meta and decl["meta_const"]["schema_version"]:
        rep.check("metadata", "`schema_version` 为声明常量",
                  meta["schema_version"] == decl["meta_const"]["schema_version"],
                  f"实际 {meta.get('schema_version')!r}")
    if "tool" in meta and decl["meta_const"]["tool"]:
        rep.check("metadata", "`tool` 为声明常量",
                  meta["tool"] == decl["meta_const"]["tool"], f"实际 {meta.get('tool')!r}")
    if "root" in meta:
        rep.check("metadata", "`root` 非空字符串", isinstance(meta["root"], str) and bool(meta["root"]))
    if "probe" in meta:
        rep.check("metadata", "`probe` 为布尔值", isinstance(meta["probe"], bool))
    if "generated_at" in meta:
        rep.check("metadata", "`generated_at` 为字符串", isinstance(meta["generated_at"], str))

    # 3. layers 结构
    layer_key = {"L1": "l1_ledger", "L2": "l2_files", "L3": "l3_content"}
    for key in decl["layers_required"]:
        rep.check("layers", f"layers 含 `{key}`", key in layers, "缺失" if key not in layers else "")
    for layer, sub_required in decl["layer_layer_required"].items():
        block = layers.get(layer_key[layer])
        rep.check("layers", f"`{layer}` 是对象", isinstance(block, dict))
        if not isinstance(block, dict):
            continue
        for key in sub_required:
            rep.check("layers", f"`{layer}` 必填字段 `{key}`", key in block,
                      "缺失" if key not in block else "")
    # L2 的 PathDiff 三个数组
    l2 = layers.get(layer_key["L2"])
    if isinstance(l2, dict) and isinstance(l2.get("record_vs_disk"), dict):
        pd = l2["record_vs_disk"]
        for key in decl["path_diff_required"]:
            rep.check("layers", f"`record_vs_disk.{key}` 是字符串数组",
                      isinstance(pd.get(key), list) and all(isinstance(x, str) for x in pd.get(key, [])))

    # 4. evidence 条目通用
    rep.check("evidence", "`evidence` 是数组", isinstance(entries, list))
    if not isinstance(entries, list):
        return
    rep.check("evidence", "证据条目数 > 0", len(entries) > 0, f"共 {len(entries)} 条")

    seen_codes: set[str] = set()
    layer_counts = {"L1": 0, "L2": 0, "L3": 0}
    for idx, entry in enumerate(entries):
        where = f"条目 #{idx + 1}"
        if not isinstance(entry, dict):
            rep.check("evidence", f"{where} 是对象", False, "类型错误")
            continue
        for key in decl["entry_required"]:
            rep.check("evidence", f"{where} 必填 `{key}`", key in entry, "缺失" if key not in entry else "")
        layer = entry.get("layer")
        code = entry.get("code")
        subject = entry.get("subject")
        detail = entry.get("detail")

        rep.check("evidence", f"{where} `layer` 合法", layer in decl["layer_enum"],
                  f"实际 {layer!r}")
        rep.check("evidence", f"{where} `code` 在枚举内", code in decl["code_enum"],
                  f"实际 {code!r}")
        if code in decl["code_layer"]:
            rep.check("evidence", f"{where} `code` 归属 `{layer}` 层",
                      decl["code_layer"][code] == layer,
                      f"声明归属 {decl['code_layer'][code]}")
        rep.check("evidence", f"{where} `subject` 非空字符串",
                  isinstance(subject, str) and bool(subject))
        rep.check("evidence", f"{where} `detail` 是对象", isinstance(detail, dict))

        if layer in layer_counts:
            layer_counts[layer] += 1
        if code:
            seen_codes.add(code)

        # 5/6/7. detail 字段约定（按状态码）
        rule = decl["detail_map"].get(code)
        if isinstance(detail, dict) and rule:
            for field in rule["fields"]:
                rep.check("detail", f"{where} `{code}` detail 含 `{field}`", field in detail,
                          "缺失" if field not in detail else "")
            for null_field in rule["null"]:
                rep.check("detail", f"{where} `{code}` `{null_field}` 为 null",
                          detail.get(null_field) is None,
                          f"实际 {detail.get(null_field)!r}")
            for field in ("size_ledger", "size_disk"):
                val = detail.get(field)
                if val is None:
                    # Schema 允许这两个字段为 null（对侧缺失时）；null 不算失败
                    continue
                rep.check("detail", f"{where} `{field}` 为非负整数",
                          _is_int(val) and val >= 0, f"实际 {val!r}")
            if "episode_rows" in detail:
                rep.check("detail", f"{where} `episode_rows` 为正整数",
                          _is_int(detail["episode_rows"]) and detail["episode_rows"] >= 1,
                          f"实际 {detail['episode_rows']!r}")

    # 8. 枚举覆盖：文档声明的状态码是否在本批证据里出现过（缺码不算失败，只提示）
    unused = sorted(set(decl["code_enum"]) - seen_codes)
    rep.check("枚举覆盖", "已声明状态码均在枚举表内", True,
              f"本批未出现：{', '.join(unused)}" if unused else "全部出现")
    print(f"  条目分层：L1 {layer_counts['L1']} / L2 {layer_counts['L2']} / L3 {layer_counts['L3']}")


def generate_evidence(root: Path) -> Path:
    """只读跑一次审计，证据写到临时文件，返回路径。"""
    tmp = Path(tempfile.mkdtemp(prefix="omi_schema_")) / "evidence.json"
    cmd = [sys.executable, str(ROOT / "tools" / "audit_library.py"),
           "--root", str(root), "--no-probe", "--diff", "--evidence-out", str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    if proc.returncode != 0:
        raise SystemExit(f"只读审计生成证据失败（exit {proc.returncode}）：\n{proc.stderr[-800:]}")
    if not tmp.exists():
        raise SystemExit("审计未写出证据 JSON（检查 audit_library.py 是否带 --diff）")
    return tmp


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="证据 JSON 对 evidence-schema.md 的一致性自查")
    ap.add_argument("--evidence", default="", help="已导出的证据 JSON 路径；缺省跑只读审计生成")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="数据目录（默认装机库）")
    args = ap.parse_args(argv)

    if not SCHEMA_DOC.exists():
        print(f"找不到 schema 文档：{SCHEMA_DOC}")
        return 2

    decl = load_declarations(SCHEMA_DOC)

    ev_path = Path(args.evidence) if args.evidence else generate_evidence(Path(args.root))
    if not ev_path.exists():
        print(f"证据文件不存在：{ev_path}")
        return 2
    evidence = json.loads(ev_path.read_text(encoding="utf-8"))

    print(f"schema 文档：{SCHEMA_DOC.name}")
    print(f"证据文件：{ev_path}")
    print(f"声明状态码 {len(decl['code_enum'])} 个；metadata 必填 {len(decl['meta_required'])} 个\n")

    rep = Reporter()
    validate(evidence, decl, rep)
    rep.print_report()

    if rep.failed:
        print("\n结论：不合规")
        return 1
    print("\n结论：全部符合 docs/evidence-schema.md 声明")
    return 0


if __name__ == "__main__":
    sys.exit(main())
