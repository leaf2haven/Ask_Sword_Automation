"""第 1 大功能：任务（内置固定日常任务 + 自定义任务，纯开关选择 + 一键按序执行，带状态灯）。"""
from __future__ import annotations

import json
import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...config import ROOT_DIR
from ...engine.builtin_tasks import BUILTIN_MAP, BUILTIN_TASKS, REF_H, REF_W
from ...engine.models import list_macro_names
from ..canvas import PreviewCanvas
from ..widgets import HoverCard, STICKER_SMALL_SIZE, ToggleSwitch, sep, sticker_label, sub, title


def _default_task_params() -> dict:
    return {
        "move_duration": 0.18,
        "hold_ms": 60,
        "click_jitter_px": 2,
        "jitter_ratio": 0.2,
        "interval_scale": 1.0,
        "post_click_sleep": 0.35,
        "ocr_roi_enabled": False,
        "ocr_roi": None,
    }


def _clean_params(raw) -> dict:
    p = _default_task_params()
    if isinstance(raw, dict):
        bounds = {
            "move_duration": (0.02, 1.0),
            "hold_ms": (20, 300),
            "click_jitter_px": (0, 15),
            "jitter_ratio": (0.0, 0.6),
            "interval_scale": (0.15, 3.0),
            "post_click_sleep": (0.05, 3.0),
        }
        for k, (lo, hi) in bounds.items():
            if k in raw and raw[k] is not None:
                try:
                    val = float(raw[k])
                    p[k] = int(round(min(hi, max(lo, val)))) if k in ("hold_ms", "click_jitter_px") else round(min(hi, max(lo, val)), 3)
                except Exception:
                    pass
        roi = raw.get("ocr_roi")
        if isinstance(roi, (list, tuple)) and len(roi) == 4:
            try:
                vals = [int(round(float(v))) for v in roi]
                if vals[2] >= 8 and vals[3] >= 8:
                    p["ocr_roi"] = vals
            except Exception:
                pass
        p["ocr_roi_enabled"] = bool(raw.get("ocr_roi_enabled", False)) and p["ocr_roi"] is not None
    return p


def _clean_biguan_count(raw) -> int:
    try:
        return max(0, min(20, int(round(float(raw)))))
    except Exception:
        return 6


def _clean_small_count(raw, default: int = 1) -> int:
    try:
        return max(0, min(10, int(round(float(raw)))))
    except Exception:
        return default

LAMP_COLORS = {
    "gray": ("#475569", "空闲（未运行）"),
    "green": ("#22c55e", "正在执行"),
    "yellow": ("#f59e0b", "排队等待中 / 已暂停"),
    "red": ("#ef4444", "执行异常或失败（重新执行可清除）"),
}


class _ClickRow(QWidget):
    clicked = Signal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class TaskPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._tasks_path = ROOT_DIR / "config" / "tasks.json"
        self.tasks: list[dict] = []
        self._builtin_on: dict[str, bool] = {b["key"]: False for b in BUILTIN_TASKS}
        self._builtin_sub_on: dict[str, bool] = {
            s["key"]: False for b in BUILTIN_TASKS for s in (b.get("subtasks") or [])
        }
        self._builtin_params: dict[str, dict] = {b["key"]: _default_task_params() for b in BUILTIN_TASKS}
        self._builtin_sub_params: dict[str, dict] = {
            "df_biguan": {"biguan_count": 6},
            "df_lilian": {"xiushan_count": 1, "zm_refresh_count": 1},
            "zm_xiushan": {"xiushan_count": 3},
            "zm_task": {"zm_refresh_count": 1},
        }
        self._builtin_expanded: set[str] = set()
        self._open_editors: set[str] = set()
        self._open_builtin_params: set[str] = set()
        self._param_handles: dict[tuple[str, str], dict] = {}
        self._rows: dict[tuple[str, str], dict] = {}
        self._sub_rows: dict[str, dict] = {}
        self._selected_ref: tuple[str, str] | None = None
        self._last_plan: list[tuple[str, str]] = []  # 上次一键执行的任务组合（供再次点击一键执行时重复运行）
        self._lamp_cache: dict[tuple[str, str], str] = {}
        self._sw_cache: dict[tuple[str, str], bool] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 14)
        root.setSpacing(12)

        # 顶部：圆角卡片收纳操作栏与状态图例（Windows 设置风格分区）
        top_card = HoverCard()
        self._register_card(top_card)
        tl_card = QVBoxLayout(top_card)
        tl_card.setContentsMargins(18, 12, 18, 12)
        tl_card.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(title("任务一键执行"))
        top.addStretch(1)
        b_run_all = QPushButton("▶ 一键执行")
        b_run_all.setMinimumHeight(44)
        b_run_all.setMinimumWidth(118)
        b_run_all.setCursor(Qt.CursorShape.PointingHandCursor)
        b_run_all.setStyleSheet("background:#15803d; border:1px solid #22c55e; color:#ffffff; font-size:15px; font-weight:bold; border-radius:6px; padding:5px 10px;")
        b_run_all.setToolTip("把所有开关为「开启」的任务（以及当前鼠标点选的一行任务）按从上到下顺序一个一个依次执行")
        b_run_all.clicked.connect(self.run_selected_tasks)
        self.b_run_all = b_run_all
        b_stop = QPushButton("全部停止 (F9)")
        b_stop.setProperty("role", "danger")
        b_stop.setMinimumHeight(44)
        b_stop.setStyleSheet("font-size:14px; font-weight:bold;")
        b_stop.clicked.connect(self.stop_all)
        top.addWidget(b_run_all)
        top.addWidget(b_stop)
        tl_card.addLayout(top)

        tip = QLabel("右侧开关只负责「开启/关闭」选择，拨好后点「▶ 一键执行」按从上到下顺序执行。大任务点「展开」可单独勾选小任务；大开关可一键全开/全关下方小任务。「参数」面板与开关选择会自动保存。")
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        tl_card.addWidget(tip)

        info_row = QHBoxLayout()
        info_row.setSpacing(14)
        self.lbl_now = QLabel("当前状态：空闲")
        self.lbl_now.setStyleSheet("font-size:15px; font-weight:bold; color:#38bdf8;")
        info_row.addWidget(self.lbl_now, 1)
        for key, txt in (("gray", "空闲"), ("green", "运行中"), ("yellow", "排队/暂停"), ("red", "异常")):
            color = LAMP_COLORS[key][0]
            l = QLabel(f"● {txt}")
            l.setStyleSheet(f"color:{color}; font-size:13px; font-weight:bold;")
            info_row.addWidget(l)
        info_row.addWidget(sticker_label("嘿嘿.png", STICKER_SMALL_SIZE))
        tl_card.addLayout(info_row)
        root.addWidget(top_card)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.container = QWidget()
        self.cl = QVBoxLayout(self.container)
        self.cl.setContentsMargins(2, 4, 6, 4)
        self.cl.setSpacing(12)
        self.cl.addStretch()
        self.scroll.setWidget(self.container)
        root.addWidget(self.scroll, 1)

        self._load_tasks()
        self._build_static_sections()
        self._rebuild_custom_rows()

    # ---------- 配置持久化（只写 config/tasks.json，绝不写 macros/） ----------
    def save_persistent_state(self) -> None:
        """关闭软件前兜底同步一次自定义开关与展开状态并落盘。"""
        if hasattr(self.ctx, "is_task_on"):
            for t in self.tasks:
                t["enabled"] = bool(self.ctx.is_task_on(t["id"]))
        self._save_tasks()

    def _save_tasks(self) -> None:
        try:
            self._tasks_path.parent.mkdir(parents=True, exist_ok=True)
            clean = []
            for t in self.tasks:
                clean.append({
                    "id": t["id"],
                    "name": t["name"],
                    "source_type": t.get("source_type", "group"),
                    "source_name": t.get("source_name", ""),
                    "repeat": max(1, int(t.get("repeat", 1))),
                    "continuous": bool(t.get("continuous", False)),
                    "enabled": bool(t.get("enabled", False)),
                    "params": _clean_params(t.get("params")),
                })
            # 大开关与「是否有任一子任务开启」保持一致
            for b in BUILTIN_TASKS:
                subs = b.get("subtasks") or []
                if subs:
                    self._builtin_on[b["key"]] = any(
                        self._builtin_sub_on.get(s["key"], False) for s in subs if s.get("implemented", True)
                    )
                elif not b.get("implemented", False):
                    self._builtin_on[b["key"]] = False
            payload = {
                "version": 3,
                "builtin_switches": {k: bool(v) for k, v in self._builtin_on.items()},
                "builtin_sub_switches": {k: bool(v) for k, v in self._builtin_sub_on.items()},
                "builtin_params": {k: _clean_params(v) for k, v in self._builtin_params.items()},
                "builtin_sub_params": {
                    "df_biguan": {"biguan_count": self.get_biguan_count()},
                    "df_lilian": {"xiushan_count": self.get_xiushan_count(), "zm_refresh_count": self.get_zm_refresh_count()},
                    "zm_xiushan": {"xiushan_count": self.get_zm_xiushan_count()},
                    "zm_task": {"zm_refresh_count": self.get_zm_task_refresh_count()},
                },
                "ui_state": {
                    "expanded_builtin": sorted(self._builtin_expanded),
                    "open_builtin_params": sorted(self._open_builtin_params),
                    "open_custom_editors": sorted(self._open_editors),
                },
                "tasks": clean,
            }
            tmp = self._tasks_path.with_name(self._tasks_path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._tasks_path)
        except Exception as e:
            self.ctx.log("WARN", f"保存任务配置失败：{e}")

    def _load_tasks(self) -> None:
        # 旧版 v2 配置没有 ui_state 字段时，首次升级默认展开灭星舟子列表
        self._builtin_expanded = {"mxz_daily"}
        loaded_ok = False
        try:
            if self._tasks_path.exists():
                data = json.loads(self._tasks_path.read_text(encoding="utf-8"))
                loaded_ok = True
                bs = data.get("builtin_switches")
                bsubs = data.get("builtin_sub_switches")
                for b in BUILTIN_TASKS:
                    key = b["key"]
                    if isinstance(bs, dict) and key in bs:
                        self._builtin_on[key] = bool(bs[key]) and bool(b.get("implemented", False))
                    for s in (b.get("subtasks") or []):
                        sk = s["key"]
                        if isinstance(bsubs, dict) and sk in bsubs:
                            self._builtin_sub_on[sk] = bool(bsubs[sk]) and bool(s.get("implemented", True))
                        else:
                            # 旧版配置迁移：没有子开关记录时，跟随原大任务开关（若无原记录则默认开启灭星舟子项）
                            legacy_parent = bool(bs.get(key, True)) if isinstance(bs, dict) else True
                            self._builtin_sub_on[sk] = bool(legacy_parent and s.get("implemented", True))
                    subs = b.get("subtasks") or []
                    if subs:
                        self._builtin_on[key] = any(self._builtin_sub_on.get(s["key"], False) for s in subs)
                bparams = data.get("builtin_params")
                if isinstance(bparams, dict):
                    for b in BUILTIN_TASKS:
                        if b["key"] in bparams:
                            self._builtin_params[b["key"]] = _clean_params(bparams[b["key"]])
                bsubparams = data.get("builtin_sub_params")
                if isinstance(bsubparams, dict) and isinstance(bsubparams.get("df_biguan"), dict):
                    self._builtin_sub_params["df_biguan"]["biguan_count"] = _clean_biguan_count(
                        bsubparams["df_biguan"].get("biguan_count", 6)
                    )
                if isinstance(bsubparams, dict) and isinstance(bsubparams.get("df_lilian"), dict):
                    ll = bsubparams["df_lilian"]
                    self._builtin_sub_params["df_lilian"] = {
                        "xiushan_count": _clean_small_count(ll.get("xiushan_count", 1), 1),
                        "zm_refresh_count": _clean_small_count(ll.get("zm_refresh_count", 1), 1),
                    }
                if isinstance(bsubparams, dict) and isinstance(bsubparams.get("zm_xiushan"), dict):
                    self._builtin_sub_params["zm_xiushan"]["xiushan_count"] = _clean_small_count(
                        bsubparams["zm_xiushan"].get("xiushan_count", 3), 3
                    )
                if isinstance(bsubparams, dict) and isinstance(bsubparams.get("zm_task"), dict):
                    self._builtin_sub_params["zm_task"]["zm_refresh_count"] = _clean_small_count(
                        bsubparams["zm_task"].get("zm_refresh_count", 1), 1
                    )
                uis = data.get("ui_state")
                if isinstance(uis, dict):
                    self._builtin_expanded = set(uis.get("expanded_builtin") or [])
                    self._open_builtin_params = set(uis.get("open_builtin_params") or [])
                    self._open_editors = set(uis.get("open_custom_editors") or [])
                self.tasks = []
                for d in data.get("tasks", []):
                    if not isinstance(d, dict):
                        continue
                    self.tasks.append({
                        "id": str(d.get("id") or uuid.uuid4().hex[:8]),
                        "name": str(d.get("name") or "未命名任务"),
                        "source_type": str(d.get("source_type") if d.get("source_type") in ("macro", "group") else "group"),
                        "source_name": str(d.get("source_name") or ""),
                        "repeat": max(1, int(d.get("repeat", 1) or 1)),
                        "continuous": bool(d.get("continuous", False)),
                        "enabled": bool(d.get("enabled", False)),
                        "params": _clean_params(d.get("params")),
                    })
        except Exception:
            self.tasks = []
        if not loaded_ok:
            # 全新配置默认展开灭星舟子列表并默认开启其三个子任务，开箱即用
            self._builtin_expanded = {"mxz_daily"}
            for sk in self._builtin_sub_on:
                self._builtin_sub_on[sk] = True
            self._builtin_on["mxz_daily"] = True

    def find_task(self, task_id: str) -> dict | None:
        return next((t for t in self.tasks if t["id"] == task_id), None)

    # ---------- 分区构建（内置固定任务区 + 自定义任务区） ----------
    def _build_static_sections(self) -> None:
        # 清空整个布局（包括底部 stretch）后按固定顺序重建
        while self.cl.count() > 0:
            item = self.cl.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rows.clear()
        self._sub_rows.clear()
        self._param_handles.clear()

        # ① 内置固定任务标题行
        h_builtin = QHBoxLayout()
        h_builtin.setSpacing(12)
        h_builtin.addWidget(sub("内置固定任务（游戏每日必做）", "#38bdf8"))
        h_builtin.addWidget(sticker_label("乖巧.png", STICKER_SMALL_SIZE))
        h_builtin.addStretch()
        lbl_b_tip = QLabel("点「展开」查看/勾选小任务；右侧大开关控制全部小任务")
        lbl_b_tip.setObjectName("mutedLabel")
        lbl_b_tip.setWordWrap(True)
        lbl_b_tip.setMinimumWidth(0)
        lbl_b_tip.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h_builtin.addWidget(lbl_b_tip)
        hw_b = QWidget()
        hw_b.setLayout(h_builtin)
        h_builtin.setContentsMargins(0, 6, 0, 4)
        self.cl.addWidget(hw_b)

        for b in BUILTIN_TASKS:
            key = b["key"]
            row = self._make_builtin_row(b)
            self.cl.addWidget(row)

        # ② 自定义任务标题行
        h_custom = QHBoxLayout()
        h_custom.setSpacing(12)
        h_custom.addWidget(sub("自定义任务（自己绑定的宏或分组）", "#22c55e"))
        h_custom.addWidget(sticker_label("爱你.png", STICKER_SMALL_SIZE))
        h_custom.addStretch()
        b_add = QPushButton("＋ 新建自定义任务")
        b_add.setProperty("role", "primary")
        b_add.setMinimumHeight(38)
        b_add.clicked.connect(lambda: self.add_task())
        h_custom.addWidget(b_add)
        hw_c = QWidget()
        hw_c.setLayout(h_custom)
        h_custom.setContentsMargins(0, 14, 0, 4)
        self.cl.addWidget(hw_c)

        # 自定义任务行占位（索引位置固定，在 hw_c 之后插入）
        self._custom_insert_index = self.cl.count()
        self.cl.addStretch(1)

    def _register_card(self, w) -> None:
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(w)

    def _make_builtin_row(self, b: dict) -> QWidget:
        key = b["key"]
        subs = b.get("subtasks") or []
        expanded = key in self._builtin_expanded
        outer = HoverCard()
        self._register_card(outer)
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(12, 4, 12, 8)
        ol.setSpacing(6)

        line_w = _ClickRow()
        line_w.setCursor(Qt.CursorShape.PointingHandCursor)
        line_w.clicked.connect(lambda k=key: self._select_row(("builtin", k)))
        hl = QHBoxLayout(line_w)
        hl.setContentsMargins(6, 13, 6, 13)
        hl.setSpacing(12)

        lamp = QLabel()
        lamp.setFixedSize(18, 18)
        lamp.setStyleSheet("background:#475569; border-radius:9px;")
        hl.addWidget(lamp)

        col = QVBoxLayout()
        col.setSpacing(4)
        lbl_name = QLabel(b["name"])
        lbl_name.setStyleSheet("font-size:16px; font-weight:bold;")
        lbl_sub = QLabel(b["desc"])
        lbl_sub.setObjectName("mutedLabel")
        lbl_sub.setWordWrap(True)
        col.addWidget(lbl_name)
        col.addWidget(lbl_sub)
        hl.addLayout(col, 1)

        b_expand = QPushButton("收起 ▴" if expanded else "展开 ▾")
        b_expand.setMinimumSize(84, 38)
        b_expand.setCheckable(True)
        b_expand.setChecked(expanded)
        b_expand.setCursor(Qt.CursorShape.PointingHandCursor)
        b_expand.setToolTip("展开 / 收起下方子任务列表（展开状态会自动保存）")
        hl.addWidget(b_expand)

        b_param = QPushButton("参数")
        b_param.setMinimumSize(80, 38)
        b_param.setCheckable(True)
        b_param.setChecked(key in self._open_builtin_params)
        b_param.setCursor(Qt.CursorShape.PointingHandCursor)
        b_param.setToolTip("点击展开模拟点击参数 / OCR 识别区域设置（本大任务下所有小任务共用），再次点击收起")
        hl.addWidget(b_param)

        sw = ToggleSwitch(checked=False)
        if not b.get("implemented", False):
            sw.setEnabled(False)
            sw.setToolTip("该内置任务暂未开放，后续开放后可通过开关选择")
        else:
            sw.setToolTip("大功能总开关：打开即开启下方所有小任务开关，关闭即关闭下方所有小任务开关")
        sw.toggled.connect(lambda on, k=key: self._on_builtin_switch(k, on))
        hl.addWidget(sw)

        ol.addWidget(line_w)

        # 行下方子任务列表（可展开/收起，轻量无卡片框）
        w_children = QWidget()
        w_children.setStyleSheet("background: transparent;")
        cl_box = QVBoxLayout(w_children)
        cl_box.setContentsMargins(36, 0, 6, 8)
        cl_box.setSpacing(0)
        inner = QWidget()
        inner.setObjectName("subIndentLine")
        inner.setStyleSheet("")
        il = QVBoxLayout(inner)
        il.setContentsMargins(14, 0, 0, 0)
        il.setSpacing(0)
        if subs:
            for s in subs:
                il.addWidget(self._make_subtask_row(key, s))
        else:
            p_row = QWidget()
            ph = QHBoxLayout(p_row)
            ph.setContentsMargins(0, 12, 6, 12)
            pl_lbl = QLabel("子任务列表暂未开放，后续更新后可在这里单独勾选每日必做小项")
            pl_lbl.setObjectName("mutedLabel")
            ph.addWidget(pl_lbl, 1)
            soon = QLabel("待开放")
            soon.setObjectName("mutedLabel")
            ph.addWidget(soon)
            il.addWidget(p_row)
        cl_box.addWidget(inner)
        w_children.setVisible(expanded)
        b_expand.toggled.connect(lambda on, k=key, w=w_children, btn=b_expand: self._on_builtin_expand_toggled(k, on, w, btn))
        ol.addWidget(w_children)

        # 行下方展开面板（参数设置）
        w_params = QWidget()
        w_params.setStyleSheet("background: transparent;")
        pl = QVBoxLayout(w_params)
        pl.setContentsMargins(40, 4, 6, 14)
        pl.setSpacing(8)
        self._populate_sim_param_fields("builtin", key, pl, show_post_click=True, show_ocr=True)
        w_params.setVisible(b_param.isChecked())
        b_param.toggled.connect(lambda on, w=w_params, k=key: self._on_builtin_param_toggled(k, on, w))
        ol.addWidget(w_params)
        self._rows[("builtin", key)] = {
            "line": line_w, "lamp": lamp, "sw": sw, "b_cfg": b_param, "w_edit": w_params,
            "b_expand": b_expand, "w_children": w_children,
            "implemented": b.get("implemented", False),
        }
        return outer

    def _make_subtask_row(self, parent_key: str, s: dict) -> QWidget:
        sk = s["key"]
        row_w = _ClickRow()
        row_w.setCursor(Qt.CursorShape.PointingHandCursor)
        row_w.clicked.connect(lambda k=sk: self._select_row(("builtin_sub", k)))
        hl = QHBoxLayout(row_w)
        hl.setContentsMargins(0, 10, 6, 10)
        hl.setSpacing(12)

        lamp = QLabel()
        lamp.setFixedSize(14, 14)
        lamp.setStyleSheet("background:#475569; border-radius:7px;")
        hl.addWidget(lamp)

        col = QVBoxLayout()
        col.setSpacing(3)
        lbl_name = QLabel(s["name"])
        lbl_name.setStyleSheet("font-size:15px; font-weight:bold;")
        lbl_sub = QLabel(s["desc"])
        lbl_sub.setObjectName("mutedLabel")
        lbl_sub.setWordWrap(True)
        col.addWidget(lbl_name)
        col.addWidget(lbl_sub)
        hl.addLayout(col, 1)

        sw = ToggleSwitch(checked=bool(self._builtin_sub_on.get(sk, False)))
        sw.setEnabled(bool(s.get("implemented", True)))
        sw.setToolTip("单独开启/关闭该小任务；开启后点「▶ 一键执行」即执行它")
        sw.toggled.connect(lambda on, k=sk: self._on_sub_switch(k, on))
        hl.addWidget(sw)

        self._sub_rows[sk] = {
            "line": row_w, "lamp": lamp, "sw": sw, "parent": parent_key,
            "implemented": s.get("implemented", True),
        }
        if sk in ("df_biguan", "df_lilian", "zm_xiushan", "zm_task"):
            wrap = QWidget()
            wv = QVBoxLayout(wrap)
            wv.setContentsMargins(0, 0, 0, 0)
            wv.setSpacing(0)
            wv.addWidget(row_w)

            bar = QWidget()
            bh = QHBoxLayout(bar)
            bh.setContentsMargins(26, 0, 6, 10)
            bh.setSpacing(8)
            if sk == "df_biguan":
                lbl_cnt = QLabel("闭关次数：")
                lbl_cnt.setStyleSheet("font-size:13px; color:#cbd5e1;")
                sp_bg = QSpinBox()
                sp_bg.setRange(0, 20)
                sp_bg.setSingleStep(1)
                sp_bg.setSuffix(" 次")
                sp_bg.setValue(self.get_biguan_count())
                sp_bg.setMinimumHeight(28)
                sp_bg.setMinimumWidth(86)
                sp_bg.setToolTip("每次运行闭关小任务时最多闭关几次（可设 0：只打开闭关主页面后结束回洞府；聚灵石不足仍会提前结束）。第 1 次优先紫露，第 2 次起优先蓝露/绿露，材料一次性统计只在切换时重开窗口。")

                def _on_bg_count(v: int):
                    self._builtin_sub_params.setdefault("df_biguan", {})["biguan_count"] = int(v)
                    self._save_tasks()

                sp_bg.valueChanged.connect(_on_bg_count)
                note = QLabel("可设 0 次（只打开闭关主页）；第 1 次紫露优先，后续蓝/绿")
                note.setObjectName("mutedLabel")
                note.setStyleSheet("font-size:12px; color:#94a3b8;")
                bh.addWidget(lbl_cnt)
                bh.addWidget(sp_bg)
                bh.addWidget(note)
                bh.addStretch(1)
                self._sub_rows[sk]["biguan_spin"] = sp_bg
            elif sk == "zm_xiushan":
                lbl_xz = QLabel("修葺次数：")
                lbl_xz.setStyleSheet("font-size:13px; color:#cbd5e1;")
                sp_xz = QSpinBox()
                sp_xz.setRange(0, 10)
                sp_xz.setSingleStep(1)
                sp_xz.setSuffix(" 次")
                sp_xz.setValue(self.get_zm_xiushan_count())
                sp_xz.setMinimumHeight(28)
                sp_xz.setMinimumWidth(78)
                sp_xz.setToolTip("今日修葺目标总次数（0~10，默认 3）。程序先读按钮下方「今日剩余次数 R/T」算出今日已修 T-R 次，只补差额到目标值：如已手动修 1 次显示 9/10，设定 3 次则再补 2 次；已达目标或设为 0 则不点修葺。")

                def _on_zx_count(v: int):
                    self._builtin_sub_params.setdefault("zm_xiushan", {})["xiushan_count"] = int(v)
                    self._save_tasks()

                sp_xz.valueChanged.connect(_on_zx_count)
                note_xz = QLabel("按今日已修次数补差额（如 9/10 设 3 次补 2 次）；设 0 或已达目标不点")
                note_xz.setStyleSheet("font-size:12px; color:#94a3b8;")
                bh.addWidget(lbl_xz)
                bh.addWidget(sp_xz)
                bh.addWidget(note_xz)
                bh.addStretch(1)
                self._sub_rows[sk]["xiushan_spin"] = sp_xz
            elif sk == "zm_task":
                lbl_zr = QLabel("宗门刷新次数：")
                lbl_zr.setStyleSheet("font-size:13px; color:#cbd5e1;")
                sp_zr = QSpinBox()
                sp_zr.setRange(0, 10)
                sp_zr.setSingleStep(1)
                sp_zr.setSuffix(" 次")
                sp_zr.setValue(self.get_zm_task_refresh_count())
                sp_zr.setMinimumHeight(28)
                sp_zr.setMinimumWidth(78)
                sp_zr.setToolTip("宗门任务刷新次数（可设 0：不刷新，直接一键领取并补接剩余接取任务至 5 槽满）。第 1 次免费刷新，第 2 次起弹确认窗点确定。")

                def _on_zt_count(v: int):
                    self._builtin_sub_params.setdefault("zm_task", {})["zm_refresh_count"] = int(v)
                    self._save_tasks()

                sp_zr.valueChanged.connect(_on_zt_count)
                note_zr = QLabel("第 1 次免费刷新，后续确认消耗；紫及以上自动接取")
                note_zr.setStyleSheet("font-size:12px; color:#94a3b8;")
                bh.addWidget(lbl_zr)
                bh.addWidget(sp_zr)
                bh.addWidget(note_zr)
                bh.addStretch(1)
                self._sub_rows[sk]["zm_refresh_spin"] = sp_zr
            else:
                lbl_xs = QLabel("修葺次数：")
                lbl_xs.setStyleSheet("font-size:13px; color:#cbd5e1;")
                sp_xs = QSpinBox()
                sp_xs.setRange(0, 10)
                sp_xs.setSingleStep(1)
                sp_xs.setSuffix(" 次")
                sp_xs.setValue(self.get_xiushan_count())
                sp_xs.setMinimumHeight(28)
                sp_xs.setMinimumWidth(78)
                sp_xs.setToolTip("宗门修葺执行次数（可设 0：若显示「前往」也只点进去看一眼就关闭，不修葺）。第 1 次免费修葺，第 2 次起确认消耗后修葺。")

                lbl_rf = QLabel("宗门刷新次数：")
                lbl_rf.setStyleSheet("font-size:13px; color:#cbd5e1; margin-left:12px;")
                sp_rf = QSpinBox()
                sp_rf.setRange(0, 10)
                sp_rf.setSingleStep(1)
                sp_rf.setSuffix(" 次")
                sp_rf.setValue(self.get_zm_refresh_count())
                sp_rf.setMinimumHeight(28)
                sp_rf.setMinimumWidth(78)
                sp_rf.setToolTip("宗门任务刷新次数（可设 0：不刷新，直接接满剩余接取任务）。第 1 次免费刷新，第 2 次起弹确认窗点确定。")

                def _on_ll_param(_v: int = 0):
                    self._builtin_sub_params["df_lilian"] = {
                        "xiushan_count": int(sp_xs.value()),
                        "zm_refresh_count": int(sp_rf.value()),
                    }
                    self._save_tasks()

                sp_xs.valueChanged.connect(_on_ll_param)
                sp_rf.valueChanged.connect(_on_ll_param)
                note = QLabel("可设 0；修葺首次免费，刷新首次免费，紫及以上自动接取")
                note.setObjectName("mutedLabel")
                note.setStyleSheet("font-size:12px; color:#94a3b8;")
                bh.addWidget(lbl_xs)
                bh.addWidget(sp_xs)
                bh.addWidget(lbl_rf)
                bh.addWidget(sp_rf)
                bh.addWidget(note)
                bh.addStretch(1)
                self._sub_rows[sk]["xiushan_spin"] = sp_xs
                self._sub_rows[sk]["zm_refresh_spin"] = sp_rf
            wv.addWidget(bar)
            return wrap
        return row_w

    def get_biguan_count(self) -> int:
        return _clean_biguan_count((self._builtin_sub_params.get("df_biguan") or {}).get("biguan_count", 6))

    def get_xiushan_count(self) -> int:
        return _clean_small_count((self._builtin_sub_params.get("df_lilian") or {}).get("xiushan_count", 1), 1)

    def get_zm_refresh_count(self) -> int:
        return _clean_small_count((self._builtin_sub_params.get("df_lilian") or {}).get("zm_refresh_count", 1), 1)

    def get_zm_xiushan_count(self) -> int:
        return _clean_small_count((self._builtin_sub_params.get("zm_xiushan") or {}).get("xiushan_count", 3), 3)

    def get_zm_task_refresh_count(self) -> int:
        return _clean_small_count((self._builtin_sub_params.get("zm_task") or {}).get("zm_refresh_count", 1), 1)

    def _on_builtin_expand_toggled(self, key: str, on: bool, w: QWidget, btn: QPushButton) -> None:
        if on:
            self._builtin_expanded.add(key)
        else:
            self._builtin_expanded.discard(key)
        w.setVisible(on)
        btn.setText("收起 ▴" if on else "展开 ▾")
        self._save_tasks()

    def _on_builtin_param_toggled(self, key: str, on: bool, w: QWidget) -> None:
        if on:
            self._open_builtin_params.add(key)
        else:
            self._open_builtin_params.discard(key)
            # 收起时一并收起内嵌框选画面
            h = self._param_handles.get(("builtin", key))
            if h is not None:
                h["w_roi_picker"].setVisible(False)
        w.setVisible(on)
        self._save_tasks()

    # ---------- 任务参数面板与 OCR 框选区域 ----------
    def _params_for(self, kind: str, ident: str) -> dict:
        if kind == "builtin":
            # 子任务共用所属大任务的参数面板配置
            meta = BUILTIN_MAP.get(ident, {})
            pkey = meta.get("parent", ident)
            if pkey not in self._builtin_params:
                self._builtin_params[pkey] = _default_task_params()
            return self._builtin_params[pkey]
        t = self.find_task(ident)
        if t is None:
            return _default_task_params()
        if not isinstance(t.get("params"), dict):
            t["params"] = _default_task_params()
        return t["params"]

    def get_task_run_overrides(self, kind: str, ident: str) -> dict:
        """供执行器读取的任务级参数快照（随运行前实时读取最新值）。"""
        p = self._params_for(kind, ident)
        out = {
            "move_duration": float(p.get("move_duration", 0.18)),
            "hold_ms": int(p.get("hold_ms", 60)),
            "click_jitter_px": int(p.get("click_jitter_px", 2)),
            "jitter_ratio": float(p.get("jitter_ratio", 0.2)),
            "interval_scale": float(p.get("interval_scale", 1.0)),
            "post_click_sleep": float(p.get("post_click_sleep", 0.35)),
            "ocr_roi_enabled": bool(p.get("ocr_roi_enabled", False)),
            "ocr_roi": list(p["ocr_roi"]) if p.get("ocr_roi") else None,
        }
        if kind == "builtin" and ident == "df_biguan":
            out["biguan_count"] = self.get_biguan_count()
        if kind == "builtin" and ident == "df_lilian":
            out["xiushan_count"] = self.get_xiushan_count()
            out["zm_refresh_count"] = self.get_zm_refresh_count()
        if kind == "builtin" and ident == "zm_xiushan":
            out["xiushan_count"] = self.get_zm_xiushan_count()
        if kind == "builtin" and ident == "zm_task":
            out["zm_refresh_count"] = self.get_zm_task_refresh_count()
        return out

    def _populate_sim_param_fields(self, kind: str, ident: str, layout: QVBoxLayout, show_post_click: bool, show_ocr: bool) -> None:
        ref = (kind, ident)
        p = self._params_for(kind, ident)

        head = QHBoxLayout()
        lbl_cap = QLabel("模拟点击与间隔参数（调整后自动保存，作用于本大任务下所有子任务）" if kind == "builtin" else "模拟点击与间隔参数（调整后自动保存，仅作用于本任务）")
        lbl_cap.setObjectName("mutedLabel")
        head.addWidget(lbl_cap)
        head.addStretch()
        b_reset = QPushButton("恢复默认")
        b_reset.setMinimumHeight(30)
        head.addWidget(b_reset)
        layout.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnStretch(5, 1)

        def _mk_dspin(lo, hi, step, decimals=2):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setDecimals(decimals)
            s.setMinimumWidth(86)
            return s

        def _mk_spin(lo, hi, step):
            s = QSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setMinimumWidth(86)
            return s

        sp_move = _mk_dspin(0.02, 1.0, 0.02)
        sp_move.setValue(float(p["move_duration"]))
        sp_move.setToolTip("鼠标在屏幕上移动过去所用的时间（贝塞尔轨迹），默认 0.18 秒")

        sp_hold = _mk_spin(20, 300, 10)
        sp_hold.setValue(int(p["hold_ms"]))
        sp_hold.setToolTip("鼠标左键按下到松开之间保持多少毫秒，默认 60ms")

        sp_jit = _mk_spin(0, 15, 1)
        sp_jit.setValue(int(p["click_jitter_px"]))
        sp_jit.setToolTip("落点随机偏移半径（像素），越小越精准，默认 2px")

        sp_jratio = _mk_dspin(0.0, 0.6, 0.05)
        sp_jratio.setValue(float(p["jitter_ratio"]))
        sp_jratio.setToolTip("点击后间隔的随机浮动比例，默认 0.2 表示 ±20%")

        sp_scale = _mk_dspin(0.15, 3.0, 0.05)
        sp_scale.setValue(float(p["interval_scale"]))
        sp_scale.setToolTip("间隔缩放倍率：调小（如 0.5）可将等待时间缩短一半；调大则更稳更慢")

        sp_post = _mk_dspin(0.05, 3.0, 0.05)
        sp_post.setValue(float(p["post_click_sleep"]))
        sp_post.setToolTip("每次点击完成后额外等待多少秒再继续下一步，默认 0.35 秒")

        grid.addWidget(QLabel("鼠标移动(s):"), 0, 0)
        grid.addWidget(sp_move, 0, 1)
        grid.addWidget(QLabel("点击后间隔(s):" if show_post_click else "间隔缩放(倍):"), 0, 2)
        grid.addWidget(sp_post if show_post_click else sp_scale, 0, 3)
        grid.addWidget(QLabel("按住(ms):"), 0, 4)
        grid.addWidget(sp_hold, 0, 5)
        grid.addWidget(QLabel("落点抖动(px):"), 1, 0)
        grid.addWidget(sp_jit, 1, 1)
        grid.addWidget(QLabel("抖动比例:"), 1, 2)
        grid.addWidget(sp_jratio, 1, 3)
        if show_post_click:
            grid.addWidget(QLabel("等待缩放(倍):"), 1, 4)
            grid.addWidget(sp_scale, 1, 5)
        else:
            grid.addWidget(QLabel("（倍率越小越快）"), 1, 4)
            grid.itemAtPosition(1, 4).widget().setStyleSheet("color:#94a3b8; font-size:12px;")
        layout.addLayout(grid)

        def _sync_nums():
            p["move_duration"] = float(sp_move.value())
            p["hold_ms"] = int(sp_hold.value())
            p["click_jitter_px"] = int(sp_jit.value())
            p["jitter_ratio"] = float(sp_jratio.value())
            p["interval_scale"] = float(sp_scale.value())
            if show_post_click:
                p["post_click_sleep"] = float(sp_post.value())
            self._save_tasks()

        for s in (sp_move, sp_hold, sp_jit, sp_jratio, sp_scale, sp_post):
            s.valueChanged.connect(lambda _v: _sync_nums())

        def _reset_all():
            d = _default_task_params()
            for s in (sp_move, sp_hold, sp_jit, sp_jratio, sp_scale, sp_post):
                s.blockSignals(True)
            sp_move.setValue(d["move_duration"])
            sp_hold.setValue(d["hold_ms"])
            sp_jit.setValue(d["click_jitter_px"])
            sp_jratio.setValue(d["jitter_ratio"])
            sp_scale.setValue(d["interval_scale"])
            sp_post.setValue(d["post_click_sleep"])
            for s in (sp_move, sp_hold, sp_jit, sp_jratio, sp_scale, sp_post):
                s.blockSignals(False)
            _sync_nums()
            if show_ocr:
                cb_ocr.blockSignals(True)
                cb_ocr.setChecked(False)
                cb_ocr.blockSignals(False)
                _sync_roi_labels()

        b_reset.clicked.connect(_reset_all)

        handles = {"sp_move": sp_move, "sp_post": sp_post, "sp_scale": sp_scale, "sp_hold": sp_hold, "sp_jit": sp_jit}
        if show_ocr:
            sep_l = QLabel("OCR 识别区域加速（可选）：")
            sep_l.setStyleSheet("font-weight:bold; color:#38bdf8; margin-top:4px;")
            layout.addWidget(sep_l)
            tip_o = QLabel("OCR 默认只在相关小区域找文字（优化后小区域约 0.04~0.35 秒/次）。若还有特定文字区域想进一步限定，可框选识别区域。")
            tip_o.setObjectName("mutedLabel")
            tip_o.setWordWrap(True)
            layout.addWidget(tip_o)

            orow = QHBoxLayout()
            orow.setSpacing(10)
            cb_ocr = QCheckBox("启用限定区域识别")
            b_pick = QPushButton("框选识别区域")
            b_pick.setMinimumHeight(32)
            b_pick.setToolTip("点击展开游戏画面，用鼠标左键拖拽框选文字区域；再次点击收起框选画面")
            b_clear = QPushButton("清除区域")
            b_clear.setMinimumHeight(32)
            lbl_roi = QLabel("")
            lbl_roi.setObjectName("mutedLabel")
            orow.addWidget(cb_ocr)
            orow.addWidget(b_pick)
            orow.addWidget(b_clear)
            orow.addWidget(lbl_roi, 1)
            layout.addLayout(orow)

            w_roi_picker = QWidget()
            rl = QVBoxLayout(w_roi_picker)
            rl.setContentsMargins(0, 4, 0, 0)
            rl.setSpacing(6)
            rbar = QHBoxLayout()
            rtip = QLabel("在下方游戏画面按住左键拖出方框即可保存（松手自动生效）；可反复重画")
            rtip.setObjectName("mutedLabel")
            b_close_pick = QPushButton("收起框选画面")
            b_close_pick.setMinimumHeight(30)
            rbar.addWidget(rtip, 1)
            rbar.addWidget(b_close_pick)
            rl.addLayout(rbar)
            canvas = PreviewCanvas(min_height=200)
            canvas.setMaximumHeight(300)
            canvas.set_mode("roi")
            rl.addWidget(canvas)
            w_roi_picker.setVisible(False)
            layout.addWidget(w_roi_picker)

            handles.update({"cb_ocr": cb_ocr, "lbl_roi": lbl_roi, "b_pick": b_pick, "b_clear": b_clear, "w_roi_picker": w_roi_picker, "canvas": canvas})

            def _sync_roi_labels():
                roi = p.get("ocr_roi")
                cb_ocr.blockSignals(True)
                cb_ocr.setChecked(bool(p.get("ocr_roi_enabled") and roi))
                cb_ocr.blockSignals(False)
                if roi:
                    lbl_roi.setText(f"当前区域：({roi[0]}, {roi[1]})  {roi[2]}×{roi[3]}")
                else:
                    lbl_roi.setText("当前未框选区域（使用默认识别区域）")
                self._draw_roi_overlay(ref)

            def _toggle_picker():
                if w_roi_picker.isVisible():
                    w_roi_picker.setVisible(False)
                    return
                try:
                    img, _cr = self.ctx.capture_current()
                except Exception as e:
                    self.ctx.log("WARN", f"无法抓取游戏画面进行框选（请先绑定游戏）：{e}")
                    return
                canvas.set_frame(img)
                canvas.set_mode("roi")
                _sync_roi_labels()
                w_roi_picker.setVisible(True)

            def _on_ocr_toggled(on: bool):
                if on and not p.get("ocr_roi"):
                    # 尚未框选时自动展开框选画面让用户画一块
                    p["ocr_roi_enabled"] = False
                    _sync_roi_labels()
                    if not w_roi_picker.isVisible():
                        _toggle_picker()
                    self.ctx.log("INFO", "请先在下方画面上拖拽框选一块 OCR 识别区域，松手后会自动启用")
                    return
                p["ocr_roi_enabled"] = bool(on)
                self._save_tasks()
                self._draw_roi_overlay(ref)

            def _clear_roi():
                p["ocr_roi"] = None
                p["ocr_roi_enabled"] = False
                self._save_tasks()
                _sync_roi_labels()
                self.ctx.log("INFO", "已清除本任务的 OCR 识别区域，恢复默认识别范围")

            cb_ocr.toggled.connect(_on_ocr_toggled)
            b_pick.clicked.connect(_toggle_picker)
            b_clear.clicked.connect(_clear_roi)
            b_close_pick.clicked.connect(lambda: w_roi_picker.setVisible(False))
            canvas.regionSelected.connect(lambda x, y, w, h, r=ref: self._on_roi_picked(r, x, y, w, h))
            _sync_roi_labels()

        self._param_handles[ref] = handles

    def _draw_roi_overlay(self, ref: tuple[str, str]) -> None:
        h = self._param_handles.get(ref)
        if not h or "canvas" not in h:
            return
        roi_ref = self._params_for(ref[0], ref[1]).get("ocr_roi")
        img = h["canvas"].frame_bgr
        ov = []
        if roi_ref and img is not None:
            ih, iw = img.shape[:2]
            rx = int(round(roi_ref[0] * iw / REF_W))
            ry = int(round(roi_ref[1] * ih / REF_H))
            rw = int(round(roi_ref[2] * iw / REF_W))
            rh = int(round(roi_ref[3] * ih / REF_H))
            ov.append({"rect": (rx, ry, rw, rh), "color": (34, 197, 94), "label": "OCR 识别区域", "thick": 2})
        h["canvas"].overlays = ov
        h["canvas"].update()

    def _on_roi_picked(self, ref: tuple[str, str], x: int, y: int, w: int, h: int) -> None:
        hh = self._param_handles.get(ref)
        if not hh:
            return
        img = hh["canvas"].frame_bgr
        if img is None:
            return
        ih, iw = img.shape[:2]
        rx = max(0, int(round(x * REF_W / iw)))
        ry = max(0, int(round(y * REF_H / ih)))
        rw = max(8, int(round(w * REF_W / iw)))
        rh = max(8, int(round(h * REF_H / ih)))
        rw = min(rw, REF_W - rx)
        rh = min(rh, REF_H - ry)
        p = self._params_for(ref[0], ref[1])
        p["ocr_roi"] = [rx, ry, rw, rh]
        p["ocr_roi_enabled"] = True
        self._save_tasks()

        roi = p["ocr_roi"]
        cb = hh.get("cb_ocr")
        if cb is not None:
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
        hh["lbl_roi"].setText(f"当前区域：({roi[0]}, {roi[1]})  {roi[2]}×{roi[3]}")
        self._draw_roi_overlay(ref)
        self.ctx.log("SUCCESS", f"已保存并启用 OCR 识别区域：参考坐标 ({rx}, {ry}) 大小 {rw}×{rh}（点「收起框选画面」或「参数」可收起）")

    def _select_row(self, ref: tuple[str, str]) -> None:
        # 单击选中该行；重复点击同一行保持选中（避免再次执行前点选反而把选中取消导致“没有可执行的任务”）
        self._selected_ref = ref
        self._update_row_highlights()

    def _update_row_highlights(self) -> None:
        for kref, row in self._rows.items():
            is_sel = (kref == self._selected_ref)
            bg = "rgba(0, 120, 212, 0.26)" if getattr(self.ctx, "_ui_theme", "dark") == "dark" else "rgba(0, 103, 192, 0.12)"
            row["line"].setStyleSheet(f"background:{bg}; border-radius:8px;" if is_sel else "background:transparent; border-radius:8px;")
        for sk, row in self._sub_rows.items():
            is_sel = (("builtin_sub", sk) == self._selected_ref)
            bg = "rgba(0, 120, 212, 0.22)" if getattr(self.ctx, "_ui_theme", "dark") == "dark" else "rgba(0, 103, 192, 0.10)"
            row["line"].setStyleSheet(f"background:{bg}; border-radius:8px;" if is_sel else "background:transparent; border-radius:8px;")

    def apply_builtin_switch(self, key: str, on: bool) -> list[str]:
        """更新内置大开关/子开关状态并保存，返回受影响的所有 builtin id（供队列清理与急停判断）。"""
        meta = BUILTIN_MAP.get(key, {})
        parent_meta = BUILTIN_MAP.get(meta["parent"]) if meta.get("parent") else None

        if parent_meta is not None and parent_meta.get("implemented", False):
            # 子开关：只改自己，再按子项是否全开/部分开同步大开关（任一子项开则大开关亮）
            self._builtin_sub_on[key] = bool(on)
            pkey = parent_meta["key"]
            psubs = parent_meta.get("subtasks") or []
            self._builtin_on[pkey] = any(self._builtin_sub_on.get(s["key"], False) for s in psubs if s.get("implemented", True))
            affected = [key]
        elif key in self._builtin_on:
            # 大开关：同步全部子开关
            b = next((x for x in BUILTIN_TASKS if x["key"] == key), None)
            subs = (b.get("subtasks") or []) if b else []
            if subs:
                for s in subs:
                    if s.get("implemented", True):
                        self._builtin_sub_on[s["key"]] = bool(on)
                self._builtin_on[key] = bool(on)
                affected = [key] + [s["key"] for s in subs]
            else:
                self._builtin_on[key] = bool(on) and bool(meta.get("implemented", False))
                affected = [key]
        else:
            return []

        self._save_tasks()
        return affected

    def _on_builtin_switch(self, key: str, on: bool) -> None:
        if hasattr(self.ctx, "set_builtin_enabled"):
            self.ctx.set_builtin_enabled(key, on)
        else:
            self.apply_builtin_switch(key, on)
        self.refresh_runtime()

    def _on_sub_switch(self, sk: str, on: bool) -> None:
        self._on_builtin_switch(sk, on)

    # ---------- 一键执行与开关状态查询 ----------
    def run_selected_tasks(self) -> None:
        plan: list[tuple[str, str]] = []

        def _add_builtin(bid: str) -> None:
            item = ("builtin", bid)
            if item not in plan:
                plan.append(item)

        for b in BUILTIN_TASKS:
            if not b.get("implemented", False):
                continue
            key = b["key"]
            subs = b.get("subtasks") or []
            if subs:
                enabled_subs = [
                    s["key"] for s in subs
                    if s.get("implemented", True) and self._builtin_sub_on.get(s["key"], False)
                ]
                # 点选大任务行（开关未开时）：跑当前开启的小任务；若都没开则跑全部小任务
                if self._selected_ref == ("builtin", key) and not enabled_subs:
                    enabled_subs = [s["key"] for s in subs if s.get("implemented", True)]
                for s in subs:
                    sk = s["key"]
                    if sk in enabled_subs or self._selected_ref == ("builtin_sub", sk):
                        _add_builtin(sk)
            elif self._builtin_on.get(key, False) or self._selected_ref == ("builtin", key):
                _add_builtin(key)
        for t in self.tasks:
            tid = t["id"]
            on = t.get("enabled", False)
            if hasattr(self.ctx, "is_task_on"):
                on = self.ctx.is_task_on(tid)
            ref = ("custom", tid)
            if on or self._selected_ref == ref:
                plan.append(("custom", tid))

        # 若本次没有开启开关也未点选行（例如手动关掉了所有开关），自动沿用上次执行组合再次执行
        fallback: list[tuple[str, str]] = []
        if not plan and self._last_plan:
            for kind, ident in self._last_plan:
                if kind == "builtin":
                    if BUILTIN_MAP.get(ident, {}).get("implemented", False):
                        fallback.append((kind, ident))
                elif self.find_task(ident) is not None:
                    fallback.append((kind, ident))

        if hasattr(self.ctx, "start_task_plan"):
            if plan:
                self._last_plan = list(plan)
                self.ctx.start_task_plan(plan)
            elif fallback:
                self._last_plan = list(fallback)
                if hasattr(self.ctx, "log"):
                    self.ctx.log("INFO", "未检测到新开启的开关或点选行，自动按上次执行的任务组合再次执行")
                self.ctx.start_task_plan(fallback)
            else:
                self.ctx.start_task_plan(plan)
        self.refresh_runtime()

    def clear_all_switches(self) -> None:
        for k in self._builtin_on:
            self._builtin_on[k] = False
        for sk in self._builtin_sub_on:
            self._builtin_sub_on[sk] = False
        for t in self.tasks:
            t["enabled"] = False
        if hasattr(self.ctx, "set_task_enabled"):
            for t in self.tasks:
                self.ctx.set_task_enabled(t["id"], False)
        self._save_tasks()
        self.refresh_runtime()

    # ---------- 自定义任务行与持久化操作 ----------
    def _summary_text(self, t: dict) -> str:
        kind_txt = "批量分组" if t.get("source_type") == "group" else "宏 / IF 事件"
        rep = max(1, int(t.get("repeat", 1)))
        loop_txt = " · 持续循环直到关闭" if t.get("continuous") else f" · 循环 {rep} 次"
        return f"{kind_txt}：{t.get('source_name') or '（未选择目标）'}{loop_txt}"

    def _default_target(self) -> tuple[str, str]:
        groups = getattr(getattr(self.ctx, "batch_page", None), "groups", None) or []
        g_names = [g["name"] for g in groups if g.get("name")]
        if g_names:
            return "group", g_names[0]
        names = list_macro_names()
        if names:
            return "macro", names[0]
        return "group", ""

    def add_task(self, name: str | None = None) -> dict:
        src_type, src_name = self._default_target()
        t = {
            "id": uuid.uuid4().hex[:8],
            "name": name or f"新任务 {len(self.tasks) + 1}",
            "source_type": src_type,
            "source_name": src_name,
            "repeat": 1,
            "continuous": False,
            "enabled": False,
            "params": _default_task_params(),
        }
        self.tasks.append(t)
        self._save_tasks()
        self._rebuild_custom_rows()
        self._open_editors.add(t["id"])
        self._apply_editor_visibility(t["id"])
        self.ctx.log("INFO", f"已新建自定义任务「{t['name']}」（在下方设置条里改名称与目标后，拨开关再点「一键执行」运行）")
        return t

    def remove_task(self, task_id: str) -> None:
        if self.ctx is not None and hasattr(self.ctx, "set_task_enabled"):
            self.ctx.set_task_enabled(task_id, False)
        self.tasks = [t for t in self.tasks if t["id"] != task_id]
        self._open_editors.discard(task_id)
        if self._selected_ref == ("custom", task_id):
            self._selected_ref = None
        self._save_tasks()
        self._rebuild_custom_rows()

    def move_task(self, task_id: str, delta: int) -> None:
        i = next((idx for idx, t in enumerate(self.tasks) if t["id"] == task_id), -1)
        j = i + delta
        if 0 <= i < len(self.tasks) and 0 <= j < len(self.tasks):
            self.tasks[i], self.tasks[j] = self.tasks[j], self.tasks[i]
            self._save_tasks()
            self._rebuild_custom_rows()

    def stop_all(self) -> None:
        # 停止执行与清空队列即可，不抹掉用户已选好的开关（方便停止后改选或直接重跑）
        if hasattr(self.ctx, "stop_all_tasks_and_run"):
            self.ctx.stop_all_tasks_and_run()
        else:
            self.ctx.stop_run()
        self.refresh_runtime()

    def _fill_target_combo(self, cb: QComboBox, source_type: str, current: str) -> None:
        cb.blockSignals(True)
        cb.clear()
        if source_type == "group":
            names = []
            for g in getattr(getattr(self.ctx, "batch_page", None), "groups", []):
                gn = g.get("name")
                if gn and gn not in names:
                    names.append(gn)
            for n in names:
                cb.addItem(f"分组：{n}", userData=n)
            if current and current not in names:
                cb.addItem(f"分组：{current}（当前不存在）", userData=current)
        else:
            for n in list_macro_names():
                cb.addItem(n, userData=n)
            if current and cb.findData(current) < 0:
                cb.addItem(current, userData=current)
        if current and cb.findData(current) >= 0:
            cb.setCurrentIndex(cb.findData(current))
        cb.blockSignals(False)

    def _make_custom_row(self, t: dict) -> QWidget:
        tid = t["id"]
        outer = HoverCard()
        self._register_card(outer)
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(12, 4, 12, 8)
        ol.setSpacing(6)

        line_w = _ClickRow()
        line_w.setCursor(Qt.CursorShape.PointingHandCursor)
        line_w.clicked.connect(lambda i=tid: self._select_row(("custom", i)))
        hl = QHBoxLayout(line_w)
        hl.setContentsMargins(6, 11, 6, 11)
        hl.setSpacing(12)

        lamp = QLabel()
        lamp.setFixedSize(18, 18)
        hl.addWidget(lamp)

        col = QVBoxLayout()
        col.setSpacing(3)
        lbl_name = QLabel(t["name"])
        lbl_name.setStyleSheet("font-size:16px; font-weight:bold;")
        lbl_sub = QLabel(self._summary_text(t))
        lbl_sub.setObjectName("mutedLabel")
        lbl_sub.setWordWrap(True)
        col.addWidget(lbl_name)
        col.addWidget(lbl_sub)
        hl.addLayout(col, 1)

        b_up = QPushButton("↑")
        b_up.setFixedSize(36, 36)
        b_up.clicked.connect(lambda: self.move_task(tid, -1))
        b_down = QPushButton("↓")
        b_down.setFixedSize(36, 36)
        b_down.clicked.connect(lambda: self.move_task(tid, 1))
        b_cfg = QPushButton("设置")
        b_cfg.setMinimumSize(64, 36)
        b_cfg.setCheckable(True)
        b_cfg.setChecked(tid in self._open_editors)
        b_del = QPushButton("删除")
        b_del.setMinimumSize(64, 36)
        b_del.setToolTip("删除这一行自定义任务（只删任务清单，绝不删除宏文件）")

        sw = ToggleSwitch(checked=False)

        for w in (b_up, b_down, b_cfg, b_del, sw):
            hl.addWidget(w)
        ol.addWidget(line_w)

        # 行内设置条
        w_edit = QWidget()
        w_edit.setStyleSheet("background: transparent;")
        el = QVBoxLayout(w_edit)
        el.setContentsMargins(38, 2, 6, 14)
        el.setSpacing(8)

        r_a = QHBoxLayout()
        r_a.setSpacing(8)
        r_a.addWidget(QLabel("任务名称:"))
        ed_name = QLineEdit(t["name"])
        ed_name.setPlaceholderText("例如：每日任务奖励领取")
        ed_name.setMinimumWidth(120)
        r_a.addWidget(ed_name, 1)
        r_a.addSpacing(8)
        r_a.addWidget(QLabel("目标类型:"))
        cb_type = QComboBox()
        cb_type.addItem("指定宏 / IF", userData="macro")
        cb_type.addItem("指定分组", userData="group")
        cb_type.setCurrentIndex(max(0, cb_type.findData(t.get("source_type", "group"))))
        cb_type.setMinimumContentsLength(6)
        cb_type.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        r_a.addWidget(cb_type)
        r_a.addSpacing(8)
        r_a.addWidget(QLabel("目标:"))
        cb_target = QComboBox()
        cb_target.setMinimumWidth(140)
        cb_target.setMinimumContentsLength(8)
        cb_target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._fill_target_combo(cb_target, t.get("source_type", "group"), t.get("source_name", ""))
        r_a.addWidget(cb_target, 2)
        el.addLayout(r_a)

        r_b = QHBoxLayout()
        r_b.setSpacing(10)
        r_b.addWidget(QLabel("本任务循环次数:"))
        sp_repeat = QSpinBox(minimum=1, maximum=999, value=max(1, int(t.get("repeat", 1))))
        r_b.addWidget(sp_repeat)
        r_b.addSpacing(8)
        cb_cont = QCheckBox("持续循环直到手动关闭")
        cb_cont.setChecked(bool(t.get("continuous", False)))
        r_b.addWidget(cb_cont)
        r_b.addStretch()
        b_done = QPushButton("收起设置")
        b_done.setMinimumHeight(32)
        r_b.addWidget(b_done)
        el.addLayout(r_b)
        # 模拟点击参数（点击「设置」展开、再点「收起设置」或「设置」收起）
        self._populate_sim_param_fields("custom", tid, el, show_post_click=False, show_ocr=False)
        ol.addWidget(w_edit)

        ed_name.editingFinished.connect(lambda: (t.__setitem__("name", ed_name.text().strip() or "未命名任务"), lbl_name.setText(t["name"]), self._save_tasks()))
        ed_name.textChanged.connect(lambda s: (t.__setitem__("name", s), lbl_name.setText(s or "未命名任务")))

        def _type_changed() -> None:
            st = cb_type.currentData() or "group"
            t["source_type"] = st
            self._fill_target_combo(cb_target, st, "")
            t["source_name"] = cb_target.currentData() or ""
            lbl_sub.setText(self._summary_text(t))
            self._save_tasks()

        cb_type.currentIndexChanged.connect(lambda _i: _type_changed())
        cb_target.currentIndexChanged.connect(lambda _i: (t.__setitem__("source_name", str(cb_target.currentData() if cb_target.currentData() is not None else cb_target.currentText())), lbl_sub.setText(self._summary_text(t)), self._save_tasks()))
        sp_repeat.valueChanged.connect(lambda v: (t.__setitem__("repeat", max(1, int(v))), lbl_sub.setText(self._summary_text(t)), self._save_tasks()))
        cb_cont.toggled.connect(lambda on: (t.__setitem__("continuous", bool(on)), lbl_sub.setText(self._summary_text(t)), self._save_tasks()))

        def _cfg_toggled(on: bool) -> None:
            if on:
                self._fill_target_combo(cb_target, t.get("source_type", "group"), t.get("source_name", ""))
                self._open_editors.add(tid)
            else:
                self._open_editors.discard(tid)
            w_edit.setVisible(on)
            self._save_tasks()

        b_cfg.toggled.connect(_cfg_toggled)
        b_done.clicked.connect(lambda: b_cfg.setChecked(False))
        b_del.clicked.connect(lambda: self.remove_task(tid))
        sw.toggled.connect(lambda on: self._on_custom_switch(tid, on))

        w_edit.setVisible(tid in self._open_editors)
        self._rows[("custom", tid)] = {"line": line_w, "lamp": lamp, "sw": sw, "sub": lbl_sub, "w_edit": w_edit, "b_cfg": b_cfg}
        return outer

    def _on_custom_switch(self, tid: str, on: bool) -> None:
        t = self.find_task(tid)
        if t is not None:
            t["enabled"] = bool(on)
        if hasattr(self.ctx, "set_task_enabled"):
            self.ctx.set_task_enabled(tid, on)
        self._save_tasks()
        self.refresh_runtime()

    def _apply_editor_visibility(self, tid: str) -> None:
        row = self._rows.get(("custom", tid))
        if row:
            vis = tid in self._open_editors
            row["b_cfg"].blockSignals(True)
            row["b_cfg"].setChecked(vis)
            row["b_cfg"].blockSignals(False)
            row["w_edit"].setVisible(vis)

    def _rebuild_custom_rows(self) -> None:
        # 移除自定义区域旧行（保留内置区、自定义标题行和底部 stretch），先脱离容器避免延迟销毁重叠绘制
        while self.cl.count() > self._custom_insert_index + 1:
            item = self.cl.takeAt(self._custom_insert_index)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for k in [k for k in self._rows if k[0] == "custom"]:
            del self._rows[k]

        insert_at = self._custom_insert_index
        for k in [k for k in self._param_handles if k[0] == "custom"]:
            del self._param_handles[k]
        for t in self.tasks:
            self.cl.insertWidget(insert_at, self._make_custom_row(t))
            insert_at += 1
        self._lamp_cache.clear()
        self._sw_cache.clear()
        self._update_row_highlights()
        self.refresh_runtime()

    # ---------- 运行态同步（供 MainWindow._poll_ui 定时调用） ----------
    @staticmethod
    def _worst_or_active_lamp(keys: list[str]) -> str:
        # 优先级：有子项正在运行显示绿 > 异常红 > 排队黄 > 空闲灰
        for k in ("green", "red", "yellow"):
            if k in keys:
                return k
        return "gray"

    def refresh_runtime(self) -> None:
        # 注意：不要在这里用 ctx.is_task_on 反写 t["enabled"]！窗口初始化阶段 ctx._task_on 尚未从磁盘同步，
        # 反写会把刚从 tasks.json 加载的开关抹成 False。开关写入统一由 _on_custom_switch / set_task_enabled 维护。
        for sk, srow in self._sub_rows.items():
            on = bool(self._builtin_sub_on.get(sk, False))
            ref = ("builtin_sub", sk)
            sw = srow["sw"]
            if self._sw_cache.get(ref) != on:
                sw.blockSignals(True)
                sw.setChecked(on)
                sw.blockSignals(False)
                self._sw_cache[ref] = on
                sw.update()
            lamp_key = self.ctx.get_row_lamp_key("builtin", sk) if hasattr(self.ctx, "get_row_lamp_key") else "gray"
            if self._lamp_cache.get(ref) != lamp_key:
                color, tip = LAMP_COLORS.get(lamp_key, LAMP_COLORS["gray"])
                srow["lamp"].setStyleSheet(f"background:{color}; border-radius:7px; border:1px solid rgba(255,255,255,0.18);")
                srow["lamp"].setToolTip(tip)
                self._lamp_cache[ref] = lamp_key

        for ref, row in self._rows.items():
            kind, ident = ref
            if kind == "builtin":
                on = self._builtin_on.get(ident, False)
                bmeta = BUILTIN_MAP.get(ident, {})
                subs = bmeta.get("subtasks") or []
                if subs and hasattr(self.ctx, "get_row_lamp_key"):
                    sub_lamps = [self.ctx.get_row_lamp_key("builtin", s["key"]) for s in subs]
                    lamp_key = self._worst_or_active_lamp(sub_lamps)
                else:
                    lamp_key = self.ctx.get_row_lamp_key(kind, ident) if hasattr(self.ctx, "get_row_lamp_key") else "gray"
            else:
                on = bool(self.find_task(ident) and self.find_task(ident).get("enabled", False))
                if hasattr(self.ctx, "is_task_on"):
                    on = self.ctx.is_task_on(ident)
                lamp_key = self.ctx.get_row_lamp_key(kind, ident) if hasattr(self.ctx, "get_row_lamp_key") else "gray"

            sw = row["sw"]
            if self._sw_cache.get(ref) != on:
                sw.blockSignals(True)
                sw.setChecked(on)
                sw.blockSignals(False)
                self._sw_cache[ref] = on
                sw.update()

            if self._lamp_cache.get(ref) != lamp_key:
                color, tip = LAMP_COLORS.get(lamp_key, LAMP_COLORS["gray"])
                radius = 9 if row["lamp"].width() >= 16 else 7
                row["lamp"].setStyleSheet(f"background:{color}; border-radius:{radius}px; border:1px solid rgba(255,255,255,0.18);")
                row["lamp"].setToolTip(tip)
                self._lamp_cache[ref] = lamp_key

        if hasattr(self.ctx, "get_run_banner"):
            self.lbl_now.setText(self.ctx.get_run_banner())

    def showEvent(self, event) -> None:
        self.refresh_runtime()
        super().showEvent(event)
