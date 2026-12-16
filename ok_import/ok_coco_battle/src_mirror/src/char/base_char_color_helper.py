"""手机投屏下 BaseChar 的颜色/可用性适配辅助。

单独成模块是为了避免循环导入: BaseChar 被 BaseCombatTask 引用, 而颜色阈值常量
定义在 BaseCombatTask 里。这里用最小依赖 (只认 task.touch.is_phone_mirror) 做判定,
不反向 import BaseChar / BaseCombatTask。

所有判定都只在投屏下生效, PC / MuMu / 云游戏走原样。
"""

# 与 src.task.BaseCombatTask.PHONE_MIRROR_WHITE_TOLERANCE 保持一致。
# 这里写死数值而不是 import, 就是为了避开循环依赖; 改动时两处同步。
WHITE_TOLERANCE = 20


def is_phone_mirror(task):
    return getattr(getattr(task, 'touch', None), 'is_phone_mirror', False) is True


def skill_color(task, color):
    """技能图标颜色范围: 投屏下放宽白色区间, 否则原样返回。"""
    if not is_phone_mirror(task):
        return color
    widened = {}
    for channel, (low, high) in color.items():
        widened[channel] = (max(0, low - WHITE_TOLERANCE), min(255, high + WHITE_TOLERANCE))
    return widened


def liberation_box(task, half=0.030):
    """投屏下大招按钮的取样框: 围绕已校准的 r 键位画一个小方框。

    ``box_liberation`` 是 PC 布局的固定框, 投屏画面上它落在场地中央,
    读到的白色占比恒为 0 -> ``liberation_available()`` 永远 False ->
    角色从头到尾不放共鸣解放(用户: "怎么不会放大招")。
    手游的大招就是右下那个圆形按钮, 而它的位置键位表里已经校准过, 直接用它。
    """
    try:
        from src import phone_mirror_keymap as keymap
        point = keymap.lookup('r')
    except Exception:
        point = None
    if point is None:
        return None
    box_of_screen = getattr(task, 'box_of_screen', None)
    if not callable(box_of_screen):
        return None
    x, y = float(point[0]), float(point[1])
    return box_of_screen(max(0.0, x - half), max(0.0, y - half),
                         min(1.0, x + half), min(1.0, y + half))
