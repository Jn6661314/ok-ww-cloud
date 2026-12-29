"""在 ok-ww 进程内启动/停止宿主主屏桥（供桌面端「双机模式」页签使用）。"""
from __future__ import annotations

import threading

from ok.dualpc.dualpc_config import DEFAULT_BRIDGE_PORT, bridge_urls
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)


class BridgeRuntime:
    """单个进程内宿主桥的生命周期管理。"""

    def __init__(self):
        self._server = None
        self._thread = None
        self._bind = ''
        self._port = 0
        self._token = ''

    @property
    def running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def status(self) -> dict:
        if not self.running:
            return {'running': False, 'bind': '', 'port': 0, 'token': '', 'urls': []}
        return {
            'running': True,
            'bind': self._bind,
            'port': int(self._port),
            'token': self._token,
            'urls': list(bridge_urls(self._bind, self._port)),
        }

    def start(self, bind: str = '0.0.0.0', port: int = DEFAULT_BRIDGE_PORT, token: str = '') -> dict:
        if self.running:
            raise RuntimeError('屏幕桥已经在运行，请先停止')
        from ok.dualpc.host_screen_bridge import BridgeServer, _dpi_aware
        try:
            _dpi_aware()
        except Exception:
            pass
        bind = str(bind or '0.0.0.0').strip()
        port = DEFAULT_BRIDGE_PORT if port is None else int(port)
        try:
            server = BridgeServer.create(bind, port, token or '')
        except OSError as e:
            if getattr(e, 'winerror', None) == 10048 or getattr(e, 'errno', None) in (48, 98, 10048):
                raise RuntimeError(f'端口 {port} 已被占用，请换一个端口或先关闭占用程序') from e
            raise RuntimeError(f'无法监听 {bind}:{port}：{e}') from e
        actual_port = int(server.server_address[1])
        thread = threading.Thread(
            target=server.serve_forever, kwargs={'poll_interval': 0.2},
            name='dualpc-host-bridge', daemon=True,
        )
        thread.start()
        self._server = server
        self._thread = thread
        self._bind = bind
        self._port = actual_port
        self._token = token or ''
        logger.info(f'双机宿主屏幕桥已启动: {bind}:{actual_port} (token={"on" if token else "off"})')
        return self.status()

    def stop(self) -> bool:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        self._bind = ''
        self._port = 0
        self._token = ''
        if server is None:
            return False
        try:
            server.shutdown()
        except Exception as e:  # noqa: BLE001
            logger.warning(f'停止宿主屏幕桥异常: {e}')
        try:
            server.server_close()
        except Exception:
            pass
        if thread is not None:
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass
        logger.info('双机宿主屏幕桥已停止')
        return True