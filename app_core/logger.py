"""轻量日志：文件落盘 + 内存队列供 UI 定时拉取，避免跨线程直接操作控件。"""
from __future__ import annotations

import datetime as _dt
import queue
from pathlib import Path

from .config import LOG_DIR

_LOG_FILE = LOG_DIR / f"app_{_dt.date.today():%Y%m%d}.log"


def write_file(level: str, message: str) -> None:
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{ts}] [{level}] {message}\n"
    try:
        with _LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


class LogBus:
    """UI 与后台执行线程共用的日志总线。"""

    def __init__(self) -> None:
        self.queue: "queue.Queue[tuple[str, str]]" = queue.Queue(maxsize=2000)
        self.event_queue: "queue.Queue[dict]" = queue.Queue(maxsize=4000)

    def log(self, level: str, message: str) -> None:
        level = level.upper()
        write_file(level, message)
        try:
            self.queue.put_nowait((level, message))
        except queue.Full:
            # 队列满时丢弃最旧一条防止内存膨胀
            try:
                self.queue.get_nowait()
                self.queue.put_nowait((level, message))
            except Exception:
                pass

    def info(self, msg: str) -> None:
        self.log("INFO", msg)

    def warn(self, msg: str) -> None:
        self.log("WARN", msg)

    def error(self, msg: str) -> None:
        self.log("ERROR", msg)

    def success(self, msg: str) -> None:
        self.log("SUCCESS", msg)

    def drain(self, limit: int = 100) -> list[tuple[str, str]]:
        items: list[tuple[str, str]] = []
        for _ in range(limit):
            try:
                items.append(self.queue.get_nowait())
            except queue.Empty:
                break
        return items

    def publish_event(self, payload: dict, file_line: str | None = None) -> None:
        """发布结构化计时事件给 UI 树形耗时列表（可选同步写入日志文件）。"""
        if file_line:
            write_file("STEP_TIME", file_line)
        try:
            self.event_queue.put_nowait(payload)
        except queue.Full:
            try:
                self.event_queue.get_nowait()
                self.event_queue.put_nowait(payload)
            except Exception:
                pass

    def drain_events(self, limit: int = 100) -> list[dict]:
        out: list[dict] = []
        for _ in range(limit):
            try:
                out.append(self.event_queue.get_nowait())
            except queue.Empty:
                break
        return out


LOG_BUS = LogBus()
