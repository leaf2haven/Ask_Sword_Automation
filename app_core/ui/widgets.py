"""轻量纯布局辅助：大标题、小标题、细分隔线、滑动开关（替代层层嵌套的小卡片窗口）。"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QLabel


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
