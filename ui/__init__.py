# -*- coding: utf-8 -*-
"""己间 OMIYRA 的界面层（主题 + 小组件）。

只有两个模块：
- `theme`：颜色/字号/间距令牌 + `apply(root)` 统一配 ttk 样式；
- `widgets`：区块、空状态、分割线这类与业务无关的视觉件。

不含任何业务逻辑，也不 import gui / updater_core 之外的东西。
"""
