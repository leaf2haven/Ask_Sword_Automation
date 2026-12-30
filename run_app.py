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


def _run_self_test() -> int:
    """离线打包自检入口（`剑行助手.exe --self-test`）：验证内置 OCR 模型与 UI 资源在打包环境中可正常加载。"""
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from PIL import Image, ImageDraw, ImageFont

    app = QApplication(sys.argv)
    from app_core.config import ROOT_DIR, TEMPLATE_DIR
    from app_core.vision.ocr import OCR_SERVICE
    from app_core.ui.widgets import load_app_icon, sticker_pixmap, STICKER_DIR, ASSETS_DIR, ICON_DIR

    assert not load_app_icon().isNull(), "app icon load failed"
    assert (STICKER_DIR / "乖巧.png").exists() and not sticker_pixmap("乖巧.png", 64, 64).isNull(), "sticker asset missing"
    assert (ASSETS_DIR / "donation_qr.png").exists(), "donation asset missing"
    assert (ICON_DIR / "app_icon.ico").exists(), "ico file missing"
    assert (TEMPLATE_DIR / "返回图标1.png").exists(), "template files missing next to exe"

    # 渲染一张含中文与数字的小图跑真实 RapidOCR 推理，确认模型文件已随包分发且 onnxruntime 可用
    im = Image.new("RGB", (360, 90), (255, 255, 255))
    draw = ImageDraw.Draw(im)
    font = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 36)
    draw.text((16, 20), "剑行 123", font=font, fill=(0, 0, 0))
    bgr = np.array(im)[:, :, ::-1].copy()
    items = OCR_SERVICE.recognize(bgr)
    texts = "".join(getattr(x, "text", "") for x in items)
    assert items, f"OCR returned no text in frozen package"
    if sys.stdout is not None:
        print(f"[SELF-TEST] OK root={ROOT_DIR} ocr={texts!r}", flush=True)
    app.quit()
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return _run_self_test()
    # 在创建任何 Qt 窗口前开启 DPI 感知，避免 Windows 缩放下截图与鼠标坐标错位
    from app_core.drivers.win32 import DPI_STATUS

    # 设置 Windows 应用用户模型 ID，保证任务栏显示自定义图标而不是 Python 默认图标
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("leaf2haven.AskSwordHelper")
    except Exception:
        pass

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("剑行助手")
    app.setOrganizationName("JianXing")

    from app_core.ui.app import MainWindow
    from app_core.ui.widgets import load_app_icon

    app.setWindowIcon(load_app_icon())
    win = MainWindow()
    win.show()
    if sys.stdout is not None:
        print(f"[剑行助手] DPI 状态：{DPI_STATUS}", flush=True)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
