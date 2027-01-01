"""自查：版本号四处必须同口径（v1.15.13 起钉成断言）。

`brand.VERSION` 是运行时唯一来源；`packaging/version_info.txt` 是 PyInstaller 写进 exe
资源的东西（运行时读不到，只能静态改）；`CHANGELOG.md` 顶部条目是对外说法；
`git tag` 是发布标记（发版由董事长拍板，测试里不查）。

历史教训：v1.15.9 之后 `filevers` / `prodvers` 两个**数字元组**一直没跟，停在
`(1, 15, 9, 0)`，而两个**版本串**一路改到 1.15.12 —— exe 属性页上「文件版本」的
数字层面和字符串层面会显示成两个不同版本。所以这里数字元组也一并钉住。

跑法：`py -3.12 tests\test_version_consistency.py`
退出码：全过 0，任一项失败 1。
"""
import re
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import brand  # noqa: E402

VI = (TOOL / "packaging" / "version_info.txt").read_text(encoding="utf-8")
CL = (TOOL / "CHANGELOG.md").read_text(encoding="utf-8")

fail = 0
total = 0


def check(name, cond, extra=""):
    global fail, total
    total += 1
    print(("  OK   " if cond else "  FAIL ") + name + ("" if cond else f" | {extra}"))
    if not cond:
        fail += 1


def one(pattern, text, label):
    m = re.search(pattern, text)
    if not m:
        check(f"{label} 能在 version_info.txt 里找到", False, pattern)
        return None
    return m


ver = brand.VERSION
parts = [int(x) for x in ver.split(".")] if re.fullmatch(r"\d+\.\d+\.\d+", ver) else []

check("brand.VERSION 是 x.y.z（三段数字）", bool(parts), ver)

m_file = one(r"StringStruct\('FileVersion',\s*'([^']+)'\)", VI, "FileVersion 串")
m_prod = one(r"StringStruct\('ProductVersion',\s*'([^']+)'\)", VI, "ProductVersion 串")
m_fnum = one(r"filevers=\(([^)]*)\)", VI, "filevers 数字元组")
m_pnum = one(r"prodvers=\(([^)]*)\)", VI, "prodvers 数字元组")

check("version_info.FileVersion == brand.VERSION",
      bool(m_file) and m_file.group(1) == ver,
      f"{m_file.group(1) if m_file else '缺失'} != {ver}")
check("version_info.ProductVersion == brand.VERSION",
      bool(m_prod) and m_prod.group(1) == ver,
      f"{m_prod.group(1) if m_prod else '缺失'} != {ver}")


def nums(m):
    if not m:
        return []
    return [int(x.strip()) for x in m.group(1).split(",") if x.strip() != ""]


fnum, pnum = nums(m_fnum), nums(m_pnum)
check("version_info.filevers 前三位 == VERSION",
      len(parts) == 3 and fnum[:3] == parts,
      f"filevers={fnum} vs {parts}")
check("version_info.prodvers 前三位 == VERSION",
      len(parts) == 3 and pnum[:3] == parts,
      f"prodvers={pnum} vs {parts}")

heads = re.findall(r"^## (.+)$", CL, flags=re.M)
top = heads[0] if heads else ""
check("CHANGELOG 顶部条目带当前版本号",
      ver in top, f"顶部条目={top!r} 不含 {ver}")

print(f"\n{'全部通过' if not fail else f'失败 {fail} 项'}  （共 {total} 项）")
sys.exit(1 if fail else 0)
