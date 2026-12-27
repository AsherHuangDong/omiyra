# -*- coding: utf-8 -*-
"""错误码最小集（Phase 1 / T1.5）。

现状问题：引擎里 67 处 except 全部就地转成中文文案，界面与运行历史只能显示
一句字符串，「站点解析失败」和「源确实没更新」长得一样。

本模块只做两件事：
1. 定义 8 个稳定错误码，供界面、运行历史、日志共用；
2. 提供 classify()，把现有的 (status, message) 归类成错误码。

**约束**：本阶段只"追加" code 字段，不改任何既有文案与流程。归类是关键词
启发式，肯定会有判错的情况；P3 起改由各层主动上报 code，classify 退化为兜底。
"""
from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    """8 个错误码。值就是落盘值，不要随意改名（运行历史里存的是它）。"""

    NO_UPDATE = "NO_UPDATE"                      # 源没有更新，属正常结果
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"    # 源连不上 / 超时 / 全部候选不可用
    SOURCE_PARSE_FAILED = "SOURCE_PARSE_FAILED"  # 源能连上但页面/播放列表解析不了
    MATCH_UNRESOLVED = "MATCH_UNRESOLVED"        # 匹配不到归属（哪部剧/哪一季）
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"          # 下载失败（含分片、tdl）
    MERGE_REJECTED = "MERGE_REJECTED"            # 合并自检拒收 / 构建失败
    DISK_OR_PERMISSION = "DISK_OR_PERMISSION"    # 磁盘空间、权限、文件占用
    UNKNOWN = "UNKNOWN"                          # 兜底


# 界面文案（给用户看的一句话；内部细节仍写日志）
TEXT: dict[str, str] = {
    ErrorCode.NO_UPDATE.value: "源无更新",
    ErrorCode.SOURCE_UNAVAILABLE.value: "源不可用",
    ErrorCode.SOURCE_PARSE_FAILED.value: "站点解析失败",
    ErrorCode.MATCH_UNRESOLVED.value: "归属不明",
    ErrorCode.DOWNLOAD_FAILED.value: "下载失败",
    ErrorCode.MERGE_REJECTED.value: "合并拒收",
    ErrorCode.DISK_OR_PERMISSION.value: "磁盘或权限问题",
    ErrorCode.UNKNOWN.value: "其他失败",
}

# 这些关键词按顺序匹配，先命中先归类。顺序有意义：
# 「权限」类要先于通用的「失败」，否则会被吞成 UNKNOWN。
_RULES: list[tuple[str, tuple[str, ...]]] = [
    (ErrorCode.DISK_OR_PERMISSION.value, (
        "权限", "拒绝访问", "Access is denied", "PermissionError",
        "空间不足", "磁盘已满", "Errno 28", "No space",
        "另一个程序正在使用", "being used by another process",
    )),
    (ErrorCode.MERGE_REJECTED.value, (
        "自检", "拒收", "合并失败", "concat", "时长为 0", "比旧片小",
    )),
    (ErrorCode.DOWNLOAD_FAILED.value, (
        "下载失败", "分片", "tdl", "HTTP 4", "HTTP 5", "状态码",
    )),
    (ErrorCode.SOURCE_PARSE_FAILED.value, (
        "解析", "playlist", "播放列表", "剧集页", "m3u8", "JSON", "结构",
    )),
    (ErrorCode.SOURCE_UNAVAILABLE.value, (
        "不可用", "超时", "timeout", "Timeout", "Connection", "连接",
        "RemoteDisconnected", "Max retries", "SSL",
    )),
    (ErrorCode.MATCH_UNRESOLVED.value, (
        "匹配", "归属", "季", "找不到", "没有找到",
    )),
]


def text_of(code: str) -> str:
    """错误码 → 用户可读文案。未知码回落 UNKNOWN 的文案。"""
    return TEXT.get(str(code), TEXT[ErrorCode.UNKNOWN.value])


def classify(status: str, message: str, new: int = 0) -> str:
    """把现有 (status, message) 归到错误码。

    status 取值沿用现状：ok / error / skip / pending / updated / done。
    - 成功且没有新集 → NO_UPDATE
    - error / skip → 按 message 关键词归类
    - 其余成功但有过更新 → 不产生错误码，返回空串（调用方决定是否写字段）
    """
    status = (status or "").strip().lower()
    text = message or ""
    if status in ("ok", "updated", "done", "pending") and not new:
        return ErrorCode.NO_UPDATE.value
    if status in ("ok", "updated", "done") and new:
        return ""
    for code, words in _RULES:
        if any(w and w in text for w in words):
            return code
    return ErrorCode.UNKNOWN.value
