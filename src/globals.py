import os.path

import cv2

from ok import Config, Logger, get_path_relative_to_exe, og

logger = Logger.get_logger(__name__)

# 手机投屏的配置名(与 config.py 里的 ConfigOption 一致)。
PHONE_MIRROR_CONFIG = 'MuMu 安卓 Config'  # 三合一后并入此配置(显示名「手机投屏/远程串流」)
# 两种投屏模式(见 src/phone_mirror_config.py)。
PHONE_MIRROR_MODE_ENGINE = '内置引擎'
PHONE_MIRROR_MODE_DESKTOP = '桌面端'


class Globals:

    def __init__(self, exit_event):
        self._yolo_model = None
        self.mini_map_arrow = None
        self.logged_in = False
        # 远控/串流窗口(UU远程/ToDesk/Moonlight 等)是另一条独立的路, 先处理;
        # 手机投屏在后面, 它的优先级更高(会覆盖成手机设备)。
        self._apply_stream_window()
        self._apply_phone_mirror()
        # 云游戏兼容设置: 分辨率写回 browser.resolution(启动时读一次, 须在浏览器设备
        # 创建前), 兼容模式下放宽 16:9 契约。必须放在设备模式应用之后, 免得与投屏
        # 的放宽互相覆盖。
        self._apply_cloud_compat()
        # 低侵入「减特征」层(四层独立开关, 全部默认关闭): 只在
        # %APPDATA%/ok-ww-custom/stealth_lite.json 写了 {"enable": true} 才安装。
        # 层开关 shadow_runtime/process_hook/artifacts 各自独立, only_pc_exe=true
        # (默认) 时只有本地 PC 客户端启用, 云游戏/手机投屏/远控窗口一律跳过。
        # 必须在设备模式应用之后判定(标志才就位), 且仍在 Analytics 实例创建之前。
        try:
            from src import stealth_lite
            device_manager = getattr(og, 'device_manager', None)
            if stealth_lite.should_enable(device_manager):
                app_config = getattr(getattr(og, 'app', None), 'config', None)
                if stealth_lite.install(config=app_config, enabled=True):
                    stealth_lite.install_input_jitter()
                    layers = ','.join(stealth_lite.status()['layers'].keys()) or 'none'
                    logger.info(f'stealth lite: 已开启 [{layers}](仅本地PC exe, 不保证防封)')
        except Exception as e:
            logger.warning(f'stealth lite init failed: {e}')

        # 移植进来的 stealthfw(OKWW-GB 防封层) 与上面的 stealth_lite 会改同一批运行时
        # 对象, 必须协商, 否则互相覆盖:
        #   1) stealthfw 装在 Globals 之前(stealth_main.py), 此时设备模式还没定,
        #      所以这里补一次设备模式判定 —— 宿主默认 only_pc_exe=True,
        #      云游戏/手机投屏/远控串流不做伪装(没有本地 ACE, 且伪装会干扰投屏定位)。
        #   2) 判定不通过时撤掉 stealthfw, 并让 stealth_lite 也让路(它装在后面,
        #      会覆盖 stealthfw 的同名 patch)。
        try:
            device_manager = getattr(og, 'device_manager', None)
            import stealthfw
            if stealthfw.installed():
                from stealthfw import gate
                allowed, reason = gate.device_allowed(device_manager)
                if not allowed:
                    stealthfw.disable(reason)
                    logger.info(f'stealthfw 已撤防: {reason}')
                else:
                    logger.info(f'stealthfw 保持启用: {reason}')
        except ImportError:
            pass  # 未部署 stealthfw(原版启动路径), 无需处理
        except Exception as e:
            logger.warning(f'stealthfw device gate failed: {e}')

        # 云浏览器窗口自适应(官方 v4.0.1): 按实测渲染几何把云游戏窗口摆正。
        # 只处理浏览器设备, 不改 _apply_cloud_compat 的分辨率写回, 也不碰
        # 手机投屏/远控窗口; 失败只记日志, 不能影响启动。
        try:
            if og.config.get('browser'):
                from src.cloud_window import monitor_cloud_window
                monitor_cloud_window(exit_event)
        except Exception as e:
            logger.warning(f'cloud window monitor init failed: {e}')

    def reapply_device_config(self):
        """配置热更新: 运行中重新应用「手机投屏/远程串流」这一页的设备设置。

        以前这些配置只在启动时读一次, 改完必须重启 ok-ww。现在配置编辑写回后
        会调用这里, 按最新配置切换/恢复远控串流与手机投屏, 并刷新设备下拉。

        Returns:
            bool: 是否发生了设备模式变化。
        """
        device_manager = getattr(og, 'device_manager', None)
        if device_manager is None:
            return False
        before_mirror = False
        if callable(getattr(device_manager, 'get_preferred_device', None)):
            try:
                from src.combat.axis_settings import is_phone_mirror_device
                before_mirror = is_phone_mirror_device(device_manager.get_preferred_device())
            except Exception:
                before_mirror = False
        global_config = getattr(og, 'global_config', None)
        if global_config is None:
            global_config = getattr(device_manager, 'global_config', None)
        try:
            from src.stream_window import sync_stream_window
            stream_changed = sync_stream_window(global_config, device_manager)
        except Exception as e:
            logger.warning(f'reapply stream window failed: {e}')
            stream_changed = False
        try:
            mirror_changed = self._apply_phone_mirror()
        except Exception as e:
            logger.warning(f'reapply phone mirror failed: {e}')
            mirror_changed = False
        if stream_changed or mirror_changed:
            self._relax_resolution_for_phone_mirror(device_manager)
            self._refresh_device_list(device_manager)
            if not before_mirror and callable(getattr(device_manager, 'get_preferred_device', None)):
                try:
                    from src.combat.axis_settings import schedule_phone_mirror_axis_hint
                    schedule_phone_mirror_axis_hint(device_manager=device_manager)
                except Exception as e:
                    logger.debug(f'schedule phone mirror axis hint failed: {e}')
        return bool(stream_changed or mirror_changed)

    @staticmethod
    def _refresh_device_list(device_manager):
        """让设备下拉立刻反映最新的模式(远控窗口 / PC 客户端 / 投屏)。"""
        if device_manager is None:
            return
        try:
            refresh = getattr(device_manager, 'refresh', None)
            if callable(refresh):
                refresh()
        except Exception as e:
            logger.debug(f'refresh device list failed: {e}')

    def _apply_stream_window(self):
        """试验性: 若开了「远控/串流窗口」, 把设备切换成对应窗口。

        框架在构造 my_app 之前已经把 og.device_manager 准备好, 所以这里能直接改
        设备管理器; 必须在 GUI 刷新设备列表之前完成, 否则下拉里还是 PC 客户端。
        """
        try:
            from src.stream_window import apply_stream_window
            device_manager = getattr(og, 'device_manager', None)
            global_config = getattr(og, 'global_config', None)
            if global_config is None and device_manager is not None:
                global_config = getattr(device_manager, 'global_config', None)
            if apply_stream_window(global_config, device_manager):
                self._relax_resolution_for_phone_mirror(device_manager)
        except Exception as e:
            logger.warning(f'apply stream window failed: {e}')

    def _apply_phone_mirror(self):
        """手机投屏: 只有「内置引擎」模式从这里启用。

          * 内置引擎 —— 画面来自投屏内核推过来的像素, 由这里的 Enable 开关控制;
          * 桌面端   —— 画面来自 NectarLink 桌面端投屏窗口, 完全由「远程串流」
            分组的开关 + Preset(NectarLink 手机投屏)接管, 这里只负责把可能残留
            的内置引擎状态清掉, 避免两边抢画面。
        """
        try:
            from src.phone_mirror_config import MODE_DESKTOP, MODE_ENGINE
        except Exception as e:
            logger.warning(f'phone mirror config unavailable: {e}')
            return False
        device_manager = getattr(og, 'device_manager', None)
        global_config = getattr(og, 'global_config', None)
        if global_config is None and device_manager is not None:
            global_config = getattr(device_manager, 'global_config', None)
        if global_config is None:
            return False
        try:
            option = global_config.get_config(PHONE_MIRROR_CONFIG)
        except Exception as e:
            logger.debug(f'phone mirror config not available: {e}')
            return False
        try:
            try:
                from src.stream_window import stream_window_cloud_mode, stream_window_settings
                remote_settings = stream_window_settings(global_config)
                remote_cloud = bool(remote_settings and remote_settings[0]
                                    and stream_window_cloud_mode(global_config))
            except Exception:
                remote_cloud = False
            if remote_cloud:
                # 远程串流已切到「云鸣潮 安卓UA」: 以浏览器云游戏窗口为准,
                # 不能被残留的内置投屏引擎抢占成手机投屏窗口。
                try:
                    setter = getattr(device_manager, 'set_phone_mirror_engine', None)
                    if callable(setter):
                        setter(None)
                except Exception as e:
                    logger.debug(f'phone mirror cloud: 退出内置引擎模式失败({e})')
                logger.info('云鸣潮安卓UA: 由「远程串流」窗口控制, 不启动内置投屏引擎。')
                return False
            mode = str(option.get('模式', MODE_ENGINE) or MODE_ENGINE).strip()
            if mode == MODE_DESKTOP:
                # 桌面端只走「远程串流」那一条链路: 由 _apply_stream_window()
                # 读 远控串流Enable + Preset(NectarLink 手机投屏) 完成切换。
                # 「手机投屏」这边不再做第二个开关 —— 以前旧配置里勾过 Enable
                # 的用户会绕过远程串流的开关, 两处开关互相打架。
                # 但内置引擎状态仍要清掉, 否则刷新自愈会把它重新拉起来抢画面。
                try:
                    setter = getattr(device_manager, 'set_phone_mirror_engine', None)
                    if callable(setter):
                        setter(None)
                except Exception as e:
                    logger.debug(f'phone mirror desktop: 退出内置引擎模式失败({e})')
                logger.debug('手机投屏(桌面端): 由「远程串流」开关控制, 这里跳过。')
                return False
            if not option.get('Enable', False):
                return False
            return self._apply_phone_mirror_engine(option, device_manager)
        except Exception as e:
            logger.warning(f'apply phone mirror failed: {e}')
            return False

    def _apply_phone_mirror_engine(self, option, device_manager):
        """内置引擎模式: 开启时把内核跑起来, 并让设备管理器改用它。

        画面不再来自任何窗口, 而是投屏内核推过来的像素, 所以分辨率/比例完全
        由手机和这里的设置决定, 也就不会再有"分辨率不符合 16:9"的问题。
        """
        try:
            from src.phone_mirror_engine import get_engine
        except Exception as e:
            logger.warning(f'phone mirror engine unavailable: {e}')
            return False
        if device_manager is None:
            return False
        try:
            engine = get_engine()
            engine.configure(device=str(option.get('手机', '')).strip(),
                             max_size=int(option.get('画面宽度', 1920) or 1920),
                             fps=int(option.get('帧率', 30) or 30),
                             bitrate=int(option.get('码率', 800000) or 800000))
            if not engine.running:
                engine.start()
            setter = getattr(device_manager, 'set_phone_mirror_engine', None)
            if setter is None:
                logger.warning('phone mirror engine: 当前框架版本不支持, 跳过。')
                return False
            setter(engine)
            self._relax_resolution_for_phone_mirror(device_manager)
            # 不再自动弹预览窗口: 投屏时只在后台跑内核, 需要看状态时手动点配置里的按钮。
            logger.info('手机投屏: 已启用(内置引擎), 画面来自内置投屏内核, '
                        '不需要安装 NectarLink 桌面端。')
            return True
        except Exception as e:
            logger.warning(f'apply phone mirror engine failed: {e}')
            return False

    @staticmethod
    def _relax_resolution_for_phone_mirror(device_manager):
        """手机投屏模式下放宽 16:9 分辨率契约。

        投屏画面的比例由手机决定(常见 20:9 横屏), 强行要求 16:9 只会报
        "resolution error 2560x1494" 并弹一个红色错误提示, 而 ok-ww 抓的
        已经是裁掉 NectarLink 工具条和黑边后的手机画面, 识图与坐标都按画面区
        换算, 不需要 16:9。

        把 ratio / min_size 置空即可: 框架的 check_frame_and_resolution 遇到空值
        会直接判定通过, 不再报错也不再尝试 resize 窗口。

        注意 DeviceManager.supported_ratio 在构造时已经算好(16:9), 保持不变 ——
        模板与点击坐标仍按 16:9 锚点换算, 和框架的比例自适应逻辑保持一致。
        """
        if device_manager is None or not getattr(device_manager, 'phone_mirror_mode', False):
            return
        config = getattr(og, 'config', None)
        if not isinstance(config, dict):
            return
        config['supported_resolution'] = {'ratio': None, 'min_size': None, 'resize_to': None}
        logger.info('手机投屏模式: 已放宽 16:9 分辨率契约(画面比例由手机决定)。')

    @staticmethod
    def _apply_cloud_compat():
        """应用云游戏兼容设置(分辨率 + 兼容模式放宽契约)。

        分辨率在 BrowserCaptureMethod.__init__ 时读 ``og.config['browser']``
        一次, 所以只在启动时写回才有意义; 兼容模式的 ESC 刹车/esc=False 则在
        运行时读(见 touch_mode / BaseWWTask), 改完不重启也能生效。
        """
        try:
            from src import cloud_compat
            cloud_compat.apply_resolution()
            cloud_compat.relax_resolution()
        except Exception as e:
            logger.warning(f'apply cloud compat failed: {e}')
        # 云游戏输入辅助: 按当前设备对齐输入状态(浏览器隐藏光标, 其他设备恢复)。
        # 切换设备走真实 set_preferred_device 入口, 无需重建 Globals 即可在
        # 切回本机时恢复光标。退出时由 hide 内部 atexit 恢复光标。
        try:
            from ok import og
            from src import cloud_input
            device_manager = getattr(og, 'device_manager', None)
            Globals._bind_cloud_input_switch(device_manager, cloud_input)
            preferred = device_manager.get_preferred_device() if device_manager is not None else None
            state = cloud_input.sync_for_device(preferred)
            logger.info(f'cloud input applied: {state}')
        except Exception as e:
            logger.warning(f'apply cloud input failed: {e}')

    @staticmethod
    def _bind_cloud_input_switch(device_manager, cloud_input):
        """沿真实设备切换路径重新同步云输入状态。

        ``set_preferred_device`` 是界面选择设备时调用的入口；在这里包一层，
        之后从浏览器切回本机也能恢复光标，而不必重建 Globals 实例。包装只
        安装一次，不会二次替换原方法。
        """
        if device_manager is None or getattr(device_manager, '_cloud_input_switch_bound', False):
            return
        original_set_preferred = device_manager.set_preferred_device

        def _switch_then_sync(*args, **kwargs):
            result = original_set_preferred(*args, **kwargs)
            try:
                cloud_input.sync_for_device(device_manager.get_preferred_device())
            except Exception as e:
                logger.warning(f'cloud input sync on switch failed: {e}')
            return result

        device_manager.set_preferred_device = _switch_then_sync
        device_manager._cloud_input_switch_bound = True

    @property
    def yolo_model(self):
        if self._yolo_model is None:
            weights = get_path_relative_to_exe(os.path.join("assets", "echo_model", "echo.onnx"))
            if not og.config.get("ocr").get("params").get("use_openvino"):
                try:
                    from src.OnnxYolo8Detect import OnnxYolo8Detect
                except ImportError as e:
                    # onnxruntime is not in requirements.txt; fall back to OpenVINO.
                    logger.warning(f"yolo_model onnxruntime unavailable ({e}), using OpenVINO")
                else:
                    logger.info("yolo_model Using OnnxYolo8Detect")
                    self._yolo_model = OnnxYolo8Detect(weights=weights)
            if self._yolo_model is None:
                logger.info("yolo_model Using OpenVinoYolo8Detect")
                from src.OpenVinoYolo8Detect import OpenVinoYolo8Detect
                self._yolo_model = OpenVinoYolo8Detect(weights=weights)
        return self._yolo_model

    def yolo_detect(self, image, threshold=0.6, label=-1):
        return self.yolo_model.detect(image, threshold=threshold, label=label)


if __name__ == "__main__":
    glbs = Globals(exit_event=None)
