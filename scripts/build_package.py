"""一键构建 Windows 双击即用发布包（PyInstaller onedir + 单一通用压缩包）。

发布压缩包同时内置 start_app.bat 与 剑行助手.exe 两种入口，附统一的启动提示 txt：
  - zip 文件名（中文命名）：剑行助手_V{PKG_TAG}.zip，其中 PKG_TAG = V大版本号 + 两位年 + 两位月日（如 V1.0270102）
    注意：仅压缩包与更新日志使用日期测试版名，代码内 APP_VERSION 保持大版本号（如 1.0）不动，避免触发老用户误更新提示。
  - 包内启动提示 txt：双击start_app.bat或剑行助手.exe运行程序.txt（附简明启动说明）

用法（在项目根目录执行）：
    ..\\.venv\\Scripts\\python.exe scripts\\build_package.py
"""
from __future__ import annotations

import datetime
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
# 测试包命名：大版本数字（APP_VERSION，如 1.0）+ 当年两位年（27）+ 两位月日（0102）→ V1.0270102
PKG_TAG = f"V{APP_VERSION}{datetime.date.today().strftime('%y%m%d')}"
ZIP_CN_NAME = f"剑行助手_{PKG_TAG}.zip"
REMINDER_TXT_NAME = "双击start_app.bat或剑行助手.exe运行程序.txt"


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


def write_packaged_bat(folder: Path) -> None:
    """写入打包版专用 start_app.bat：双击 bat 即调用同目录下的剑行助手.exe。

    必须用 GBK(ANSI 936) 编码写入中文路径，否则 Windows cmd 按默认代码页解析 UTF-8 中文路径会乱码找不到 exe。
    """
    bat_lines = [
        "@echo off",
        "cd /d \"%~dp0\"",
        "start \"\" \"%~dp0剑行助手.exe\"",
        "exit /b 0",
        "",
    ]
    (folder / "start_app.bat").write_bytes("\r\n".join(bat_lines).encode("gbk"))


def write_clean_settings(folder: Path) -> None:
    cfg_dir = folder / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    clean_settings = {
        "app_window_width": 960,
        "app_window_height": 680,
        "ui_theme": "light",
        "log_body_expanded": False,
        "auto_pop_log_on_run": True,
        "player_realm": "大乘",
    }
    (cfg_dir / "settings.json").write_text(
        json.dumps(clean_settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_reminder_txt(folder: Path) -> None:
    content = (
        "【剑行助手 启动说明】\r\n"
        "本压缩包内已包含完整运行环境，无需安装 Python。\r\n"
        "启动方式一（优先推荐）：直接双击本文件夹下的 start_app.bat 运行。\r\n"
        "启动方式二：也可以直接双击本文件夹下的 剑行助手.exe 运行。\r\n"
        "提示：请保持整个解压文件夹完整使用，不要单独把程序拖出文件夹。第一次打开若弹出 Windows 蓝色提示窗口，点击「更多信息」再点「仍要运行」即可。\r\n"
        "打开后点左下角「绑定游戏」，勾选任务后点「一键执行」，按 F9 或日志小窗顶部红色停止按钮可随时停止。\r\n"
    )
    (folder / REMINDER_TXT_NAME).write_bytes(content.encode("utf-8-sig"))


def pack_zip(src_folder: Path, zip_path: Path) -> Path:
    """把文件夹内容压入 zip（顶层统一为 剑行助手/），并写入统一的启动提示 txt。"""
    if zip_path.exists():
        zip_path.unlink()
    reminder_arc = f"{APP_NAME}/{REMINDER_TXT_NAME}"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(src_folder.rglob("*")):
            rel = p.relative_to(src_folder).as_posix()
            arcname = f"{APP_NAME}/{rel}"
            if p.is_dir():
                if not any(p.iterdir()):
                    zf.writestr(arcname.rstrip("/") + "/", b"")
            else:
                if p.name == REMINDER_TXT_NAME:
                    continue
                zf.write(p, arcname)
        zf.writestr(reminder_arc, (src_folder / REMINDER_TXT_NAME).read_bytes() if (src_folder / REMINDER_TXT_NAME).exists() else "".encode())
    print(f"[BUILD] 已生成：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.1f} MB）", flush=True)
    return zip_path


def main() -> list[Path]:
    work_dist = APP_DIR / "dist"
    build_dir = APP_DIR / "build"
    app_out = work_dist / APP_NAME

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

    for sub in ("templates", "docs", "config", "macros", "logs"):
        p = app_out / sub
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True, exist_ok=True)

    tracked = git_tracked_templates()
    for rel in tracked:
        src = APP_DIR / rel
        dst = app_out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    print(f"[BUILD] 已拷入干净小模板 {len(tracked)} 个")

    tutorial_src = APP_DIR / "docs" / "使用教程.md"
    if tutorial_src.exists():
        shutil.copy2(tutorial_src, app_out / "docs" / "使用教程.md")
    write_clean_settings(app_out)
    write_packaged_bat(app_out)
    write_reminder_txt(app_out)

    # 先把单一 zip 输出到 dist，再由发布流程原封不动拷入根目录 Release/（Release/ 与线上附件字节一致）
    work_dist.mkdir(parents=True, exist_ok=True)
    zip_path = pack_zip(app_out, work_dist / ZIP_CN_NAME)

    for old_zip in work_dist.glob("*.zip"):
        if old_zip != zip_path:
            old_zip.unlink()

    print(f"[BUILD] 单一打包压缩包已生成：{zip_path}", flush=True)
    return [zip_path]


if __name__ == "__main__":
    main()
