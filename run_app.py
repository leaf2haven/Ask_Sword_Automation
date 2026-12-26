"""剑行助手启动入口。

双击 start_app.bat 或运行本脚本即可打开桌面应用。
仅使用屏幕截图 + 图像/OCR 识别 + 标准模拟鼠标点击，无任何内存访问/注入。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 确保项目根目录在导入路径中
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    # 在创建任何 Qt 窗口前开启 DPI 感知，避免 Windows 缩放下截图与鼠标坐标错位
    from app_core.drivers.win32 import DPI_STATUS

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("剑行助手")
    app.setOrganizationName("JianXing")

    from app_core.ui.app import MainWindow

    win = MainWindow()
    win.show()
    print(f"[剑行助手] DPI 状态：{DPI_STATUS}")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
