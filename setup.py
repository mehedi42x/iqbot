#!/usr/bin/env python3
"""iqbot one-command installer.

Run from the repository root:

    python setup.py

It automatically:
  1. checks the Python version,
  2. on Termux, installs any missing system packages (git, nano,
     ca-certificates) with ``pkg``,
  3. makes sure pip exists and installs every Python package from
     ``requirements.txt`` (websocket-client, requests, ...),
  4. creates ``.env`` from ``.env.example`` if it does not exist yet
     (never overwrites an existing ``.env``),
  5. creates the ``logs/`` and ``data/`` folders,
  6. verifies the installed packages import and the bot code compiles.

Options:
    python setup.py --preview    show what would happen, change nothing
    python setup.py --check      verify only, install nothing
    python setup.py --skip-pkg   skip Termux system packages
    python setup.py --skip-pip   skip Python packages

No credentials are asked for or stored by this script. Put your IQ
Option email/password in the local ``.env`` yourself afterwards, and
never commit that file.
"""

from __future__ import annotations

import argparse
import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ROOT / "requirements.txt"
ENV_EXAMPLE = ROOT / ".env.example"
ENV_FILE = ROOT / ".env"

# Termux system packages the bot / user needs, mapped to the command
# that proves they are present. ca-certificates has no command, so it
# is always requested together with any other missing package.
TERMUX_PACKAGES = {
    "git": "git",
    "nano": "nano",
    "openssl-tool": "openssl",
}
TERMUX_ALWAYS_WITH_INSTALL = ["ca-certificates"]

# Python packages verified after installation: import name -> pip name.
VERIFY_IMPORTS = {
    "websocket": "websocket-client",
    "requests": "requests",
}

MIN_PYTHON = (3, 10)


def is_termux() -> bool:
    """True when running inside Termux on Android."""
    return bool(os.environ.get("TERMUX_VERSION")) or Path(
        "/data/data/com.termux"
    ).exists()


def log(message: str) -> None:
    print(f"[setup] {message}", flush=True)


def run(command: list[str], preview: bool = False) -> int:
    """Run a command, streaming its output. Returns the exit code."""
    log("$ " + " ".join(command))
    if preview:
        return 0
    return subprocess.call(command, cwd=ROOT)


def missing_termux_packages() -> list[str]:
    missing = [
        package
        for package, command in TERMUX_PACKAGES.items()
        if shutil.which(command) is None
    ]
    if missing:
        missing += [
            p for p in TERMUX_ALWAYS_WITH_INSTALL if p not in missing
        ]
    return missing


def install_termux_packages(preview: bool = False) -> bool:
    if not is_termux():
        log("Not Termux - skipping system packages.")
        return True
    missing = missing_termux_packages()
    if not missing:
        log("Termux system packages already present.")
        return True
    log(f"Installing Termux packages: {', '.join(missing)}")
    if run(["pkg", "update", "-y"], preview) != 0:
        log("WARNING: 'pkg update' failed; trying install anyway.")
    return run(["pkg", "install", "-y", *missing], preview) == 0


def pip_install(args: list[str], preview: bool = False) -> bool:
    """pip install with an externally-managed-environment fallback."""
    base = [sys.executable, "-m", "pip", "install", *args]
    if run(base, preview) == 0:
        return True
    if preview:
        return True
    log("Retrying with --break-system-packages ...")
    return run([*base, "--break-system-packages"], preview) == 0


def install_python_packages(preview: bool = False) -> bool:
    # Make sure pip itself exists.
    probe = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if probe.returncode != 0:
        log("pip not found - bootstrapping with ensurepip ...")
        if run([sys.executable, "-m", "ensurepip", "--upgrade"], preview) != 0:
            log("ERROR: could not bootstrap pip.")
            return False

    log("Upgrading pip ...")
    pip_install(["--upgrade", "pip"], preview)  # non-fatal if it fails

    if REQUIREMENTS.exists():
        log(f"Installing packages from {REQUIREMENTS.name} ...")
        if pip_install(["-r", str(REQUIREMENTS)], preview):
            return True
        log("requirements.txt install failed; trying packages one by one.")
    ok = True
    for pip_name in VERIFY_IMPORTS.values():
        if not pip_install([pip_name], preview):
            ok = False
    return ok


def ensure_env_file(preview: bool = False) -> None:
    if ENV_FILE.exists() and ENV_EXAMPLE.exists():
        # Merge in any NEW keys from .env.example (e.g. IQ_STRATEGY)
        # without touching existing values like email/password.
        existing = ENV_FILE.read_text(encoding="utf-8")
        have = {line.split("=", 1)[0].strip()
                for line in existing.splitlines()
                if "=" in line and not line.strip().startswith("#")}
        missing = [line for line in
                   ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
                   if "=" in line and not line.strip().startswith("#")
                   and line.split("=", 1)[0].strip() not in have]
        if missing:
            log(f".env exists - adding {len(missing)} new option(s): "
                + ", ".join(m.split("=", 1)[0] for m in missing))
            if not preview:
                with ENV_FILE.open("a", encoding="utf-8") as fh:
                    fh.write("\n# Added by setup.py (new options)\n")
                    fh.write("\n".join(missing) + "\n")
        else:
            log(".env already exists and is up to date.")
        return
    if not ENV_EXAMPLE.exists():
        log("WARNING: .env.example missing; cannot create .env.")
        return
    log("Creating .env from .env.example ...")
    if preview:
        return
    shutil.copyfile(ENV_EXAMPLE, ENV_FILE)
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass
    log("Edit .env and put your IQ_EMAIL / IQ_PASSWORD there (local only).")


def ensure_dirs(preview: bool = False) -> None:
    for name in ("logs", "data"):
        folder = ROOT / name
        if not folder.exists():
            log(f"Creating {name}/ folder ...")
            if not preview:
                folder.mkdir(parents=True, exist_ok=True)


def verify() -> bool:
    ok = True
    for import_name, pip_name in VERIFY_IMPORTS.items():
        try:
            importlib.import_module(import_name)
            log(f"OK: {pip_name} imports fine.")
        except ImportError:
            log(f"MISSING: {pip_name} (import {import_name}) not installed.")
            ok = False
    # Compile-check the bot code without running it.
    targets = [str(ROOT / "bot.py"), str(ROOT / "main"), str(ROOT / "strategy")]
    result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", *targets],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode == 0:
        log("OK: bot code compiles.")
    else:
        log("ERROR: bot code failed to compile.")
        ok = False
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install everything iqbot needs, automatically."
    )
    parser.add_argument("--preview", action="store_true",
                        help="show what would happen, change nothing")
    parser.add_argument("--check", action="store_true",
                        help="verify only, install nothing")
    parser.add_argument("--skip-pkg", action="store_true",
                        help="skip Termux system packages")
    parser.add_argument("--skip-pip", action="store_true",
                        help="skip Python packages")
    args = parser.parse_args(argv)

    print("=" * 56)
    print("  iqbot setup - installing everything automatically")
    print("=" * 56)

    if sys.version_info < MIN_PYTHON:
        log(
            f"ERROR: Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ required, "
            f"you have {sys.version.split()[0]}."
        )
        if is_termux():
            log("Run: pkg install -y python   then: python setup.py")
        return 1
    log(f"Python {sys.version.split()[0]} OK.")

    if args.check:
        return 0 if verify() else 1

    success = True
    if not args.skip_pkg:
        success = install_termux_packages(args.preview) and success
    if not args.skip_pip:
        success = install_python_packages(args.preview) and success
    ensure_env_file(args.preview)
    ensure_dirs(args.preview)

    if args.preview:
        log("Preview finished - nothing was changed.")
        return 0

    if not verify():
        success = False

    print("=" * 56)
    if success:
        log("Setup complete!")
        log("Next steps:")
        log("  1. nano .env        (put IQ_EMAIL / IQ_PASSWORD, PRACTICE)")
        log("  2. python bot.py doctor")
        log("  3. python bot.py probe --seconds 60")
        log("  4. python bot.py    (interactive menu)")
    else:
        log("Setup finished with problems - see messages above.")
        log("Fix the errors and run: python setup.py")
    print("=" * 56)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
