"""一键构建 Windows 双击即用发布包（PyInstaller onedir + 两个中文启动方式压缩包）。

输出到项目根目录下的 `Release/` 文件夹（该目录已加入 .gitignore，不进入代码仓库；供本地测试与上传 GitHub Releases 使用）：
  - 剑行助手_v1.0_双击exe启动.zip   （内含提醒文件「双击剑行助手.exe运行程序.txt」）
  - 剑行助手_v1.0_双击bat启动.zip   （内含可启动 exe 的 GBK 编码 start_app.bat 与「双击start_app.bat运行程序.txt」）

用法（在项目根目录执行）：
    ..\\.venv\\Scripts\\python.exe scripts\\build_package.py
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
ZIP_EXE_NAME = f"剑行助手_v{APP_VERSION}_双击exe启动.zip"
ZIP_BAT_NAME = f"剑行助手_v{APP_VERSION}_双击bat启动.zip"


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


def pack_zip(src_folder: Path, zip_path: Path, extra_txt_name: str) -> Path:
    """把文件夹内容压入 zip（顶层统一为 剑行助手/），并写入指定的 0 字节空提醒 txt。"""
    if zip_path.exists():
        zip_path.unlink()
    reminder_arc = f"{APP_NAME}/{extra_txt_name}"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(src_folder.rglob("*")):
            rel = p.relative_to(src_folder).as_posix()
            arcname = f"{APP_NAME}/{rel}"
            if p.is_dir():
                if not any(p.iterdir()):
                    zf.writestr(arcname.rstrip("/") + "/", b"")
            else:
                if p.name == extra_txt_name:
                    continue
                zf.write(p, arcname)
        # 空提醒文件（0 字节，标题即指引）
        zf.writestr(reminder_arc, b"")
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

    # 根目录 Release 文件夹：放两份 zip + 两份已解压好可立即双击测试的文件夹（移动/替换旧内容）
    release_dir = APP_DIR / "Release"
    release_dir.mkdir(parents=True, exist_ok=True)
    for old in release_dir.iterdir():
        if old.is_dir():
            shutil.rmtree(old)
        else:
            old.unlink()

    # 本地直接测试用：两份解压好的内容（exe 版与 bat 版共享同一可执行资源，提醒 txt 各自不同）
    test_exe = release_dir / "测试_双击exe启动"
    test_bat = release_dir / "测试_双击bat启动"
    shutil.copytree(app_out, test_exe)
    shutil.copytree(app_out, test_bat)
    (test_exe / "双击剑行助手.exe运行程序.txt").write_bytes(b"")
    (test_bat / "双击start_app.bat运行程序.txt").write_bytes(b"")

    zip_exe = pack_zip(test_exe, release_dir / ZIP_EXE_NAME, "双击剑行助手.exe运行程序.txt")
    zip_bat = pack_zip(test_bat, release_dir / ZIP_BAT_NAME, "双击start_app.bat运行程序.txt")

    # 清理 dist 下旧的英文 zip（如有），保持发布文件统一集中在 Release 文件夹
    for old_zip in work_dist.glob("*.zip"):
        old_zip.unlink()

    print(f"[BUILD] 全部 Release 测试产物已放在：{release_dir}", flush=True)
    return [zip_exe, zip_bat]


if __name__ == "__main__":
    main()
