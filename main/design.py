"""Unique Termux terminal design for iqbot. Presentation only.

No trading or network logic lives here.  Stdlib only, ANSI colors that
switch themselves off when output is not a TTY, NO_COLOR is set, or
TERM=dumb.  Layout adapts to narrow Termux screens (~40-80 columns).
"""
from __future__ import annotations

import os
import shutil
import sys
from typing import Iterable, Optional, Sequence

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[96m"
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
MAGENTA = "\033[95m"
BLUE = "\033[94m"
WHITE = "\033[97m"


def colors_enabled(stream=None) -> bool:
    stream = stream if stream is not None else sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def term_width(width: Optional[int] = None) -> int:
    if width:
        return max(32, width)
    return max(32, min(shutil.get_terminal_size((80, 24)).columns, 100))


def paint(text: str, *codes: str, color: Optional[bool] = None) -> str:
    if color is None:
        color = colors_enabled()
    if not color or not codes:
        return text
    return "".join(codes) + text + RESET


def _fit(text: str, width: int) -> str:
    """Truncate plain text to width (call before painting)."""
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


_BANNER_WIDE = [
    "  ___ ___  ____   ___ _____",
    " |_ _/ _ \\| __ ) / _ \\_   _|",
    "  | | | | |  _ \\| | | || |  ",
    "  | | |_| | |_) | |_| || |  ",
    " |___\\__\\_\\____/ \\___/ |_|  ",
]
_BANNER_NARROW = [
    "  ___ ___  ___  ___ _____",
    " |_ _/ _ \\| _ )/ _ \\_   _|",
    "  | | (_) | _ \\ (_) || | ",
    " |___\\__\\_\\___/\\___/ |_| ",
]


def banner(width: Optional[int] = None, color: Optional[bool] = None) -> str:
    w = term_width(width)
    art = _BANNER_WIDE if w >= 56 else _BANNER_NARROW
    lines = [paint(_fit(line, w), BOLD, CYAN, color=color) for line in art]
    tag = "IQ Option  •  Termux Auto Bot  •  PRACTICE-first"
    lines.append(paint(_fit("  " + tag, w), DIM, color=color))
    lines.append(paint("─" * w, MAGENTA, color=color))
    return "\n".join(lines)


def section(title: str, width: Optional[int] = None,
            color: Optional[bool] = None) -> str:
    w = term_width(width)
    head = f"◆ {title} "
    return paint(_fit(head + "─" * max(0, w - len(head)), w),
                 BOLD, BLUE, color=color)


def _box(title: str, rows: Sequence[str], width: int,
         color: Optional[bool], accent: str = CYAN) -> str:
    inner = width - 4
    top = "╭─ " + _fit(title, inner - 2) + " " + "─" * max(
        0, width - len(title) - 6) + "╮"
    lines = [paint(_fit(top, width), accent, color=color)]
    for row in rows:
        plain = _fit(row, inner)
        lines.append(paint("│ ", accent, color=color) + plain
                     + " " * (inner - len(plain))
                     + paint(" │", accent, color=color))
    lines.append(paint("╰" + "─" * (width - 2) + "╯", accent, color=color))
    return "\n".join(lines)


def status_panel(*, account_mode: str = "PRACTICE", asset: str = "EURUSD",
                 trade_type: str = "digital", amount: float = 1.0,
                 dry_run: bool = True, balance: Optional[float] = None,
                 width: Optional[int] = None,
                 color: Optional[bool] = None) -> str:
    """Color-coded status: green PRACTICE / red REAL, yellow dry-run."""
    w = term_width(width)
    mode = account_mode.upper()
    badge = "DRY-RUN (no order sent)" if dry_run else "LIVE ORDERS"
    rows = [
        f"Account : {mode}" + ("  ● safe demo" if mode == "PRACTICE"
                                else "  ● REAL MONEY"),
        f"Asset   : {asset}    Type: {trade_type}",
        f"Amount  : ${amount:.2f}    Mode: {badge}",
    ]
    if balance is not None:
        rows.append(f"Balance : ${balance:,.2f}")
    accent = GREEN if mode == "PRACTICE" else RED
    panel = _box("STATUS", rows, w, color, accent=accent)
    if dry_run:
        panel += "\n" + paint(_fit("  ⚠ dry-run ON — signals only, "
                                   "nothing is sent", w),
                              YELLOW, color=color)
    return panel


def menu(items: Sequence[str], width: Optional[int] = None,
         color: Optional[bool] = None) -> str:
    w = term_width(width)
    lines = [section("MENU", w, color)]
    for i, item in enumerate(items, 1):
        num = paint(f"  [{i}]", BOLD, CYAN, color=color)
        lines.append(num + " " + _fit(item, w - 7))
    lines.append(paint(_fit("  Type a number and press Enter", w),
                       DIM, color=color))
    return "\n".join(lines)


def success(msg: str, color: Optional[bool] = None) -> str:
    return paint("✔ " + msg, BOLD, GREEN, color=color)


def warning(msg: str, color: Optional[bool] = None) -> str:
    return paint("⚠ " + msg, YELLOW, color=color)


def error(msg: str, color: Optional[bool] = None) -> str:
    return paint("✘ " + msg, BOLD, RED, color=color)


def info(msg: str, color: Optional[bool] = None) -> str:
    return paint("ℹ " + msg, CYAN, color=color)


def trade_result_card(*, asset: str, direction: str, amount: float,
                      result: str, profit: float,
                      payout_percent: Optional[float] = None,
                      width: Optional[int] = None,
                      color: Optional[bool] = None) -> str:
    w = term_width(width)
    res = result.upper()
    accent = GREEN if res == "WIN" else RED if res == "LOSS" else YELLOW
    sign = "+" if profit >= 0 else "-"
    rows = [
        f"{asset}  {direction.upper()}  ${amount:.2f}",
        f"Result : {res}   P/L: {sign}${abs(profit):.2f}",
    ]
    if payout_percent:
        rows.append(f"Payout : {payout_percent:.0f}%")
    return _box("TRADE RESULT", rows, w, color, accent=accent)


def table(headers: Sequence[str], rows: Iterable[Sequence[object]],
          width: Optional[int] = None,
          color: Optional[bool] = None) -> str:
    w = term_width(width)
    str_rows = [[str(c) for c in row] for row in rows]
    cols = len(headers)
    col_w = [max(len(str(headers[i])),
                 *(len(r[i]) for r in str_rows)) if str_rows
             else len(str(headers[i])) for i in range(cols)]
    # Shrink widest columns until the table fits the screen.
    while sum(col_w) + 3 * (cols - 1) > w and max(col_w) > 4:
        col_w[col_w.index(max(col_w))] -= 1

    def fmt(cells: Sequence[str]) -> str:
        return "   ".join(_fit(c, col_w[i]).ljust(col_w[i])
                           for i, c in enumerate(cells))

    lines = [paint(fmt([str(h) for h in headers]), BOLD, CYAN, color=color),
             paint("─" * min(w, sum(col_w) + 3 * (cols - 1)),
                   DIM, color=color)]
    lines += [fmt(r) for r in str_rows]
    return "\n".join(lines)


_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def spinner_line(frame: int, label: str,
                 color: Optional[bool] = None) -> str:
    return paint(_SPINNER[frame % len(_SPINNER)] + " " + label,
                 CYAN, color=color)


def progress_bar(done: int, total: int, width: Optional[int] = None,
                 color: Optional[bool] = None) -> str:
    w = term_width(width)
    bar_w = max(10, w - 14)
    frac = 0.0 if total <= 0 else min(1.0, done / total)
    filled = int(bar_w * frac)
    bar = "█" * filled + "░" * (bar_w - filled)
    return paint(f"[{bar}] {done}/{total} {frac * 100:.0f}%",
                 GREEN, color=color)
