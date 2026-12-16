"""插件内自动打本页。

复用当前定制版的 EndgamePlanTab 实现；实际逻辑走 coco_src 镜像，
与宿主 src 中的同名类隔离。插件停用时宿主不会导入本模块。
"""
from coco_src.gui.EndgamePlanTab import EndgamePlanTab as EndgameTab

__all__ = ['EndgameTab']
