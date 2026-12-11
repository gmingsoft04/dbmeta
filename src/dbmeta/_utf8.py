"""
dbmeta._utf8 — 统一 UTF-8 标准流输出

Windows 控制台默认代码页为 cp936(GBK):
  - 打印 ▶(U+25B6) 等非 GBK 字符会抛 UnicodeEncodeError 打断进程
  - stdout/stderr 被重定向到文件时, 内容也会按 GBK 落盘, 与 Linux 不一致

use_utf8_stdio() 把控制台代码页切到 65001 并把 stdout/stderr 重配为 UTF-8,
使 CLI / Web 在所有平台上的输出编码一致 (幂等, 可在多个入口重复调用)。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable

_APPLIED = False


def _set_windows_console_cp() -> None:
    """把 Windows 控制台输入/输出代码页切到 UTF-8; 非 Windows 或无控制台时静默跳过。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:  # 无常量控制台 (重定向/服务/被禁用) 时忽略
        pass


def use_utf8_stdio(streams: Iterable[object] | None = None) -> None:
    """把标准输出/错误统一切到 UTF-8 (幂等)。

    参数:
        streams: 仅测试用 (默认 sys.stdout / sys.stderr)。
    """
    global _APPLIED
    if streams is None:
        if _APPLIED:
            return
        _APPLIED = True
        _set_windows_console_cp()
        streams = (sys.stdout, sys.stderr)
    for stream in streams:
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:  # 某些包装流没有 reconfigure
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
