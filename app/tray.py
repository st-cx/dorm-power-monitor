"""系统托盘：常驻后台 + 定时自动查询"""

import logging
import threading

from .constants import APP_TITLE

logger = logging.getLogger(__name__)

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_PYSTRAY = True
except ImportError:
    pystray = None
    HAS_PYSTRAY = False


def _make_icon_image():
    """画一个 ⚡ 图标"""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, 62, 62], radius=16, fill=(26, 26, 26, 235))
    d.polygon([(35, 8), (52, 31), (37, 31), (37, 56), (20, 31), (34, 31)],
              fill=(0, 210, 211, 255))
    return img


class TrayManager:
    """托盘图标与菜单（回调均在托盘线程触发，操作 UI 须 after 回主线程）"""

    def __init__(self, app, on_query=None, on_exit=None):
        self.app = app
        self.on_query = on_query
        self.on_exit = on_exit
        self.icon = None
        self.status_text = APP_TITLE

    @property
    def available(self) -> bool:
        return HAS_PYSTRAY

    def start(self):
        if not HAS_PYSTRAY or self.icon:
            return
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: self.status_text, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("显示主窗口", self._show, default=True),
            pystray.MenuItem("立即查询电费", self._query),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._quit),
        )
        self.icon = pystray.Icon("power_analyzer", _make_icon_image(),
                                 self.status_text, menu)
        self.icon.run_detached()
        logger.info("托盘已启动")

    def update_status(self, text: str):
        """更新托盘状态行与悬浮提示（如 '⚡ 1-101: 208.4度 | 约可用45天'）"""
        self.status_text = text or APP_TITLE
        if self.icon:
            try:
                icon = self.icon
                icon.title = self.status_text
            except Exception as e:
                logger.debug("托盘状态更新失败: %s", e)

    def _show(self):
        self.app.after(0, self.app.show_window)

    def _query(self):
        if self.on_query:
            threading.Thread(target=self.on_query, daemon=True).start()

    def _quit(self):
        self.app.after(0, self.on_exit if self.on_exit else self.app.quit_app)

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception as e:
                logger.debug("托盘退出异常: %s", e)
            self.icon = None


class AutoQueryScheduler:
    """定时自动查询：间隔小时数可配置，0 表示关闭"""

    def __init__(self, app, interval_hours: float):
        self.app = app
        self.interval_hours = max(0.0, float(interval_hours or 0))
        self._timer = None
        self._stopped = False

    def start(self):
        if self.interval_hours <= 0:
            return
        self._schedule()

    def _schedule(self):
        if self._stopped or self.interval_hours <= 0:
            return
        self._timer = threading.Timer(self.interval_hours * 3600, self._tick)
        self._timer.daemon = True
        self._timer.start()

    def _tick(self):
        try:
            ok, bal, msg = self.app.core.fetch_online()
            logger.info("定时查询 %s: ok=%s %s", self.app.core.current_room, ok, msg)
            try:
                self.app.after(0, self.app.refresh_all)
            except Exception:
                pass          # 窗口可能已销毁，别让回调把定时器带崩
        except Exception as e:
            logger.warning("定时查询异常: %s", e)
        self._schedule()

    def stop(self):
        self._stopped = True
        if self._timer:
            self._timer.cancel()
            self._timer = None
