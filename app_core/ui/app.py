"""剑行助手主窗口：左侧三大功能导航列表，点击后右侧切换对应功能区。"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPalette

from ..config import PLAYER_REALMS, save_settings, set_player_realm
from ..drivers.capture import ScreenCapture
from ..drivers.win32 import activate_window, find_game_window, get_client_rect, is_window, list_visible_windows
from ..logger import LOG_BUS
from .qt_utils import MacroRunnerThread
from .theme import build_qss, PALETTES
from .widgets import ThemeSlider, CardShadowManager
from .log_panel import RunLogPanel, FloatingLogWindow


def _monitor_work_area_px(x: int, y: int) -> tuple[int, int, int, int] | None:
    """取包含屏幕物理坐标 (x, y) 的显示器工作区（排除任务栏），返回物理像素 (left, top, right, bottom)。"""
    try:
        import ctypes
        from ctypes import wintypes

        class _PT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class _RECT_(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT_), ("rcWork", _RECT_), ("dwFlags", wintypes.DWORD)]

        u32 = ctypes.windll.user32
        u32.MonitorFromPoint.argtypes = [_PT, wintypes.DWORD]
        u32.MonitorFromPoint.restype = wintypes.HANDLE
        u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MI)]
        u32.GetMonitorInfoW.restype = wintypes.BOOL
        mon = u32.MonitorFromPoint(_PT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
        mi = _MI()
        mi.cbSize = ctypes.sizeof(_MI)
        if mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcWork
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return None


def _outer_window_rect_px(widget) -> tuple[int, int, int, int] | None:
    """读取窗口外框物理像素矩形 (left, top, right, bottom)（含系统标题栏与边框）。"""
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u32.GetWindowRect.restype = wintypes.BOOL
        rc = wintypes.RECT()
        if u32.GetWindowRect(wintypes.HWND(int(widget.winId())), ctypes.byref(rc)):
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        pass
    return None


def _visible_frame_rect_px(widget) -> tuple[int, int, int, int] | None:
    """DWM 可见窗口外框矩形（不含 Windows 10/11 左右两侧约 8px 不可见缩放边框），返回物理像素。"""
    try:
        import ctypes
        from ctypes import wintypes

        rc = wintypes.RECT()
        # DWMWA_EXTENDED_FRAME_BOUNDS = 9
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(int(widget.winId())), 9, ctypes.byref(rc), ctypes.sizeof(rc)) == 0:
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        pass
    return _outer_window_rect_px(widget)


class _HotkeyBridge(QObject):
    stop_sig = Signal()
    pause_sig = Signal()
    rec_stop_sig = Signal()


class MainWindow(QMainWindow):
    # 堆叠页索引：0=任务，1=批量执行，2=IF/ELSE 条件，3=宏录制，4=设置与须知
    PAGE_TITLES = [
        ("任务", "为单个宏、IF 事件或分组设置一键开关任务，多任务自动排队执行"),
        ("批量执行", "把宏与 IF 事件按分组编排顺序，自定义循环与间隔批量运行"),
        ("IF / ELSE 条件", "管理条件规则事件：根据文字或图片识别结果自动分流或点击"),
        ("宏录制", "录制日常操作步骤并编辑保存为宏文件"),
        ("设置与须知", "调整窗口大小、日志自动弹出、自愿捐赠与开源须知"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("剑行助手")
        from .widgets import load_app_icon
        self.setWindowIcon(load_app_icon())
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("leaf2haven.AskSwordHelper")
        except Exception:
            pass

        from ..config import load_settings

        self.settings = load_settings()
        self._ui_theme = str(self.settings.get("ui_theme", "light")) if self.settings.get("ui_theme", "light") in ("dark", "light") else "light"
        self._card_shadow_mgr = CardShadowManager(self, theme_mode=self._ui_theme)
        self.setMinimumSize(600, 520)
        self.resize(int(self.settings.get("app_window_width", 960)), int(self.settings.get("app_window_height", 680)))
        self._adv_nav_expanded = False

        self.capture = ScreenCapture()
        self.bound_hwnd: int = 0
        self.runner_thread: MacroRunnerThread | None = None
        self.recorder = None
        # 任务开关与执行来源状态
        self._task_on: set[str] = set()
        self._builtin_on: set[str] = set()
        self._task_queue: list[dict] = []
        self._active_exec: dict | None = None
        self._active_task_id: str | None = None
        self._task_errors: set[str] = set()
        self._run_origin: dict | None = None
        self._run_failed_global: bool = False
        self._side_lamp_cache: str = ""
        self._main_closing: bool = False
        self._float_passthrough_state: bool | None = None
        self._task_seq_counter: int = 0
        self._active_task_seq: int | None = None
        self._active_task_t0: float | None = None
        self._pending_task_start: tuple[int, str, str] | None = None
        self._batch_t0: float | None = None
        self._batch_last_s: float = 0.0
        self._rec_page = None
        self._rec_overlay: QWidget | None = None
        self._run_target_hwnd: int = 0
        self._last_min_restore_log_ts: float = 0.0
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(300)
        self._rec_timer.timeout.connect(self._tick_rec_overlay)

        self._hotkey_bridge = _HotkeyBridge()
        self._hotkey_bridge.stop_sig.connect(self.stop_run)
        self._hotkey_bridge.pause_sig.connect(self.toggle_pause)
        self._hotkey_bridge.rec_stop_sig.connect(lambda: self.stop_global_recording(cancel=False))

        self._build_ui()
        # 清掉启动前可能残留的历史计时事件，再恢复上次保存的日志窗口停靠/独立模式
        LOG_BUS.drain_events(10000)
        self._restore_log_window_mode()
        # 首次打开默认日志处于收起小横条状态（用户手动展开过则按持久化偏好恢复）
        if self.log_panel._mode in ("docked", "hidden_dock"):
            self.log_panel.set_body_visible(bool(self.settings.get("log_body_expanded", False)))
        # 启动后自动静默检查一次 GitHub 最新版本（连不上/超时不弹窗，仅在版本卡下方标签给出结果）
        self._update_auto_timer = QTimer(self)
        self._update_auto_timer.setSingleShot(True)
        self._update_auto_timer.setInterval(1600)
        self._update_auto_timer.timeout.connect(self._auto_silent_check_update)
        self._update_auto_timer.start()
        # 恢复上次关闭软件时保存的任务开关状态（TaskPage 已从 tasks.json 读入，这里同步进运行态集合）
        self._task_on = {t["id"] for t in self.task_page.tasks if t.get("enabled", False)}
        self._sync_builtin_runtime_set()
        self.task_page.refresh_runtime()
        self.set_ui_theme(self._ui_theme, save=False)
        self._start_hotkey_listener()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(120)
        self._poll_timer.timeout.connect(self._poll_ui)
        self._poll_timer.start()

        auto = find_game_window()
        if auto:
            self.bound_hwnd = auto["hwnd"]
            LOG_BUS.success(f"已自动绑定游戏主窗口：{auto['title']}（句柄 {auto['hwnd']}{'，当前最小化' if auto.get('minimized') else ''}）")
        else:
            LOG_BUS.info("未自动检测到游戏窗口，可在左侧下方点「绑定游戏」。")
        self.refresh_windows()
        self._refresh_bound_label()
        self.switch_page(0)

    # ---------- 界面搭建 ----------
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ===== 左侧大功能列表导航（极简干净，仅保留品牌、分组与必要绑定控件） =====
        from .widgets import sticker_label, STICKER_SMALL_SIZE

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(192)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(10, 18, 10, 12)
        sl.setSpacing(5)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(8, 0, 4, 0)
        brand = QLabel("剑行助手")
        brand.setObjectName("brandTitle")
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        brand_row.addWidget(sticker_label("嘿嘿.png", STICKER_SMALL_SIZE))
        sl.addLayout(brand_row)
        sl.addSpacing(12)

        def _section_label(txt: str) -> QLabel:
            lb = QLabel(txt)
            lb.setObjectName("navSection")
            # 纯标识文字，不是按钮也不可点击
            lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            return lb

        def _faint_sep() -> QFrame:
            holder = QWidget()
            holder.setStyleSheet("background:transparent;")
            h = QHBoxLayout(holder)
            h.setContentsMargins(8, 4, 8, 4)
            line = QFrame()
            line.setObjectName("navFaintSep")
            h.addWidget(line)
            return holder

        # ---- 重要板块：任务 + 设置与须知 ----
        sl.addWidget(_section_label("重要"))
        self.nav_task_btn = QPushButton("任务")
        self.nav_task_btn.setProperty("role", "mainnav")
        self.nav_task_btn.setCheckable(True)
        self.nav_task_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav_task_btn.clicked.connect(lambda _c=False: self.switch_page(0))
        sl.addWidget(self.nav_task_btn)

        self.nav_settings_btn = QPushButton("设置与须知")
        self.nav_settings_btn.setProperty("role", "mainnav")
        self.nav_settings_btn.setCheckable(True)
        self.nav_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav_settings_btn.clicked.connect(lambda _c=False: self.switch_page(4))
        sl.addWidget(self.nav_settings_btn)

        # 重要板块与自定义板块之间的淡淡分隔横线
        sl.addWidget(_faint_sep())

        # ---- 自定义板块：高级自定义（点击展开/收起三个子功能） ----
        sl.addWidget(_section_label("自定义"))
        self.nav_adv_btn = QPushButton("▸  高级自定义")
        self.nav_adv_btn.setProperty("role", "mainnav")
        self.nav_adv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav_adv_btn.setToolTip("点击展开/收起「批量执行、IF / ELSE 条件、宏录制」子功能列表")
        self.nav_adv_btn.clicked.connect(self.toggle_adv_nav)
        sl.addWidget(self.nav_adv_btn)

        self.adv_nav_container = QWidget()
        self.adv_nav_container.setStyleSheet("background:transparent;")
        adv_l = QVBoxLayout(self.adv_nav_container)
        adv_l.setContentsMargins(10, 0, 0, 2)
        adv_l.setSpacing(2)

        self.sub_nav_btns: list[QPushButton] = []
        for idx, title_txt in ((1, "批量执行"), (2, "IF / ELSE 条件"), (3, "宏录制")):
            b = QPushButton(title_txt)
            b.setProperty("subnav", True)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, i=idx: self.switch_page(i))
            adv_l.addWidget(b)
            self.sub_nav_btns.append(b)
        self.adv_nav_container.setVisible(self._adv_nav_expanded)
        sl.addWidget(self.adv_nav_container)

        # 兼容映射：页面索引 → 对应导航按钮；nav_btns 保留为顶层三个导航按钮
        self._page_nav_btns = {
            0: self.nav_task_btn,
            4: self.nav_settings_btn,
            1: self.sub_nav_btns[0],
            2: self.sub_nav_btns[1],
            3: self.sub_nav_btns[2],
        }
        self.nav_btns = [self.nav_task_btn, self.nav_settings_btn, self.nav_adv_btn]

        sl.addStretch(1)

        line = QFrame()
        line.setObjectName("lineSep")
        sl.addWidget(line)

        lbl_win = QLabel("目标游戏窗口")
        lbl_win.setStyleSheet("font-weight:bold; font-size:14px;")
        sl.addWidget(lbl_win)

        self.win_combo = QComboBox()
        sl.addWidget(self.win_combo)

        wrow = QHBoxLayout()
        b_ref = QPushButton("刷新")
        b_ref.clicked.connect(self.refresh_windows)
        b_bind_game = QPushButton("绑定游戏")
        b_bind_game.setProperty("role", "primary")
        b_bind_game.clicked.connect(self.auto_bind_game_window)
        wrow.addWidget(b_ref)
        wrow.addWidget(b_bind_game)
        sl.addLayout(wrow)

        self.win_combo.activated.connect(lambda _i: self._bind_combo_selected())

        # 玩家修仙境界选择（全局变量，默认大乘；后续不同境界解锁功能按钮时读取 config.get_player_realm()）
        cur_realm = set_player_realm(self.settings.get("player_realm", "大乘"))
        self.settings["player_realm"] = cur_realm
        self.b_realm = QPushButton(f"当前境界：{cur_realm} ▾")
        self.b_realm.setCheckable(True)
        self.b_realm.setMinimumHeight(32)
        self.b_realm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_realm.setToolTip("选择你的修仙境界并作为全局变量保存（后续不同境界的专属功能将据此适配）")
        self.b_realm.toggled.connect(self._on_realm_btn_toggled)
        sl.addWidget(self.b_realm)

        self.realm_list = QListWidget()
        self.realm_list.setMinimumWidth(0)
        self.realm_list.setFixedHeight(172)
        self.realm_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.realm_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for rm in PLAYER_REALMS:
            it = QListWidgetItem(rm)
            it.setSizeHint(QSize(140, 26))
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.realm_list.addItem(it)
        self.realm_list.itemClicked.connect(self._on_realm_item_clicked)
        self.realm_list.setVisible(False)
        sl.addWidget(self.realm_list)
        self._sync_realm_list_selection(cur_realm)

        # 左下角主题切换滑条：左=炫黑主题，右=透白主题（自动保存重启记忆）
        sl.addSpacing(4)
        theme_sep = QFrame()
        theme_sep.setObjectName("lineSep")
        sl.addWidget(theme_sep)
        th_wrap = QHBoxLayout()
        th_wrap.setContentsMargins(0, 2, 0, 0)
        self.theme_slider = ThemeSlider(checked=(self._ui_theme == "light"))
        self.theme_slider.set_theme_mode(self._ui_theme)
        self.theme_slider.toggled.connect(lambda on: self.set_ui_theme("light" if on else "dark", save=True))
        th_wrap.addStretch(1)
        th_wrap.addWidget(self.theme_slider)
        th_wrap.addStretch(1)
        sl.addLayout(th_wrap)
        root.addWidget(sidebar)

        # ===== 右侧内容区 =====
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        # 当前功能标题栏（仿 Windows 设置：简洁标题 + 小号副标题，扁平无卡片框）
        header = QFrame()
        header.setObjectName("appHeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(22, 10, 22, 10)
        hv = QVBoxLayout()
        hv.setSpacing(2)
        self.page_title_lbl = QLabel("宏录制")
        self.page_title_lbl.setStyleSheet("font-size:19px; font-weight:bold;")
        self.page_sub_lbl = QLabel("")
        self.page_sub_lbl.setObjectName("mutedLabel")
        self.page_sub_lbl.setMinimumWidth(0)
        self.page_sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hv.addWidget(self.page_title_lbl)
        hv.addWidget(self.page_sub_lbl)
        hv_wrap = QWidget()
        hv_wrap.setMinimumWidth(0)
        hv_wrap.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hv_wrap.setLayout(hv)
        hl.addWidget(hv_wrap, 1)

        self.status_label = QLabel("空闲")
        self.status_label.setStyleSheet("font-weight:bold; font-size:14px; color:#38bdf8;")
        hl.addWidget(self.status_label)

        # 右上角右侧竖排两枚全局按钮：上=暂停/继续 (F12)，下=醒目的「使用教程」（左带可爱表情图标）
        hdr_btns_col = QVBoxLayout()
        hdr_btns_col.setSpacing(6)
        self.b_pause = QPushButton("暂停/继续 (F12)")
        self.b_pause.setMinimumHeight(32)
        self.b_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_pause.clicked.connect(self.toggle_pause)
        hdr_btns_col.addWidget(self.b_pause)

        from .widgets import sticker_pixmap
        self.btn_top_tutorial = QPushButton("使用教程")
        self.btn_top_tutorial.setProperty("role", "primary")
        self.btn_top_tutorial.setMinimumHeight(42)
        self.btn_top_tutorial.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_top_tutorial.setIcon(QIcon(sticker_pixmap("乖巧.png", 40, 40)))
        self.btn_top_tutorial.setIconSize(QSize(36, 36))
        self.btn_top_tutorial.setStyleSheet("font-size:14px; font-weight:bold;")
        self.btn_top_tutorial.setToolTip("跳转到「设置与须知 → 使用教程」并自动展开教程内容")
        self.btn_top_tutorial.clicked.connect(lambda _c=False: self.open_tutorial_page())
        hdr_btns_col.addWidget(self.btn_top_tutorial)
        hl.addLayout(hdr_btns_col)
        rl.addWidget(header)

        # 页面堆叠顺序：0=任务 / 1=批量执行 / 2=IF·ELSE 条件 / 3=宏录制 / 4=设置与须知
        self.stack = QStackedWidget()
        from .pages.task_page import TaskPage
        from .pages.record_page import RecordPage
        from .pages.batch_page import BatchPage
        from .pages.ifelse_page import IfElsePage
        from .pages.settings_page import SettingsPage

        self.batch_page = BatchPage(self)
        self.ifelse_page = IfElsePage(self)
        self.record_page = RecordPage(self)
        self.task_page = TaskPage(self)
        self.settings_page = SettingsPage(self)
        self.stack.addWidget(self.task_page)
        self.stack.addWidget(self.batch_page)
        self.stack.addWidget(self.ifelse_page)
        self.stack.addWidget(self.record_page)
        self.stack.addWidget(self.settings_page)
        rl.addWidget(self.stack, 1)

        # 底部运行日志区：同一实例可停靠在此处，也可弹出为独立置顶悬浮窗
        self._bottom_log_host = QWidget()
        self._bottom_log_host.setObjectName("bottomLogHost")
        self._bottom_log_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.log_dock_layout = QVBoxLayout(self._bottom_log_host)
        self.log_dock_layout.setContentsMargins(0, 0, 0, 0)
        self.log_dock_layout.setSpacing(0)
        self.log_panel = RunLogPanel(self)
        self.log_dock_layout.addWidget(self.log_panel)
        rl.addWidget(self._bottom_log_host)

        # 日志独立/隐藏时，底部保留一条极简恢复工具条（避免窗口隐藏后找不回来）
        self._log_placeholder = QFrame()
        self._log_placeholder.setObjectName("logPlaceholder")
        ph_l = QHBoxLayout(self._log_placeholder)
        ph_l.setContentsMargins(14, 4, 14, 4)
        ph_l.setSpacing(8)
        self.lbl_log_place = QLabel("运行日志")
        self.b_place_show = QPushButton("显示日志")
        self.b_place_show.clicked.connect(self._on_placeholder_show)
        self.b_place_dock = QPushButton("收回 APP 底部")
        self.b_place_dock.clicked.connect(self._dock_placeholder_back)
        ph_l.addWidget(self.lbl_log_place, 1)
        ph_l.addWidget(self.b_place_show)
        ph_l.addWidget(self.b_place_dock)
        self._log_placeholder.setVisible(False)
        rl.addWidget(self._log_placeholder)

        # 兼容原有属性引用
        self.log_box = self.log_panel.log_box
        self.lbl_run_info = self.log_panel.lbl_run_info
        self.b_toggle_log = self.log_panel.b_toggle_log
        self.float_log_win = FloatingLogWindow(self)

        root.addWidget(right, 1)
        self.apply_theme_inline_styles()

    # ---------- 主题切换与卡片注册 ----------
    def set_ui_theme(self, mode: str, save: bool = True) -> None:
        mode = mode if mode in ("dark", "light") else "dark"
        self._ui_theme = mode
        self.settings["ui_theme"] = mode
        app = QApplication.instance()
        if app is not None:
            p0 = PALETTES[mode]
            pal = QPalette()
            pal.setColor(QPalette.ColorRole.Window, QColor(p0["bg"]))
            pal.setColor(QPalette.ColorRole.WindowText, QColor(p0["text"]))
            pal.setColor(QPalette.ColorRole.Base, QColor(p0["input_bg"]))
            pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p0["card_alt"]))
            pal.setColor(QPalette.ColorRole.Text, QColor(p0["text"]))
            pal.setColor(QPalette.ColorRole.Button, QColor(p0["card_alt"]))
            pal.setColor(QPalette.ColorRole.ButtonText, QColor(p0["text"]))
            pal.setColor(QPalette.ColorRole.Highlight, QColor(p0["select"]))
            pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
            pal.setColor(QPalette.ColorRole.Link, QColor(p0["accent"]))
            pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p0["card"]))
            pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p0["text"]))
            pal.setColor(QPalette.ColorRole.Mid, QColor(p0["border"]))
            app.setPalette(pal)
            app.setStyleSheet(build_qss(mode))
        self._card_shadow_mgr.set_theme_mode(mode)
        if hasattr(self, "theme_slider"):
            self.theme_slider.setChecked(mode == "light")
            self.theme_slider.set_theme_mode(mode)
        self.apply_theme_inline_styles()
        if save:
            try:
                save_settings(self.settings)
            except Exception:
                pass

    def apply_theme_inline_styles(self) -> None:
        p = PALETTES.get(self._ui_theme, PALETTES["dark"])
        if hasattr(self, "_bottom_log_host"):
            self._bottom_log_host.setStyleSheet(f"#bottomLogHost {{ background:{p['card']}; border-top:1px solid {p['border']}; }}")
        if hasattr(self, "_log_placeholder"):
            self._log_placeholder.setStyleSheet(
                f"QFrame#logPlaceholder {{ background:{p['sidebar']}; border-top:1px solid {p['border']}; }}"
                f"QFrame#logPlaceholder QLabel {{ background:transparent; color:{p['muted']}; font-size:12px; }}"
                f"QFrame#logPlaceholder QPushButton {{ background:{p['card']}; border:1px solid {p['border']}; border-radius:6px; "
                f"padding:2px 10px; font-size:12px; font-weight:normal; min-height:22px; color:{p['text']}; }}"
                f"QFrame#logPlaceholder QPushButton:hover {{ background:{p['btn_hover']}; }}"
            )
        if hasattr(self, "log_panel"):
            self.log_panel.apply_theme(self._ui_theme)
        if hasattr(self, "float_log_win") and self.float_log_win is not None:
            self.float_log_win.apply_theme(self._ui_theme)
        for page_attr in ("task_page", "batch_page", "ifelse_page", "record_page", "settings_page"):
            page = getattr(self, page_attr, None)
            if page is not None and hasattr(page, "apply_theme"):
                try:
                    page.apply_theme(self._ui_theme)
                except Exception:
                    pass
    def register_card_widget(self, w: QWidget) -> None:
        if hasattr(self, "_card_shadow_mgr") and self._card_shadow_mgr is not None:
            self._card_shadow_mgr.register(w)

    def toggle_adv_nav(self) -> None:
        self.set_adv_nav_expanded(not self._adv_nav_expanded)

    def set_adv_nav_expanded(self, on: bool) -> None:
        self._adv_nav_expanded = bool(on)
        self.adv_nav_container.setVisible(self._adv_nav_expanded)
        self.nav_adv_btn.setText("▾  高级自定义" if self._adv_nav_expanded else "▸  高级自定义")

    # ---------- 境界全局变量与使用教程跳转 / 自动检查更新 ----------
    def _sync_realm_list_selection(self, realm: str) -> None:
        for i in range(self.realm_list.count()):
            it = self.realm_list.item(i)
            if it.text() == realm:
                self.realm_list.blockSignals(True)
                self.realm_list.setCurrentItem(it)
                self.realm_list.blockSignals(False)
                self.realm_list.scrollToItem(it)
                break

    def _on_realm_btn_toggled(self, on: bool) -> None:
        self.realm_list.setVisible(bool(on))
        cur = self.settings.get("player_realm", "大乘")
        self.b_realm.setText(f"当前境界：{cur} {'▴' if on else '▾'}")
        if on:
            self._sync_realm_list_selection(cur)

    def _on_realm_item_clicked(self, item: QListWidgetItem) -> None:
        realm = set_player_realm(item.text())
        self.settings["player_realm"] = realm
        try:
            save_settings(self.settings)
        except Exception:
            pass
        self.b_realm.setChecked(False)

    def get_current_realm(self) -> str:
        """返回当前全局玩家境界（与 config.get_player_realm() 一致）。"""
        from ..config import get_player_realm
        return get_player_realm()

    def open_tutorial_page(self) -> None:
        """顶部「使用教程」按钮：跳到设置与须知页并展开「使用教程」手风琴，滚动到教程内容处。"""
        if self.isMinimized():
            self.showNormal()
        self.switch_page(4)
        self.settings_page.open_tutorial()
        self.raise_()
        self.activateWindow()

    def _dock_placeholder_back(self) -> None:
        self.dock_log_panel(persist=False)
        self.log_panel.set_body_visible(False)
        self._save_log_prefs()

    def _auto_silent_check_update(self) -> None:
        if self._main_closing:
            return
        if not bool(self.settings.get("auto_check_update", True)):
            return
        sp = getattr(self, "settings_page", None)
        if sp is not None:
            sp.check_update(silent=True)

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        # 切换到高级自定义下的页面时自动确保下拉列表展开；切到其它页面绝不自动收起，只能再点高级自定义收起
        if index in (1, 2, 3) and not self._adv_nav_expanded:
            self.set_adv_nav_expanded(True)
        for idx, b in self._page_nav_btns.items():
            b.setChecked(idx == index)
        self.nav_adv_btn.setProperty("childActive", index in (1, 2, 3))
        st = self.nav_adv_btn.style()
        st.unpolish(self.nav_adv_btn)
        st.polish(self.nav_adv_btn)
        title, desc = self.PAGE_TITLES[index]
        self.page_title_lbl.setText(title)
        self.page_sub_lbl.setText(desc)

    def _maybe_pop_log_for_run(self) -> None:
        """「点击一键执行时弹出日志窗口」开关开启时：一键执行真正弹出置顶的运行日志小窗口。

        - 当前为底部停靠模式：弹出为独立半透明置顶悬浮窗（看得见弹出的新窗口）；
        - 已处于悬浮模式（含隐藏/最小化）：恢复显示并置顶到游戏上方。
        """
        if not bool(self.settings.get("auto_pop_log_on_run", True)):
            return
        lp = self.log_panel
        if lp.parentWidget() is self.float_log_win or lp._mode in ("floating", "hidden_float"):
            self.show_log_float(persist=False)
            self.float_log_win.showNormal()
            self.float_log_win.raise_()
            lp.set_body_visible(True)
        else:
            self.pop_log_panel(persist=False)
        # 一键执行自动弹出的小窗统一默认贴在游戏窗口左上角对齐并采用更小巧的 320×280 尺寸（左侧黑边区不挡竖屏主画面，且不会越界出屏幕）
        self._place_log_float_default_corner(compact=True)
        self._refresh_log_placeholder()

    def _place_log_float_default_corner(self, compact: bool = False) -> None:
        """把悬浮日志窗可见外框左上角对齐到游戏客户区左上角；compact=True 时恢复默认小尺寸 320×280。

        注意：get_client_rect / Win32 外框坐标是物理像素，Qt move 是逻辑像素，125% 缩放下混用会把窗口推出屏幕底部；
        这里统一先算物理像素目标并钳制在显示器工作区内，再按 dpr 换算成逻辑坐标 move 并做一次误差反馈校正。
        """
        try:
            lp = self.log_panel
            if compact:
                w, h = 320, 280
                lp.sp_float_w.blockSignals(True)
                lp.sp_float_h.blockSignals(True)
                lp.sp_float_w.setValue(w)
                lp.sp_float_h.setValue(h)
                lp.sp_float_w.blockSignals(False)
                lp.sp_float_h.blockSignals(False)
                self.float_log_win.resize(w, h)
            if self.float_log_win.isMinimized():
                self.float_log_win.showNormal()
            if not self.float_log_win.isVisible():
                self.float_log_win.show()
            from PySide6.QtCore import QPoint as _QPoint

            cr = get_client_rect(self.bound_hwnd) if self.bound_hwnd > 0 else None
            scr_obj = self.float_log_win.screen() or QGuiApplication.primaryScreen()
            if cr is not None and not getattr(cr, "is_minimized", False) and cr.width >= 400:
                tx, ty = int(cr.left), int(cr.top)
            else:
                avail = scr_obj.availableGeometry()
                dpr0 = max(1.0, float(scr_obj.devicePixelRatio() or 1.0))
                tx, ty = int(avail.left() * dpr0 + 12), int(avail.top() * dpr0 + 12)

            wa = _monitor_work_area_px(tx, ty)
            if wa is None:
                avail = scr_obj.availableGeometry()
                dpr0 = max(1.0, float(scr_obj.devicePixelRatio() or 1.0))
                wa = (int(avail.left() * dpr0), int(avail.top() * dpr0), int(avail.right() * dpr0), int(avail.bottom() * dpr0))

            for _pass in range(2):
                outer = _outer_window_rect_px(self.float_log_win)
                vis = _visible_frame_rect_px(self.float_log_win)
                if outer is None:
                    break
                # 可见外框左上角当前物理坐标 = outer.left + (vis.left - outer.left)
                pad_l = (vis[0] - outer[0]) if vis is not None else 0
                pad_t = (vis[1] - outer[1]) if vis is not None else 0
                ow, oh = max(1, outer[2] - outer[0]), max(1, outer[3] - outer[1])
                cur_vx, cur_vy = outer[0] + pad_l, outer[1] + pad_t
                # 目标可见左上角 (tx, ty)，并保证整个外框（含不可见边）都不越出工作区
                want_vx = max(wa[0] - pad_l, min(int(tx), wa[2] - ow - pad_l))
                want_vy = max(wa[1] - pad_t, min(int(ty), wa[3] - oh - pad_t))
                err_x, err_y = want_vx - cur_vx, want_vy - cur_vy
                if abs(err_x) <= 1 and abs(err_y) <= 1:
                    break
                dpr = max(1.0, float(self.float_log_win.devicePixelRatioF() or scr_obj.devicePixelRatio() or 1.0))
                self.float_log_win.move(self.float_log_win.pos() + _QPoint(int(round(err_x / dpr)), int(round(err_y / dpr))))
                self.float_log_win.pos()
        except Exception:
            pass

    def _toggle_log(self) -> None:
        self.log_panel.toggle_body()

    # ---------- 日志面板：底部停靠 / 独立置顶悬浮 / 隐藏 / 最小化 ----------
    def _save_log_prefs(self) -> None:
        try:
            m = self.log_panel._mode
            self.settings["log_window_mode"] = m
            self.settings["log_topmost"] = bool(self.log_panel.cb_topmost.isChecked())
            self.settings["log_auto_passthrough"] = bool(self.log_panel.cb_passthrough.isChecked())
            self.settings["log_float_opacity"] = float(self.float_log_win.windowOpacity())
            if m == "floating" and not self.float_log_win.isMinimized():
                self.settings["log_float_geometry"] = self.float_log_win.geometry_list()
                self.settings["log_float_size"] = [int(self.float_log_win.width()), int(self.float_log_win.height())]
            self.settings["log_body_expanded"] = bool(self.log_panel._body_visible)
            save_settings(self.settings)
        except Exception:
            pass

    def set_log_float_size(self, w: int, h: int) -> None:
        w, h = int(w), int(h)
        self.settings["log_float_size"] = [w, h]
        if self.log_panel.parentWidget() is self.float_log_win and not self.float_log_win.isMinimized():
            self.float_log_win.resize(w, h)
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def set_log_float_opacity(self, alpha: float) -> None:
        a = max(0.45, min(1.0, float(alpha)))
        self.settings["log_float_opacity"] = a
        self.float_log_win.setWindowOpacity(a)
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _restore_log_window_mode(self) -> None:
        mode = str(self.settings.get("log_window_mode", "docked") or "docked")
        if mode == "floating":
            self.pop_log_panel(persist=False)
        elif mode == "hidden_float":
            self.pop_log_panel(persist=False)
            self.hide_log_window(persist=False)
        elif mode == "hidden_dock":
            self.hide_log_window(persist=False)
        else:
            self.dock_log_panel(persist=False)

    def pop_log_panel(self, persist: bool = True) -> None:
        if self.log_panel.parentWidget() is self.float_log_win:
            self.show_log_float(persist=persist)
            return
        self.log_dock_layout.removeWidget(self.log_panel)
        self.float_log_win.set_content(self.log_panel)
        self.log_panel.set_mode("floating")
        self.log_panel.setVisible(True)
        self.log_panel.set_body_visible(True)
        self.float_log_win.set_topmost(self.log_panel.cb_topmost.isChecked())

        # 尺寸：优先用新保存的 log_float_size；首次默认用 320×280 小巧尺寸
        size_cfg = self.settings.get("log_float_size")
        has_custom_size = isinstance(size_cfg, list) and len(size_cfg) == 2 and int(size_cfg[0]) >= 280 and int(size_cfg[1]) >= 240
        w, h = (int(size_cfg[0]), int(size_cfg[1])) if has_custom_size else (320, 280)

        geo = self.settings.get("log_float_geometry")
        if has_custom_size and isinstance(geo, list) and len(geo) == 4:
            x, y = int(geo[0]), int(geo[1])
        else:
            # 默认位置先给左上角近似值，后面 _place_log_float_default_corner 会用物理像素精确对齐
            try:
                cr = get_client_rect(self.bound_hwnd) if self.bound_hwnd > 0 else None
                if cr is not None and not getattr(cr, "is_minimized", False) and cr.width >= 400:
                    dpr = max(1.0, float((self.float_log_win.screen() or QGuiApplication.primaryScreen()).devicePixelRatio() or 1.0))
                    x = int(cr.left / dpr)
                    y = int(cr.top / dpr)
                else:
                    scr = QGuiApplication.primaryScreen().availableGeometry()
                    x, y = int(scr.x() + 20), int(scr.y() + 20)
            except Exception:
                x, y = 120, 120
        self.float_log_win.resize(w, h)
        self.float_log_win.move(x, y)
        if has_custom_size and isinstance(geo, list) and len(geo) == 4:
            # 非默认位置时才先按保存坐标放置（仅作初始定位，随后弹出的 _place_log_float_default_corner 会覆盖为左上角对齐）
            cur_geo = self.float_log_win.geometry()
            self.float_log_win.move(x + (x - cur_geo.left()), y + (y - cur_geo.top()))
        else:
            # 无自定义几何记录时，统一默认贴在游戏窗口左上角对齐（物理像素 SetWindowPos，不越界、不抢焦点）
            self._place_log_float_default_corner(compact=False)

        # 应用半透明并同步设置面板控件显示（不触发信号重复写盘）
        alpha = max(0.45, min(1.0, float(self.settings.get("log_float_opacity", 0.88) or 0.88)))
        self.float_log_win.setWindowOpacity(alpha)
        lp = self.log_panel
        lp.sp_float_w.blockSignals(True)
        lp.sp_float_h.blockSignals(True)
        lp.sp_float_w.setValue(w)
        lp.sp_float_h.setValue(h)
        lp.sp_float_w.blockSignals(False)
        lp.sp_float_h.blockSignals(False)
        lp.sl_float_opacity.blockSignals(True)
        lp.sl_float_opacity.setValue(int(round(alpha * 100)))
        lp.sl_float_opacity.blockSignals(False)
        lp.lbl_float_op.setText(f"{lp.sl_float_opacity.value()}%")

        self.float_log_win.showNormal()
        self.float_log_win.raise_()
        self._sync_float_input_mode(force=True)
        self._bottom_log_host.setVisible(False)
        self._refresh_log_placeholder()
        if persist:
            self._save_log_prefs()

    def dock_log_panel(self, persist: bool = True) -> None:
        if not self.float_log_win.isMinimized() and self.log_panel.parentWidget() is self.float_log_win:
            self.settings["log_float_geometry"] = self.float_log_win.geometry_list()
        self.float_log_win.hide()
        self.float_log_win.layout().removeWidget(self.log_panel)
        self.log_dock_layout.addWidget(self.log_panel)
        self.log_panel.set_mode("docked")
        self.log_panel.setVisible(True)
        self.log_panel.set_body_visible(True)
        self._bottom_log_host.setVisible(True)
        self._log_placeholder.setVisible(False)
        if persist:
            self._save_log_prefs()

    def hide_log_window(self, persist: bool = True) -> None:
        m = self.log_panel._mode
        if m in ("floating", "hidden_float") or self.log_panel.parentWidget() is self.float_log_win:
            if self.log_panel.parentWidget() is self.float_log_win and not self.float_log_win.isMinimized():
                self.settings["log_float_geometry"] = self.float_log_win.geometry_list()
            self.float_log_win.hide()
            self.log_panel.set_mode("hidden_float")
            self._bottom_log_host.setVisible(False)
        else:
            self.log_panel.setVisible(False)
            self.log_panel.set_mode("hidden_dock")
            self._bottom_log_host.setVisible(False)
        self._refresh_log_placeholder()
        if persist:
            self._save_log_prefs()

    def show_log_float(self, persist: bool = True) -> None:
        if self.log_panel.parentWidget() is not self.float_log_win:
            self.pop_log_panel(persist=False)
        self.float_log_win.showNormal()
        self.float_log_win.raise_()
        self.float_log_win.activateWindow()
        self.log_panel.set_mode("floating")
        self._refresh_log_placeholder()
        if persist:
            self._save_log_prefs()

    def minimize_log_window(self) -> None:
        if self.log_panel.parentWidget() is self.float_log_win:
            self.float_log_win.showMinimized()

    def set_log_auto_passthrough(self, on: bool) -> None:
        cb = self.log_panel.cb_passthrough
        if cb.isChecked() != bool(on):
            cb.blockSignals(True)
            cb.setChecked(bool(on))
            cb.blockSignals(False)
        self.settings["log_auto_passthrough"] = bool(on)
        try:
            save_settings(self.settings)
        except Exception:
            pass
        self._sync_float_input_mode(force=True)

    def _sync_float_input_mode(self, force: bool = False) -> None:
        """脚本真实执行鼠标动作期间，悬浮日志窗自动鼠标穿透（点击落到下层游戏，不被自己的置顶窗挡住）。"""
        fw = getattr(self, "float_log_win", None)
        lp = getattr(self, "log_panel", None)
        if fw is None or lp is None or lp.parentWidget() is not fw:
            return
        should_pass = bool(
            self.settings.get("log_auto_passthrough", True)
            and self.is_running()
            and self.runner_thread is not None
            and not getattr(self.runner_thread.executor, "is_paused", False)
            and fw.isVisible()
            and not fw.isMinimized()
        )
        if force or self._float_passthrough_state != should_pass:
            fw.set_click_through(should_pass)
            self._float_passthrough_state = should_pass

    def set_log_topmost(self, on: bool) -> None:
        cb = self.log_panel.cb_topmost
        if cb.isChecked() != bool(on):
            cb.blockSignals(True)
            cb.setChecked(bool(on))
            cb.blockSignals(False)
        was_visible = self.float_log_win.isVisible() and not self.float_log_win.isMinimized()
        self.float_log_win.set_topmost(on)
        if was_visible and self.log_panel.parentWidget() is self.float_log_win:
            self.float_log_win.showNormal()
            self.float_log_win.raise_()
        self.settings["log_topmost"] = bool(on)
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _on_placeholder_show(self) -> None:
        if self.log_panel._mode == "hidden_dock":
            self.log_panel.setVisible(True)
            self.log_panel.set_mode("docked")
            self.log_panel.set_body_visible(True)
            self._bottom_log_host.setVisible(True)
            self._refresh_log_placeholder()
            self._save_log_prefs()
        else:
            self.show_log_float()

    def _refresh_log_placeholder(self) -> None:
        m = self.log_panel._mode
        if m == "docked":
            self._log_placeholder.setVisible(False)
            return
        self._log_placeholder.setVisible(True)
        if m == "hidden_float":
            self.lbl_log_place.setText("日志窗口已隐藏（当前为独立窗口模式）")
            self.b_place_show.setText("显示悬浮日志")
            self.b_place_dock.setVisible(True)
        elif m == "hidden_dock":
            self.lbl_log_place.setText("运行日志面板已隐藏")
            self.b_place_show.setText("恢复底部日志")
            self.b_place_dock.setVisible(False)
        else:
            self.lbl_log_place.setText("运行日志正在独立置顶窗口中显示")
            self.b_place_show.setText("聚焦悬浮日志")
            self.b_place_dock.setVisible(True)

    def add_to_batch(self, name: str) -> None:
        self.batch_page.add_macro_to_queue(name)
        self.batch_page.status_label.setText(f"已将「{name}」加入当前分组，队列共 {len(self.batch_page.batch_items)} 个宏")

    # ---------- 窗口绑定与画面抓取 ----------
    def refresh_windows(self) -> None:
        wins = list_visible_windows()
        cur = self.bound_hwnd
        self.win_combo.blockSignals(True)
        self.win_combo.clear()
        self.win_combo.addItem("（选择窗口）", userData=0)
        for w in wins:
            cls_tag = "游戏" if w.get("class_name") == "UnityWndClass" else w.get("class_name", "")
            min_tag = "·最小化" if w.get("minimized") else ""
            self.win_combo.addItem(f"{w['title']} [{cls_tag}]{min_tag}", userData=w["hwnd"])
        self.win_combo.addItem("全屏测试模式", userData=-1)
        idx = self.win_combo.findData(cur)
        self.win_combo.setCurrentIndex(max(0, idx))
        self.win_combo.blockSignals(False)

    def _bind_combo_selected(self) -> None:
        hwnd = self.win_combo.currentData()
        if hwnd is not None and int(hwnd) != 0:
            self.bound_hwnd = int(hwnd)
            if hwnd > 0:
                from ..drivers.win32 import get_window_title
                t = get_window_title(int(hwnd))
                if t:
                    self.settings["window_keyword"] = t
                    save_settings(self.settings)
            self._refresh_bound_label()
            LOG_BUS.info(f"已绑定窗口句柄 {self.bound_hwnd}")

    def auto_bind_game_window(self) -> bool:
        win = find_game_window()
        if win is None:
            LOG_BUS.warn("未找到游戏主窗口（请确认《问剑长生》已启动）")
            return False
        self.bound_hwnd = win["hwnd"]
        self.settings["window_keyword"] = win["title"]
        save_settings(self.settings)
        self.refresh_windows()
        self._refresh_bound_label()
        LOG_BUS.success(f"已绑定游戏主窗口：{win['title']}（句柄 {win['hwnd']}）")
        return True

    def _refresh_bound_label(self) -> None:
        # 句柄与客户区尺寸不再以侧栏小字展示，只放在下拉框悬停提示里供需要时查看
        cr = get_client_rect(self.bound_hwnd) if self.bound_hwnd > 0 else None
        if cr is not None:
            min_s = "（当前最小化）" if cr.is_minimized else ""
            self.win_combo.setToolTip(f"已绑定句柄：{cr.hwnd}\n客户区尺寸：{cr.width}×{cr.height}{min_s}")
        elif self.bound_hwnd == -1:
            self.win_combo.setToolTip("当前为全屏测试模式")
        else:
            self.win_combo.setToolTip("尚未绑定游戏窗口，可点击「绑定游戏」自动识别")

    def capture_current(self):
        if self.bound_hwnd == -1:
            return self.capture.grab_screen()
        if not self.bound_hwnd:
            raise RuntimeError("尚未绑定目标窗口，请点击左侧下方「绑定游戏」")
        cr = get_client_rect(self.bound_hwnd)
        if cr is None:
            auto = find_game_window()
            if auto:
                self.bound_hwnd = auto["hwnd"]
            else:
                self.bound_hwnd = 0
                raise RuntimeError("绑定的窗口已关闭，请重新点「绑定游戏」。")
        img, client_cr = self.capture.grab_client(self.bound_hwnd)
        if getattr(self.capture, "last_restored_from_min", False):
            LOG_BUS.info("目标窗口处于最小化，已用「不抢焦点」方式恢复至后台以抓取独立画面。")
        return img, client_cr

    def resolve_run_hwnd(self) -> int:
        if self.bound_hwnd == -1:
            return 0
        if not self.bound_hwnd or get_client_rect(self.bound_hwnd) is None:
            raise RuntimeError("目标窗口无效，请先点击左侧「绑定游戏」")
        return self.bound_hwnd

    # ---------- 任务开关与「一键依次执行」调度（全局单鼠标串行，一个一个来） ----------
    @staticmethod
    def _desc_key(desc: dict) -> str:
        return ("b:" if desc["kind"] == "builtin" else "c:") + str(desc["id"])

    def is_task_on(self, task_id: str) -> bool:
        """自定义任务开关是否打开。"""
        return task_id in self._task_on

    def is_builtin_on(self, builtin_key: str) -> bool:
        return builtin_key in self._builtin_on

    def _sync_builtin_runtime_set(self) -> None:
        """根据 TaskPage 当前持久化的大/小开关状态重建 MainWindow._builtin_on 集合。"""
        from ..engine.builtin_tasks import BUILTIN_MAP, BUILTIN_TASKS

        self._builtin_on.clear()
        tp = self.task_page
        for b in BUILTIN_TASKS:
            if b.get("implemented", False) and tp._builtin_on.get(b["key"], False):
                self._builtin_on.add(b["key"])
        for sk, on in getattr(tp, "_builtin_sub_on", {}).items():
            if on and BUILTIN_MAP.get(sk, {}).get("implemented", False):
                self._builtin_on.add(sk)

    def get_row_lamp_key(self, kind: str, ident: str) -> str:
        key = ("b:" if kind == "builtin" else "c:") + str(ident)
        if self.is_running() and self._active_exec is not None and self._desc_key(self._active_exec) == key:
            if self.runner_thread is not None and self.runner_thread.executor.is_paused:
                return "yellow"
            return "green"
        if any(self._desc_key(d) == key for d in self._task_queue):
            return "yellow"
        if key in self._task_errors:
            return "red"
        return "gray"

    def get_task_lamp_key(self, task_id: str) -> str:
        return self.get_row_lamp_key("custom", task_id)

    def set_builtin_enabled(self, builtin_key: str, enabled: bool) -> None:
        """内置大开关/小开关：只决定开启/关闭是否参与一键执行（不自动启动），并自动持久化。"""
        from ..engine.builtin_tasks import BUILTIN_MAP

        meta = BUILTIN_MAP.get(builtin_key)
        if meta is None:
            return
        if enabled and not meta.get("implemented", False):
            LOG_BUS.warn(f"内置任务「{meta['name']}」暂未开放，当前不能开启")
            self.task_page.refresh_runtime()
            return

        if hasattr(self.task_page, "apply_builtin_switch"):
            affected = self.task_page.apply_builtin_switch(builtin_key, enabled)
        else:
            affected = [builtin_key]
            if enabled:
                self._builtin_on.add(builtin_key)
            else:
                self._builtin_on.discard(builtin_key)

        if enabled:
            for aid in affected:
                self._task_errors.discard("b:" + aid)
        else:
            affected_set = set(affected)
            self._task_queue = [d for d in self._task_queue if not (d["kind"] == "builtin" and d["id"] in affected_set)]
            for aid in affected:
                self._task_errors.discard("b:" + aid)
            if (self.is_running() and self._active_exec is not None
                    and self._active_exec.get("kind") == "builtin"
                    and self._active_exec.get("id") in affected_set
                    and self.runner_thread is not None):
                self.runner_thread.executor.request_stop()
                LOG_BUS.info(f"已关闭内置任务「{meta['name']}」，正在停止本次执行…")

        self._sync_builtin_runtime_set()
        self.task_page.refresh_runtime()

    def set_task_enabled(self, task_id: str, enabled: bool) -> None:
        """自定义任务开关：选择开启/关闭参与一键执行；关闭正在执行的本任务时停止它。"""
        t = self.task_page.find_task(task_id)
        if t is None:
            return
        if enabled:
            self._task_errors.discard("c:" + task_id)
            self._task_on.add(task_id)
            t["enabled"] = True
        else:
            self._task_on.discard(task_id)
            self._task_errors.discard("c:" + task_id)
            t["enabled"] = False
            self._task_queue = [d for d in self._task_queue if not (d["kind"] == "custom" and d["id"] == task_id)]
            if self.is_running() and self._active_exec is not None and self._active_exec.get("kind") == "custom" and self._active_exec.get("id") == task_id and self.runner_thread is not None:
                self.runner_thread.executor.request_stop()
                self.status_label.setText("正在停止该任务…")
        self.task_page.refresh_runtime()

    def start_task_plan(self, plan: list[tuple[str, str]]) -> None:
        """一键执行入口：按传入顺序把任务加入执行队列，一个一个依次执行（不并发）。"""
        # 先把游戏窗口切到最上层（保证用户能直接看到鼠标在游戏内点击）
        if bool(self.settings.get("auto_activate_window", True)):
            try:
                h_act = self.resolve_run_hwnd()
            except Exception:
                h_act = int(self.bound_hwnd or 0)
            if h_act and is_window(h_act):
                try:
                    activate_window(h_act)
                except Exception:
                    pass
        # 窗口防遮挡自动归位：放在弹出日志小窗之前，保证后续鼠标点击不被屏幕底边/任务栏截断，小窗也贴到新左上角
        if bool(self.settings.get("auto_align_game_window", True)):
            try:
                h_align = self.resolve_run_hwnd()
            except Exception:
                h_align = int(self.bound_hwnd or 0)
            if h_align and is_window(h_align):
                from ..drivers.win32 import ensure_game_window_visible
                ensure_game_window_visible(h_align, log_fn=lambda lv, m: LOG_BUS.log(lv, m))
        # 开启「一键执行弹出日志窗口」时，一点击就先弹出日志窗口（放在提前返回之前，绝不漏弹）
        self._maybe_pop_log_for_run()
        added = 0
        for kind, ident in plan:
            desc = {"kind": kind, "id": ident}
            key = self._desc_key(desc)
            if self._active_exec is not None and self._desc_key(self._active_exec) == key:
                continue
            if any(self._desc_key(d) == key for d in self._task_queue):
                continue
            if kind == "builtin":
                from ..engine.builtin_tasks import BUILTIN_MAP
                m = BUILTIN_MAP.get(ident)
                if m is None or not m.get("implemented", False):
                    LOG_BUS.warn(f"内置任务 {ident} 未开放，已跳过")
                    continue
                desc["name"] = m["name"]
            else:
                t = self.task_page.find_task(ident)
                if t is None:
                    continue
                if not t.get("source_name"):
                    LOG_BUS.warn(f"自定义任务「{t['name']}」未设置执行目标，已跳过")
                    continue
                desc["name"] = t["name"]
            self._task_errors.discard(key)
            self._task_queue.append(desc)
            added += 1

        if added == 0 and not self.is_running():
            LOG_BUS.warn("没有可执行的任务：请先拨动右侧开关开启任务（或在列表点选一行任务）后再点「一键执行」")
            self.task_page.refresh_runtime()
            return

        if self.is_running():
            LOG_BUS.info(f"已将 {added} 个任务加入排队，当前任务结束后会自动接着一个一个执行")
        else:
            # 新一轮一键执行：重置左上角当前总用时并清空上一轮计时树（内置任务等游戏就绪后再开始正式计时）
            self._batch_t0 = None
            self._batch_last_s = 0.0
            if hasattr(self, "log_panel"):
                self.log_panel.batch_reset()
            LOG_BUS.info(f"===== 一键执行：共 {added} 个任务进入队列，开始逐个执行 =====")
        self._maybe_pop_log_for_run()
        self._pump_task_queue()
        self.task_page.refresh_runtime()

    def _task_run_spec(self, t: dict) -> tuple[list[dict], int] | None:
        """根据任务绑定的目标生成 run_groups 参数 (groups, loop_count)。"""
        loop_count = max(1, int(t.get("repeat", 1)))
        if t.get("source_type") == "group":
            clean = self.batch_page._clean_groups()
            matched = [g for g in clean if g["name"] == t.get("source_name")]
            if not matched:
                return None
            for g in matched:
                g["enabled"] = True  # 任务显式开关优先，不被批量页里的停用标记挡住
            groups = matched
        else:
            nm = str(t.get("source_name") or "").strip()
            if not nm:
                return None
            groups = [{"name": t["name"], "enabled": True, "repeat": 1, "items": [{"name": nm, "repeat": 1, "enabled": True}]}]
        if t.get("continuous"):
            loop_count = 999999
        return groups, loop_count

    def _pump_task_queue(self) -> None:
        """当前没有任务在运行时，从一键执行队列取出下一个任务启动（一个一个执行）。"""
        if self.is_running():
            return
        while self._task_queue:
            desc = self._task_queue.pop(0)
            key = self._desc_key(desc)
            self._active_exec = desc
            self._active_task_id = key
            tparams = self.task_page.get_task_run_overrides(desc["kind"], desc["id"]) if hasattr(self.task_page, "get_task_run_overrides") else {}
            if desc["kind"] == "builtin":
                self.start_batch(
                    None, dry_run=False, loop_count=1, between_delay_s=1.0,
                    continue_on_error=True, builtin_key=desc["id"],
                    origin={"kind": "task", "id": key, "name": desc["name"], "params": tparams}, quiet=True,
                )
            else:
                t = self.task_page.find_task(desc["id"])
                spec = self._task_run_spec(t) if t is not None else None
                if spec is None:
                    LOG_BUS.error(f"任务「{desc['name']}」的目标已不存在或无效，跳过")
                    self._task_errors.add(key)
                    self._active_exec = None
                    self._active_task_id = None
                    continue
                groups, loop_count = spec
                self.start_batch(
                    None, dry_run=False, loop_count=loop_count, between_delay_s=1.0,
                    continue_on_error=True, groups=groups,
                    origin={"kind": "task", "id": key, "name": desc["name"], "params": tparams}, quiet=True,
                )
            if not self.is_running():
                self._active_exec = None
                self._active_task_id = None
                self._task_errors.add(key)
                continue
            self._task_seq_counter += 1
            self._active_task_seq = self._task_seq_counter
            if desc["kind"] == "builtin":
                # 内置任务先经过「游戏就绪门」：游戏未启动/登录期间不计时、不建任务行，收到 game_ready 再正式计时
                self._active_task_t0 = None
                self._pending_task_start = (self._active_task_seq, str(desc["id"]), desc["name"])
                LOG_BUS.info(f"任务「{desc['name']}」已提交执行器（若游戏未启动或停在登录页，将先启动并登录游戏，进入主界面后开始计时）")
            else:
                self._active_task_t0 = time.perf_counter()
                self._pending_task_start = None
                if hasattr(self, "log_panel"):
                    self.log_panel.task_started(self._active_task_seq, str(desc["id"]), desc["name"])
                LOG_BUS.info(f"—— 开始执行任务「{desc['name']}」" + (f"（后面还有 {len(self._task_queue)} 个排队）" if self._task_queue else "") + " ——")
            break
        self.task_page.refresh_runtime()

    def get_run_banner(self) -> str:
        if self.is_running() and self.runner_thread is not None:
            info = self.runner_thread.executor.progress_info
            paused = "（已暂停）" if self.runner_thread.executor.is_paused else ""
            origin_name = info.get("origin_name") or (self._run_origin or {}).get("name", "")
            group_name = info.get("group_name") or ""
            macro_name = info.get("macro_name") or ""
            parts = [f"任务「{origin_name}」" if origin_name else "批量队列"]
            if group_name and (group_name != origin_name or not origin_name):
                parts.append(f"组「{group_name}」")
            if macro_name:
                parts.append(f"宏「{macro_name}」")
            tail = f"（后面还有 {len(self._task_queue)} 个排队）" if self._task_queue else ""
            return f"当前正在执行{paused}：" + " → ".join(parts) + tail
        if self._task_queue:
            return f"当前状态：{len(self._task_queue)} 个任务排队中"
        if self._run_failed_global:
            return "当前状态：空闲（上次运行有失败项，红灯提示）"
        return "当前状态：空闲"

    # ---------- 批量运行控制 ----------
    def log(self, level: str, msg: str) -> None:
        LOG_BUS.log(level, msg)

    def is_running(self) -> bool:
        return self.runner_thread is not None and self.runner_thread.isRunning()

    def start_batch(self, items: list[dict] | None = None, dry_run: bool = False, loop_count: int = 1,
                    between_delay_s: float = 1.0, continue_on_error: bool = True,
                    groups: list[dict] | None = None, origin: dict | None = None, quiet: bool = False,
                    builtin_key: str | None = None) -> None:
        if self.is_running():
            if not quiet:
                QMessageBox.information(self, "正在运行", "已有批量任务在运行中，请先按 F9 停止。")
            return
        try:
            hwnd = self.resolve_run_hwnd()
        except Exception as e:
            fallback_hwnd = None
            if builtin_key is not None:
                try:
                    from ..drivers.win32 import find_game_window
                    fw = find_game_window()
                    if fw and fw.get("hwnd"):
                        fallback_hwnd = int(fw["hwnd"])
                except Exception:
                    pass
            if fallback_hwnd is not None:
                hwnd = fallback_hwnd
                self.bound_hwnd = hwnd
                LOG_BUS.info(f"原绑定窗口已失效，自动识别当前启动器/游戏窗口（句柄 {hwnd}）")
            else:
                if quiet:
                    LOG_BUS.error(f"启动任务失败（目标窗口无效）：{e}")
                else:
                    QMessageBox.warning(self, "未绑定窗口", str(e))
                return

        self._run_origin = origin
        self._run_target_hwnd = int(hwnd)
        # 一键执行/批量开始正式运行时，立即把游戏窗口切到前台
        if not dry_run and bool(self.settings.get("auto_activate_window", True)):
            try:
                activate_window(int(hwnd))
            except Exception:
                pass
        # 非试运行时先确保游戏窗口完整处于屏幕工作区内（优先最大化自适应技巧，仍遮挡则慢速拖动标题栏），并放在弹出悬浮日志窗之前
        if not dry_run and bool(self.settings.get("auto_align_game_window", True)):
            try:
                from ..drivers.win32 import ensure_game_window_visible
                ensure_game_window_visible(int(hwnd), log_fn=lambda lv, m: LOG_BUS.log(lv, m))
            except Exception:
                pass
        if origin is None:
            self._active_task_id = None
        self._run_failed_global = False
        self.runner_thread = MacroRunnerThread(
            items, hwnd, self.settings, self.capture, dry_run=dry_run,
            loop_count=loop_count, between_delay_s=between_delay_s, continue_on_error=continue_on_error,
            groups=groups, builtin_key=builtin_key,
            params_override=(origin or {}).get("params"),
        )
        if origin and origin.get("name"):
            self.runner_thread.executor.progress_info["origin_name"] = origin["name"]
        self.runner_thread.finished_summary.connect(self._on_run_finished)
        if self._batch_t0 is None and builtin_key is None:
            self._batch_t0 = time.perf_counter()
            self._batch_last_s = 0.0
        if not quiet:
            self._maybe_pop_log_for_run()
        self.runner_thread.start()
        self._sync_float_input_mode(force=True)
        tag = "试运行（不点击鼠标）" if dry_run else ("任务执行" if origin and origin.get("kind") == "task" else "批量执行")
        self.status_label.setStyleSheet("font-weight:bold; font-size:14px; color:#f59e0b;" if dry_run else "font-weight:bold; font-size:14px; color:#22c55e;")
        self.status_label.setText(f"{tag}中")

    def _on_run_finished(self, summary: dict) -> None:
        # 防串线保护：若是过期旧线程发出的完成信号，绝不能把当前新线程清掉
        sender = self.sender() if hasattr(self, "sender") else None
        if sender is not None and self.runner_thread is not None and sender is not self.runner_thread:
            try:
                sender.deleteLater()
            except Exception:
                pass
            return
        self.status_label.setStyleSheet("font-weight:bold; font-size:14px; color:#38bdf8;")
        self.status_label.setText("空闲")
        self.batch_page.status_label.setText(f"上次运行结束：成功 {summary.get('done', 0)} 次，失败 {summary.get('failed', 0)} 次")
        t = self.runner_thread
        was_user_stop = bool(t is not None and (t.executor.is_stop_requested() or summary.get("aborted", False))) or bool(summary.get("aborted", False))
        finished_desc = self._active_exec
        self.runner_thread = None
        self._active_task_id = None
        self._active_exec = None
        self._run_origin = None
        if t is not None:
            t.deleteLater()

        if finished_desc:
            fkey = self._desc_key(finished_desc)
            if summary.get("failed", 0) > 0 and not was_user_stop:
                self._task_errors.add(fkey)
            else:
                self._task_errors.discard(fkey)
        self._run_failed_global = (summary.get("failed", 0) > 0 and not was_user_stop)

        # 先把当前线程结束前最后发出的步骤计时事件排空归位，再结算该任务总用时（防止收尾步骤串到下一任务）
        if hasattr(self, "log_panel"):
            for ev in LOG_BUS.drain_events(500):
                self._handle_bus_event(ev)

        # 记录刚完成任务的总用时
        if self._active_task_seq is not None and self._active_task_t0 is not None and hasattr(self, "log_panel"):
            t_dur = time.perf_counter() - self._active_task_t0
            t_status = "已停止" if was_user_stop else ("失败" if summary.get("failed", 0) > 0 else "已完成")
            self.log_panel.task_finished(self._active_task_seq, t_dur, t_status)
        self._active_task_seq = None
        self._active_task_t0 = None
        self._pending_task_start = None

        # 非手动急停时，自动接着执行下一个排队任务（一个一个来）
        if not was_user_stop and self._task_queue and not self.is_running():
            self._pump_task_queue()
        if not self.is_running() and not self._task_queue and self._batch_t0 is not None:
            self._batch_last_s = time.perf_counter() - self._batch_t0
            self._batch_t0 = None
        self._sync_float_input_mode(force=True)
        self.task_page.refresh_runtime()

    def stop_all_tasks_and_run(self) -> None:
        self.stop_run()

    def stop_run(self) -> None:
        # F9 / 急停 / 全部停止：清空执行排队并中止当前任务；保留用户已勾选的开关，方便改选或立即重跑
        now = time.monotonic()
        last_ts = getattr(self, "_last_stop_ts", 0.0)
        # 长按 F9 自动连发防抖（0.5 秒内重复触发不重复处理，但仍确保 request_stop 已置位）
        th = self.runner_thread
        if th is not None:
            try:
                th.executor.request_stop()
            except Exception:
                pass
        if now - last_ts < 0.5:
            return
        self._last_stop_ts = now

        self._task_queue.clear()
        self._sync_float_input_mode(force=True)
        if not self.is_running() and self._batch_t0 is not None:
            self._batch_last_s = time.perf_counter() - self._batch_t0
            self._batch_t0 = None
        if self.recorder is not None:
            self.stop_global_recording(cancel=True)
        if th is not None and (self.is_running() or not getattr(th, "isFinished", lambda: True)()):
            LOG_BUS.info("已发送立即停止指令，正在中止当前任务并清空队列…")
            self.status_label.setText("正在停止…")
        elif self.is_running():
            self.runner_thread.executor.request_stop()
            self.status_label.setText("正在停止…")
        else:
            LOG_BUS.info("当前没有正在运行的任务")
        self.task_page.refresh_runtime()

    def toggle_pause(self) -> None:
        if self.is_running():
            paused = self.runner_thread.executor.toggle_pause()
            self._sync_float_input_mode(force=True)
            self.lbl_run_info.setText("已暂停（按 F12 继续）" if paused else "继续运行中")

    def _handle_bus_event(self, ev: dict) -> None:
        if ev.get("type") == "game_ready":
            # 游戏真正进入主界面后才把后台句柄同步给主窗口并启动正式计时
            h = ev.get("hwnd")
            if h:
                self.bound_hwnd = int(h)
            if self._pending_task_start is not None:
                seq, tkey, tname = self._pending_task_start
                self._pending_task_start = None
                now = time.perf_counter()
                self._active_task_t0 = now
                if self._batch_t0 is None:
                    self._batch_t0 = now
                    self._batch_last_s = 0.0
                if hasattr(self, "log_panel"):
                    self.log_panel.task_started(seq, tkey, tname)
                LOG_BUS.info(f"—— 开始执行任务「{tname}」（已进入游戏主界面，正式计时） ——")
            return
        self.log_panel.step_finished(ev)

    def _poll_ui(self) -> None:
        # 运行期间持续守护：一旦游戏窗口被最小化，自动恢复到前台让用户看到鼠标点击
        if self.is_running() and bool(self.settings.get("auto_activate_window", True)):
            from ..drivers.win32 import is_minimized
            h_guard = int(self._run_target_hwnd or self.bound_hwnd or 0)
            if h_guard and is_window(h_guard) and is_minimized(h_guard):
                try:
                    activate_window(h_guard)
                    now_m = time.monotonic()
                    if now_m - self._last_min_restore_log_ts > 3.0:
                        self._last_min_restore_log_ts = now_m
                        LOG_BUS.info("检测到游戏窗口被最小化，已自动恢复到前台继续执行")
                    # 最小化恢复后可能回到屏幕外的旧位置，顺手确认一次客户区完整可见（已在工作区内时零开销直接返回）
                    if bool(self.settings.get("auto_align_game_window", True)):
                        try:
                            from ..drivers.win32 import ensure_game_window_visible
                            ensure_game_window_visible(h_guard, log_fn=lambda lv, m: LOG_BUS.log(lv, m))
                        except Exception:
                            pass
                except Exception:
                    pass
        items = LOG_BUS.drain(200)
        for lv, msg in items:
            self.log_panel.append_raw_log(lv, msg)
        if items and self.log_box.isVisible():
            sb = self.log_box.verticalScrollBar()
            sb.setValue(sb.maximum())

        for ev in LOG_BUS.drain_events(200):
            self._handle_bus_event(ev)

        now_perf = time.perf_counter()
        total_s = (now_perf - self._batch_t0) if self._batch_t0 is not None else self._batch_last_s
        active_s = (now_perf - self._active_task_t0) if self._active_task_t0 is not None else None
        active_name = (self._active_exec or {}).get("name", "") if isinstance(self._active_exec, dict) else ""
        self.log_panel.tick_clock(total_s, active_name, active_s, self.is_running())
        self._sync_float_input_mode()

        if self.is_running() and self.runner_thread is not None:
            ex = self.runner_thread.executor
            info = ex.progress_info
            stats = ex.stats
            paused = "【已暂停】" if ex.is_paused else ""
            bp, bt = info.get("batch_pos"), info.get("batch_total")
            gname = info.get("group_name")
            group_txt = f"组「{gname}」 " if gname else ""
            batch_txt = f"{group_txt}队列 [{bp}/{bt}]  " if bp and bt else ""
            macro_nm = info.get('macro_name', '')
            if macro_nm:
                self.lbl_run_info.setText(f"{paused}{batch_txt}宏「{macro_nm}」 步骤 {info.get('step_index', 0)}/{info.get('total_steps', 0)}")
            else:
                self.lbl_run_info.setText(f"{paused}内置任务执行中" + (f"（重试 {stats.get('retries', 0)}）" if stats.get('retries') else ""))
        elif self.lbl_run_info.text():
            self.lbl_run_info.setText("")

        # 侧栏已移除运行状态小字与状态灯，右上角状态栏在运行/暂停时实时刷新文字
        if self.is_running() and self.runner_thread is not None:
            ex = self.runner_thread.executor
            paused = "【已暂停】" if ex.is_paused else ""
            origin_name = ex.progress_info.get("origin_name") or (self._run_origin or {}).get("name", "")
            self.status_label.setText(f"{paused}{'任务运行中：' + origin_name if origin_name else '正在执行…'}")
        self.task_page.refresh_runtime()

    # ---------- 全局录制与热键 ----------
    def start_global_recording(self, page) -> None:
        if self.recorder is not None:
            return
        hwnd = self.resolve_run_hwnd()
        from ..recorder.global_recorder import GlobalMouseRecorder

        self.recorder = GlobalMouseRecorder(hwnd=hwnd, capture=self.capture, save_anchors=True)
        self.recorder.start()
        self._rec_page = page

        ov = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        ov.setWindowTitle("剑行录制器")
        ov.resize(360, 78)
        ol = QVBoxLayout(ov)
        ol.setContentsMargins(12, 8, 12, 8)
        ol.setSpacing(6)
        self._rec_overlay_label = QLabel("● 录制中：已记录 0 次点击（F10 结束）")
        self._rec_overlay_label.setStyleSheet("font-weight:bold; color:#ef4444; background:transparent;")
        ol.addWidget(self._rec_overlay_label)
        orow = QHBoxLayout()
        b_ok = QPushButton("结束并生成步骤 (F10)")
        b_ok.setProperty("role", "primary")
        b_ok.clicked.connect(lambda: self.stop_global_recording(cancel=False))
        b_cancel = QPushButton("取消录制")
        b_cancel.clicked.connect(lambda: self.stop_global_recording(cancel=True))
        orow.addWidget(b_ok)
        orow.addWidget(b_cancel)
        ol.addLayout(orow)
        ov.setStyleSheet("background-color:#0f172a; border:1px solid #38bdf8; border-radius:8px;")
        scr = QGuiApplication.primaryScreen().availableGeometry()
        ov.move(scr.x() + (scr.width() - ov.width()) // 2, scr.y() + 24)
        ov.show()
        self._rec_overlay = ov
        self._rec_timer.start()
        self.showMinimized()
        LOG_BUS.info("全局鼠标录制已开始：只记录目标窗口内的左键点击，按 F10 结束")

    def _tick_rec_overlay(self) -> None:
        if self.recorder is not None and self._rec_overlay is not None:
            self._rec_overlay_label.setText(f"● 录制中：已记录 {self.recorder.count} 次点击（F10 结束）")

    def stop_global_recording(self, cancel: bool = False) -> None:
        if self.recorder is None:
            return
        self._rec_timer.stop()
        if self._rec_overlay is not None:
            self._rec_overlay.close()
            self._rec_overlay.deleteLater()
            self._rec_overlay = None
        rec = self.recorder
        self.recorder = None
        steps = [] if cancel else rec.stop_and_build_steps(0.5)
        if cancel:
            rec.stop_and_build_steps()
            LOG_BUS.warn("已取消本次全局录制")
        self.showNormal()
        self.raise_()
        self.activateWindow()
        page = self._rec_page
        self._rec_page = None
        if page is not None and not cancel:
            page.on_global_recording_finished(steps)

    def _start_hotkey_listener(self) -> None:
        try:
            from pynput import keyboard

            def _on_press(key):
                name = getattr(key, "name", None)
                if name == "f9":
                    self._hotkey_bridge.stop_sig.emit()
                elif name == "f12":
                    self._hotkey_bridge.pause_sig.emit()
                elif name == "f10":
                    if self.recorder is not None:
                        self._hotkey_bridge.rec_stop_sig.emit()

            listener = keyboard.Listener(on_press=_on_press)
            listener.daemon = True
            listener.start()
            self._hk_listener = listener
        except Exception as e:
            LOG_BUS.warn(f"全局热键启动失败：{e}")
            self._hk_listener = None

    def closeEvent(self, event) -> None:
        self._main_closing = True
        self._task_queue.clear()
        try:
            self._save_log_prefs()
        except Exception:
            pass
        if getattr(self, "float_log_win", None) is not None:
            self.float_log_win.close()
        # 关闭前把当前开关、子开关、展开面板与参数状态完整写盘
        if hasattr(self.task_page, "save_persistent_state"):
            self.task_page.save_persistent_state()
        if self.runner_thread is not None:
            try:
                self.runner_thread.executor.request_stop()
                if self.runner_thread.isRunning():
                    self.runner_thread.wait(2000)
            except Exception:
                pass
        if self.recorder is not None:
            self.stop_global_recording(cancel=True)
        if getattr(self, "_hk_listener", None) is not None:
            try:
                self._hk_listener.stop()
            except Exception:
                pass
        self.settings["app_window_width"] = self.width()
        self.settings["app_window_height"] = self.height()
        save_settings(self.settings)
        super().closeEvent(event)
