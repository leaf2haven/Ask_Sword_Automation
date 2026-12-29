"""QSS 主题样式：现代深色/浅色配色、圆角卡片与按钮层级，纯 Qt 原生渲染无重型依赖。"""
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

PALETTES = {
    "dark": {
        "bg": "#1f2023",
        "sidebar": "#25262a",
        "card": "#2b2c30",
        "card_alt": "#26272b",
        "card_hover": "#323339",
        "border": "#3a3c42",
        "text": "#f2f2f2",
        "muted": "#a8adb5",
        "accent": "#60cdff",
        "accent_bg": "#0078d4",
        "accent_hover": "#1087d8",
        "input_bg": "#1b1c1f",
        "danger": "#c42b1c",
        "danger_hover": "#d13423",
        "success": "#22c55e",
        "warn": "#f59e0b",
        "select": "#0078d4",
        "btn_hover": "#35363b",
        "btn_hover_border": "#50525a",
        "nav_text": "#dcdcdc",
    },
    "light": {
        "bg": "#f3f3f3",
        "sidebar": "#ececec",
        "card": "#ffffff",
        "card_alt": "#f7f8fa",
        "card_hover": "#f4f7fb",
        "border": "#e2e4e8",
        "text": "#1b1d21",
        "muted": "#5f6672",
        "accent": "#0067c0",
        "accent_bg": "#0067c0",
        "accent_hover": "#1975c9",
        "input_bg": "#ffffff",
        "danger": "#c42b1c",
        "danger_hover": "#d13423",
        "success": "#16a34a",
        "warn": "#d97706",
        "select": "#0067c0",
        "btn_hover": "#f5f5f5",
        "btn_hover_border": "#c8cdd5",
        "nav_text": "#33373d",
    },
}


def build_qss(mode: str = "dark") -> str:
    p = PALETTES.get(mode, PALETTES["dark"])
    icon_tag = "dark" if mode == "dark" else "light"
    up_icon = (ASSETS_DIR / f"spin_up_{icon_tag}.png").as_posix()
    down_icon = (ASSETS_DIR / f"spin_down_{icon_tag}.png").as_posix()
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
QFrame#card, QGroupBox, QFrame[card="true"], QWidget[card="true"] {{
    background: {p['card']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QFrame[panel="true"], QWidget[panel="true"] {{
    background: {p['card']};
    border: 1px solid {p['border']};
    border-radius: 10px;
}}
QFrame[card="true"]:hover, QWidget[card="true"]:hover {{
    background: {p['card_hover']};
    border: 1px solid {p['btn_hover_border']};
}}
QFrame#appHeaderBar {{
    background: {p['bg']};
    border-bottom: none;
}}
QTreeWidget {{
    background: {p['input_bg']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    outline: none;
    color: {p['text']};
}}
QTreeWidget::item {{
    padding: 4px 4px;
    min-height: 20px;
}}
QTreeWidget::item:hover {{
    background: {p['card_alt']};
}}
QTreeWidget::item:selected {{
    background: {p['select']};
    color: #ffffff;
}}
QGroupBox {{
    margin-top: 14px;
    padding-top: 16px;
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
    color: {p['muted']};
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
QWidget#subIndentLine {{
    border-left: 2px solid {p['border']};
    background: transparent;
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
    border-radius: 6px;
    padding: 5px 11px;
    font-weight: normal;
}}
QPushButton:hover {{
    border-color: {p['btn_hover_border']};
    background: {p['btn_hover']};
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
    border-radius: 6px;
    text-align: left;
    padding: 12px 14px;
    font-size: 15px;
    font-weight: normal;
    color: {p['nav_text']};
}}
QPushButton[role="mainnav"]:hover {{
    background: {p['card']};
    color: {p['text']};
}}
QPushButton[role="mainnav"]:checked {{
    background: {p['card']};
    color: {p['accent']};
    font-weight: bold;
    border-left: 3px solid {p['accent']};
}}
QPushButton[role="mainnav"][childActive="true"] {{
    color: {p['accent']};
    font-weight: bold;
}}
QLabel#navSection {{
    color: {p['muted']};
    font-size: 12px;
    font-weight: bold;
    padding-left: 10px;
    background: transparent;
}}
QFrame#navFaintSep {{
    background: {p['border']};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QPushButton[subnav="true"] {{
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 6px;
    text-align: left;
    padding: 9px 12px;
    font-size: 13px;
    font-weight: normal;
    color: {p['muted']};
}}
QPushButton[subnav="true"]:hover {{
    background: {p['card']};
    color: {p['text']};
}}
QPushButton[subnav="true"]:checked {{
    background: {p['card']};
    color: {p['accent']};
    font-weight: bold;
    border-left: 3px solid {p['accent']};
}}
QPushButton[accordion="true"] {{
    background: {p['card']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    padding: 12px 16px;
    text-align: left;
    font-size: 15px;
    font-weight: bold;
    color: {p['text']};
}}
QPushButton[accordion="true"]:hover {{
    background: {p['card_hover']};
    border-color: {p['btn_hover_border']};
}}
QPushButton[accordion="true"]:checked {{
    background: {p['card']};
    border: 1px solid {p['accent']};
    color: {p['accent']};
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
QSpinBox, QDoubleSpinBox {{
    padding-right: 22px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    height: 16px;
    background: transparent;
    border: none;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    height: 16px;
    background: transparent;
    border: none;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover,
QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
    background: transparent;
    border: none;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{up_icon}");
    width: 12px;
    height: 12px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{down_icon}");
    width: 12px;
    height: 12px;
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background: {p['card']};
    color: {p['text']};
    border: 1px solid {p['border']};
    selection-background-color: {p['select']};
}}
QCheckBox, QRadioButton {{
    spacing: 6px;
    background: transparent;
    color: {p['text']};
}}
QScrollArea, QWidget#qt_scrollarea_viewport, QStackedWidget {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['btn_hover_border']};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p['muted']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
    background: transparent;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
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
QListWidget {{
    alternate-background-color: {p['card_alt']};
}}
QListWidget::item, QTableWidget::item {{
    padding: 7px 6px;
    min-height: 22px;
}}
QListWidget::item:hover {{
    background: {p['card_alt']};
}}
QListWidget::item:selected {{
    background: {p['select']};
    color: #ffffff;
}}
QTreeWidget::branch {{
    background: transparent;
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
