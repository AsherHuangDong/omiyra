# 体检证据口径与证据 JSON Schema（L1 / L2 / L3）

版本：schema v1.0
适用范围：`tools/audit_library.py`（`--diff` / `--evidence-out`）与 `engine/ledger_diff.py`
性质：本工具自有字段定义，不引入共享运行时；状态码枚举以 `engine/ledger_diff.py::LAYER_CODES` 为代码来源。

## 1. 三层证据口径

体检是**只读体检**：只输出证据，不自动修复、不删账本差异、不写装机库（checksum 补算写在
sqlite backup 工作副本上）。结论按三层分开，层与层之间不互相替代：

| 层 | 名称 | 比对对象 | 证据来源 | 口径要点 |
| --- | --- | --- | --- | --- |
| L1 | 记录层（ledger record） | `episode` 表逐行 | `episode.verified` / `episode.source` / `episode.file_path` | 只有 `verified=1` 才算「有文件依据」；`verified<>1`（含 `log` 回溯、`estimate` 均分）只是推算，单列证据，**不进入 L2 文件差集** |
| L2 | 文件层（file） | `file_record` 索引 ↔ 磁盘实际文件 | `file_record.file_path` / `size_bytes`；磁盘扫描清单 `output_dir`，跳过半成品与非视频 | 文件差集**只**以 `file_record` 为账本侧来源；L1 的推算记录不参与本层 |
| L3 | 内容层（content） | `file_record` 的 checksum 覆盖与字节一致性 | `file_record.checksum` / `checksum_algorithm` / `size_bytes` ↔ 磁盘文件大小 | 不解码、不探测时长；哈希为空即未做内容核验 |

> L1 → 磁盘的「有依据记录在不在磁盘」是 L1 交叉核对，不是 L2 文件差集；报告中两节分列。

## 2. (a) 统一状态码映射

状态码是证据条目 `code` 字段的合法取值，按层分组。新增状态码必须先扩本节与
`LAYER_CODES` 枚举，再改代码。

| 状态码 | 层 | 含义 | 触发条件 | 主要来源字段 |
| --- | --- | --- | --- | --- |
| `L1_RECORD_VERIFIED` | L1 | 有文件依据的记录 | `episode.verified = 1`，且 `file_path` 非空 | `episode.file_path`, `episode.source` |
| `L1_RECORD_ESTIMATE` | L1 | 仅推算的记录 | `episode.verified` 为空或 `<>1`，`file_path` 非空 | `episode.source`（`log` / `estimate`） |
| `L2_FILE_MATCHED` | L2 | 索引与磁盘两边都有 | 路径归一化后同时出现在 `file_record` 与磁盘扫描结果，且字节一致 | `file_record.size_bytes` ↔ 磁盘 `st_size` |
| `L2_FILE_ONLY_LEDGER` | L2 | 账本有、磁盘没有（A−B） | 路径在 `file_record`，磁盘扫描不到 | `file_record.file_path` |
| `L2_FILE_ONLY_DISK` | L2 | 磁盘有、索引没有（B−A） | 路径在磁盘扫描结果，`file_record` 没有 | 磁盘扫描路径 |
| `L3_CONTENT_HASHED` | L3 | 已做内容核验 | `checksum` 非空，且索引字节与磁盘实际一致 | `file_record.checksum`, `checksum_algorithm` |
| `L3_CONTENT_HASH_MISSING` | L3 | 未做内容核验 | `checksum` 为空；索引字节与磁盘一致 | `file_record.checksum` |
| `L3_CONTENT_SIZE_MISMATCH` | L3 | 字节不一致 | 索引 `size_bytes` 与磁盘实际大小不符（无论哈希是否已算） | `file_record.size_bytes` ↔ 磁盘 `st_size` |
| `L3_CONTENT_UNREADABLE` | L3 | 读不了 / 计算期间大小变动 | 打开失败、`stat` 失败，或算前算后大小不一致（补算时跳过该条） | 异常类型记录在运行日志 |

归一化键：`os.path.normcase(os.path.abspath(path))`，Windows 不区分大小写；
磁盘侧只扫清单里出现过的 `output_dir`（不递归子目录），跳过
`.tmp / .part / .building / .download / .crdownload` 后缀。

## 3. (b) 运行元信息（run metadata）字段

`metadata` 描述「这次跑的是哪份库、用什么跑的」，不含任何账本结论。两次审计对账时，
**只比对 `layers` 与 `evidence`，`metadata.generated_at` 等运行瞬时字段不参与 diff**。

| 字段 | 类型 | 含义 | 参与两次 diff |
| --- | --- | --- | --- |
| `schema_version` | string | 证据 schema 版本，当前 `"1.0"` | 是 |
| `tool` | string | 产出工具标识，固定 `"omiyra-audit"` | 是 |
| `tool_version` | string | 工具版本号（取自 `brand.VERSION`） | 是 |
| `generated_at` | string | 运行时刻，ISO-8601 秒级 | 否（瞬时字段） |
| `root` | string | 本次体检的数据目录绝对路径 | 是 |
| `probe` | boolean | 是否做了 ffprobe 时长体检 | 是 |
| `python` | string | 解释器版本（`sys.version` 首段） | 否 |
| `platform` | string | 运行平台（`sys.platform`） | 否 |

## 4. (c) 证据格式 JSON Schema

### 4.1 顶层结构

```json
{
  "metadata": { "...": "RunMetadata" },
  "layers": { "...": "Layers" },
  "evidence": [ { "...": "EvidenceEntry" } ]
}
```

### 4.2 JSON Schema（Draft-07，本工具自有字段）

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "$id": "https://omiyra.local/schemas/audit-evidence-1.0.json",
  "title": "OMIYRA 体检证据",
  "type": "object",
  "required": ["metadata", "layers", "evidence"],
  "properties": {
    "metadata": { "$ref": "#/definitions/RunMetadata" },
    "layers": { "$ref": "#/definitions/Layers" },
    "evidence": {
      "type": "array",
      "items": { "$ref": "#/definitions/EvidenceEntry" }
    }
  },
  "definitions": {
    "RunMetadata": {
      "type": "object",
      "required": ["schema_version", "tool", "tool_version", "generated_at", "root", "probe"],
      "properties": {
        "schema_version": { "type": "string", "const": "1.0" },
        "tool": { "type": "string", "const": "omiyra-audit" },
        "tool_version": { "type": "string" },
        "generated_at": { "type": "string", "format": "date-time" },
        "root": { "type": "string", "minLength": 1 },
        "probe": { "type": "boolean" },
        "python": { "type": "string" },
        "platform": { "type": "string" }
      },
      "additionalProperties": true
    },
    "Layers": {
      "type": "object",
      "required": ["l1_ledger", "l2_files", "l3_content"],
      "properties": {
        "l1_ledger": { "$ref": "#/definitions/L1Ledger" },
        "l2_files": { "$ref": "#/definitions/L2Files" },
        "l3_content": { "$ref": "#/definitions/L3Content" }
      },
      "additionalProperties": false
    },
    "L1Ledger": {
      "type": "object",
      "required": ["episode_rows", "verified", "estimate", "verified_paths", "estimate_paths"],
      "properties": {
        "episode_rows": { "type": "integer", "minimum": 0 },
        "verified": { "type": "integer", "minimum": 0 },
        "estimate": { "type": "integer", "minimum": 0 },
        "verified_paths": { "type": "integer", "minimum": 0 },
        "estimate_paths": { "type": "integer", "minimum": 0 },
        "by_source": { "type": "object" },
        "paths": {
          "type": "object",
          "properties": {
            "verified": { "type": "array", "items": { "type": "string" } },
            "estimate": { "type": "array", "items": { "type": "string" } }
          }
        }
      },
      "additionalProperties": false
    },
    "L2Files": {
      "type": "object",
      "required": ["record_vs_disk"],
      "properties": {
        "record_vs_disk": { "$ref": "#/definitions/PathDiff" },
        "disk": {
          "type": "object",
          "properties": {
            "count": { "type": "integer", "minimum": 0 },
            "bytes": { "type": "integer", "minimum": 0 }
          },
          "additionalProperties": false
        },
        "note": { "type": "string" }
      },
      "additionalProperties": false
    },
    "L3Content": {
      "type": "object",
      "required": ["total", "hashed", "missing", "missing_bytes"],
      "properties": {
        "total": { "type": "integer", "minimum": 0 },
        "hashed": { "type": "integer", "minimum": 0 },
        "missing": { "type": "integer", "minimum": 0 },
        "missing_bytes": { "type": "integer", "minimum": 0 },
        "algorithms": { "type": "array", "items": { "type": "string" } }
      },
      "additionalProperties": false
    },
    "PathDiff": {
      "type": "object",
      "required": ["matched", "only_ledger", "only_disk"],
      "properties": {
        "matched": { "type": "array", "items": { "type": "string" } },
        "only_ledger": { "type": "array", "items": { "type": "string" } },
        "only_disk": { "type": "array", "items": { "type": "string" } }
      },
      "additionalProperties": false
    },
    "EvidenceEntry": {
      "type": "object",
      "required": ["layer", "code", "subject", "detail"],
      "properties": {
        "layer": { "type": "string", "enum": ["L1", "L2", "L3"] },
        "code": {
          "type": "string",
          "enum": [
            "L1_RECORD_VERIFIED", "L1_RECORD_ESTIMATE",
            "L2_FILE_MATCHED", "L2_FILE_ONLY_LEDGER", "L2_FILE_ONLY_DISK",
            "L3_CONTENT_HASHED", "L3_CONTENT_HASH_MISSING",
            "L3_CONTENT_SIZE_MISMATCH", "L3_CONTENT_UNREADABLE"
          ]
        },
        "subject": { "type": "string", "minLength": 1, "description": "证据主体：归一化后的文件路径" },
        "detail": {
          "type": "object",
          "properties": {
            "episode_rows": { "type": "integer", "minimum": 1 },
            "size_ledger": { "type": ["integer", "null"], "minimum": 0 },
            "size_disk": { "type": ["integer", "null"], "minimum": 0 },
            "algorithm": { "type": ["string", "null"] }
          },
          "additionalProperties": true
        }
      },
      "additionalProperties": false
    }
  }
}
```

### 4.3 条目 `detail` 字段约定

| `code` | `detail` 字段 |
| --- | --- |
| `L1_RECORD_VERIFIED` / `L1_RECORD_ESTIMATE` | `episode_rows`：该路径下的 episode 行数 |
| `L2_FILE_MATCHED` | `size_ledger`（索引字节）、`size_disk`（磁盘字节） |
| `L2_FILE_ONLY_LEDGER` | `size_ledger`、`size_disk: null` |
| `L2_FILE_ONLY_DISK` | `size_ledger: null`、`size_disk` |
| `L3_CONTENT_HASHED` | `size_ledger`、`size_disk`、`algorithm` |
| `L3_CONTENT_HASH_MISSING` / `L3_CONTENT_SIZE_MISMATCH` | `size_ledger`、`size_disk`（文件不在磁盘时 `size_disk` 取 null）；`algorithm: null` |
| `L3_CONTENT_UNREADABLE` | 补算时读不了 / 计算期间大小变动的条目跳过不写哈希，该码不产出证据条目，异常类型记在运行日志 |

## 5. 示例（节选）

```json
{
  "metadata": {
    "schema_version": "1.0",
    "tool": "omiyra-audit",
    "tool_version": "1.15.4",
    "generated_at": "2026-12-31T23:59:00",
    "root": "C:\\Users\\me\\AppData\\Local\\Programs\\OMIYRA",
    "probe": false,
    "python": "3.12.10",
    "platform": "win32"
  },
  "layers": {
    "l1_ledger": { "episode_rows": 1429, "verified": 149, "estimate": 1280,
                    "verified_paths": 131, "estimate_paths": 124 },
    "l2_files": { "record_vs_disk": { "matched": 140, "only_ledger": 23, "only_disk": 2 },
                  "disk": { "count": 142, "bytes": 454835443200 } },
    "l3_content": { "total": 163, "hashed": 0, "missing": 163, "missing_bytes": 500556209335,
                    "algorithms": [] }
  },
  "evidence": [
    { "layer": "L1", "code": "L1_RECORD_VERIFIED", "subject": "F:\\girls\\剧1-1.mp4",
      "detail": { "episode_rows": 12 } },
    { "layer": "L2", "code": "L2_FILE_ONLY_LEDGER", "subject": "F:\\girls\\丢了的1-4.mp4",
      "detail": { "size_ledger": 73400320, "size_disk": null } },
    { "layer": "L3", "code": "L3_CONTENT_HASH_MISSING", "subject": "F:\\girls\\剧1-1.mp4",
      "detail": { "size_ledger": 73400320, "size_disk": 73400320, "algorithm": null } }
  ]
}
```

## 6. 只读与隔离约束

- 体检过程不修改 `watchlist.json`、不动视频文件、不删账本差异；
- 索引库默认 `mode=ro` 打开；唯一显式写操作是 `--checksum-missing` 补算 checksum，
  写入目标为工作副本 `.work/audit_checksum/library.db`（sqlite backup API 从装机库复制），
  装机库 `library.db` 全程不被写；
- 工作副本是断点续跑的检查点：已算过的行绝不重算；中断后重跑只补剩余空值；
  `--fresh-copy` 可强制从装机库重新复制一份；
- 两次审计对账标准：同一份库连续两次运行，`layers` 与 `evidence` 完全一致（diff = 0）。
