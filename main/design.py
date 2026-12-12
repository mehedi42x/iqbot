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
    "██╗ ██████╗ ██████╗  ██████╗ ████████╗",
    "██║██╔═══██╗██╔══██╗██╔═══██╗╚══██╔══╝",
    "██║██║   ██║██████╔╝██║   ██║   ██║   ",
    "██║██║▄▄ ██║██╔══██╗██║   ██║   ██║   ",
    "██║╚██████╔╝██████╔╝╚██████╔╝   ██║   ",
    "╚═╝ ╚══▀▀═╝ ╚═════╝  ╚═════╝    ╚═╝   ",
]
_BANNER_NARROW = [
    "╔══════════════════════╗",
    "║  ◆  I Q B O T  ◆     ║",
    "╚══════════════════════╝",
]


def banner(width: Optional[int] = None, color: Optional[bool] = None) -> str:
    w = term_width(width)
    art = _BANNER_WIDE if w >= 44 else _BANNER_NARROW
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
    import re as _re
    for row in rows:
        plain = _fit(_re.sub(r"\033\[[0-9;]*m", "", row), inner)
        shown = row if len(plain) >= len(
            _re.sub(r"\033\[[0-9;]*m", "", row)) else plain
        lines.append(paint("│ ", accent, color=color) + shown
                     + " " * (inner - len(plain))
                     + paint(" │", accent, color=color))
    lines.append(paint("╰" + "─" * (width - 2) + "╯", accent, color=color))
    return "\n".join(lines)


def status_panel(*, account_mode: str = "PRACTICE", asset: str = "EURUSD",
                 trade_type: str = "digital", amount: float = 1.0,
                 balance: Optional[float] = None,
                 width: Optional[int] = None,
                 color: Optional[bool] = None) -> str:
    """Color-coded status: green PRACTICE / red REAL, LIVE ORDERS."""
    w = term_width(width)
    mode = account_mode.upper()
    badge = "LIVE ORDERS"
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
    if mode == "REAL":
        panel += "\n" + paint(_fit("  ⚠ REAL account + LIVE ORDERS — "
                                   "real money at risk", w),
                              BOLD, RED, color=color)
    return panel


def _money(amount: Optional[float], currency: str = "USD") -> str:
    if amount is None:
        return "unknown - not fetched"
    code = (currency or "USD").upper()
    if code == "USD":
        return f"${amount:,.2f} USD"
    return f"{amount:,.2f} {code}"


def _wrap(text: str, width: int) -> list[str]:
    """Word-wrap plain text to width (for long error reasons)."""
    words = text.split()
    if not words:
        return [""]
    lines, current = [], words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def account_card(*, connected: Optional[bool] = None,
                 connection_error: Optional[str] = None,
                 connection_label: Optional[str] = None,
                 account_mode: str = "PRACTICE",
                 balance: Optional[float] = None,
                 currency: str = "USD",
                 other_mode: Optional[str] = None,
                 other_balance: Optional[float] = None,
                 other_currency: str = "USD",
                 user_balance_id: Optional[object] = None,
                 strategy_display: str = "",
                 strategy_id: str = "",
                 asset: str = "EURUSD",
                 trade_type: str = "binary",
                 amount: float = 1.0,
                 duration_minutes: int = 1,
                 max_stake: float = 5.0,
                 max_open_trades: int = 1,
                 daily_loss_limit: float = 10.0,
                 max_trades_per_day: int = 20,
                 cooldown_seconds: int = 60,
                 enable_margin: bool = False,
                 kill_switch_active: Optional[bool] = None,
                 smart_mode: bool = False,
                 martingale: bool = False,
                 width: Optional[int] = None,
                 color: Optional[bool] = None) -> str:
    """Rich ACCOUNT DETAILS card shown at the top on startup.

    Presentation only: every value is passed in by main/main.py.
    No email/secrets are accepted as input or shown.
    """
    w = term_width(width)
    mode = (account_mode or "PRACTICE").upper()
    if connection_label:
        connection = connection_label
    elif connected:
        connection = "● Connected"
    elif connection_error:
        connection = "○ Not connected"
    else:
        connection = "○ Not connected"
    strategy_label = strategy_display or strategy_id or "(none)"
    def _row(label: str, value: str, code: str) -> str:
        return (paint(f"{label:<12}: ", DIM, color=color)
                + paint(value, BOLD, code, color=color))

    rows = [
        _row("Account", mode, GREEN if mode == "PRACTICE" else RED),
        _row("Balance", _money(balance, currency), GREEN),
        _row("Asset", f"{asset} ({trade_type})", CYAN),
        _row("Trade amount", f"${amount:.2f}", YELLOW),
        _row("Strategy", strategy_label, MAGENTA),
        _row("Expiry", f"{duration_minutes} min", BLUE),
        _row("Smart trade", "ON" if smart_mode else "OFF",
             GREEN if smart_mode else DIM),
        _row("Martingale", "ON" if martingale else "OFF",
             GREEN if martingale else DIM),
    ]
    if connection_error:
        rows.append(f"  ↳ {connection_error}")
    accent = GREEN if mode == "PRACTICE" else RED
    panel = _box("ACCOUNT DETAILS", rows, w, color, accent=accent)
    if mode == "REAL":
        panel += "\n" + paint(_fit("  ⚠ REAL account + LIVE ORDERS — "
                                   "real money at risk", w),
                              BOLD, RED, color=color)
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


def trade_placed_card(*, asset: str, direction: str, amount: float,
                      trade_type: str, trade_id: str,
                      payout_percent: Optional[float] = None,
                      width: Optional[int] = None,
                      color: Optional[bool] = None) -> str:
    w = term_width(width)
    arrow = "▲ HIGHER" if direction == "call" else "▼ LOWER"
    rows = [
        f"{asset}   {arrow}   ${amount:.2f}   {trade_type}",
        f"Trade ID : {trade_id}",
    ]
    if payout_percent:
        rows.append(f"Payout   : {payout_percent:.0f}%"
                    f"   win +${amount * payout_percent / 100:.2f}")
    return _box("● TRADE PLACED", rows, w, color, accent=CYAN)


def trade_result_card(*, asset: str, direction: str, amount: float,
                      result: str, profit: float,
                      payout_percent: Optional[float] = None,
                      balance: Optional[float] = None,
                      width: Optional[int] = None,
                      color: Optional[bool] = None) -> str:
    w = term_width(width)
    res = result.upper()
    accent = GREEN if res in ("WIN", "WON") else RED if res in (
        "LOSS", "LOST") else YELLOW
    icon = "✔" if res in ("WIN", "WON") else "✘" if res in (
        "LOSS", "LOST") else "="
    sign = "+" if profit >= 0 else "-"
    rows = [
        f"{asset}   {direction.upper()}   ${amount:.2f}",
        f"Result   : {icon} {res}      P/L: {sign}${abs(profit):.2f}",
    ]
    if payout_percent:
        rows.append(f"Payout   : {payout_percent:.0f}%")
    if balance is not None:
        rows.append(f"Balance  : ${balance:,.2f}")
    return _box("TRADE RESULT", rows, w, color, accent=accent)


def balance_line(amount: float, currency: str = "USD",
                 mode: str = "PRACTICE",
                 color: Optional[bool] = None) -> str:
    return paint(f"  💰 Balance: ${amount:,.2f} {currency} ({mode})",
                 BOLD, GREEN if mode == "PRACTICE" else RED, color=color)


def waiting_line(msg: str, color: Optional[bool] = None) -> str:
    return paint(f"  ◌ {msg}", DIM, color=color)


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


def live_trade_line(asset: str, direction: str, entry: float | None,
                    current: float | None, seconds_left: float,
                    time_text: str = "") -> str:
    """Live line, same format as result line, updated every second."""
    arrow = "▲" if direction == "call" else "▼"
    if entry is None or current is None:
        state = "loading..."
    else:
        diff = current - entry
        winning = diff > 0 if direction == "call" else diff < 0
        state = "WINNING" if winning else "LOSING" if diff != 0 else "FLAT"
        import time as _t
        dots = "." * (int(_t.time() * 2) % 3 + 1)
        state = f"{state}{dots}"
    if colors_enabled():
        acolor = GREEN if direction == "call" else RED
        scolor = GREEN if state.startswith("WINNING") else \
            RED if state.startswith("LOSING") else YELLOW
        return (f"{DIM}{time_text}{RESET} | {BOLD}{CYAN}{asset}{RESET} "
                f"{acolor}{arrow}{RESET} | {scolor}{state}{RESET}")
    return f"{time_text} | {asset} {arrow} | {state}"


def trade_box(asset: str, direction: str, trade_id: str,
              time_text: str, result: str | None = None,
              profit: float | None = None,
              balance: float | None = None) -> str:
    """One minimal box per trade: pair, id, time, call/put, result."""
    arrow = "▲ CALL" if direction == "call" else "▼ PUT"
    if result is None:
        state = "◌ loading..."
    elif result == "won":
        state = f"✔ WIN  +${profit or 0:.2f}"
    elif result == "lost":
        state = f"✘ LOSS  -${abs(profit or 0):.2f}"
    else:
        state = f"= {result.upper()}  ${profit or 0:+.2f}"
    lines = [f"{asset}   {arrow}", f"ID {trade_id}   {time_text}",
             state]
    if balance is not None:
        lines.append(f"Balance ${balance:,.2f}")
    width = max(len(x) for x in lines) + 2
    top = "╭" + "─" * width + "╮"
    bottom = "╰" + "─" * width + "╯"
    body = "\n".join("│ " + x.ljust(width - 1) + "│" for x in lines)
    return f"{top}\n{body}\n{bottom}"


def trade_line(time_text: str, asset: str, direction: str,
               profit: float | None = None,
               balance: float | None = None) -> str:
    """One clean line per trade. Green win, red loss."""
    arrow = "▲" if direction == "call" else "▼"
    if colors_enabled():
        acolor = GREEN if direction == "call" else RED
        arrow = f"{acolor}{arrow}{RESET}"
        asset = f"{BOLD}{CYAN}{asset}{RESET}"
        time_text = f"{DIM}{time_text}{RESET}"
    if profit is None:
        return f"{time_text} | {asset} {arrow} | {YELLOW}loading...{RESET}" if colors_enabled() else f"{time_text} | {asset} {arrow} | loading..."
    sign = "+" if profit > 0 else "-" if profit < 0 else ""
    amount = f"{sign}${abs(profit):.2f}"
    if colors_enabled():
        color = GREEN if profit > 0 else RED if profit < 0 else YELLOW
        amount = f"{color}{amount}{RESET}"
    bal = f" | ${balance:,.2f}" if balance is not None else ""
    return f"{time_text} | {asset} {arrow} | {amount}{bal}"


def animate_banner() -> None:
    """Animated opening banner (rich if available, ANSI fallback)."""
    if not colors_enabled():
        print(banner())
        return
    try:
        import time as _time
        from rich.console import Console
        from rich.panel import Panel
        from rich.text import Text
        console = Console()
        frames = ["IQBOT", "◆ IQBOT ◆", "◆◆ IQBOT ◆◆"]
        for frame in frames:
            console.print(Panel(Text(frame, justify="center",
                                     style="bold cyan"),
                                border_style="cyan"))
            _time.sleep(0.15)
    except Exception:
        print(banner())


class connecting:
    """Animated 'connecting' spinner, cleared when done."""
    def __enter__(self):
        self._stop = False
        if colors_enabled():
            import threading, time as _t
            def spin():
                frames = "◐◓◑◒"
                i = 0
                while not self._stop:
                    print(f"\r{frames[i % 4]} connecting...",
                          end="", flush=True)
                    i += 1
                    _t.sleep(0.12)
            self._thread = threading.Thread(target=spin, daemon=True)
            self._thread.start()
        return self
    def __exit__(self, *exc):
        self._stop = True
        thread = getattr(self, "_thread", None)
        if thread is not None:
            thread.join(timeout=1)  # no spinner frame after the clear
        if colors_enabled():
            print("\r" + " " * 24 + "\r", end="", flush=True)
        return False

