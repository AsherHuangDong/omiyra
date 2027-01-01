# A-001 契约确认 · TM-03（追更管家 OMIYRA）→ 总经办

- 确认日期：2027-01-01
- 契约登记：`D:\tools\manager\contracts\TG-CLI-CONTRACT-v1.md`（A-001，总经办登记）
- 上游主体：`tgsearch` v0.3.1（TM-02，commit `ea1ebd9` / tag `v0.3.1`）
- 样本：`D:\tools\manager\platform\contracts\tgsearch-pages-sample.txt`
  99,283 B，sha256 `e62b3d74305d78541dcfb21854851ab58e0ad91dd7071db6b5f5e110fd65d2e9`
  （仓库内副本 `tests/fixtures/tgsearch-pages-sample.txt`，**字节一致**，单测第一条断言核 sha256）

## 一、结论：三条兼容，全部确认

| # | 契约第三节第 2 条 | 确认 | 本侧实现位置 | 钉住的断言 |
| --- | --- | --- | --- | --- |
| ① | 只读 payload 段、跳过 `#` 行 | **确认** | `updater_core._tg_read_out()`（跳过 `#` 开头行，从前往后找第一段能解析的对象） | 样本首行是 `# tgsearch-evidence v1`、只有 1 行 `#`；读出的正是 payload 11 个键；**不含** meta 段字段（`readMode/tool/writtenAt/sourceDbMtime`）；裸 `read_json()` 读不出（返回 `{}`） |
| ② | 按 `nextCursor` 续翻、原样回传 | **确认** | `_tg_search_once(..., pages, cursor)` 透传 `-pages` / `-cursor`；`_tg_all_channels()` 用上一页 `nextCursor` 续翻 | 续翻命令行里 `-cursor` 后面就是样本那个游标**一字不改**；`-pages` 透传；游标形态 4 段 `rate\|peerId\|peerKind\|offsetId`；`hasMore=true` ⇒ 游标非空 |
| ③ | `hasMore=false` 即停，不拿空游标重试 | **确认** | `_tg_all_channels()` 里新增 `more[q]`：停不停只看 `hasMore`，游标只决定「还能翻时怎么走」；空游标不重试 | `hasMore=false` + 空游标 → 只搜 1 次；`hasMore=false` 但上游犯规留了游标 → **仍只搜 1 次**（不空转）；`hasMore=true` → 第二轮带同一游标 |

**契约生效条件第 2 条（TM-03 书面确认）就此满足。**

测试：`tests/test_tg_contract_a001.py`，**26 项全过，退出码 0**。

## 二、只对样本里真出现过的字段写断言

- payload 键（11）：`chatId / chatTitle / hasMore / hits / kind / meta / nextCursor / pages / query / scanned / total`
- meta 键（9）：`tool / version / writtenAt / status / readMode / sourceDbMtime / dataAgeSeconds / sha256 / size`
- 命中键（9）：`album / chatId / chatKind / chatTitle / chatUsername / date / groupedId / id / text`
- 相册项键（9）：`duration / ext / file / height / id / kind / size / width / text`
- `total`：只核「是整数」，**不核数值**（契约第四节：服务端估算值会漂，不作断言项）

## 三、没有样本支撑的部分，明确分开

`hasMore=false` 这个**状态**在样本里没有（样本是 `hasMore=true` + 有游标）。所以：

- 「`hasMore=false` 即停」的三条断言是**我方侧行为断言**（按契约第四节不变量构造 payload，
  只用了样本里真有的 `hasMore` / `nextCursor` 两个键，没有编造任何新字段）；
- 它们证明的是「我这边收到 false 一定停」，**不**证明「上游一定会给 false 且游标为空」——
  后者要等上游给一份到底页的真实样本，属**未验证项**。

## 四、边界

- 本确认只覆盖 `tgsearch` CLI 的 flag 与正文键；Wails 绑定签名与 GUI `/search` 响应体未纳入
  （与契约第四节一致，靠 `wails3 generate bindings` 兜底），本侧不对此作兼容承诺。
- 下游对两字段做「缺失容错」：没有 `pages` / `nextCursor` 的 0.3.0 输出照旧能读（断言里有一条
  老上游「无 `hasMore`」仍按「有游标就翻」走，命令行与 0.3.0 逐字一致）。
- 任一方向变更仍走：提出方 → 总经办登记（版本号 +0.1）→ 对方确认兼容 → 才可发。
