"""Shared on-disk state for the background gateway lifecycle.

``freeproxy-up`` starts the gateway detached and records it under
``$XDG_STATE_HOME/freeproxy`` (``~/.local/state/freeproxy`` by default):

- ``gateway.pid`` — PID of the detached gateway;
- ``gateway.log`` — stdout/stderr of that gateway.

``freeproxy-down`` and ``freeproxy-logs`` read the same location so the three
commands stay in sync. All helpers are side-effect free except
:func:`remove_pid_file`, which refuses to delete a PID file that no longer
records the expected PID.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

STATE_DIR_NAME = "freeproxy"
PID_FILENAME = "gateway.pid"
LOG_FILENAME = "gateway.log"


def state_dir(env: Mapping[str, str] | None = None) -> Path:
    """Return the state directory, honouring ``XDG_STATE_HOME``."""
    source = os.environ if env is None else env
    base = (source.get("XDG_STATE_HOME") or "").strip()
    root = Path(base).expanduser() if base else Path.home() / ".local" / "state"
    return root / STATE_DIR_NAME


def log_path(base: Path | None = None) -> Path:
    return (base if base is not None else state_dir()) / LOG_FILENAME


def pid_path(base: Path | None = None) -> Path:
    return (base if base is not None else state_dir()) / PID_FILENAME


def read_pid(path: Path) -> int | None:
    """Read a positive PID from *path*; ``None`` when missing or invalid."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    try:
        pid = int(text)
    except ValueError:
        return None
    return pid if pid > 0 else None


def pid_alive(pid: int) -> bool:
    """Best-effort liveness probe that never signals the process."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def remove_pid_file(path: Path, pid: int) -> bool:
    """Delete *path* only when it still records *pid*.

    Returns ``True`` when this call removed the file, or when it vanished
    between the read and the unlink. A missing file, a file recording a
    different PID, or an unlink failure returns ``False``; in the last two
    cases the file is left in place.
    """
    if read_pid(path) != pid:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True
