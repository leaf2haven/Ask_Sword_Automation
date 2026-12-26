"""宏任务与步骤数据模型（纯 dataclass + JSON）。

向后兼容承诺：
- 旧版宏 JSON 的所有字段原样读取，未知字段在内存读写时也会完整保留（_extra），绝不丢失。
- 新增 if_else / run_macro 步骤字段均为带默认值的末尾可选字段，不影响旧宏加载与运行。
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..config import MACRO_DIR

STEP_TYPES = ("click", "wait", "verify", "key", "if_else", "run_macro")

STEP_TYPE_LABELS = {
    "click": "鼠标点击",
    "wait": "固定等待",
    "verify": "视觉校验",
    "key": "键盘按键",
    "if_else": "IF分支",
    "run_macro": "调用宏",
}

ON_ERROR_LABELS = {
    "goto_main": "回主界面后从头重试",
    "close_popups": "清理兜底弹窗后重试该步",
    "ignore": "跳过该步继续执行",
    "stop": "立即停止全部运行",
}


@dataclass
class Step:
    # ---- 旧字段保持顺序与默认值不变 ----
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    type: str = "click"
    enabled: bool = True
    x: int = 0
    y: int = 0
    base_w: int = 0
    base_h: int = 0
    interval: float = 0.8
    template: str = ""
    use_template: bool = False
    require_template: bool = False
    search_radius: int = 180
    threshold: float = 0.85
    verify_mode: str = "image"
    target_text: str = ""
    timeout_s: float = 4.0
    key_name: str = "esc"
    note: str = ""
    # ---- 新增字段（仅追加在末尾，默认空值不影响旧数据）----
    cond_type: str = "ocr_text"          # if_else 条件类型: ocr_text / image
    cond_keyword: str = ""               # OCR 条件关键词（逗号/顿号分隔多个词）
    cond_match_all: bool = False         # True=全部词都出现才成立；False=任意一个词出现即成立
    cond_roi: list = field(default_factory=list)  # 可选 OCR 搜索区域 [x, y, w, h]，空为全客户区
    macro_name: str = ""                 # run_macro 类型：要调用的已保存宏名称
    then_steps: list["Step"] = field(default_factory=list)  # if_else 条件成立时执行
    else_steps: list["Step"] = field(default_factory=list)  # if_else 条件不成立时执行
    _extra: dict = field(default_factory=dict, repr=False, compare=False)
    # ---- IF 命中自动点击追加字段（末尾追加，默认 False 不影响旧规则）----
    cond_auto_click: bool = False          # IF 识别命中后立即自动点击识别到的目标中心
    cond_click_offset_x: int = 0           # 自动点击相对命中中心的横向偏移（像素）
    cond_click_offset_y: int = 0           # 自动点击相对命中中心的纵向偏移（像素）
    cond_click_all: bool = False           # True=一次把所有命中目标都点一遍；False=只点第一个命中目标

    def to_dict(self) -> dict:
        d = dict(self._extra)
        for f in self.__dataclass_fields__.values():
            if f.name != "_extra":
                d[f.name] = getattr(self, f.name)
        d["then_steps"] = [s.to_dict() if isinstance(s, Step) else dict(s) for s in self.then_steps]
        d["else_steps"] = [s.to_dict() if isinstance(s, Step) else dict(s) for s in self.else_steps]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Step":
        known = {f.name for f in cls.__dataclass_fields__.values()} - {"_extra"}
        kwargs = {k: v for k, v in d.items() if k in known}
        extra = {k: v for k, v in d.items() if k not in known}
        s = cls(**kwargs)
        s._extra = extra
        s.then_steps = [cls.from_dict(x) for x in (d.get("then_steps") or []) if isinstance(x, dict)]
        s.else_steps = [cls.from_dict(x) for x in (d.get("else_steps") or []) if isinstance(x, dict)]
        if s.type not in STEP_TYPES:
            s.type = "click"
        if s.cond_type not in ("ocr_text", "image"):
            s.cond_type = "ocr_text"
        try:
            s.interval = max(0.05, float(s.interval))
        except Exception:
            s.interval = 0.8
        try:
            s.threshold = min(0.99, max(0.3, float(s.threshold)))
        except Exception:
            s.threshold = 0.85
        try:
            s.timeout_s = max(0.2, float(s.timeout_s))
        except Exception:
            s.timeout_s = 4.0
        return s

    def _branch_brief(self, steps: list["Step"], empty_txt: str = "跳过") -> str:
        if not steps:
            return empty_txt
        if len(steps) == 1 and steps[0].type == "run_macro":
            return f"执行宏「{steps[0].macro_name}」"
        return f"{len(steps)}个子步骤"

    def describe(self) -> str:
        if self.type == "click":
            base = f"点击 ({self.x}, {self.y})"
            if self.use_template and self.template:
                mode = "严格找图" if self.require_template else "找图纠偏"
                base += f" · {mode}[{self.template}]"
            return base
        if self.type == "wait":
            return f"等待 {self.interval:.2f} 秒"
        if self.type == "verify":
            if self.verify_mode == "ocr_text":
                return f"校验文字出现：「{self.target_text}」"
            return f"校验图像出现：{self.template or '(未选图)'}"
        if self.type == "key":
            return f"按键：{self.key_name.upper()}"
        if self.type == "if_else":
            if self.cond_type == "image":
                cond_txt = f"图[{self.template or '未选'}]"
            else:
                join_txt = "且" if self.cond_match_all else "任一"
                cond_txt = f"OCR[{self.cond_keyword}]({join_txt})"
            th = self._branch_brief(self.then_steps)
            el = self._branch_brief(self.else_steps)
            auto_txt = "＋自动点命中处 " if self.cond_auto_click else ""
            return f"IF {cond_txt} → {auto_txt}{th} ｜ 否则 → {el}"
        if self.type == "run_macro":
            return f"调用宏「{self.macro_name}」"
        return self.type


@dataclass
class MacroTask:
    name: str = "未命名宏"
    steps: list[Step] = field(default_factory=list)
    start_delay_s: float = 3.0
    max_duration_s: float = 180.0
    step_retries: int = 1
    on_error: str = "goto_main"
    max_task_retries: int = 2
    remark: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "steps": [s.to_dict() for s in self.steps],
            "start_delay_s": self.start_delay_s,
            "max_duration_s": self.max_duration_s,
            "step_retries": self.step_retries,
            "on_error": self.on_error,
            "max_task_retries": self.max_task_retries,
            "remark": self.remark,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MacroTask":
        t = cls(
            name=str(d.get("name", "未命名宏")),
            steps=[Step.from_dict(sd) for sd in d.get("steps", []) if isinstance(sd, dict)],
            start_delay_s=float(d.get("start_delay_s", 3.0)),
            max_duration_s=float(d.get("max_duration_s", 180.0)),
            step_retries=max(0, int(d.get("step_retries", 1))),
            on_error=str(d.get("on_error", "goto_main")),
            max_task_retries=max(0, int(d.get("max_task_retries", 2))),
            remark=str(d.get("remark", "")),
        )
        if t.on_error not in ON_ERROR_LABELS:
            t.on_error = "goto_main"
        return t

    def file_path(self, directory: Path | None = None) -> Path:
        directory = directory or MACRO_DIR
        safe = re.sub(r'[\\/:*?"<>|\s]+', "_", self.name).strip("_") or "macro"
        return directory / f"{safe}.json"


def list_macro_files() -> list[Path]:
    return sorted(MACRO_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)


def load_macro_from_file(path: Path) -> MacroTask:
    data = json.loads(path.read_text(encoding="utf-8"))
    task = MacroTask.from_dict(data)
    if path.stem and task.name == "未命名宏":
        task.name = path.stem
    return task


def list_macro_names() -> list[str]:
    names: list[str] = []
    for p in list_macro_files():
        try:
            t = load_macro_from_file(p)
            if t.name not in names:
                names.append(t.name)
        except Exception:
            continue
    return sorted(names)


def find_macro_by_name(name: str) -> MacroTask | None:
    """按名称只读加载已保存宏（优先精确匹配宏 name，其次匹配文件名 stem）。"""
    name = (name or "").strip()
    if not name:
        return None
    by_stem: MacroTask | None = None
    for p in list_macro_files():
        try:
            t = load_macro_from_file(p)
        except Exception:
            continue
        if t.name == name:
            return t
        if p.stem == name and by_stem is None:
            by_stem = t
    return by_stem


def save_macro(task: MacroTask) -> Path:
    p = task.file_path()
    p.write_text(json.dumps(task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def list_if_rules() -> list[MacroTask]:
    """只读列出所有包含 IF/ELSE 步骤的已保存规则事件（每个 JSON 文件只读取一次）。"""
    out: list[MacroTask] = []
    for p in list_macro_files():
        try:
            t = load_macro_from_file(p)
        except Exception:
            continue
        if any(s.type == "if_else" for s in t.steps):
            out.append(t)
    return sorted(out, key=lambda t: t.name)


def list_if_rule_names() -> list[str]:
    """只读返回所有已保存 IF 规则事件的名称列表（可直接作为宏名加入批量队列）。"""
    names: list[str] = []
    for t in list_if_rules():
        if t.name not in names:
            names.append(t.name)
    return sorted(names)


def find_if_rule_file(name: str) -> Path | None:
    """按规则名定位对应的 IF 规则 JSON 文件（只读查找；非 IF 规则文件不返回）。"""
    name = (name or "").strip()
    if not name:
        return None
    by_stem: Path | None = None
    for p in list_macro_files():
        try:
            t = load_macro_from_file(p)
        except Exception:
            continue
        if not any(s.type == "if_else" for s in t.steps):
            continue
        if t.name == name:
            return p
        if p.stem == name and by_stem is None:
            by_stem = p
    return by_stem


def delete_if_rule_file(name: str) -> Path:
    """显式删除指定的 IF 规则文件（仅在用户在界面点删除并弹窗确认后调用）。

    安全限制：若该文件不是包含 if_else 步骤的规则文件，拒绝删除，绝不误删普通宏。
    """
    p = find_if_rule_file(name)
    if p is None or not p.exists():
        raise FileNotFoundError(f"未找到 IF 规则文件：{name}")
    t = load_macro_from_file(p)
    if not any(s.type == "if_else" for s in t.steps):
        raise ValueError(f"文件「{p.name}」不是 IF/ELSE 规则，已拒绝删除以保护普通宏")
    p.unlink()
    return p
