"""
config.py — User preferences for the oh-my-wrist daemon.

Preferences are stored in ~/.oh-my-wrist/config.json.  All fields have
sensible defaults so the file does not need to exist before first use.

Schema
------
{
  "haptic_enabled": true,
  "quiet_start": "22:00",
  "quiet_end": "08:00",
  "connection_id": 0,
  "approval_enabled": true,
  "approval_timeout_s": 60
}

``approval_enabled`` / ``approval_timeout_s`` control approving Claude Code
permission requests from the watch (see :mod:`ohm.approval`).  After the
timeout the request falls back to Claude Code's normal terminal prompt.

Quiet-hours logic
-----------------
If ``quiet_start`` and ``quiet_end`` define a window that spans midnight
(e.g. 22:00 → 08:00) the check wraps correctly.  If they are equal the
quiet window is treated as disabled (never quiet).
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

CONFIG_DIR = Path.home() / ".oh-my-wrist"
CONFIG_PATH = CONFIG_DIR / "config.json"

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

_DEFAULTS: dict = {
    "haptic_enabled": True,
    "quiet_start": "22:00",
    "quiet_end": "08:00",
    "connection_id": 0,
    "approval_enabled": True,
    "approval_timeout_s": 60,
}

# The installed PermissionRequest hook has a fixed Claude Code timeout
# (see install._APPROVE_HOOK_TIMEOUT_S); the daemon wait must end before it.
APPROVAL_TIMEOUT_MIN_S = 5
APPROVAL_TIMEOUT_MAX_S = 110


def _ensure_private_config_dir() -> None:
    """Create the config directory with user-only permissions where supported."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(CONFIG_DIR, 0o700)


def _chmod_private_file(path: Path | str) -> None:
    """Best-effort user-only file permissions on POSIX platforms."""
    if os.name == "posix":
        os.chmod(path, 0o600)


def _coerce_connection_id(value: object) -> int:
    """Return a valid 0..255 connection ID, falling back to the default."""
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _DEFAULTS["connection_id"]
    if 0 <= n <= 255:
        return n
    return _DEFAULTS["connection_id"]


def _coerce_approval_timeout(value: object) -> int:
    """Return an approval timeout clamped to the supported range."""
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return _DEFAULTS["approval_timeout_s"]
    return max(APPROVAL_TIMEOUT_MIN_S, min(APPROVAL_TIMEOUT_MAX_S, n))


# ---------------------------------------------------------------------------
# Config dataclass-like object
# ---------------------------------------------------------------------------


class Config:
    """Loaded configuration with typed accessors."""

    def __init__(self, data: dict) -> None:
        self.haptic_enabled: bool = bool(
            data.get("haptic_enabled", _DEFAULTS["haptic_enabled"])
        )
        self.quiet_start: str = str(data.get("quiet_start", _DEFAULTS["quiet_start"]))
        self.quiet_end: str = str(data.get("quiet_end", _DEFAULTS["quiet_end"]))
        self.connection_id: int = _coerce_connection_id(
            data.get("connection_id", _DEFAULTS["connection_id"])
        )
        self.approval_enabled: bool = bool(
            data.get("approval_enabled", _DEFAULTS["approval_enabled"])
        )
        self.approval_timeout_s: int = _coerce_approval_timeout(
            data.get("approval_timeout_s", _DEFAULTS["approval_timeout_s"])
        )

    # ------------------------------------------------------------------
    # Quiet-hours helpers
    # ------------------------------------------------------------------

    def _parse_time(self, hhmm: str) -> dtime:
        """Parse an 'HH:MM' string into a :class:`datetime.time` object."""
        try:
            h, m = hhmm.split(":")
            return dtime(int(h), int(m))
        except (ValueError, AttributeError):
            return dtime(0, 0)

    def is_quiet(self, now: Optional[dtime] = None) -> bool:
        """Return True if the current local time falls within the quiet window.

        If ``quiet_start == quiet_end`` the window is treated as disabled and
        this method always returns False.
        """
        qs = self._parse_time(self.quiet_start)
        qe = self._parse_time(self.quiet_end)

        if qs == qe:
            # Window disabled
            return False

        t = now if now is not None else datetime.now().time()

        if qs < qe:
            # Normal window (e.g. 08:00 → 22:00)
            return qs <= t < qe
        else:
            # Overnight window (e.g. 22:00 → 08:00)
            return t >= qs or t < qe

    def haptic_allowed(self, now: Optional[dtime] = None) -> bool:
        """Return True if haptic feedback may be sent right now."""
        return self.haptic_enabled and not self.is_quiet(now)

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "haptic_enabled": self.haptic_enabled,
            "quiet_start": self.quiet_start,
            "quiet_end": self.quiet_end,
            "connection_id": self.connection_id,
            "approval_enabled": self.approval_enabled,
            "approval_timeout_s": self.approval_timeout_s,
        }

    def __repr__(self) -> str:
        return (
            f"Config(haptic_enabled={self.haptic_enabled!r}, "
            f"quiet_start={self.quiet_start!r}, "
            f"quiet_end={self.quiet_end!r}, "
            f"connection_id={self.connection_id!r}, "
            f"approval_enabled={self.approval_enabled!r}, "
            f"approval_timeout_s={self.approval_timeout_s!r})"
        )


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------


def load_config() -> Config:
    """Load config from disk; return defaults if the file is absent or corrupt."""
    try:
        raw = CONFIG_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            data = {}
    except FileNotFoundError:
        data = {}
    except (json.JSONDecodeError, OSError):
        data = {}
    return Config({**_DEFAULTS, **data})


def save_config(cfg: Config) -> None:
    """Atomically write *cfg* to disk."""
    _ensure_private_config_dir()
    data = json.dumps(cfg.to_dict(), indent=2) + "\n"
    # Atomic write via temp file + rename
    fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".config_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        _chmod_private_file(tmp)
        os.replace(tmp, CONFIG_PATH)
        _chmod_private_file(CONFIG_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get_control_token() -> str:
    """Return a per-user token required for daemon control IPC messages."""
    token_path = CONFIG_DIR / "control.token"
    lock_path = CONFIG_DIR / ".control.token.lock"
    _ensure_private_config_dir()

    while True:
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if token:
            _chmod_private_file(token_path)
            return token

        try:
            lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(lock_fd)
            break
        except FileExistsError:
            try:
                # Recover from a writer that crashed while holding the lock.
                if time.time() - lock_path.stat().st_mtime > 5:
                    lock_path.unlink()
            except FileNotFoundError:
                pass
            time.sleep(0.01)
            continue

    try:
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if token:
            _chmod_private_file(token_path)
            return token

        token = secrets.token_urlsafe(32)
        fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".control_", suffix=".token")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(token + "\n")
            _chmod_private_file(tmp)
            os.replace(tmp, token_path)
            _chmod_private_file(token_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return token
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


def set_haptic(enabled: bool) -> Config:
    """Toggle haptic alerts and persist the change."""
    cfg = load_config()
    cfg.haptic_enabled = enabled
    save_config(cfg)
    return cfg


def set_quiet_start(hhmm: str) -> Config:
    """Set quiet-hours start time (HH:MM) and persist."""
    cfg = load_config()
    cfg.quiet_start = hhmm
    save_config(cfg)
    return cfg


def set_quiet_end(hhmm: str) -> Config:
    """Set quiet-hours end time (HH:MM) and persist."""
    cfg = load_config()
    cfg.quiet_end = hhmm
    save_config(cfg)
    return cfg


def set_connection_id(connection_id: int) -> Config:
    """Set the BLE connection ID (0..255) and persist."""
    if not 0 <= connection_id <= 255:
        raise ValueError("connection_id must be in 0..255")
    cfg = load_config()
    cfg.connection_id = connection_id
    save_config(cfg)
    return cfg


def set_approval(enabled: bool | None = None, timeout_s: int | None = None) -> Config:
    """Update watch-approval settings and persist."""
    cfg = load_config()
    if enabled is not None:
        cfg.approval_enabled = enabled
    if timeout_s is not None:
        cfg.approval_timeout_s = _coerce_approval_timeout(timeout_s)
    save_config(cfg)
    return cfg
