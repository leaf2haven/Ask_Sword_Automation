"""QSS 主题样式：现代深色/浅色配色、圆角卡片与按钮层级，纯 Qt 原生渲染无重型依赖。"""

PALETTES = {
    "dark": {
        "bg": "#1f2023",
        "sidebar": "#25262a",
        "card": "#2b2c30",
        "card_alt": "#26272b",
        "border": "#3a3c42",
        "text": "#f2f2f2",
        "muted": "#a0a0a0",
        "accent": "#60cdff",
        "accent_bg": "#0078d4",
        "accent_hover": "#1087d8",
        "input_bg": "#1b1c1f",
        "danger": "#c42b1c",
        "danger_hover": "#d13423",
        "success": "#22c55e",
        "warn": "#f59e0b",
        "select": "#0078d4",
    },
    "light": {
        "bg": "#f1f5f9",
        "sidebar": "#ffffff",
        "card": "#ffffff",
        "card_alt": "#f8fafc",
        "border": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#64748b",
        "accent": "#0284c7",
        "accent_bg": "#0284c7",
        "accent_hover": "#0369a1",
        "input_bg": "#ffffff",
        "danger": "#ef4444",
        "danger_hover": "#dc2626",
        "success": "#16a34a",
        "warn": "#d97706",
        "select": "#2563eb",
    },
}


def build_qss(mode: str = "dark") -> str:
    p = PALETTES.get(mode, PALETTES["dark"])
    return f"""
* {{
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", sans-serif;
    font-size: 14px;
    color: {p['text']};
}}
QMainWindow, QWidget#centralRoot {{
    background: {p['bg']};
}}
QFrame#sidebar {{
    background: {p['sidebar']};
    border-right: 1px solid {p['border']};
}}
QFrame#card, QGroupBox {{
    background: {p['card']};
    border: 1px solid {p['border']};
    border-radius: 6px;
}}
QFrame#appHeaderBar {{
    background: {p['bg']};
    border-bottom: 1px solid #33353b;
}}
QTreeWidget {{
    background: {p['input_bg']};
    border: 1px solid {p['border']};
    border-radius: 6px;
    outline: none;
}}
QTreeWidget::item {{
    padding: 4px 4px;
    min-height: 20px;
}}
QTreeWidget::item:hover {{
    background: {p['card_alt']};
}}
QTreeWidget::item:selected {{
    background: rgba(0, 120, 212, 0.35);
    color: {p['text']};
}}
QGroupBox {{
    margin-top: 12px;
    padding-top: 14px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    top: 2px;
    color: {p['text']};
    padding: 0 4px;
}}
QLabel#brandTitle {{
    font-size: 19px;
    font-weight: bold;
    color: {p['accent']};
}}
QLabel#pageTitle {{
    font-size: 20px;
    font-weight: bold;
}}
QLabel#mutedLabel, QLabel.muted {{
    color: #a0a0a0;
    font-size: 12px;
}}
QLabel#secTitle {{
    font-size: 17px;
    font-weight: bold;
    color: {p['text']};
}}
QLabel#subTitle {{
    font-size: 15px;
    font-weight: bold;
    color: {p['accent']};
}}
QFrame#lineSep {{
    background: {p['border']};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QPushButton {{
    background: {p['card_alt']};
    border: 1px solid {p['border']};
    border-radius: 5px;
    padding: 5px 11px;
    font-weight: normal;
}}
QPushButton:hover {{
    border-color: #50525a;
    background: #35363b;
}}
QPushButton:pressed {{
    background: {p['input_bg']};
}}
QPushButton:disabled {{
    color: {p['muted']};
    background: {p['card_alt']};
    border-color: {p['border']};
}}
QPushButton[role="primary"] {{
    background: {p['accent_bg']};
    border: 1px solid {p['accent_bg']};
    color: #ffffff;
    font-weight: bold;
}}
QPushButton[role="primary"]:hover {{
    background: {p['accent_hover']};
}}
QPushButton[role="danger"] {{
    background: {p['danger']};
    border: 1px solid {p['danger']};
    color: #ffffff;
    font-weight: bold;
}}
QPushButton[role="danger"]:hover {{
    background: {p['danger_hover']};
}}
QPushButton[role="nav"] {{
    background: transparent;
    border: none;
    text-align: left;
    padding: 11px 14px;
    border-radius: 8px;
    font-size: 14px;
    color: {p['muted']};
}}
QPushButton[role="nav"]:hover {{
    background: {p['card']};
    color: {p['text']};
}}
QPushButton[role="nav"]:checked {{
    background: {p['card']};
    color: {p['accent']};
    font-weight: bold;
    border-left: 3px solid {p['accent']};
}}
QPushButton[role="mainnav"] {{
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 5px;
    text-align: left;
    padding: 12px 14px;
    font-size: 15px;
    font-weight: normal;
    color: #dcdcdc;
}}
QPushButton[role="mainnav"]:hover {{
    background: {p['card']};
    color: #ffffff;
}}
QPushButton[role="mainnav"]:checked {{
    background: {p['card']};
    color: {p['accent']};
    font-weight: bold;
    border-left: 3px solid {p['accent']};
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {p['input_bg']};
    border: 1px solid {p['border']};
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 24px;
    font-size: 14px;
    selection-background-color: {p['select']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {p['accent']};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background: {p['card']};
    border: 1px solid {p['border']};
    selection-background-color: {p['select']};
}}
QCheckBox, QRadioButton {{
    spacing: 6px;
    background: transparent;
}}
QTableWidget, QListWidget, QPlainTextEdit {{
    background: {p['input_bg']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    gridline-color: {p['border']};
    selection-background-color: {p['select']};
    selection-color: #ffffff;
}}
QTableWidget {{
    alternate-background-color: {p['card_alt']};
}}
QHeaderView::section {{
    background: {p['card_alt']};
    color: {p['text']};
    border: none;
    border-bottom: 1px solid {p['border']};
    padding: 9px 8px;
    font-weight: bold;
    font-size: 14px;
}}
QListWidget::item, QTableWidget::item {{
    padding: 7px 6px;
    min-height: 22px;
}}
QPlainTextEdit#logBox {{
    font-family: Consolas, "Microsoft YaHei UI", monospace;
    font-size: 12px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QSplitter::handle {{
    background: {p['border']};
}}
QProgressBar {{
    border: 1px solid {p['border']};
    border-radius: 5px;
    background: {p['input_bg']};
    text-align: center;
}}
QProgressBar::chunk {{
    background: {p['accent_bg']};
    border-radius: 4px;
}}
QToolTip {{
    background: {p['card']};
    color: {p['text']};
    border: 1px solid {p['accent']};
}}
QMenu {{
    background: {p['card']};
    color: {p['text']};
    border: 1px solid {p['border']};
    padding: 4px;
}}
QMenu::item {{
    padding: 8px 18px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background: {p['select']};
    color: #ffffff;
}}
QMenu::separator {{
    height: 1px;
    background: {p['border']};
    margin: 4px 6px;
}}
QTabWidget::pane {{
    border: 1px solid {p['border']};
    border-radius: 8px;
    background: {p['card']};
    top: -1px;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: {p['card_alt']};
    color: {p['muted']};
    border: 1px solid {p['border']};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 8px 16px;
    margin-right: 4px;
}}
QTabBar::tab:hover {{
    color: {p['text']};
    border-color: {p['accent']};
}}
QTabBar::tab:selected {{
    background: {p['card']};
    color: {p['accent']};
    font-weight: bold;
    border-color: {p['accent']};
}}
"""
