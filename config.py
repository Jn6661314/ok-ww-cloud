import os
import re
from pathlib import Path

# 锁定定制版: 禁止官方 pyappify 启动器自动升级把定制文件刷回官方版。
# 本定制版的在线更新走 src/gui/CustomUpdateCard (GitHub Releases), 与 pyappify
# 相互独立, 禁用 pyappify 不影响程序内检查更新。
# 必须在 pyappify 初始化前设置; config.py 是最早加载的用户文件。
os.environ.setdefault('OK_DISABLE_PYAPPIFY', '1')

from ok import Box, ConfigOption, Icon, Logger
from ok.util.GlobalConfig import create_basic_options
from src.game_launcher import get_game_launch_arguments
from src.phone_mirror import ANDROID_MIRROR_APK_URL, open_android_mirror_apk
from src.phone_mirror_config import (MODE_DESKTOP, MODE_ENGINE,
                                     migrate_phone_mirror_config)
from src.task.process_feature import process_feature
from src.task.redeem_codes import codes_active
from src.task.task_icons import task_icon

version = "v4.0.6"

logger = Logger.get_logger(__name__)

# 桌面端模式的提示文字: 这一模式走的是「远程串流」里的 NectarLink 手机投屏,
# 手机投屏分组自己的 Enable 开关不再是入口, 用只读文字行告诉用户去哪开。
DESKTOP_MODE_HINT = (
    '桌面端模式由「远程串流」控制: 请在下方「远程串流」打开开关, '
    '并把 Preset 选为「NectarLink 手机投屏」。'
    '此模式下「手机投屏」的开关不生效, 改完需要重启 ok-ww。'
)

# 应用启动最早期就把旧的投屏配置并进合并后的菜单。必须在框架读配置之前做完:
# ConfigOption 的名字就是配置文件名, 不迁移的话用户原来的设置会"消失"。
try:
    migrate_phone_mirror_config()
except Exception as e:  # 迁移失败不该挡住启动
    logger.warning(f'迁移手机投屏配置失败: {e}')

# 应用启动最早期把「手机投屏」「远控串流窗口(试验性)」并进合并后的菜单。
try:
    from src.mirror_stream_config import migrate_mirror_stream_config
    migrate_mirror_stream_config()
except Exception as e:
    logger.warning(f'迁移手机投屏/远程串流配置失败: {e}')


def _phone_mirror_mode():
    """当前「手机投屏」菜单里选的模式; 读不到时按内置引擎处理。"""
    try:
        from ok import og
        config = getattr(og, 'global_config', None)
        if config is None:
            manager = getattr(og, 'device_manager', None)
            config = getattr(manager, 'global_config', None)
        if config is not None:
            option = config.get_config('MuMu 安卓 Config')  # 三合一后的配置名
            if isinstance(option, dict) and option.get('模式'):
                return str(option['模式']).strip()
    except Exception as e:
        logger.debug(f'读手机投屏模式失败: {e}')
    return MODE_ENGINE


def _engine_button_allowed(action):
    """内置引擎按钮只在「内置引擎」模式下生效。

    桌面端模式根本不用这个内核; 以前点「预览画面」/「启动投屏内核」照样把它
    拉起来, 和 NectarLink 桌面端抢同一个手机画面, 两边都点不准。
    """
    mode = _phone_mirror_mode()
    if mode != MODE_ENGINE:
        logger.warning(f'手机投屏当前是「{mode}」模式, 不启动内置投屏内核({action})')
        return False
    return True


def _open_phone_mirror_apk():
    """「下载手机端」按钮的回调: 打开网盘地址。"""
    return open_android_mirror_apk()


def _open_phone_mirror_pairing():
    """「配对手机」按钮: 打开配对窗口, 手机扫码即可。"""
    if not _engine_button_allowed('配对手机'):
        return False
    try:
        from src.phone_mirror_engine import get_engine
        from src.phone_mirror_pairing import open_pairing_dialog
    except Exception as e:
        logger.error(f'手机投屏: 打开配对窗口失败({e})')
        return False
    engine = get_engine()
    # 一定要配对模式: 跑着的是普通内核时, 引擎会自己换成一个配对内核起来,
    # 免得点了「配对手机」却一直等不到二维码。
    engine.pair = True
    if not engine.start():
        logger.error('手机投屏: 投屏内核启动失败')
        return False
    open_pairing_dialog(engine=engine)
    return True


def _start_phone_mirror_engine():
    """「启动投屏内核」按钮: 立刻把内核跑起来(手机上点允许即可出画面)。"""
    if not _engine_button_allowed('启动投屏内核'):
        return False
    try:
        from src.phone_mirror_engine import get_engine
    except Exception as e:
        logger.error(f'手机投屏: 投屏内核启动失败({e})')
        return False
    engine = get_engine()
    engine.pair = False
    if engine.start():
        logger.info('手机投屏: 内核已启动, 等手机上点「允许」。需要看画面时点「预览手机画面」。')
        return True
    return False


def _stop_phone_mirror_engine():
    """「停止投屏内核」按钮: 彻底关掉投屏(内核进程一起退出)。

    以前没有这个按钮: 投屏一开就没地方关, 只能退 ok-ww, 而退 ok-ww 也不会
    停内核 —— 于是内核一直在后台占着端口、手机端也一直显示投屏中。
    """
    try:
        from src.phone_mirror_engine import stop_engine
    except Exception as e:
        logger.error(f'手机投屏: 停止内核失败({e})')
        return False
    stop_engine()
    # 只停进程还不够: 设备管理器若还留在引擎模式, 下一次刷新会自愈再把内核
    # 拉起来, 桌面端模式和内置引擎就会同时抢画面。这里把设备模式也切回去。
    try:
        from ok import og
        manager = getattr(og, 'device_manager', None)
        if manager is not None:
            setter = getattr(manager, 'set_phone_mirror_engine', None)
            if callable(setter):
                setter(None)
            if _phone_mirror_mode() == MODE_DESKTOP:
                from src.phone_mirror import NECTARLINK_WINDOW_PATTERN
                from src.stream_window import apply_stream_window
                apply_stream_window(None, manager, title=NECTARLINK_WINDOW_PATTERN, phone=True)
    except Exception as e:
        logger.warning(f'手机投屏: 停内核后恢复设备模式失败({e})')
    logger.info('手机投屏: 内核已停止, 投屏已关闭(再投屏需点「启动投屏内核」或重启 ok-ww)。')
    return True


def _open_phone_mirror_keymap():
    """「校准键位」按钮: 在投屏画面上点一下, 把这个位置绑到某个键。

    手游不认按键事件(只认触点), 所以 ok-ww 的 e / 1 / 2 / ` 必须由自己翻译成
    那个位置的触摸 —— 位置因手机而异, 所以让用户点一次。

    只有真的能显示手机画面才开窗: 内核没起来或 NectarLink 窗口没开时, 以前
    会弹出一个一直黑屏的校准窗, 用户对着黑屏点不出坐标。现在先探测画面,
    拿不到就提示该开内核还是该开投屏窗口, 不打开空窗。
    """
    try:
        from src import phone_mirror_frames as frames
        from src.phone_mirror_engine import get_engine
        from src.phone_mirror_keymap_ui import open_calibration_dialog
    except Exception as e:
        logger.error(f'手机投屏: 打开键位校准失败({e})')
        return False
    engine = get_engine()
    if not frames.can_show(engine):
        hint = frames.status_hint()
        logger.warning(f'手机投屏: 暂不能校准 - {hint}')
        # 有 GUI 就弹一句提示, 没 GUI(脚本/测试)时日志里也留得下来。
        try:
            from PySide6.QtWidgets import QApplication
            from ok.ui.qt.kit.dialogs import Dialog
            parent = QApplication.activeWindow()
            if parent is not None:
                dialog = Dialog(parent, '手机投屏 · 暂不能校准', hint)
                dialog.set_cancel_visible(False)
                dialog.exec()
                dialog.deleteLater()
        except Exception as e:
            logger.debug(f'手机投屏: 弹校准提示失败({e})')
        return False
    return open_calibration_dialog(engine=engine)


def _open_phone_mirror_preview():
    """「预览画面」按钮: 在电脑上开个小窗口显示手机画面。"""
    if not _engine_button_allowed('预览画面'):
        return False
    try:
        from src.phone_mirror_engine import get_engine
        from src.phone_mirror_preview import show_preview
    except Exception as e:
        logger.error(f'手机投屏: 打开预览窗口失败({e})')
        return False
    return show_preview(get_engine()) is not None


def _find_most_recently_run_pc_exe():
    try:
        import codecs
        import struct
        import winreg
    except ImportError:
        return None

    user_assist_key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
    candidates = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, user_assist_key) as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                guid = winreg.EnumKey(root, index)
                try:
                    with winreg.OpenKey(root, fr"{guid}\Count") as count_key:
                        for value_index in range(winreg.QueryInfoKey(count_key)[1]):
                            encoded_path, data, _ = winreg.EnumValue(count_key, value_index)
                            path = os.path.expandvars(codecs.decode(encoded_path, "rot_13"))
                            if not path.casefold().endswith(r"\wuthering waves.exe"):
                                continue
                            if not Path(path).is_file():
                                continue
                            last_run = struct.unpack_from("<Q", data, 60)[0] if len(data) >= 68 else 0
                            candidates.append((last_run, path))
                except OSError:
                    continue
    except OSError:
        return None

    return max(candidates, default=(0, None))[1]


def _find_pc_exe_from_registry():
    try:
        import winreg
    except ImportError:
        return None

    uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    registry_views = (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in registry_views:
            try:
                with winreg.OpenKey(root, uninstall_key, 0, winreg.KEY_READ | view) as key:
                    subkey_count = winreg.QueryInfoKey(key)[0]
                    for index in range(subkey_count):
                        try:
                            subkey_name = winreg.EnumKey(key, index)
                            with winreg.OpenKey(key, subkey_name) as subkey:
                                display_name = _read_registry_value(subkey, "DisplayName", winreg)
                                if not _is_wuthering_waves_registry_entry(subkey_name, display_name):
                                    continue
                                for value_name in (
                                        "InstallPath", "InstallLocation", "LauncherPath",
                                        "DisplayIcon", "UninstallString"):
                                    registered_path = _read_registry_value(subkey, value_name, winreg)
                                    if game_exe := _find_pc_exe_near_registered_path(registered_path):
                                        return game_exe
                        except OSError:
                            continue
            except OSError:
                continue
    return None


def _read_registry_value(key, name, winreg):
    try:
        return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def _is_wuthering_waves_registry_entry(subkey_name, display_name):
    names = f"{subkey_name} {display_name}".casefold()
    return "wuthering waves" in names or "鸣潮" in names or "鳴潮" in names


def _find_pc_exe_near_registered_path(registered_path):
    if not registered_path:
        return None

    path_text = os.path.expandvars(registered_path.strip().strip('"'))
    exe_end = path_text.casefold().find(".exe")
    if exe_end >= 0:
        path_text = path_text[:exe_end + 4]

    registered = Path(path_text)
    install_folder = registered.parent if registered.suffix.casefold() == ".exe" else registered
    candidates = (
        install_folder / "Wuthering Waves.exe",
        install_folder / "Wuthering Waves Game" / "Wuthering Waves.exe",
        install_folder.parent / "Wuthering Waves Game" / "Wuthering Waves.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def calculate_pc_exe_path(running_path):
    if running_path is None:
        return _find_most_recently_run_pc_exe() or _find_pc_exe_from_registry()
    game_exe_folder = Path(running_path).parents[3]
    return str(game_exe_folder / "Wuthering Waves.exe")


def blur_area(width, height):
    """Bottom-right region where the game prints the UID (player id).

    Saved screenshots always pass through this box, so a cloud account's UID never
    ends up in a log image.  The Basic Options "Enable Blur" toggle paints the same
    box over the live window (Blur or Inpaint algorithm).  The box reaches the frame
    edges on purpose: on a 16:9 frame the UID occupies roughly 87%..100% x 97.5%..100%,
    and stopping short of the right edge clipped the last digits.
    """
    return Box(width * 0.870, height * 0.975, width * 0.130, height * 0.025)


basic_config_option = create_basic_options(enable_blur=True)

key_config_option = ConfigOption('Game Hotkey', {
    'Echo Key': 'q',
    'Liberation Key': 'r',
    'Resonance Key': 'e',
    'Tool Key': 't',
    'Jump Key': 'space',
    'Dodge Key': 'lshift',
    'Wheel Key': 'tab',
    'Guidebook Key': 'f2',
    'Bag Key': 'b',
}, description='In Game Hotkey for Skills', config_description={
    'Bag Key': 'In-game hotkey used to open the Bag.',
}, show_at_tab=True, icon=Icon.GAME)

char_config_option = ConfigOption('Character Config', {
    'Iuno C6': False,
    'Roccia C6': False,
    'Chisa DPS': False,
    'Suoming DPS': False,
}, description='Character Config', show_at_tab=True, icon=Icon.PEOPLE)

monthly_card_config_option = ConfigOption('Monthly Card Config', {
    'Check Monthly Card': True,
    'Monthly Card Time': 4
}, description='Turn on to avoid interruption by monthly card when executing tasks', config_description={
    'Check Monthly Card': 'Check for monthly card to avoid interruption of tasks',
    'Monthly Card Time': 'Your computer\'s local time when the monthly card will popup, hour in (1-24)'
})

# MuMu/安卓编队配置: 手游右上角是圆形头像(比 PC 头像大约 1.7 倍), PC 头像模板
# 直接固定尺度匹配必然弱匹配(实测 0.62~0.79 抖动), 队伍身份每帧都在漂 ->
# 奶妈/主C/副C 类型乱变, 切人优先级全乱。除了缩放匹配+投票锁定外,
# 允许用户直接手填编队(最高优先级, 完全不做画面识别 —— "编队为准")。
# 手填编队下拉的角色选项(官方英文名, 用下拉选, 不会写错)。与 CharFactory 的
# mismatched_names 官方名一致; 这里用静态列表避免 config.py 顶层 import 角色类
# 造成循环依赖/拖慢启动。要加新角色时同步这里 + CharFactory 即可。
_MUMU_TEAM_CHARACTERS = [
    '', 'Aalto', 'Aemeath', 'Augusta', 'Baizhi', 'Brant', 'Buling', 'Calcharo',
    'Camellya', 'Cantarella', 'Carlotta', 'Cartethyia', 'Changli', 'Chisa', 'Chixia',
    'Ciaccona', 'Danjin', 'Denia', 'Encore', 'Galbrena', 'Hiyuki', 'Hsin', 'Iuno',
    'Jianxin', 'JingRan', 'Jinhsi', 'Jiyan', 'Lily', 'Lingyang', 'Lucilla', 'Lucy',
    'Lumi', 'Lupa', 'Luuk Herssen', 'Lynae', 'Mornye', 'Mortefi', 'Phoebe', 'Phrolova',
    'Qingxiao', 'Qiuyuan', 'Rebecca', 'Roccia', 'Rover', 'Sanhua', 'Shorekeeper',
    'Sigrika', 'Suisui', 'Suoming', 'Taoqi', 'Verina', 'Xiangli Yao', 'Yangyang',
    'Yangyang: Xuanling', 'Yinlin', 'Youhu', 'Yuanwu', 'Zani', 'Zhezhi',
]
# 手机投屏/远程串流: 三个原本独立的菜单(安卓编队/手机投屏/远控串流)合成一个,
# 页内用 group 分成三块卡片。内部名仍是「MuMu 安卓 Config」—— 这个文件里已经
# 有用户的编队设置, 而且 BaseWWTask 等运行时按此名读取, 保持不变最省事; 菜单上
# 显示的名字用 display_name 覆盖成「手机投屏/远程串流」。
def _calibrate_android_avatar_callback():
    """「校准角色头像」按钮: 打开实时画面窗口，用户点名每个框对应谁。"""
    import traceback

    def show(title, message, critical=False):
        logger.error(f'手机投屏: {title} - {message}')
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is None:
                return
            parent = QApplication.activeWindow()
            box = QMessageBox(parent)
            box.setWindowTitle(title)
            box.setIcon(QMessageBox.Critical if critical else QMessageBox.Information)
            box.setText(message)
            box.exec()
        except Exception as e:
            logger.debug(f'手机投屏: 弹头像校准提示失败({e})')

    try:
        from src import phone_mirror_frames as frames
        from src.android_avatar_calibration_ui import open_calibration_dialog
        from src.phone_mirror_engine import get_engine
    except Exception:
        show('头像校准窗口加载失败', traceback.format_exc(), critical=True)
        return False
    try:
        engine = get_engine()
        if not frames.can_show(engine):
            hint = frames.status_hint()
            show('暂不能校准头像', hint)
            return False
        return open_calibration_dialog(engine=engine)
    except Exception:
        show('头像校准失败', traceback.format_exc(), critical=True)
        return False


def _detect_android_team_callback():
    """「识别当前编队」按钮: 手动发起一次手机版编队图像确认。"""
    try:
        from src.android_team_detect import submit_manual_detect
        ok, message = submit_manual_detect()
        logger.info(f'手动识别编队: {message}')
        return ok
    except Exception as e:
        logger.error(f'手机投屏: 手动识别编队失败({e})')
        return False


android_config_option = ConfigOption('MuMu 安卓 Config', {
    # ---- 编队 ----
    'MuMu 编队': '',
    'MuMu 编队角色1': '',
    'MuMu 编队角色2': '',
    'MuMu 编队角色3': '',
    '识别当前编队': '',
    '校准角色头像': '',
    # ---- 手机投屏 ----
    'Enable': False,
    '模式': MODE_ENGINE,
    '桌面端提示': DESKTOP_MODE_HINT,
    '手机': '',
    '画面宽度': '1920',
    '帧率': '60',
    '码率': '800000',
    '配对手机': '',
    '启动投屏内核': '',
    '停止投屏内核': '',
    '校准键位': '',
    '预览画面': '',
    '下载手机端': '',
    '手机端下载地址': ANDROID_MIRROR_APK_URL,
    # ---- 远程串流 ----
    '远控串流Enable': False,
    'Preset': 'Manual',
    'Window Title': '',
    'Force Pynput': True,
}, display_name='手机投屏/远程串流',
   description='把安卓编队、手机投屏、远程串流窗口三合一: 页内分三块设置。'
              '手机投屏把手机画面投到 PC 上驱动鸣潮(内置引擎推荐); '
              '远程串流把 UU远程/ToDesk/向日葵/Parsec/Moonlight 等窗口当 PC 设备(试验性); '
              '编队手填或识别后, MuMu/ADB/手机投屏共用。',
   config_type={
       'MuMu 编队角色1': {'type': 'drop_down', 'options': _MUMU_TEAM_CHARACTERS, 'searchable': True,
                          'group': '编队'},
       'MuMu 编队角色2': {'type': 'drop_down', 'options': _MUMU_TEAM_CHARACTERS, 'searchable': True,
                          'group': '编队'},
       'MuMu 编队角色3': {'type': 'drop_down', 'options': _MUMU_TEAM_CHARACTERS, 'searchable': True,
                          'group': '编队'},
       'MuMu 编队': {'group': '编队'},
       '识别当前编队': {'type': 'button', 'text': '识别当前编队(手机投屏)', 'callback': _detect_android_team_callback,
                        'group': '编队'},
       '校准角色头像': {'type': 'button', 'text': '校准角色头像(手机投屏)',
                        'callback': _calibrate_android_avatar_callback, 'group': '编队'},
       # 桌面端模式由「远程串流」的 NectarLink 手机投屏预设接管, 这边不再给
       # Enable 复选框, 显示一段只读提示告诉用户去哪开启。sub_configs 是框架
       # 自带的按父项取值显隐子行的机制, 切模式即时生效。
       'Enable': {'group': '手机投屏'},
       '模式': {'type': 'drop_down', 'options': [MODE_ENGINE, MODE_DESKTOP], 'group': '手机投屏',
                'sub_configs': {
                    MODE_ENGINE: ['Enable'],
                    MODE_DESKTOP: ['桌面端提示'],
                }},
       '桌面端提示': {'type': 'info', 'group': '手机投屏'},
       '画面宽度': {'type': 'drop_down', 'options': ['1280', '1600', '1920', '2560'], 'group': '手机投屏'},
       '帧率': {'type': 'drop_down', 'options': ['24', '30', '60'], 'group': '手机投屏'},
       '手机': {'group': '手机投屏'},
       '码率': {'group': '手机投屏'},
       '配对手机': {'type': 'button', 'text': '配对手机(扫码)', 'callback': _open_phone_mirror_pairing, 'group': '手机投屏'},
       '启动投屏内核': {'type': 'button', 'text': '启动投屏内核', 'callback': _start_phone_mirror_engine, 'group': '手机投屏'},
       '停止投屏内核': {'type': 'button', 'text': '停止投屏内核(关闭投屏)', 'callback': _stop_phone_mirror_engine, 'group': '手机投屏'},
       '校准键位': {'type': 'button', 'text': '校准键位(点屏幕)', 'callback': _open_phone_mirror_keymap, 'group': '手机投屏'},
       '预览画面': {'type': 'button', 'text': '预览手机画面', 'callback': _open_phone_mirror_preview, 'group': '手机投屏'},
       '下载手机端': {'type': 'button', 'text': '下载手机端(网盘)', 'callback': _open_phone_mirror_apk, 'group': '手机投屏'},
       '手机端下载地址': {'group': '手机投屏'},
       '远控串流Enable': {'group': '远程串流'},
       'Preset': {'type': 'drop_down',
                  'options': ['Manual', 'Moonlight', 'UU远程', 'ToDesk', '向日葵', 'Parsec',
                              'NectarLink 手机投屏', '云鸣潮 安卓UA'], 'group': '远程串流'},
       'Window Title': {'group': '远程串流'},
       'Force Pynput': {'group': '远程串流'},
   },
   config_description={
       'MuMu 编队角色1': '编队 1 号位(当前出战). 下拉支持输中文或英文筛选(如 卡提希娅/Cartethyia)。三个槽位选 2~3 个即生效, 完全按此编队战斗',
       'MuMu 编队角色2': '编队 2 号位. 支持中英文筛选; 与角色1/3 不要重复',
       'MuMu 编队角色3': '编队 3 号位. 两人队留空即可',
       'MuMu 编队': '兼容旧版: 手动填逗号分隔的角色名。上面的下拉优先于此项',
       '识别当前编队': '手机投屏专用: 点一次切人键, 用头像消失/留下/新出现确认完整三人编队, 自动填好上面三个下拉。需先启动一次自动战斗、在主界面/队伍栏操作',
       '校准角色头像': '手机投屏专用: 打开实时队伍栏截图，框出待命头像，给每个框点名对应角色；窗口会实时显示脚本推断的当前上场角色。保存后只学你标过的头像',
       'Enable': '内置引擎模式: 开启后设备下拉里出现「手机投屏」; 改完立即生效, 不用重启。桌面端模式请用下方「远程串流」的开关',
       '模式': '内置引擎 = ok-ww 自带投屏内核, 不用装 NectarLink 桌面端(推荐); 桌面端 = 抓 NectarLink 桌面端投屏窗口(由下方「远程串流」控制)',
       '桌面端提示': DESKTOP_MODE_HINT,
       '手机': '内置引擎模式: 要投屏的手机(id 前缀或名字); 留空表示只有一台配对手机时自动选',
       '画面宽度': '内置引擎模式: 向手机请求的画面最长边(像素)。1920 对应 1080p',
       '帧率': '内置引擎模式: 向手机请求的帧率。默认 60 更跟手; 手机发热或卡顿时降到 30',
       '码率': '内置引擎模式: 向手机请求的视频码率(bps)。画面发糊就往上调',
       '配对手机': '打开配对窗口, 手机用 NectarLink 客户端扫码即可配对(只需一次)',
       '启动投屏内核': '立刻把投屏内核跑起来; 手机上点「允许」后就能出画面',
       '停止投屏内核': '彻底关掉投屏: 内核进程退出。关闭 ok-ww 时也会自动停',
       '校准键位': '打开投屏画面, 逐个点「切人/技能 E/共鸣 R」等位置, ok-ww 学会把这些键变成手机触点。手游只认触点, 不做这步技能/切人没反应',
       '预览画面': '手动打开一个窗口显示手机实时画面(可置顶)',
       '下载手机端': '点击打开网盘, 下载 NectarLink 的 Android 客户端',
       '手机端下载地址': '手机端客户端的下载地址(网盘分享, 含提取码)',
       '远控串流Enable': '开启后设备下拉里只列出标题匹配的远控/串流窗口, 鸣潮 PC 客户端不再出现; 改完立即生效, 不用重启, 关掉会自动恢复 PC 客户端。要求被控电脑游戏全屏 16:9、远控窗口客户区也 16:9 且画面铺满',
       'Preset': '选软件后用内置窗口标题预设。Moonlight 匹配串流窗口「<主机名> - Moonlight」; 选「NectarLink 手机投屏」时窗口里是安卓画面, 编队识别按安卓端处理; 选「云鸣潮 安卓UA」时窗口是云·鸣潮网页云游戏的手机端画面(用安卓 UA 打开), 同样按安卓端处理; Manual 时用下面的 Window Title',
       'Window Title': '窗口标题关键字(正则, 忽略大小写), 如 UU远程 或 ToDesk|SunloginClient|Parsec',
       'Force Pynput': '远控软件基本不处理窗口消息(PostMessage), 必须用真实键鼠事件, 保持开启',
   }, show_at_tab=True, icon='monitor')

# 云鸣潮(浏览器云游戏)专用设置。「隐藏系统鼠标光标」采用云鸣潮真实鼠标锁插件的逻辑:
# 开启=放行原生真实指针锁, 由浏览器在锁定期间收掉系统光标(解锁/呼出菜单自动恢复);
# 关闭=绝对坐标(不锁鼠标), 光标始终可见; 不再往页面注入 cursor:none 样式。
cloud_config_option = ConfigOption('云游戏', {
    '兼容模式Enable': False,
    '云鸣潮打开地址': '',
    '画面分辨率': '1600x900',
    '隐藏系统鼠标光标': True,
    '锁定鼠标模式': '真实锁定',
    '中键居中不移动鼠标': True,
    '云页面触摸模式': False,
    '云页面触摸桥': False,
    '触摸桥端口': 9611,
    '战斗按键重复次数': 1,
    '战斗按键重复间隔(毫秒)': 30,
    '聚落重锁超时(秒)': 8,
    '聚落重锁次数': 3,
    '顶部Boss文字兜底': False,
    '战斗排轴Enable': False,
}, description='云鸣潮(浏览器云游戏)兼容设置', config_type={
    '兼容模式Enable': {'group': '云鸣潮兼容'},
    '云鸣潮打开地址': {'type': 'line_edit', 'minimum_width': 340, 'group': '云鸣潮兼容'},
    '画面分辨率': {'type': 'drop_down', 'options': ['1600x900', '1920x1080', '1280x720'],
                    'group': '云鸣潮兼容'},
    '隐藏系统鼠标光标': {'group': '输入与视角'},
    '锁定鼠标模式': {'type': 'drop_down',
                    'options': ['真实锁定', '绝对坐标', '伪锁定(旧)'],
                    'group': '输入与视角'},
    '中键居中不移动鼠标': {'group': '输入与视角'},
    '云页面触摸模式': {'group': '输入与视角'},
    '云页面触摸桥': {'group': '输入与视角'},
    '触摸桥端口': {'group': '输入与视角'},
    '战斗按键重复次数': {'group': '输入与视角'},
    '战斗按键重复间隔(毫秒)': {'group': '输入与视角'},
    # 整数项靠默认值(8/3)自动推断为 NumberEditor；不能写 'type': 'int'，
    # 否则 config_editor 把它当显式类型却无对应分支，抛 ValueError 让整个设置页空白。
    '聚落重锁超时(秒)': {'group': '聚落/4C 刷声骸'},
    '聚落重锁次数': {'group': '聚落/4C 刷声骸'},
    '顶部Boss文字兜底': {'group': '战斗判定'},
    '战斗排轴Enable': {'group': '战斗排轴'},
}, config_description={
    '兼容模式Enable':
        '开启后: 任务判不到大世界时不再自动反复按 ESC(改由云游戏错误恢复链重启浏览器), '
        '并给返回键加刹车(10秒内最多5次)、放宽16:9分辨率校验。'
        '用于修复「OCR正常但识别框偏移→一直重复ESC卡死」。默认关闭, 需要重启 ok-ww。',
    '云鸣潮打开地址':
        'PC 端云鸣潮浏览器打开地址（http/https 完整链接）。留空使用内置官方地址 '
        'https://mc.kurogames.com/cloud/#/；填写后仅影响 PC 端云鸣潮浏览器，'
        '不影响「云鸣潮 安卓UA」。无效地址会自动回退内置地址。改完需重新选择云游戏设备或重启 ok-ww 生效。',
    '画面分辨率':
        '云游戏浏览器窗口/画布分辨率。默认 1600x900; Win11 可上 1920x1080, '
        'Win10 上 1080p+WebRTC 会闪退请勿选。改完需重启 ok-ww。',
    '隐藏系统鼠标光标':
        '云鸣潮鼠标锁定总开关(与「云鸣潮真实鼠标锁」插件同一逻辑): '
        '开启时放行浏览器原生真实指针锁——进入游戏后点击画面即锁定鼠标并隐藏系统光标, '
        '大世界可 360° 转视角, 按 Alt/Esc 呼出菜单或解锁时系统光标自动恢复可见; '
        '不再往页面注入 cursor:none, 登录页/菜单不会再被藏掉光标。'
        '关闭时切回绝对坐标(拒绝锁定请求), 不锁鼠标、光标始终可见, 代价是鼠标能移出浏览器窗口。'
        '注意: 云游戏画面里的游戏内光标由云端渲染进视频帧, 本地隐藏不了。'
        '程序对游戏的点击/转向走浏览器内部通道, 不受影响。退出程序自动恢复。',
    '锁定鼠标模式':
        '云鸣潮页面的指针锁(requestPointerLock)高级档位, 只在「隐藏系统鼠标光标」开启时生效。'
        '真实锁定(默认): 放行浏览器原生锁定, 平台据此切到锁定鼠标, 鼠标不会滑出窗口、视角操作正常, '
        '并借助浏览器的指针锁机制隐藏系统光标; 按 Alt/Esc 呼出菜单/解锁时光标自动恢复。'
        '绝对坐标: 拒绝页面的锁定请求, 鼠标坐标始终是画面内的绝对位置, 不锁鼠标、游戏内光标常亮。'
        '伪锁定(旧): 旧版做法(只伪造 DOM 状态), 页面会把位移算两遍, 光标越滑越偏、跑出画面, 仅为复现问题保留。'
        '隐藏系统鼠标光标开关关闭时, 无论这里选什么都统一按绝对坐标执行。',
    '中键居中不移动鼠标':
        '云游戏下按中键"居中视角"时, 不再先把鼠标移到画面中心——'
        '游戏在指针锁定下会把这次移动当成转向, 造成视角乱转/灵敏度不对。'
        '关闭则恢复旧行为(先移动再点)。',
    '云页面触摸模式':
        '按安卓手机 UA + 触摸设备打开云页面。云·鸣潮的手机端页面只绑触摸事件, '
        '用桌面方式打开时点画面只会被当成重新加指针锁, 画面完全不动。'
        '开启后浏览器启动时就用安卓 UA 和移动端视口, 需要配合下面的「云页面触摸桥」一起用。'
        '默认关闭; 开启后要重启 ok-ww 与云游戏设备才生效。',
    '云页面触摸桥':
        '云页面按手机(安卓 UA)打开、只认触摸事件时, 系统鼠标点上去画面不会动(只会被当成重新加指针锁)。'
        '开启后 ok-ww 在本机 127.0.0.1 起一个只给本机用的端点, 把点击/拖动/摇杆翻译成页面触摸事件送给浏览器。'
        '默认关闭, 关着时输入路径与旧版完全一致; 必须是同一台机器上的浏览器云游戏。',
    '触摸桥端口':
        '触摸桥监听的本地端口, 默认 9611。只有「云页面触摸桥」开启时才占用; '
        '端口被别的程序占了会在日志里报一行 warning, 任务照常跑。',
    '战斗按键重复次数':
        '修「浏览器按键掉包」: 战斗期间把发给浏览器的每个按键连发几次。'
        '云游戏靠 CDP 送按键, 网络/页面卡顿时偶尔吞掉一次按下或松开, 表现是该放的技能没放、'
        '该切的人没切。连发 2~3 次可显著减少掉包, 代价是战斗中每次按键多花几十毫秒。'
        '1 = 关闭(默认, 与旧版一致); 建议 2, 掉包严重时 3。'
        '只影响浏览器云游戏, 且只在战斗循环里生效——大世界走位、菜单、切人等非战斗按键仍单发。',
    '战斗按键重复间隔(毫秒)':
        '战斗按键连发之间的间隔, 默认 30。太小(如 5)浏览器事件循环可能把两次按键合并成一次, '
        '等于没重复; 太大(如 150)会让战斗手感变钝、技能排队。30~50 比较合适。',
    '聚落重锁超时(秒)':
        '刷残象聚落 / 刷 4C 通用: 读不到目标(云游戏血条闪断)时, 原地重锁等待的秒数。'
        '默认 8 秒, 比旧的 5 秒更耐心; 调大可减少聚落"打几只就切下一个"和刷 4C 时'
        '"中键锁敌丢包就以为没怪、脱战站桩挨打"。',
    '聚落重锁次数':
        '刷残象聚落 / 刷 4C 通用: 重锁失败后最多重试几次才放弃当前目标。'
        '默认 3 次, 比旧的 2 次更耐心; 调大可减少聚落提前切换和刷 4C 提前脱战。'
        '4C 里只在"已经看到血条又突然没了"时才重锁, boss 正常打死不会多等。',
    '顶部Boss文字兜底':
        '修「刷 4C 时中键锁敌丢包 -> 以为没怪 -> 脱战站桩被打死」: 打开后, '
        '战斗判定会额外看屏幕顶部中间那一行 boss 名字——认出约 3 个字以上的浅色文字, '
        '就当这一场还没打完, 不许因为「这一帧没读到红血条」提前脱战。'
        '它只是辅助: 不主动开打、不参与找怪, 也不依赖 OCR 认字(只看有没有文字), '
        '所以个别 boss 没有名字条也不影响正常打。默认关闭; 打开后建议先观察一两个 boss。'
        '只对浏览器云游戏和安卓投屏生效, 本地 PC 完全不受影响。',
    '战斗排轴Enable':
        '按固定战斗轴(排轴)打, 代替「角色脚本 + 启发式切人」。打开后战斗按 '
        '「一/二/三号位各一列有序模块 + 每个角色独立驻场秒数」执行: 进场先跑一遍该角色的模块, '
        '驻场到点前只按间隔重复技能/大招/声骸, 到点按轴里的切人目标交棒。'
        '切人必须先确认头像到位才开始计驻场, 确认不到就跳过这个角色、绝不拿错角色的轴硬打 —— '
        '这正是投屏端「拿错角色的连招乱按、看着像乱打」的根源。'
        '轴线文件: config 目录下 combat_axis.json, 不存在时自动生成「云·4C 默认轴」; '
        '改完保存即生效, 下一场战斗重新读。默认关闭, 关闭时完全走旧的角色脚本。',
}, icon='monitor')  # 合并进「设置」菜单(可被搜索栏定位), 不再单独占一个 tab; 键名不变, 配置自动沿用

coco_battle_config_option = ConfigOption('COCO 战斗', {
    'Enable': False,
}, description='COCO 战斗/打本总开关（默认关闭，插件仍有 bug 待修）', config_type={
    'Enable': {'group': 'COCO 战斗'},
}, config_description={
    'Enable': '默认关闭：不应用 COCO 打本队伍代码覆盖，三个自动打本任务不会启动，'
              '回到 ok-ww 原版战斗逻辑（COCO 战斗插件仍有 bug，未修完前建议保持关闭）。'
              '需要用时手动开启，开启后立即生效，改完不用重启。',
}, icon='combat')

config = {
    'debug': False,  # Optional, default: False
    'custom_tasks': True,
    "gui": {
        "type": "qt",
    },
    'task_category_icons': {
        'all': task_icon('category-all'),
        'onetime': task_icon('category-onetime'),
        'trigger': task_icon('category-trigger'),
    },
    'task_category_colors': {
        'all': {'light': '#526174', 'dark': '#B5BECF'},
        'onetime': {'light': '#087C70', 'dark': '#72D9CC'},
        'trigger': {'light': '#AC3652', 'dark': '#F09AA8'},
        'group:Daily Activities': {'light': '#2668AA', 'dark': '#8ABCF0'},
        'group:Echo Management': {'light': '#8C651A', 'dark': '#E8C27C'},
        'group:Multi-account': {'light': '#7650A5', 'dark': '#C2A3EA'},
    },
    'config_folder': 'configs',
    'blur_area': blur_area,
    'gui_icon': 'icons/icon.png',
    # 自定义轴（队伍代码/队伍工坊）：ok-ww 历史版本自带，现以自定义页签形式保留。
    'custom_tabs': [
        ["src.gui.CharacterCodeTab", "CharacterCodeTab"],
        # 配置备份/迁移已内嵌到「设置」页（可搜索），不再单独注册「游戏」分组页签，
        # 避免同一个功能在两处重复出现。UserDataTab.UserDataActions 仍供设置页复用。
        # 自动打本页与深塔/矩阵/海墟任务改由 ok_import/ok_coco_battle 插件注册；
        # 主主不再直接注册，插件停用时任务与页签都不加载。
        # 减特征设置：界面勾选框写 stealth_lite.json，手动重启生效（默认全关）
        ["src.gui.StealthLiteTab", "StealthLiteTab"],
        # 单电脑双机：宿主桥启停 / 虚拟机配置 / Web 控制台启动与全流程教程
        ["src.gui.DualPcTab", "DualPcTab"],
        # 独立空间已打包为 ok_import/okww_vault 插件，页签由插件 manifest 注册，
        # 启停走插件管理页（configs/plugin_switches.json）；主程序不再常驻注册。
    ],
    # 手机投屏/远程串流三合一, 只保留一个 option(内部名仍为 MuMu 安卓 Config)
    'global_configs': [basic_config_option, key_config_option, char_config_option, monthly_card_config_option,
                       android_config_option, cloud_config_option, coco_battle_config_option],
    'ocr': {
        'lib': 'onnxocr',
        'auto_simplify': True,
        'params': {
            'use_openvino': True,
            'use_npu': True,
        }
    },
    # 打开插件管理页，使 ok_coco_battle 能在界面上启用/停用；插件启停状态在 configs/plugin_switches.json。
    'plugin': True,
    'my_app': ['src.globals', 'Globals'],
    'start_timeout': 120,  # default 60
    'wait_until_settle_time': 0,
    # required if using feature detection
    'template_matching': {
        'template_folder': os.path.join('assets', 'templates'),
        'default_horizontal_variance': 0.002,
        'default_vertical_variance': 0.002,
        'default_threshold': 0.8,
        'feature_processor': process_feature,
        'vcenter_features': ['monthly_card', 'skip_dialog_check'],
        'hcenter_features': ['monthly_card', 'suisui_forte3', 'message_dialog', 'claim_stamina_sign',
                             'skip_dialog_check', 'skip_quest_confirm', 'skip_quest_confirm_new',
                             'login_close', 'garden_confirm', 'garden_continue_game',
                             'garden_unpause', 'garden_get_gold', 'garden_get_purple', 'garden_get_skip',
                             'garden_not_interested_confirm', 'garden_not_interested', 'a_garden_back',
                             'garden_get_confirm_gray', 'the_garden_max', 'garden_shop_close', 'garden_new_stage',
                             'a_garden_restart', 'suisui_forte2', 'e_forte', 'f_break_full']
    },
    'windows': {  # required  when supporting windows game
        'top_hwnd_class': [re.compile('CAgreementDlg'), re.compile('CLoginDlg_P_'),
                           'CefBrowserWindow', 'Chrome_RenderWidgetHostHWND', '#32770',
                           re.compile('CNativeLoginDlg'), 'Static', 'ComboBox', 'ComboLBox', 'Button'
                           ],
        'calculate_pc_exe_path': calculate_pc_exe_path,
        'launch_arguments': get_game_launch_arguments,
        'exe': 'Client-Win64-Shipping.exe',
        'hwnd_class': 'UnrealWindow',
        'interaction': ['PostMessage', 'Pynput'],
        'capture_method': ['WGC', 'WGC_HDR','BitBlt_RenderFull'],  # Windows版本支持的话, 优先使用WGC, 否则使用BitBlt_Full
        'check_hdr': False,
        'force_no_hdr': False,
        'check_auto_hdr': True,
        'check_night_light': True,
        'force_no_night_light': False,
    },
    # Optional: run the PC game in a Windows child session so tasks never move the
    # user's own mouse or keyboard. Uses the 'windows' settings above to find the game.
    'child_session': {
        'resolution': (1920, 1080),
        'nick': 'Wuthering Waves (Child Session)',
    },
    # 本地安卓模拟器入口（MuMu/雷电等）：ADB 设备会出现在设备选择列表。
    # 抓屏默认走 MuMu IPC（快, 且支持长按重击）；非 MuMu 模拟器没有 ipc 通道时,
    # 框架会自动回退到 adb 抓屏。输入走 ADBInteraction + 真实键盘事件叠加
    # （见 BaseWWTask.send_key）：手游不认 input keyevent, 必须由模拟器键位映射转发。
    'adb': {
        'packages': ['com.kurogame.mingchao', 'com.kurogame.wutheringwaves'],
        'capture_method': 'ipc',
    },
    'browser': {
        'url': 'https://mc.kurogames.com/cloud/#/',
        # Win10 上把 viewport 设到 1920x1080 再开 WebRTC 抓屏, Chromium 会直接闪退;
        # 1600x900 同样是官方 supported_resolution 列明的 16:9 档位, 不闪退且识别照常
        # (模板按帧宽高等比缩放)。确需 1080p 的 Win11 用户可自行改回 (1920, 1080)。
        'resolution': (1600, 900),
        # Chrome first: Edge ships with Windows, so listing it first never picks the
        # Chrome a user installed on purpose. Edge stays as the fallback.
        'channels': ['chrome', 'msedge', 'chromium'],
        'capture': 'webrtc',
        # Keep SDR video in the compositor; direct video overlays clip WGC colors on HDR displays.
        'args': ['--webrtc-ip-handling-policy=default', '--force-color-profile=srgb',
                 '--disable-direct-composition'],
        # Win10 也能用：抓屏走 WebRTC，不依赖 WGC/Win11；分辨率已降到 1600x900 防闪退。
        'nick': '云游戏(需安装Chrome或Edge)',
    },
    'window_size': {
        'width': 1200,
        'height': 800,
        'min_width': 1200,
        'min_height': 800,
    },
    'supported_resolution': {
        'ratio': '16:9',
        'resize_to': [(3840, 2160), (2560, 1440), (1920, 1080), (1600, 900), (1280, 720)],
        'min_size': (1280, 720)
    },
    'links': {
        'default': {
            'github': 'https://github.com/ok-oldking/ok-wuthering-waves',
            'discord': 'https://discord.gg/vVyCatEBgA',
            'faq': 'https://ok-script.com/ok-ww/'
        },
        'zh_CN': {
            'github': 'https://github.com/ok-oldking/ok-wuthering-waves',
            'discord': 'https://discord.gg/vVyCatEBgA',
            'faq': 'https://ok-script.com/ok-ww',
        },
    },
    'about': """
    <p style="color:red;">
    <strong>本软件是免费开源的。</strong> 如果你被收费，请立即退款。
    </p>
    <p style="color:red;">
        <strong>本软件仅供个人使用，用于学习Python编程、计算机视觉、UI自动化等。</strong> 请勿将其用于任何营利性或商业用途。
    </p>
    <p style="color:red;">
        <strong>使用本软件可能会导致账号被封。</strong> 请在了解风险后再使用。
    </p>
""",
    'screenshots_folder': "screenshots",
    # 定制：截图一律不落盘（实时预览与画框不受影响）。改回 False 可恢复官方行为。
    'disable_screenshot_saving': True,
    'gui_title': 'OK-WW',  # Optional
    'mirrorchyan_rid': 'okww',  # MirrorChyan 资源 id(完整包的 About 页 CDK 更新用)
    'game_name': 'Wuthering Waves',
    # 'coco_feature_folder': get_path(__file__, 'assets/coco_feature'),  # required if using feature detection
    'log_file': 'logs/ok-ww.log',  # Optional, auto rotating every day
    'error_log_file': 'logs/ok-ww_error.log',
    'launcher_log_file': 'logs/launcher.log',
    'launcher_error_log_file': 'logs/launcher_error.log',
    'version': version,
    'onetime_tasks': [  # tasks to execute
        # 日常任务只注册一次: DailyTask 会按所选设备(PC/云鸣潮/MuMu)自动切换操作方式。
        # MuMu 专用入口 src/task/AndroidDailyTask.py 保留给"想显式确认设备"的用户,
        # 默认不注册, 避免任务列表里出现两个每日任务。
        ["src.task.DailyTask", "DailyTask"],
        ["src.task.MainQuestTask", "MainQuestTask"],
        # 方块对决·命运博弈全自动任务（整合自 Reisaku0/WuwaSquareUp-Assistant）：
        # 自动寻路/飞行、自动配装与选骰、领奖核对、断点续跑，云鸣潮浏览器与本地 PC 客户端 16:9 均可。
        ["src.task.BlockDuelTask", "BlockDuelTask"],
        # 4.0 前瞻兑换码：仅在兑换码有效期内显示，过期后自动从菜单移除。
        *([["src.task.RedeemCodeTask", "RedeemCodeTask"]] if codes_active() else []),
        # 3.8 活动的 GalGame / 拉海洛方块已结束，与官方 v4.0.1 同步下架（任务文件一并删除）。
        ["src.task.FarmEchoTask", "FarmEchoTask"],
        ["src.task.NightmareNestTask", "NightmareNestTask"],
        ["src.task.TacetTask", "TacetTask"],
        ["src.task.ForgeryTask", "ForgeryTask"],
        ["src.task.SimulationTask", "SimulationTask"],
        ["src.task.CultivationTask", "CultivationTask"],
        ["src.task.MultiAccountDailyTask", "MultiAccountDailyTask"],
        ["src.task.MultiAccountConfigTask", "MultiAccountConfigTask"],
        ["src.task.MergeEchoTask", "MergeEchoTask"],
        ["src.task.EnhanceEchoTask", "EnhanceEchoTask"],
        ["src.task.ChangeEchoTask", "ChangeEchoTask"],
        ["src.task.GardenTask", "GardenTask"],
        # 深塔/终焉矩阵/冥歌海墟改由 ok_coco_battle 插件注册（见 manifest.json）。
        # ["src.task.DiagnosisTask", "DiagnosisTask"],
    ], 'trigger_tasks': [
        ["src.task.AutoCombatTask", "AutoCombatTask"],
        ["src.task.AutoPickTask", "AutoPickTask"],
        ["src.task.AutoLoginTask", "AutoLoginTask"],
        ["src.task.SkipDialogTask", "AutoDialogTask"],
        ["src.task.FastTravelTask", "FastTravelTask"],
        ["src.task.MouseResetTask", "MouseResetTask"],
    ], 'scene': ["src.scene.WWScene", "WWScene"],
    'update_pyappify': {
        'to_version': '1.2.3',
        'zip_url': 'https://github.com/ok-oldking/ok-wuthering-waves/releases/download/v3.5.30/ok-ww-win32.zip',
        'sha256': '447207edbfb6944beb994347048e155df99775eb18c87dcae54dda125071c94a',
    }

}


# ---------------------------------------------------------------------------
# 单电脑双机 (Single-PC Dual Machine)
#   主主电脑跑 tools/dualpc/host_screen_bridge.py 暴露主屏桥; 小虚拟机里的本程序
#   读 configs/dualpc.json 决定是否切到「双机远程主屏」设备:
#     {"enabled": true, "url": "http://192.168.x.1:8766", "token": "", "monitor": 0}
#   也可以用环境变量 OKWW_REMOTE_DESKTOP=http://... 直接开启(优先于文件)。
#   关闭时(无文件或 enabled=false)对原有逻辑零影响。
# ---------------------------------------------------------------------------
def _load_dualpc_config():
    import json

    data = {}
    path = os.environ.get('OKWW_DUALPC_CONFIG') or os.path.join('configs', 'dualpc.json')
    try:
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f) or {}
    except Exception as e:
        logger.warning(f'读取双机配置失败 {path}: {e}')
        data = {}
    env_url = os.environ.get('OKWW_REMOTE_DESKTOP')
    if env_url:
        data['url'] = env_url
        data['enabled'] = True
    config_out = {
        'enabled': bool(data.get('enabled')),
        'url': str(data.get('url') or '').strip(),
        'token': str(data.get('token') or ''),
        'monitor': int(data.get('monitor') or 0),
        'timeout': float(data.get('timeout') or 5.0),
        'jpeg_quality': int(data.get('jpeg_quality') or 85),
    }
    if config_out['enabled'] and config_out['url']:
        # 双机模式: 游戏在主主上跑, 本机(虚拟机)不要尝试启动鸣潮客户端。
        windows_cfg = config.get('windows')
        if isinstance(windows_cfg, dict):
            windows_cfg['start_exe'] = False
        logger.info(f'单电脑双机已开启: 主屏桥 {config_out["url"]}')
    else:
        config_out['enabled'] = False
    return config_out


config['remote_desktop'] = _load_dualpc_config()
