"""轻量纯布局辅助：大标题、小标题、细分隔线、滑动开关（替代层层嵌套的小卡片窗口）。"""
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
STICKER_DIR = ASSETS_DIR / "stickers"
ICON_DIR = Path(__file__).resolve().parent / "icons"


def load_app_icon() -> QIcon:
    """加载应用图标（优先多尺寸 ico，兼容任务栏与标题栏及悬浮小窗）。"""
    ico = ICON_DIR / "app_icon.ico"
    if ico.exists():
        ic = QIcon(str(ico))
        if not ic.isNull():
            return ic
    png = ICON_DIR / "app_icon.png"
    return QIcon(str(png)) if png.exists() else QIcon()
# 统一贴纸尺寸标准（原图均为 240×240，只允许等比缩小不允许放大超过原尺寸，避免模糊）：
# 统一小档 64px：四个主功能页与侧栏品牌装饰；统一大档 120px：设置与须知页装饰与捐赠专属贴纸。
STICKER_SMALL_SIZE = 64
STICKER_BIG_SIZE = 120
STICKER_MAX_SIZE = 240
_PIXMAP_CACHE: dict[tuple[str, int, int], QPixmap] = {}


def sticker_pixmap(name: str, width: int, height: int | None = None) -> QPixmap:
    key = (name, int(width), int(height or width))
    if key not in _PIXMAP_CACHE:
        p = STICKER_DIR / name
        pm = QPixmap(str(p))
        if not pm.isNull():
            h = int(height or width)
            pm = pm.scaled(int(width), h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        _PIXMAP_CACHE[key] = pm
    return _PIXMAP_CACHE[key]


class StickerLabel(QLabel):
    """纯静态装饰表情贴纸：不可点击、鼠标穿透、背景透明、不改变父布局最小宽。"""

    def __init__(self, name: str, size: int = STICKER_SMALL_SIZE, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("stickerLabel")
        sz = max(1, min(STICKER_MAX_SIZE, int(size)))
        self._box_w = sz
        self._box_h = sz
        self.setFixedSize(self._box_w, self._box_h)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setStyleSheet("background: transparent; border: none;")
        pm = sticker_pixmap(name, sz, sz)
        self.setPixmap(pm)


def sticker_label(name: str, size: int = STICKER_SMALL_SIZE, parent=None) -> StickerLabel:
    return StickerLabel(name, size=size, parent=parent)


class ToggleSwitch(QAbstractButton):
    """Windows 设置风格的滑动开关（滑轨 + 圆钮 + 开启/关闭文字），兼容 QAbstractButton 的 setChecked/isChecked/toggled。"""

    def __init__(self, checked: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(78, 32)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("点击开启 / 关闭该任务（仅表示选择，点顶部「▶ 一键执行」统一运行）")

    def text(self) -> str:
        return "开启" if self.isChecked() else "关闭"

    def setText(self, _t: str) -> None:  # 兼容旧代码调用，显示文字始终随开关状态绘制
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        enabled = self.isEnabled()
        on = self.isChecked() and enabled

        # 左侧状态文字
        p.setFont(QFont("Microsoft YaHei", 11, QFont.Weight.Bold))
        txt_color = QColor("#22c55e") if on else (QColor("#94a3b8") if enabled else QColor("#475569"))
        p.setPen(txt_color)
        label = "开启" if self.isChecked() else "关闭"
        p.drawText(QRectF(0, 0, 32, 32), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

        # 滑轨
        track = QRectF(32, 4, 44, 24)
        track_color = QColor("#16a34a") if on else (QColor("#334155") if enabled else QColor("#1e293b"))
        if self.underMouse() and enabled:
            track_color = track_color.lighter(115)
        p.setPen(QPen(QColor("#22c55e") if on else QColor("#475569"), 1))
        p.setBrush(track_color)
        p.drawRoundedRect(track, 12, 12)

        # 圆钮（直径 18px，开启贴滑轨最右侧内缩 2px，关闭贴最左侧内缩 2px，左右对称）
        knob_x = track.right() - 11.0 if self.isChecked() else track.left() + 11.0
        knob_color = QColor("#ffffff") if enabled else QColor("#64748b")
        p.setBrush(knob_color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(knob_x - 9, 7, 18, 18))
        p.end()


def title(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("secTitle")
    return l


def sub(text: str, color: str | None = None) -> QLabel:
    l = QLabel(text)
    l.setObjectName("subTitle")
    if color:
        l.setStyleSheet(f"font-size:15px; font-weight:bold; color:{color};")
    return l


def sep() -> QFrame:
    f = QFrame()
    f.setObjectName("lineSep")
    return f


def panel_card(margins: tuple[int, int, int, int] = (16, 14, 16, 14), spacing: int = 10) -> QFrame:
    """静态倒角功能面板（白/深色圆角矩形背景，不随鼠标悬停变色，适合框住一组参数与功能控件）。"""
    f = QFrame()
    f.setProperty("panel", True)
    f.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return f


class DrawerHandleButton(QPushButton):
    """贴在卡片右边栏的竖条小箭头按钮：收起时显示向左小三角（点击向左展开），展开后显示向右小三角。"""

    def __init__(self, label: str = "参数", parent=None) -> None:
        super().__init__(parent)
        self._expanded = False
        self._label = label
        self.setFixedWidth(28)
        self.setMinimumHeight(140)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._update_tip()

    def set_expanded(self, on: bool) -> None:
        self._expanded = bool(on)
        self._update_tip()
        self.update()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_label(self, text: str) -> None:
        self._label = text
        self._update_tip()

    def _update_tip(self) -> None:
        self.setToolTip("点击收起「{}」参数面板".format(self._label) if self._expanded else "点击展开「{}」参数面板".format(self._label))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        pal = self.palette()
        bg = pal.color(QPalette.ColorRole.Button)
        fg = pal.color(QPalette.ColorRole.Text)
        bd = pal.color(QPalette.ColorRole.Mid)
        if self.underMouse():
            bg = bg.lighter(108) if pal.color(QPalette.ColorRole.Window).lightness() < 128 else bg.darker(105)
        p.setBrush(bg)
        p.setPen(QPen(bd, 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 9, 9)
        # 左侧补齐直边，使其紧贴左侧卡片右边栏融为一体
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRect(QRectF(0, 10, 2, max(0.0, h - 20)))

        # 小三角箭头：收起 ◀（向左展开），展开 ▶（向右收起）
        cx, cy = w / 2.0 + 1.0, h / 2.0 - 58.0
        p.setBrush(fg)
        if not self._expanded:
            pts = [QPointF(cx - 5.5, cy), QPointF(cx + 3.5, cy - 6.0), QPointF(cx + 3.5, cy + 6.0)]
        else:
            pts = [QPointF(cx + 5.5, cy), QPointF(cx - 3.5, cy - 6.0), QPointF(cx - 3.5, cy + 6.0)]
        p.drawPolygon(QPolygonF(pts))

        # 竖向文字标签（逆时针旋转 90 度，自下而上读，位于箭头下方互不重叠）
        p.save()
        p.translate(w / 2.0 + 5.0, h / 2.0 + 14.0)
        p.rotate(-90.0)
        p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        p.setPen(fg)
        p.drawText(QRectF(-48, -10, 96, 20), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self._label)
        p.restore()
        p.end()


class EdgeDrawer(QWidget):
    """右缘抽屉容器（覆盖式展开，绝不挤压或撑宽主卡片布局）。

    主卡片右侧预留 28px 边条位置，小箭头按钮紧贴主卡片右边栏；点开后面板在主卡片右侧内部浮出。
    """

    toggled = Signal(bool)

    def __init__(self, content: QWidget, panel_widget: QWidget, drawer_width: int = 330,
                 label: str = "参数设置", initially_open: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._expanded = False
        self._drawer_width = int(drawer_width)
        self._label = label
        self._handle_w = 28

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, self._handle_w, 0)
        lay.setSpacing(0)
        self.content_widget = content
        lay.addWidget(content, 1)

        self.drawer_card = QFrame(self)
        self.drawer_card.setProperty("card", True)
        self.drawer_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dc_lay = QVBoxLayout(self.drawer_card)
        dc_lay.setContentsMargins(0, 0, 0, 0)
        dc_lay.setSpacing(0)

        self.scroll = QScrollArea(self.drawer_card)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setMinimumWidth(0)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        panel_widget.setMinimumWidth(0)
        self.scroll.setWidget(panel_widget)
        dc_lay.addWidget(self.scroll, 1)
        # 兼容旧引用
        self.drawer_wrap = self.drawer_card

        self.handle = DrawerHandleButton(label=label, parent=self)
        self.handle.clicked.connect(self.toggle_drawer)

        self.set_expanded(bool(initially_open))
        self._reposition()

    def _reposition(self) -> None:
        w, h = self.width(), self.height()
        hw = self._handle_w
        self.handle.setGeometry(w - hw, 0, hw, h)
        self.handle.raise_()
        dw = min(self._drawer_width, max(200, w - hw - 40))
        self.drawer_card.setGeometry(max(0, w - hw - dw), 0, dw, h)
        self.drawer_card.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reposition()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reposition()

    # 兼容直观命名
    @property
    def toggle_button(self):
        return self.handle

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle_drawer(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, on: bool) -> None:
        self._expanded = bool(on)
        self.drawer_card.setVisible(self._expanded)
        self.handle.set_expanded(self._expanded)
        self._reposition()
        self.toggled.emit(self._expanded)


class HoverCard(QFrame):
    """Windows 设置风格的圆角卡片容器：静态细边框圆角，鼠标悬停时由阴影管理器加立体投影浮起。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)


class CardShadowManager(QObject):
    """按需给注册了 card=True 的控件做悬停投影（QEvent.Enter/Leave），不全局拦截鼠标移动事件，性能极轻。"""

    def __init__(self, parent=None, theme_mode: str = "dark") -> None:
        super().__init__(parent)
        self._mode = theme_mode if theme_mode in ("dark", "light") else "dark"
        self._items: set = set()

    def register(self, widget: QWidget) -> None:
        try:
            if widget in self._items:
                return
            self._items.add(widget)
            widget.setProperty("card", True)
            widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            widget.installEventFilter(self)
            st = widget.style()
            if st is not None:
                st.unpolish(widget)
                st.polish(widget)
        except Exception:
            pass

    def set_theme_mode(self, mode: str) -> None:
        self._mode = mode if mode in ("dark", "light") else "dark"
        for w in list(self._items):
            try:
                sh = getattr(w, "_card_shadow_effect", None)
                if sh is not None:
                    sh.setColor(self._shadow_color())
            except Exception:
                self._items.discard(w)

    def _shadow_color(self) -> QColor:
        return QColor(0, 0, 0, 120) if self._mode == "dark" else QColor(20, 32, 56, 46)

    def _set_hover_shadow(self, w: QWidget, enabled: bool) -> None:
        try:
            sh = getattr(w, "_card_shadow_effect", None)
            if sh is None:
                sh = QGraphicsDropShadowEffect()
                w.setGraphicsEffect(sh)
                sh.setBlurRadius(26)
                sh.setOffset(0, 5)
                sh.setColor(self._shadow_color())
                setattr(w, "_card_shadow_effect", sh)
            sh.setEnabled(bool(enabled))
        except Exception:
            pass

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if et == QEvent.Type.Destroy:
            try:
                self._items.discard(obj)
            except Exception:
                pass
            return False
        if et in (QEvent.Type.Enter, QEvent.Type.Leave):
            try:
                if obj in self._items and obj.isVisible():
                    self._set_hover_shadow(obj, et == QEvent.Type.Enter)
            except RuntimeError:
                self._items.discard(obj)
            except Exception:
                pass
        return False


class ThemeSlider(QWidget):
    """左下角主题滑条：左侧「炫黑」/ 右侧「透白」。圆钮在左=炫黑主题，圆钮在右=透白主题。"""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)  # True=透白(右)，False=炫黑(左)
        self._mode = "dark"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(176, 36)
        self.setToolTip("滑动切换主题：圆钮在左为「炫黑」深色主题，圆钮在右为「透白」浅色主题")

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, on: bool) -> None:
        self._checked = bool(on)
        self.update()

    def set_theme_mode(self, mode: str) -> None:
        self._mode = mode if mode in ("dark", "light") else "dark"
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        txt_idle = QColor("#94a3b8") if self._mode == "dark" else QColor("#6b7280")
        txt_on = QColor("#60cdff") if self._mode == "dark" else QColor("#0067c0")
        w, h = self.width(), self.height()
        # 布局：炫黑 (0..42) | 滑轨 (46..94) | 透白 (100..146)，整体居中
        x0 = max(0, (w - 142) // 2)
        track = QRectF(x0 + 46, (h - 22) / 2.0, 46, 22)

        p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        # 炫黑（左）
        p.setPen(txt_idle if self._checked else txt_on)
        p.drawText(QRectF(x0, 0, 42, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "炫黑")

        # 滑轨
        on = self._checked
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0067c0") if on else (QColor("#3b424d") if self._mode == "dark" else QColor("#b8c0cc")))
        p.drawRoundedRect(track, 11, 11)

        # 圆钮（左=炫黑，右=透白）
        knob_x = track.right() - 11.0 if on else track.left() + 11.0
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(knob_x - 9, track.top() + 2, 18, 18))

        # 透白（右）
        p.setPen(txt_on if self._checked else txt_idle)
        p.drawText(QRectF(x0 + 100, 0, 42, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "透白")
        p.end()
