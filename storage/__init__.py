# -*- coding: utf-8 -*-
"""存储层：清单、设置、运行状态、历史的唯一读写入口。

外部代码（GUI / CLI / 未来的 Engine 服务层）只依赖 storage.repository，
不直接碰 watchlist.json / state.json / runs.json。
"""
