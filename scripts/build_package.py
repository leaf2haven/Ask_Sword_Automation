"""一键构建 Windows 双击即用发布包（PyInstaller onedir + 干净模板/文档 + 空提醒 txt + zip）。

用法（在项目根目录执行）：
    .venv\\Scripts\\python.exe scripts\\build_package.py   （或仓库根目录 ../.venv/Scripts/python.exe scripts/build_package.py）
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

from app_core.config import APP_VERSION  # noqa: E402

APP_NAME = "剑行助手"
RELEASE_ZIP_NAME = f"JianXingHelper_v{APP_VERSION}_Windows_x64.zip"


def git_tracked_templates() -> list[str]:
    git_candidates = [
        "git",
        r"F:\Program Files (x86)\Git\cmd\git.exe",
    ]
    for g in git_candidates:
        try:
            p = subprocess.run(
                [g, "-c", "core.quotepath=false", "ls-files", "templates"],
                cwd=str(APP_DIR), capture_output=True, text=True, encoding="utf-8", check=True,
            )
            return [l.strip() for l in p.stdout.splitlines() if l.strip()]
        except Exception:
            continue
    raise RuntimeError("无法通过 git ls-files 获取干净模板清单")


def main() -> Path:
    dist_dir = APP_DIR / "dist"
    build_dir = APP_DIR / "build"
    app_out = dist_dir / APP_NAME

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onedir", "--windowed",
        "--name", APP_NAME,
        "--icon", str(APP_DIR / "app_core" / "ui" / "icons" / "app_icon.ico"),
        "--specpath", str(build_dir),
        "--paths", str(APP_DIR),
        "--collect-all", "rapidocr",
        "--collect-all", "onnxruntime",
        "--add-data", f"{APP_DIR / 'app_core' / 'ui' / 'assets'};app_core/ui/assets",
        "--add-data", f"{APP_DIR / 'app_core' / 'ui' / 'icons'};app_core/ui/icons",
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.QtWebEngineQuick",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtQuick3D",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.QtMultimedia",
        "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "PySide6.QtPdfWidgets",
        "--exclude-module", "PySide6.QtCharts",
        "--exclude-module", "PySide6.QtSql",
        str(APP_DIR / "run_app.py"),
    ]
    print("[BUILD] 执行 PyInstaller 打包…", flush=True)
    subprocess.run(cmd, cwd=str(APP_DIR), check=True)

    exe_path = app_out / f"{APP_NAME}.exe"
    if not exe_path.exists():
        raise RuntimeError(f"PyInstaller 未生成预期可执行文件：{exe_path}")

    # 清理旧的发布附带目录后拷入干净运行资源（仅 git 跟踪的小图标模板，绝无全屏参考图）
    for sub in ("templates", "docs", "config", "macros", "logs"):
        p = app_out / sub
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)

    for rel in git_tracked_templates():
        src = APP_DIR / rel
        dst = app_out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    print(f"[BUILD] 已拷入干净小模板 {len(git_tracked_templates())} 个")

    tutorial_src = APP_DIR / "docs" / "使用教程.md"
    if tutorial_src.exists():
        shutil.copy2(tutorial_src, app_out / "docs" / "使用教程.md")

    clean_settings = {
        "app_window_width": 960,
        "app_window_height": 680,
        "ui_theme": "light",
        "log_body_expanded": False,
        "auto_pop_log_on_run": True,
        "player_realm": "大乘",
    }
    (app_out / "config" / "settings.json").write_text(
        json.dumps(clean_settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 空提醒文档（标题即指引，内容为空）
    reminder = app_out / f"双击{APP_NAME}.exe运行程序.txt"
    reminder.write_bytes(b"")

    zip_path = dist_dir / RELEASE_ZIP_NAME
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(app_out.rglob("*")):
            arcname = f"{APP_NAME}/{p.relative_to(app_out).as_posix()}"
            if p.is_dir():
                if not any(p.iterdir()):
                    zf.writestr(arcname.rstrip("/") + "/", b"")
            else:
                zf.write(p, arcname)
    print(f"[BUILD] 发布压缩包已生成：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.1f} MB）", flush=True)
    return zip_path


if __name__ == "__main__":
    main()
