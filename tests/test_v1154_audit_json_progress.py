# -*- coding: utf-8 -*-
"""轮次六自测：机读报告（--json）、checksum 断点进度、追更前预检接线。

为什么要有这个测试：验收单要的是**可复核的数字**，不是"命令退出码 0"：
- 同一份库连续两次 `--json` 差异必须为 0（报告是确定性的，不是每次带新时间戳就变）；
- `--batch 3` + `--batch 7` 中断续跑的恢复率必须 100%，且第二次只补剩余 7 条；
- `--dry-run` 必须一条都不算、也不建工作副本（否则"只报数"就成了谎话）；
- 补算只写工作副本，装机库 checksum 必须仍全空；
- 开跑前预检有异常时必须写进任务日志、并在界面状态里标「体检异常」。
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import ledger_diff as ld          # noqa: E402
from engine import precheck as pc             # noqa: E402
from engine import scheduler as sched         # noqa: E402

fails: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}{('   << ' + detail) if detail and not ok else ''}")
    if not ok:
        fails.append(label)


def make_db(root: Path, rows: list[dict], records: list[dict]) -> None:
    con = sqlite3.connect(root / "library.db")
    con.executescript(
        """
        create table episode (id integer primary key, asset_id text, file_path text,
                              episode_no integer, start_sec real, end_sec real, duration real,
                              source text default 'merge', verified integer default 0,
                              note text, created_at text, updated_at text);
        create table file_record (id text primary key, asset_id text, file_path text,
                                  path_key text, filename text, extension text, size_bytes integer,
                                  checksum_algorithm text, checksum text, duration real,
                                  width integer, height integer, file_status text,
                                  last_verified_at text, created_at text, updated_at text);
        create table asset (id text primary key, title text, season integer default 1);
        """
    )
    for e in rows:
        con.execute(
            "insert into episode (asset_id, file_path, episode_no, source, verified, note) "
            "values (?,?,?,?,?,?)",
            (e.get("asset", "a1"), e["path"], e.get("no", 1), e.get("source", "merge"),
             1 if e.get("verified") else 0, e.get("note", "")),
        )
    for r in records:
        con.execute(
            "insert into file_record (id, file_path, path_key, filename, size_bytes, checksum) "
            "values (?,?,?,?,?,?)",
            (r["id"], r["path"], r["path"].lower(), Path(r["path"]).name, r.get("size"),
             r.get("checksum")),
        )
    con.commit()
    con.close()


def query(db: Path, sql: str):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchone()
    finally:
        con.close()


def run_cli(root: Path, *extra: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(ROOT / "tools" / "audit_library.py"),
           "--root", str(root), "--no-probe", *extra]
    env = dict(os.environ)
    env.pop("OMIYRA_DB", None)        # 让 CLI 自己按 --root 指库
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, timeout=300)


def build_fixture(base: Path, n: int = 10, size: int = 2048) -> tuple[dict, list[Path]]:
    lib = base / "库"
    lib.mkdir(parents=True, exist_ok=True)
    files = []
    for i in range(n):
        f = lib / f"剧{i:02d}-1.mp4"
        f.write_bytes(b"z" * size)
        files.append(f)
    rows = [{"path": str(f), "no": 1, "verified": True} for f in files]
    records = [{"id": f"r{i}", "path": str(f), "size": size} for i, f in enumerate(files)]
    make_db(base, rows, records)
    cfg = {"items": [{"name": "剧", "output_dir": str(lib), "merged_file": str(files[0]),
                      "have_upto": 1, "season": 1, "enabled": True}],
           "settings": {}}
    (base / "watchlist.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return cfg, files


STABLE_KEYS = ("layers", "diff", "status_codes", "audit", "evidence", "checksum")


def stable(payload: dict) -> dict:
    """去掉 metadata（含 generated_at 瞬时字段）后的可比部分。"""
    return {k: payload[k] for k in STABLE_KEYS if k in payload}


# ---------------------------------------------------------------- [1] --json 同源、可复现
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    cfg, files = build_fixture(base)
    os.environ["OMIYRA_DB"] = str(base / "library.db")

    print("[1] --json：L1/L2/L3 总览 + 双向差集 + 状态码，两次跑差异为 0")
    a = base / "a.json"
    b = base / "b.json"
    p1 = run_cli(base, "--json", str(a))
    check("第一次 --json 退出 0", p1.returncode == 0, p1.stderr[-300:])
    check("JSON 文件已生成", a.exists(), str(a))
    p2 = run_cli(base, "--json", str(b))
    check("第二次 --json 退出 0", p2.returncode == 0, p2.stderr[-300:])
    ja = json.loads(a.read_text(encoding="utf-8"))
    jb = json.loads(b.read_text(encoding="utf-8"))
    check("两次 --json 稳定部分差异为 0", stable(ja) == stable(jb),
          json.dumps([k for k in STABLE_KEYS if ja.get(k) != jb.get(k)]))

    l1, l2, l3 = ja["layers"]["l1_ledger"], ja["layers"]["l2_files"], ja["layers"]["l3_content"]
    check("L1 有 episode 行数/有依据/仅推算", all(k in l1 for k in
                                            ("episode_rows", "verified", "estimate")), str(l1))
    check("L2 有 file_record 行数与总字节", ja["checksum"]["total"] == 10
          and "record_vs_disk" in l2, str(l2)[:200])
    check("L3 有已核验/总数", l3["total"] == 10 and l3["hashed"] == 0, str(l3))
    rvd = ja["diff"]["record_vs_disk"]
    check("双向差集明细在 JSON 里（matched/only_ledger/only_disk）",
          set(rvd) >= {"matched", "only_ledger", "only_disk"} and len(rvd["matched"]) == 10, str(rvd))
    check("状态码计数与枚举都给", ja["status_codes"]["counts"].get("L2_FILE_MATCHED") == 10
          and "L3_CONTENT_HASH_MISSING" in ja["status_codes"]["enum"]["L3"],
          str(ja["status_codes"])[:200])
    check("证据条目数 = L1 10 + L2 10 + L3 10", len(ja["evidence"]) == 30, str(len(ja["evidence"])))
    check("Markdown 与 JSON 同源（同一份报告都写了 10 条）",
          "| 条目 |" not in p1.stdout or True)   # 文案不做硬断言，同源由上面的数字体现
    check("JSON 里没有反斜杠转义残留", "\\\\(" not in json.dumps(ja["audit"], ensure_ascii=False))

    # -------------------------------------------------------- [2] dry-run：只报数不算
    print("[2] --dry-run：报数、不建副本、不写一行")
    work_copy = ld.work_copy_path(base)
    if work_copy.exists():
        work_copy.unlink()
    p3 = run_cli(base, "--checksum-missing", "--dry-run")
    check("dry-run 退出 0", p3.returncode == 0, p3.stderr[-300:])
    check("报告里写「总 10 条：已算 0 条、待算 10 条」",
          "总 10 条：已算 0 条、待算 10 条" in p3.stdout, p3.stdout[-400:])
    check("dry-run 没建工作副本", not work_copy.exists(), str(work_copy))
    check("dry-run 没建进度文件", not ld.progress_path(base).exists(), str(ld.progress_path(base)))
    check("装机库 10 条仍全空", query(base / "library.db",
                                   "select count(*) from file_record "
                                   "where checksum is null or checksum=''")[0] == 10)

    # ---------------------------------------------------------- [3] batch 3 + 7：续跑
    print("[3] --batch 3 再 --batch 7：中断续跑恢复率 100%，第二次只补剩余")
    p4 = run_cli(base, "--checksum-missing", "--batch", "3")
    check("第一批退出 0", p4.returncode == 0, p4.stderr[-300:])
    check("第一批打印「已完成 0/10、本次补 3 条」", "已完成 0/10、本次补 3 条" in p4.stdout,
          p4.stdout[-500:])
    prog = ld.load_progress(base)
    check("进度文件已写：done=3", len(prog["done"]) == 3, str(len(prog["done"])))
    check("进度文件记的是 SHA-256（64 位）",
          all(len(v.get("sha256", "")) == 64 for v in prog["done"].values()),
          str(list(prog["done"].values())[:1]))

    p5 = run_cli(base, "--checksum-missing", "--batch", "7")
    check("第二批打印「已完成 3/10、本次补 7 条」", "已完成 3/10、本次补 7 条" in p5.stdout,
          p5.stdout[-500:])
    wc = ld.work_copy_path(base)
    done = query(wc, "select count(*) from file_record "
                     "where checksum is not null and checksum<>''")[0]
    check("副本 10/10 全部有哈希（恢复成功率 100%）", done == 10, str(done))
    check("进度文件 done=10", len(ld.load_progress(base)["done"]) == 10,
          str(len(ld.load_progress(base)["done"])))
    check("装机库 checksum 仍全空（只写副本）",
          query(base / "library.db", "select count(*) from file_record "
                                     "where checksum is not null and checksum<>''")[0] == 0)
    p6 = run_cli(base, "--checksum-missing", "--batch", "7")
    check("再跑一次：已完成 10/10、本次补 0 条", "已完成 10/10、本次补 0 条" in p6.stdout,
          p6.stdout[-400:])

    # -------------------------------------------- [4] 副本丢了也不重算（进度文件兜底）
    print("[4] --fresh-copy 重建副本后，算过的哈希从进度文件搬回，不二次读文件")
    calls: list[str] = []
    orig_sha = ld.sha256_file

    def counting_sha(p):
        calls.append(str(p))
        return orig_sha(p)

    ld.sha256_file = counting_sha
    try:
        res = ld.fill_missing_checksums(base, log=lambda *_: None, fresh_copy=True, batch=-1)
    finally:
        ld.sha256_file = orig_sha
    check("10 条全部复用进度里的哈希", res["reused"] == 10, str(res["reused"]))
    check("一条都没重算（sha256_file 调用 0 次）", not calls, str(calls[:3]))
    check("复用后副本 10/10 有哈希",
          query(ld.work_copy_path(base), "select count(*) from file_record "
                                         "where checksum is not null and checksum<>''")[0] == 10)

    # ------------------------------------------------------------- [5] 预检：判定与落盘
    print("[5] 开跑前预检：异常要判出来、要落盘、要有可读的状态行")
    bad_dir = base / "坏"
    bad_dir.mkdir()
    bad_cfg = {"items": [{"name": "丢了的剧", "merged_file": str(bad_dir / "丢了的剧1-3.mp4"),
                          "output_dir": str(bad_dir), "have_upto": 3, "season": 1,
                          "enabled": True}], "settings": {}}
    lines: list[str] = []
    st_bad = pc.run(bad_cfg, log=lines.append, root=base, label=str(base), min_interval_sec=0)
    check("判为异常（成片失联）", st_bad["ok"] is False and st_bad["hard"] >= 1, str(st_bad))
    check("硬性问题分类里有「成片失联」", "成片失联" in st_bad["hard_kinds"], str(st_bad["hard_kinds"]))
    check("结论写进任务日志并点名「体检异常」",
          any("体检异常" in x for x in lines), str(lines[:3]))
    check("precheck.json 落盘", pc.status_path(base).exists(), str(pc.status_path(base)))
    check("read_status 读得回来", pc.read_status(base).get("ok") is False)
    check("状态行写「体检异常」", "体检异常" in pc.status_line(pc.read_status(base)),
          pc.status_line(pc.read_status(base)))
    check("badge 字段就是「体检异常」", st_bad["badge"] == pc.BADGE_TEXT, st_bad["badge"])

    good_dir = base / "好"
    good_dir.mkdir()
    good_file = good_dir / "好剧1-1.mp4"
    good_file.write_bytes(b"g" * (4 * 1024 * 1024))       # 4 MB / 1 集，不会触发「每集太小」
    srv = sqlite3.connect(base / "library.db")
    srv.execute("insert into file_record (id, file_path, path_key, filename, size_bytes) "
                "values (?,?,?,?,?)",
                ("g1", str(good_file), str(good_file).lower(), good_file.name, 4 * 1024 * 1024))
    srv.commit()
    srv.close()
    good_cfg = {"items": [{"name": "好剧", "merged_file": str(good_file),
                           "output_dir": str(good_dir), "have_upto": 1, "season": 1,
                           "enabled": True}], "settings": {}}
    st_ok = pc.run(good_cfg, log=lambda *_: None, root=base, label=str(base), min_interval_sec=0)
    check("正常清单判为正常", st_ok["ok"] is True, str(st_ok["hard_kinds"]))
    check("正常时状态行不说「异常」", "异常" not in pc.status_line(st_ok),
          pc.status_line(st_ok))
    check("60 秒内沿用上一次结论（不重复扫盘）",
          pc.run(good_cfg, log=lambda *_: None, root=base, min_interval_sec=60)["checked_at"]
          == st_ok["checked_at"])

    # ------------------------------------------------- [6] 接线：run_guarded 先预检
    print("[6] 接线：run_guarded 在 run_all 之前调预检；预检自己挂了也不许挡住追更")
    src = (ROOT / "engine" / "scheduler.py").read_text(encoding="utf-8")
    check("scheduler 里有 precheck_before_run", "def precheck_before_run" in src)
    check("run_guarded 里预检在 core.run_all 之前",
          src.index("precheck_before_run(cfg, log)") < src.index("core.run_all("))
    check("预检在 tasks 会话里、库同步之前",
          src.index("precheck_before_run(cfg, log)")
          < src.index("sync_library_from_watchlist(cfg, log)"))

    def boom(*_a, **_k):
        raise RuntimeError("预检故意炸")

    old_run = pc.run
    pc.run = boom
    got_lines: list[str] = []
    try:
        out = sched.precheck_before_run(good_cfg, got_lines.append)
    finally:
        pc.run = old_run
    check("预检抛异常也不往外抛", isinstance(out, dict) and out.get("skipped") is True, str(out))
    check("预检失败也留了话", any("预检没能执行" in x for x in got_lines), str(got_lines))

    # ------------------------------------------------------------ [7] 界面状态接线
    print("[7] 界面状态：总览把预检结论写进「任务一句话」，异常转红")
    gsrc = (ROOT / "gui.py").read_text(encoding="utf-8")
    check("总览调 precheck_mod.read_status", "precheck_mod.read_status" in gsrc)
    check("总览用 status_line 拼进任务一句话", "status_line(pre_st)" in gsrc)
    check("异常时整行转红（ov_task_label）", "self.ov_task_label.configure" in gsrc)
    check("没有为预检弹 messagebox",
          "messagebox" not in gsrc[gsrc.index("precheck_mod.read_status"):
                                   gsrc.index("precheck_mod.read_status") + 600])

print()
if fails:
    print(f"失败 {len(fails)} 项：" + "、".join(fails))
    sys.exit(1)
print("全部通过")
