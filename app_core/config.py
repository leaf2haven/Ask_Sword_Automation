"""全局路径与配置读写（仅用标准库 json，保持轻量）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# PyInstaller 打包（frozen）时以 exe 所在目录为根目录，保证配置/宏/日志/教程文档与模板随程序持久保存（不丢在临时解压目录）
if getattr(sys, "frozen", False):
    ROOT_DIR = Path(sys.executable).resolve().parent
else:
    ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT_DIR / "config"
MACRO_DIR = ROOT_DIR / "macros"
TEMPLATE_DIR = ROOT_DIR / "templates"
LOG_DIR = ROOT_DIR / "logs"
SETTINGS_PATH = CONFIG_DIR / "settings.json"

for _d in (CONFIG_DIR, MACRO_DIR, TEMPLATE_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# 软件版本号：仅当用户明确要求更换版本时才修改（当前版本 1.0）
APP_VERSION = "1.0"

# 玩家修仙境界列表（供不同境界解锁不同功能按钮的后续适配使用）
PLAYER_REALMS = ["炼气", "筑基", "金丹", "元婴", "化神", "返虚", "合体", "大乘", "渡劫", "真仙期"]
DEFAULT_PLAYER_REALM = "大乘"  # 当前开发测试账号为大乘期
# 全局运行时变量：任何模块可通过 get_player_realm() 读取当前选择的境界
PLAYER_REALM = DEFAULT_PLAYER_REALM


def set_player_realm(realm: str) -> str:
    global PLAYER_REALM
    r = str(realm or "").strip()
    if r not in PLAYER_REALMS:
        r = DEFAULT_PLAYER_REALM
    PLAYER_REALM = r
    return PLAYER_REALM


def get_player_realm(settings: dict[str, Any] | None = None) -> str:
    """读取当前全局境界；传入 settings 时优先返回 settings 中合法值并同步全局变量。"""
    if settings is not None and isinstance(settings, dict) and "player_realm" in settings:
        return set_player_realm(settings.get("player_realm"))
    return PLAYER_REALM


DEFAULT_SETTINGS: dict[str, Any] = {
    # APP 自身窗口大小（首次打开默认较小尺寸）与外观/日志偏好
    "player_realm": DEFAULT_PLAYER_REALM,  # 玩家当前修仙境界（全局变量，供境界相关功能使用）
    "app_window_width": 960,
    "app_window_height": 680,
    "ui_theme": "light",               # 首次打开默认透白浅色主题
    "log_body_expanded": False,        # 首次打开日志窗口默认收起为小横条
    "auto_pop_log_on_run": True,       # 点击一键执行时默认自动弹出展开日志窗口
    # 窗口绑定与坐标
    "window_keyword": "问剑长生",
    "bound_hwnd": 0,                # 运行时优先匹配的句柄（仅本次有效，重启按关键词匹配）
    "auto_activate_window": True,   # 执行宏时自动将目标窗口置前
    "scale_with_window": True,      # 客户区尺寸变化时按比例缩放录制坐标
    # 拟人化与间隔
    "default_interval": 0.8,        # 新建点击步骤默认间隔(秒)
    "jitter_ratio": 0.2,            # 延时随机浮动比例 ±20%
    "move_duration": 0.18,          # 鼠标移动贝塞尔轨迹时长(秒)，0 为瞬移
    "hold_ms": 60,                  # 鼠标按下到抬起间隔(毫秒)
    "click_jitter_px": 2,           # 落点随机抖动半径(像素)
    # 纠错与回主界面
    "main_anchor_type": "coord",    # coord / template / none
    "main_anchor_x": 670,           # 默认回主界面客户区坐标（可在设置中改为模板匹配）
    "main_anchor_y": 920,
    "main_anchor_base_w": 1685,     # 对应主页底部导航栏大致位置（基于当前截图尺寸估算，请自行校准）
    "main_anchor_base_h": 977,
    "main_anchor_template": "",     # 模板文件名
    "popup_close_templates": [],    # 兜底关闭弹窗模板列表（用户自行加入库的模板名）
    # 热键
    "hotkey_stop": "F9",
    "hotkey_pause": "F12",
    "hotkey_record_stop": "F10",
}


def load_settings() -> dict[str, Any]:
    data = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_PATH.exists():
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                data.update(saved)
    except Exception:
        # 配置损坏时回退默认值，避免软件无法启动
        pass
    return data


def save_settings(settings: dict[str, Any]) -> None:
    SETTINGS_PATH.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def safe_template_name(filename: str) -> str:
    """校验模板文件名，防止路径穿越到 templates 目录之外。"""
    name = Path(str(filename)).name
    return name


def template_path(filename: str) -> Path | None:
    name = safe_template_name(filename)
    if not name:
        return None
    p = TEMPLATE_DIR / name
    return p if p.exists() else None
