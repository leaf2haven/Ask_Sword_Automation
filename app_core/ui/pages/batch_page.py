"""大功能二：批量执行（分组 + 组内宏 两层队列，无嵌套卡片，大列表大按钮）。"""
from __future__ import annotations

import json
import uuid

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtWidgets import QAbstractItemView, QInputDialog

from ...engine.models import list_if_rule_names, list_macro_names
from ..theme import PALETTES
from ..widgets import EdgeDrawer, STICKER_SMALL_SIZE, sep, sticker_label, sub, title

ROLE_UID = Qt.ItemDataRole.UserRole
ROLE_KIND = Qt.ItemDataRole.UserRole + 1


def _uid() -> str:
    return uuid.uuid4().hex[:10]


class _QueueTree(QTreeWidget):
    """拖拽结束后把完整树结构回调给页面，由数据模型统一接管；支持 Delete 键快捷删除。"""

    def __init__(self, on_dropped, on_delete_key=None, parent=None) -> None:
        super().__init__(parent)
        self._on_dropped = on_dropped
        self._on_delete_key = on_delete_key

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        self._on_dropped()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete and self._on_delete_key is not None:
            self._on_delete_key()
            event.accept()
            return
        super().keyPressEvent(event)


class BatchPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.groups: list[dict] = []
        self._rebuilding = False

        from ...config import ROOT_DIR
        self._plan_path = ROOT_DIR / "config" / "batch_plan.json"

        self._ui_mode = getattr(ctx, "_ui_theme", "dark") if getattr(ctx, "_ui_theme", "dark") in ("dark", "light") else "dark"
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(20)

        # ===== 左：宏选择库 + 分组列表框（圆角卡片） =====
        left = QWidget()
        left.setMinimumWidth(0)
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(left)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(16, 14, 16, 14)
        ll.setSpacing(8)
        l_title_row = QHBoxLayout()
        l_title_row.setContentsMargins(0, 0, 0, 0)
        l_title_row.addWidget(title("① 选择宏 / IF 事件"))
        l_title_row.addWidget(sticker_label("沉迷玉柬.png", STICKER_SMALL_SIZE))
        l_title_row.addStretch(1)
        ll.addLayout(l_title_row)
        tip = QLabel("蓝色【IF】项是封装好的条件规则事件，与普通宏一样可直接加入分组执行：")
        tip.setObjectName("mutedLabel")
        tip.setWordWrap(True)
        tip.setMinimumWidth(0)
        tip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ll.addWidget(tip)

        frow = QHBoxLayout()
        frow.setSpacing(6)
        frow.addWidget(QLabel("筛选:"))
        self.cb_lib_filter = QComboBox()
        self.cb_lib_filter.addItem("全部（宏 + IF 事件）", userData="all")
        self.cb_lib_filter.addItem("只看普通宏", userData="macro")
        self.cb_lib_filter.addItem("只看 IF 事件", userData="if")
        self.cb_lib_filter.setMinimumContentsLength(8)
        self.cb_lib_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_lib_filter.currentIndexChanged.connect(self.reload_library)
        frow.addWidget(self.cb_lib_filter, 1)
        ll.addLayout(frow)

        self.lib_list = QListWidget()
        self.lib_list.setMinimumWidth(0)
        self.lib_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lib_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lib_list.itemDoubleClicked.connect(lambda _it: self.add_checked())
        ll.addWidget(self.lib_list, 3)

        # 分组列表框：集中展示当前有哪些分组、每组宏数与循环次数，点击即选中为当前目标组
        self.lbl_group_list_cap = QLabel("分组列表（点击切换「当前组」，双击重命名）")
        self.lbl_group_list_cap.setObjectName("mutedLabel")
        self.lbl_group_list_cap.setStyleSheet("font-weight:bold; background:transparent;")
        ll.addWidget(self.lbl_group_list_cap)
        self.group_list = QListWidget()
        self.group_list.setObjectName("batchGroupList")
        self.group_list.setMinimumWidth(0)
        self.group_list.setMinimumHeight(86)
        self.group_list.setMaximumHeight(158)
        self.group_list.setToolTip("显示全部分组情况；单击某组即在右侧队列中选中该组，点「把勾选的宏加入当前组」即加入该组")
        self.group_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.group_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.group_list.itemClicked.connect(self._on_group_list_item_clicked)
        self.group_list.itemDoubleClicked.connect(lambda _it: self.rename_group())
        ll.addWidget(self.group_list, 2)

        b_add = QPushButton("把勾选的宏加入当前组 ↓")
        b_add.setProperty("role", "primary")
        b_add.setMinimumHeight(40)
        b_add.setStyleSheet("font-size:14px; font-weight:bold;")
        b_add.clicked.connect(self.add_checked)
        ll.addWidget(b_add)

        b_del_lib = QPushButton("从队列移除勾选项 ✕")
        b_del_lib.setMinimumHeight(34)
        b_del_lib.setStyleSheet("font-size:13px; font-weight:bold;")
        b_del_lib.setToolTip("把左栏勾选的所有宏 /【IF】事件从右侧执行队列中全部移除（只移出队列，不删除你的宏文件）")
        b_del_lib.clicked.connect(self.remove_checked_from_queue)
        ll.addWidget(b_del_lib)

        b_ref = QPushButton("刷新宏列表")
        b_ref.clicked.connect(self.reload_library)
        ll.addWidget(b_ref)
        root.addWidget(left, 2)

        # ===== 右：分组与执行队列（圆角卡片 + 右缘参数抽屉） =====
        right = QWidget()
        right.setMinimumWidth(0)
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(right)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.setSpacing(10)
        rl.addWidget(title("② 分组与执行顺序"))
        tip2 = QLabel("先跑第 1 组再跑后面的组。蓝色大行为分组，下方为组内宏，可拖拽排序；循环与参数在右边栏小箭头里：")
        tip2.setObjectName("mutedLabel")
        tip2.setWordWrap(True)
        tip2.setMinimumWidth(0)
        tip2.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        rl.addWidget(tip2)

        self.tree = _QueueTree(self._after_drag, on_delete_key=self.remove_item)
        self.tree.setMinimumWidth(0)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_menu)
        self.tree.setColumnCount(1)
        self.tree.setHeaderLabels(["执行分组  /  组内宏顺序"])
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.tree.setDragDropOverwriteMode(False)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.itemSelectionChanged.connect(self._sync_boxes)
        rl.addWidget(self.tree, 1)

        # 主卡片只保留最核心的运行控制按钮，参数按钮统一放进右缘抽屉
        run_row = QHBoxLayout()
        run_row.setSpacing(10)
        b_run = QPushButton("▶ 开始批量执行")
        b_run.setProperty("role", "primary")
        b_run.setMinimumHeight(44)
        b_run.setStyleSheet("font-size:15px; font-weight:bold;")
        b_run.clicked.connect(lambda: self.run(False))
        b_dry = QPushButton("试运行（不动鼠标）")
        b_dry.setMinimumHeight(44)
        b_dry.clicked.connect(lambda: self.run(True))
        b_stop = QPushButton("停止 (F9)")
        b_stop.setProperty("role", "danger")
        b_stop.setMinimumHeight(44)
        b_stop.clicked.connect(self.ctx.stop_run)
        run_row.addWidget(b_run, 2)
        run_row.addWidget(b_dry, 1)
        run_row.addWidget(b_stop)
        rl.addLayout(run_row)

        self.status_label = QLabel("当前队列未运行")
        self.status_label.setMinimumWidth(0)
        rl.addWidget(self.status_label)

        # ===== 右缘抽屉参数面板：整齐分块收纳全部组管理/顺序/循环参数 =====
        params = QWidget()
        params.setMinimumWidth(0)
        pl = QVBoxLayout(params)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(8)
        p_sub_row = QHBoxLayout()
        p_sub_row.addWidget(sub("分组管理"))
        p_sub_row.addWidget(sticker_label("女王驾到.png", STICKER_SMALL_SIZE))
        p_sub_row.addStretch(1)
        pl.addLayout(p_sub_row)
        grow = QGridLayout()
        grow.setSpacing(6)
        for idx, (label, fn) in enumerate((
            ("新建组", self.new_group),
            ("重命名组", self.rename_group),
            ("删除选中组", self.delete_selected_group),
            ("清空队列", self.clear_queue),
        )):
            b = QPushButton(label)
            b.clicked.connect(fn)
            grow.addWidget(b, idx // 2, idx % 2)
        pl.addLayout(grow)
        pl.addWidget(sep())

        pl.addWidget(sub("顺序调整"))
        brow = QGridLayout()
        brow.setSpacing(6)
        b_up = QPushButton("上移")
        b_up.clicked.connect(lambda: self.move_item(-1))
        b_dn = QPushButton("下移")
        b_dn.clicked.connect(lambda: self.move_item(1))
        b_rm = QPushButton("删除选中项")
        b_rm.setToolTip("把当前选中的宏、IF 事件或整组从执行队列中删除（Delete 键也可删除；不删除磁盘上的宏文件）")
        b_rm.clicked.connect(self.remove_item)
        brow.addWidget(b_up, 0, 0)
        brow.addWidget(b_dn, 0, 1)
        brow.addWidget(b_rm, 1, 0, 1, 2)
        pl.addLayout(brow)
        tip_drag = QLabel("支持拖拽排序、Delete 键或右键删除")
        tip_drag.setObjectName("mutedLabel")
        tip_drag.setWordWrap(True)
        pl.addWidget(tip_drag)
        pl.addWidget(sep())

        pl.addWidget(sub("循环与执行参数"))
        # 2×2 网格：每格内部「标签在上、输入框在下」，窄宽度也不挤
        grid2 = QGridLayout()
        grid2.setSpacing(8)

        def _cell(title_txt: str, widget: QWidget, tip_txt: str) -> QWidget:
            box = QWidget()
            box.setMinimumWidth(0)
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(3)
            lb = QLabel(title_txt)
            lb.setObjectName("mutedLabel")
            lb.setToolTip(tip_txt)
            v.addWidget(lb)
            widget.setToolTip(tip_txt)
            widget.setMinimumWidth(0)
            v.addWidget(widget)
            return box

        self.sp_repeat = QSpinBox(minimum=1, maximum=999, value=1)
        self.sp_repeat.valueChanged.connect(self._change_repeat)
        self.sp_grepeat = QSpinBox(minimum=1, maximum=999, value=1)
        self.sp_grepeat.valueChanged.connect(self._change_grepeat)
        self.sp_between = QDoubleSpinBox(minimum=0.0, maximum=120.0, value=1.0, singleStep=0.5)
        self.sp_loop = QSpinBox(minimum=1, maximum=999, value=1)
        for _sp in (self.sp_repeat, self.sp_grepeat, self.sp_between, self.sp_loop):
            _sp.setMinimumWidth(64)
            _sp.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        grid2.addWidget(_cell("本项重复", self.sp_repeat, "选中组内某个宏时，设置该宏一次连续执行的次数"), 0, 0)
        grid2.addWidget(_cell("本组循环", self.sp_grepeat, "当前这一整组宏整体重复执行多少轮再进入下一组"), 0, 1)
        grid2.addWidget(_cell("宏间隔(s)", self.sp_between, "宏与宏之间停顿的秒数"), 1, 0)
        grid2.addWidget(_cell("队列循环", self.sp_loop, "整个队列（所有分组）整体循环多少次"), 1, 1)
        pl.addLayout(grid2)

        self.cb_group_enabled = QCheckBox("启用该组")
        self.cb_group_enabled.setChecked(True)
        self.cb_group_enabled.toggled.connect(self._toggle_group_enabled)
        pl.addWidget(self.cb_group_enabled)
        self.cb_continue = QCheckBox("失败后继续下一个")
        self.cb_continue.setToolTip("某个宏失败后继续执行下一个")
        self.cb_continue.setChecked(True)
        pl.addWidget(self.cb_continue)
        pl.addStretch(1)

        self.drawer = EdgeDrawer(right, params, drawer_width=318, label="参数设置", initially_open=False)
        root.addWidget(self.drawer, 3)
        self.apply_theme(self._ui_mode)
        self.reload_library()
        self._load_plan()
        self._refresh_tree()

    # ---------- 兼容旧接口：batch_items 平铺视图 ----------
    @property
    def batch_items(self) -> list[dict]:
        return [it for g in self.groups for it in g.get("items", [])]

    @batch_items.setter
    def batch_items(self, items: list[dict]) -> None:
        items = [self._norm_item(x) for x in (items or [])]
        self.groups = [self._new_group("分组 1", items)] if items else []
        if hasattr(self, "tree"):
            self._refresh_tree()

    # ---------- 数据模型工具 ----------
    @staticmethod
    def _norm_item(d: dict) -> dict:
        return {
            "_uid": str(d.get("_uid") or _uid()),
            "name": str(d.get("name", "")),
            "repeat": max(1, int(d.get("repeat", 1) or 1)),
            "enabled": bool(d.get("enabled", True)),
        }

    def _new_group(self, name: str, items: list | None = None) -> dict:
        return {
            "_uid": _uid(),
            "name": name,
            "enabled": True,
            "repeat": 1,
            "items": [self._norm_item(x) for x in (items or [])],
        }

    def _unique_group_name(self, base: str) -> str:
        base = (base or "分组").strip()
        existing = {g["name"] for g in self.groups}
        if base not in existing:
            return base
        i = 2
        while f"{base} ({i})" in existing:
            i += 1
        return f"{base} ({i})"

    def _clean_groups(self) -> list[dict]:
        return [
            {
                "name": g["name"],
                "enabled": bool(g.get("enabled", True)),
                "repeat": max(1, int(g.get("repeat", 1))),
                "items": [
                    {"name": it["name"], "repeat": max(1, int(it.get("repeat", 1))), "enabled": bool(it.get("enabled", True))}
                    for it in g.get("items", [])
                ],
            }
            for g in self.groups
        ]

    # ---------- 库与入队 ----------
    def reload_library(self, *args) -> None:
        if not hasattr(self, "lib_list"):
            return
        checked = set()
        for i in range(self.lib_list.count()):
            li = self.lib_list.item(i)
            if li.checkState() == Qt.CheckState.Checked:
                real = li.data(Qt.ItemDataRole.UserRole) or li.text()
                checked.add(real)
        self._if_names = set(list_if_rule_names())
        mode = self.cb_lib_filter.currentData() if hasattr(self, "cb_lib_filter") else "all"
        self.lib_list.blockSignals(True)
        self.lib_list.clear()
        for n in list_macro_names():
            is_if = n in self._if_names
            if mode == "if" and not is_if:
                continue
            if mode == "macro" and is_if:
                continue
            it = QListWidgetItem(f"【IF】{n}" if is_if else n)
            it.setData(Qt.ItemDataRole.UserRole, n)
            if is_if:
                p = PALETTES.get(getattr(self, "_ui_mode", "dark"), PALETTES["dark"])
                it.setForeground(QColor(p["accent"]))
                it.setToolTip(f"IF 规则事件：{n}（可独立加入队列执行，执行时自动判定条件走 IF/ELSE）")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in checked else Qt.CheckState.Unchecked)
            self.lib_list.addItem(it)
        self.lib_list.blockSignals(False)

    def _target_group(self) -> dict | None:
        """当前选中的组（选中宏时取其所在组）；若无选中则取最后一个组，都没有则自动建第 1 组。"""
        kind, g, _it, _w = self._selected_target()
        if kind is not None and g is not None:
            return g
        if self.groups:
            return self.groups[-1]
        ng = self._new_group(self._unique_group_name("分组 1"))
        self.groups.append(ng)
        return ng

    def add_checked(self) -> None:
        names = [
            str(self.lib_list.item(i).data(Qt.ItemDataRole.UserRole) or self.lib_list.item(i).text())
            for i in range(self.lib_list.count()) if self.lib_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not names and self.lib_list.currentItem() is not None:
            cur = self.lib_list.currentItem()
            names = [str(cur.data(Qt.ItemDataRole.UserRole) or cur.text())]
        if not names:
            self.ctx.log("WARN", "请先勾选要加入队列的宏或 IF 事件")
            return
        g = self._target_group()
        for n in names:
            self.add_macro_to_queue(n, repeat=1, save=False, group=g)
        self._save_plan()
        self.ctx.log("INFO", f"已把 {len(names)} 个宏加入分组「{g['name']}」")

    def add_macro_to_queue(self, name: str, repeat: int = 1, save: bool = True, group: dict | None = None) -> None:
        g = group or self._target_group()
        it = self._norm_item({"name": name, "repeat": max(1, int(repeat)), "enabled": True})
        g["items"].append(it)
        self._refresh_tree(it["_uid"])
        if save:
            self._save_plan()

    # ---------- 树刷新与选择同步 ----------
    def _selected_target(self):
        sel = self.tree.selectedItems()
        if not sel:
            return None, None, None, None
        w = sel[0]
        kind = w.data(0, ROLE_KIND)
        uid = w.data(0, ROLE_UID)
        if kind == "group":
            g = next((x for x in self.groups if x["_uid"] == uid), None)
            return ("group", g, None, w) if g is not None else (None, None, None, None)
        for g in self.groups:
            for it in g["items"]:
                if it["_uid"] == uid:
                    return "item", g, it, w
        return None, None, None, None

    def _refresh_tree(self, select_uid: str | None = None) -> None:
        self._if_names = set(list_if_rule_names())
        self._rebuilding = True
        cur_uid = select_uid
        if cur_uid is None:
            _k, _g, _i, w = self._selected_target()
            if w is not None:
                cur_uid = w.data(0, ROLE_UID)
        p = PALETTES.get(getattr(self, "_ui_mode", "dark"), PALETTES["dark"])
        self.tree.blockSignals(True)
        self.tree.clear()
        for gi, g in enumerate(self.groups):
            rep = int(g.get("repeat", 1))
            en = bool(g.get("enabled", True))
            g_txt = f"{g['name']}    ｜  {len(g['items'])} 个宏" + (f" · 循环 {rep} 次" if rep > 1 else "") + ("" if en else "   ［本组已停用］")
            gw = QTreeWidgetItem([g_txt])
            gw.setData(0, ROLE_UID, g["_uid"])
            gw.setData(0, ROLE_KIND, "group")
            f = QFont()
            f.setPointSize(11)
            f.setBold(True)
            gw.setFont(0, f)
            gw.setForeground(0, QColor(p["accent"] if en else p["muted"]))
            gw.setBackground(0, QColor(p["card_alt"]))
            gw.setSizeHint(0, QSize(max(200, gw.sizeHint(0).width()), 36))
            self.tree.addTopLevelItem(gw)

            for ii, it in enumerate(g["items"]):
                irep = int(it.get("repeat", 1))
                ien = bool(it.get("enabled", True))
                is_if = it["name"] in getattr(self, "_if_names", set())
                tag = "【IF】" if is_if else ""
                txt = f"      {ii + 1}.  {tag}{it['name']}" + (f"    （重复 {irep} 次）" if irep > 1 else "") + ("" if ien else "  ［已停用］")
                cw = QTreeWidgetItem([txt])
                cw.setData(0, ROLE_UID, it["_uid"])
                cw.setData(0, ROLE_KIND, "item")
                cw.setForeground(0, QColor(p["accent"] if (is_if and ien) else (p["text"] if ien else p["muted"])))
                cw.setSizeHint(0, QSize(max(200, cw.sizeHint(0).width()), 34))
                gw.addChild(cw)
        self.tree.expandAll()
        self.tree.blockSignals(False)
        self._rebuilding = False
        self._refresh_group_list()

        # 恢复选中项：优先指定 uid，其次原选中 uid，最后默认选第 1 组
        target_w = self._find_widget_by_uid(cur_uid) if cur_uid else None
        if target_w is None and self.tree.topLevelItemCount() > 0:
            target_w = self.tree.topLevelItem(0)
        if target_w is not None:
            self.tree.setCurrentItem(target_w)
        self._sync_boxes()

    def _find_widget_by_uid(self, uid: str):
        for i in range(self.tree.topLevelItemCount()):
            gw = self.tree.topLevelItem(i)
            if gw.data(0, ROLE_UID) == uid:
                return gw
            for j in range(gw.childCount()):
                cw = gw.child(j)
                if cw.data(0, ROLE_UID) == uid:
                    return cw
        return None

    def _sync_boxes(self, *args) -> None:
        kind, _g, it, _w = self._selected_target()
        has = kind is not None
        self._rebuilding = True
        self.sp_repeat.setEnabled(kind == "item")
        if kind == "item" and it is not None:
            self.sp_repeat.setValue(int(it.get("repeat", 1)))
        self.sp_grepeat.setEnabled(has)
        self.cb_group_enabled.setEnabled(has)
        if has and _g is not None:
            self.sp_grepeat.setValue(int(_g.get("repeat", 1)))
            self.cb_group_enabled.setChecked(bool(_g.get("enabled", True)))
        # 同步左侧分组列表框选中态到当前组
        if hasattr(self, "group_list") and _g is not None:
            self.group_list.blockSignals(True)
            for row in range(self.group_list.count()):
                if self.group_list.item(row).data(ROLE_UID) == _g.get("_uid"):
                    self.group_list.setCurrentRow(row)
                    break
            self.group_list.blockSignals(False)
        self._rebuilding = False

    def _refresh_group_list(self) -> None:
        if not hasattr(self, "group_list"):
            return
        p = PALETTES.get(getattr(self, "_ui_mode", "dark"), PALETTES["dark"])
        _k, cur_g, _it, _w = self._selected_target() if hasattr(self, "tree") else (None, None, None, None)
        cur_uid = cur_g.get("_uid") if cur_g is not None else None
        self.group_list.blockSignals(True)
        self.group_list.clear()
        sel_row = -1
        for i, g in enumerate(self.groups):
            rep = int(g.get("repeat", 1))
            en = bool(g.get("enabled", True))
            txt = f"{i + 1}. {g['name']}（{len(g.get('items', []))} 项" + (f" · 循环{rep}" if rep > 1 else "") + ("）" if en else " · 停用）")
            li = QListWidgetItem(txt)
            li.setData(ROLE_UID, g["_uid"])
            li.setForeground(QColor(p["text"] if en else p["muted"]))
            li.setToolTip(f"分组：{g['name']}\n宏数量：{len(g.get('items', []))}，循环：{rep} 次，状态：{'启用' if en else '停用'}\n单击选中为当前目标组")
            self.group_list.addItem(li)
            if cur_uid is not None and g["_uid"] == cur_uid:
                sel_row = i
        self.group_list.blockSignals(False)
        if sel_row >= 0:
            self.group_list.setCurrentRow(sel_row)
        self.lbl_group_list_cap.setText(f"分组列表（共 {len(self.groups)} 组，点击切换「当前组」）")

    def _on_group_list_item_clicked(self, item: QListWidgetItem) -> None:
        uid = item.data(ROLE_UID)
        tw = self._find_widget_by_uid(uid)
        if tw is not None:
            self.tree.setCurrentItem(tw)
            self.tree.scrollToItem(tw)
            self._sync_boxes()

    def apply_theme(self, mode: str) -> None:
        self._ui_mode = mode if mode in ("dark", "light") else "dark"
        p = PALETTES[self._ui_mode]
        if hasattr(self, "status_label"):
            self.status_label.setStyleSheet(f"font-size:14px; font-weight:bold; color:{p['accent']}; background:transparent;")
        if hasattr(self, "tree"):
            self._refresh_tree()

    def _change_repeat(self, val: int) -> None:
        if self._rebuilding:
            return
        _k, _g, it, _w = self._selected_target()
        if it is not None:
            it["repeat"] = max(1, int(val))
            self._refresh_tree(it["_uid"])
            self._save_plan()

    def _change_grepeat(self, val: int) -> None:
        if self._rebuilding:
            return
        _k, g, _it, _w = self._selected_target()
        if g is not None:
            g["repeat"] = max(1, int(val))
            self._refresh_tree(g["_uid"])
            self._save_plan()

    def _toggle_group_enabled(self, checked: bool) -> None:
        if self._rebuilding:
            return
        _k, g, _it, _w = self._selected_target()
        if g is not None:
            g["enabled"] = bool(checked)
            self._refresh_tree(g["_uid"])
            self._save_plan()

    # ---------- 组与项操作 ----------
    def new_group(self) -> dict:
        g = self._new_group(self._unique_group_name(f"分组 {len(self.groups) + 1}"))
        self.groups.append(g)
        self._refresh_tree(g["_uid"])
        self._save_plan()
        self.ctx.log("INFO", f"已新建分组「{g['name']}」，现在勾选左侧宏点「把勾选的宏加入当前组」即可")
        return g

    def rename_group(self) -> None:
        _k, g, _it, _w = self._selected_target()
        if g is None:
            self.ctx.log("WARN", "请先选中一个分组再重命名")
            return
        name, ok = QInputDialog.getText(self, "重命名分组", "分组名称：", text=g["name"])
        if ok and name.strip():
            g["name"] = name.strip()
            self._refresh_tree(g["_uid"])
            self._save_plan()

    def delete_selected_group(self) -> None:
        _k, g, _it, _w = self._selected_target()
        if g is not None and g in self.groups:
            self.groups.remove(g)
            self._refresh_tree()
            self._save_plan()

    def move_item(self, d: int) -> None:
        kind, g, it, _w = self._selected_target()
        if g is None:
            return
        if kind == "group":
            r = self.groups.index(g)
            nr = r + d
            if 0 <= r < len(self.groups) and 0 <= nr < len(self.groups):
                self.groups[r], self.groups[nr] = self.groups[nr], self.groups[r]
                self._refresh_tree(g["_uid"])
                self._save_plan()
        elif it is not None:
            arr = g["items"]
            r = arr.index(it)
            nr = r + d
            if 0 <= r < len(arr) and 0 <= nr < len(arr):
                arr[r], arr[nr] = arr[nr], arr[r]
                self._refresh_tree(it["_uid"])
                self._save_plan()

    def remove_item(self) -> None:
        kind, g, it, _w = self._selected_target()
        if kind == "group" and g is not None:
            self.delete_selected_group()
        elif kind == "item" and g is not None and it in g["items"]:
            removed_name = it["name"]
            g["items"].remove(it)
            self._refresh_tree(g["_uid"])
            self._save_plan()
            self.ctx.log("INFO", f"已从执行队列删除「{removed_name}」（只移出队列，宏/规则文件保留未删）")

    def clear_queue(self) -> None:
        self.groups = []
        self._refresh_tree()
        self._save_plan()

    def remove_checked_from_queue(self) -> int:
        """左库删除入口：把左栏勾选的宏 /【IF】事件从执行队列所有分组中移除。"""
        names = [
            str(self.lib_list.item(i).data(Qt.ItemDataRole.UserRole) or self.lib_list.item(i).text())
            for i in range(self.lib_list.count()) if self.lib_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not names:
            self.ctx.log("WARN", "请先在左侧勾选要从队列移除的宏或【IF】事件（勾选不会删除文件，只移出队列）")
            return 0
        names_set = set(names)
        removed = 0
        for g in self.groups:
            before = len(g["items"])
            g["items"] = [it for it in g["items"] if it["name"] not in names_set]
            removed += before - len(g["items"])
        self._refresh_tree()
        self._save_plan()
        if removed:
            self.ctx.log("SUCCESS", f"已从执行队列移除 {removed} 个勾选项（只移出队列，未删除你的宏文件）")
        else:
            self.ctx.log("WARN", "当前执行队列里没有找到这些勾选项")
        return removed

    def _show_tree_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is not None:
            self.tree.setCurrentItem(item)
        kind, _g, _it, _w = self._selected_target()
        m = QMenu(self)
        act_del = m.addAction("删除选中项（移出队列）")
        act_del.triggered.connect(self.remove_item)
        m.addSeparator()
        act_new = m.addAction("新建分组")
        act_new.triggered.connect(self.new_group)
        if kind is not None and _g is not None:
            act_ren = m.addAction("重命名分组")
            act_ren.triggered.connect(self.rename_group)
            act_tog = m.addAction("启用/停用该组")
            def _toggle_g():
                _g["enabled"] = not bool(_g.get("enabled", True))
                self._refresh_tree(_g["_uid"])
                self._save_plan()
            act_tog.triggered.connect(_toggle_g)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # ---------- 拖拽后从树重建模型 ----------
    def _after_drag(self, *args) -> None:
        if self._rebuilding:
            return
        _k, _g, _it, w_sel = self._selected_target()
        keep_uid = w_sel.data(0, ROLE_UID) if w_sel is not None else None

        old_groups = {g["_uid"]: g for g in self.groups}
        old_items = {it["_uid"]: it for g in self.groups for it in g["items"]}
        claimed_items: set[str] = set()

        def _collect_children(w_parent, into_list):
            for j in range(w_parent.childCount()):
                cw = w_parent.child(j)
                kind = cw.data(0, ROLE_KIND)
                uid = cw.data(0, ROLE_UID)
                if kind == "item" and uid in old_items and uid not in claimed_items:
                    into_list.append(old_items[uid])
                    claimed_items.add(uid)
                elif kind == "group":
                    # 拖入组内的子组直接展开并入当前组，避免产生三级嵌套
                    _collect_children(cw, into_list)

        new_groups: list[dict] = []
        orphan_uids: list[str] = []
        for i in range(self.tree.topLevelItemCount()):
            tw = self.tree.topLevelItem(i)
            kind = tw.data(0, ROLE_KIND)
            uid = tw.data(0, ROLE_UID)
            if kind == "group":
                src = old_groups.get(uid)
                g = self._new_group(src["name"] if src else f"分组 {i + 1}")
                if src is not None:
                    g["enabled"] = bool(src.get("enabled", True))
                    g["repeat"] = int(src.get("repeat", 1))
                _collect_children(tw, g["items"])
                new_groups.append(g)
            else:
                # 宏被拖到最外层时收集 uid，最后统一归入独立分组，保持两层结构稳定
                uid_list: list[str] = []
                _collect_children_items_single(tw, uid_list)
                orphan_uids.extend(uid_list)

        clean_orphan_uids = [u for u in orphan_uids if u in old_items and u not in claimed_items]
        if clean_orphan_uids:
            ng = self._new_group(self._unique_group_name("未分组宏"))
            ng["items"] = [old_items[u] for u in clean_orphan_uids]
            for it in ng["items"]:
                claimed_items.add(it["_uid"])
            new_groups.append(ng)

        # 兜底：若因拖拽导致模型丢失任何宏（不应发生），补回最后一个组
        lost = [it for uid, it in old_items.items() if uid not in claimed_items]
        if lost:
            if new_groups:
                new_groups[-1]["items"].extend(lost)
            else:
                ng = self._new_group("分组 1")
                ng["items"] = lost
                new_groups.append(ng)

        self.groups = new_groups
        self._refresh_tree(keep_uid)
        self._save_plan()

    # ---------- 队列持久化（只写 config/batch_plan.json，不动宏文件）----------
    def _save_plan(self) -> None:
        try:
            self._plan_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 2,
                "groups": self._clean_groups(),
                # 同时保留平铺 items 字段，兼容外部只读旧格式
                "items": [
                    {"name": it["name"], "repeat": it["repeat"], "enabled": it["enabled"]}
                    for g in self._clean_groups() for it in g["items"]
                ],
            }
            self._plan_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            self.ctx.log("WARN", f"保存批量队列失败：{e}")

    def _load_plan(self) -> None:
        try:
            if self._plan_path.exists():
                data = json.loads(self._plan_path.read_text(encoding="utf-8"))
                if isinstance(data.get("groups"), list):
                    self.groups = []
                    for gi, gd in enumerate(data["groups"]):
                        if not isinstance(gd, dict):
                            continue
                        g = self._new_group(str(gd.get("name") or f"分组 {gi + 1}"), gd.get("items", []))
                        g["enabled"] = bool(gd.get("enabled", True))
                        g["repeat"] = max(1, int(gd.get("repeat", 1) or 1))
                        self.groups.append(g)
                elif isinstance(data.get("items"), list):
                    # 兼容旧版平铺队列：自动归入第 1 组
                    items = [self._norm_item(x) for x in data["items"] if isinstance(x, dict) and x.get("name")]
                    self.groups = [self._new_group("分组 1", items)] if items else []
        except Exception:
            self.groups = []

    def run(self, dry_run: bool) -> None:
        enabled_groups = [g for g in self.groups if g.get("enabled", True) and any(it.get("enabled", True) for it in g["items"])]
        if not enabled_groups:
            self.ctx.log("WARN", "没有已启用且非空的分组，请先新建分组并加入宏")
            return
        self.ctx.start_batch(
            None, dry_run=dry_run, loop_count=self.sp_loop.value(),
            between_delay_s=self.sp_between.value(), continue_on_error=self.cb_continue.isChecked(),
            groups=self._clean_groups(),
        )

    def showEvent(self, event) -> None:
        self.reload_library()
        super().showEvent(event)


def _collect_children_items_single(tw, out_uids: list) -> None:
    uid = tw.data(0, ROLE_UID)
    if tw.data(0, ROLE_KIND) == "item" and uid:
        out_uids.append(uid)
    for j in range(tw.childCount()):
        _collect_children_items_single(tw.child(j), out_uids)
