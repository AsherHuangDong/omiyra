# 回归基线

这里存放"改造前后应当一致"的证据，用于 P2 之后每一步都拿它做对比。

## 为什么只有计数和哈希，没有剧名

`watchlist.json` 里是用户实际的追更内容（剧名、站点地址）。本仓库是公开仓库，
把剧名与 URL 写进测试基线等于把用户内容公开。因此基线只记录：

- 条目数、启用数、`rev`、文件字节数、文件 SHA-256；
- 每种 `kind` 的条目数；
- `progress.json` 的契约（`schema_version` + 每部结果的字段名）；
- 一次单条检查的**结构结论**（`status` / `code` / `new` / `have` / `latest`，不含名称）。

判断"行为没变"靠的是这些结构不变量，而不是把原文抄一遍。

## 当前基线

`snapshot.json`，采集于 2026-12-27（P1 完成后）。

## 怎么用

```powershell
# 重新采集（会覆盖 snapshot.json，需要人工确认 diff 是否有解释）
# 见本文件末尾的采集脚本说明
```

对比时看三件事：

1. `watchlist.items / enabled / kinds` 是否变化 —— 变化必须有明确原因；
2. `progress_contract.item_fields` 是否只增不减 —— 删字段属于破坏性变更；
3. `single_item_check.code` 是否仍然是 `NO_UPDATE` —— 同一部剧在同一时点结论应当可复现。

## 注意

- `rev` 会因正常运行（检查、增删改）而变化，**不属于回归失败**；
- `watchlist.sha256` 同理，只能用来判断"两次采集之间是否被写过"。
