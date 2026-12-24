"""First-run protection: the admin account can only be created with a one-time setup code.

Without it, whoever reaches a fresh instance first could claim it. The code is written to
`<data dir>/setup-code` (readable by the owner only), not to the log, because logs are often
collected elsewhere. It changes on every start and the file disappears with the first account.
"""

import hmac
import logging
import os
import secrets
from pathlib import Path

from .config import get_settings

log = logging.getLogger("uvicorn.error")
_code: str | None = None


def setup_code() -> str:
    global _code
    if _code is None:
        configured = get_settings().setup_token
        _code = configured or "-".join(secrets.token_hex(2).upper() for _ in range(3))
    return _code


def check_setup_code(code: str | None) -> bool:
    return bool(code) and hmac.compare_digest(code.strip().upper().encode(), setup_code().upper().encode())


def code_file() -> Path:
    return get_settings().data_dir.resolve() / "setup-code"


def _in_container() -> bool:
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def announce() -> None:
    """Write the code to its file and log how to read it (on startup while no user exists)."""
    if get_settings().setup_token:
        log.warning("Pendel is not set up yet: open it in the browser and use the configured setup token.")
        return
    line = "=" * 72
    path = code_file()
    try:
        path.unlink(missing_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(setup_code() + "\n")
    except OSError as e:
        log.warning("Could not write %s (%s), so the setup code is logged instead.", path, e.strerror)
        text = "Pendel is not set up yet. Open it in the browser and enter this setup code:"
        log.warning("%s\n  %s %s\n%s", line, text, setup_code(), line)
        return
    command = f"docker exec pendel cat {path}" if _in_container() else f"sudo cat {path}"
    text = "Pendel is not set up yet. Open it in the browser and enter the setup code shown by:"
    log.warning("%s\n  %s\n    %s\n%s", line, text, command, line)


def finish() -> None:
    """Remove the code file: the instance has an account now."""
    try:
        code_file().unlink(missing_ok=True)
    except OSError as e:
        log.warning("Could not remove %s: %s", code_file(), e.strerror)


def reset() -> None:
    """Forget the code (tests)."""
    global _code
    _code = None
