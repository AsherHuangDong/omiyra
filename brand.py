"""品牌常量（唯一来源）

凡是"用户看得见的名字"都从这里取，避免同一名字散落在十几个文件里。
`01-品牌与视觉识别规范` 是这些值的依据：
- 产品名：己间 OMIYRA
- 代码/仓库/包名：小写 omiyra
- 口号：让数字，拥有自己的位置。

`TASKBAR_ID` 保持旧值不变，这是有意的：它是任务栏分组的内部身份，用户在界面上
永远看不到它；而 Windows 的任务栏固定信息是加密存储的，脚本无法在改名后重建，
改了它等于让用户手动取消固定再重新固定一次。详见 docs/P6_PLAN.md 决策点 A。
"""

APP_NAME = "己间 OMIYRA"          # 窗口标题、关于页
APP_NAME_SHORT = "OMIYRA"          # exe 名、计划任务名、目录名
SLOGAN = "让数字，拥有自己的位置。"
SLOGAN_EN = "A SPACE OF YOUR OWN."

# 版本号：这里是唯一来源（关于页、日志头都读它）。
# 发布时还要同步改 `packaging/version_info.txt` 里的 FileVersion/ProductVersion——
# 那是 PyInstaller 写进 exe 资源的东西，运行时读不到，所以只能两处一起改。
# v1.15.13（2027-01-01）：只升版本元数据，不改行为；一致性由
# `tests/test_version_consistency.py` 钉住（brand.VERSION / version_info 两组串 + 数字元组 /
# CHANGELOG 顶部条目），谁漏一处就当场红。
VERSION = "1.15.14"

# 计划任务名：每日追更 / 每小时回收站清理
TASK_NAME = "OMIYRA"
PURGE_TASK_NAME = "OMIYRA-回收站自动清理"

# 任务栏身份（AppUserModel.ID）—— 故意沿用旧值，见模块开头说明
TASKBAR_ID = "HuangDong.VideoUpdater"

# 安装位置（用户级，免管理员）
INSTALL_DIRNAME = "OMIYRA"


def window_title(extra: str = "") -> str:
    """窗口标题：`己间 OMIYRA` 或 `己间 OMIYRA · 媒体库`。"""
    return f"{APP_NAME} · {extra}" if extra else APP_NAME




