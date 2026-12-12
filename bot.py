#!/usr/bin/env python3
"""iqbot entry point — run this file.

    python bot.py            interactive Termux menu (TTY)
    python bot.py doctor     config check, no network, secrets masked
    python bot.py probe      capture redacted websocket frames
    python bot.py assets     live asset catalog (dynamic IDs/payouts)
    python bot.py balance    balances for the configured account mode
    python bot.py trade --direction call          one live manual order
    python bot.py auto --iterations 20            strategy auto loop

Layout: strategy/ holds only strategies; main/ holds all other logic
(main/main.py orchestration, main/design.py terminal design).
Orders are always live on the selected account. Default is PRACTICE
(demo money); REAL requires the double guard in
main/config.py. Credentials come from your local .env only — never
commit it (this repo may be public).
"""
from main.main import main

if __name__ == "__main__":
    raise SystemExit(main())
