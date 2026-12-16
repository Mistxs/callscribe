"""XDG paths and a tiny file logger."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path


def _xdg_dir(env_name: str, home_default: str) -> Path:
    value = os.environ.get(env_name, "")
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / home_default


def config_dir() -> Path:
    return _xdg_dir("XDG_CONFIG_HOME", ".config") / "callscribe"


def data_dir() -> Path:
    return _xdg_dir("XDG_DATA_HOME", ".local/share") / "callscribe"


def state_dir() -> Path:
    return _xdg_dir("XDG_STATE_HOME", ".local/state") / "callscribe"


def models_dir() -> Path:
    override = os.environ.get("CALLSCRIBE_MODELS_DIR")
    if override:
        return Path(override).expanduser()
    return data_dir() / "Models"


def log_dir() -> Path:
    return state_dir()


def log_file() -> Path:
    return log_dir() / "CallScribe.log"


def settings_file() -> Path:
    override = os.environ.get("CALLSCRIBE_SETTINGS")
    if override:
        return Path(override).expanduser()
    return config_dir() / "settings.json"


def bundle_dir() -> Path:
    override = os.environ.get("CALLSCRIBE_BUNDLE_DIR")
    if override:
        return Path(override)
    # Installed layout: /usr/lib/callscribe (bin/, assets/, callscribe_linux/).
    installed = Path("/usr/lib/callscribe")
    if (installed / "callscribe_linux").is_dir():
        return installed
    # Repo layout: linux/ (contains bin/, assets/, callscribe_linux/).
    return Path(__file__).resolve().parent.parent


def bundled_bin_dir() -> Path:
    return bundle_dir() / "bin"


def bundled_assets_dir() -> Path:
    return bundle_dir() / "assets"


def default_library_folder() -> Path:
    override = os.environ.get("CALLSCRIBE_LIBRARY")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Documents" / "CallScribe"


def recordings_folder(library: Path) -> Path:
    return library / "Recordings"


def transcripts_folder(library: Path) -> Path:
    return library / "Transcripts"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def display_path(path: Path) -> str:
    home = Path.home()
    try:
        rel = path.resolve().relative_to(home)
    except Exception:
        return str(path)
    if str(rel) == ".":
        return "~"
    return "~/" + str(rel)


_log_lock = threading.Lock()


def _append_log(level: str, message: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} [{level}] {message}\n"
    try:
        with _log_lock:
            directory = log_dir()
            directory.mkdir(parents=True, exist_ok=True)
            with open(log_file(), "a", encoding="utf-8") as handle:
                handle.write(line)
    except Exception:
        pass


def log_info(message: str) -> None:
    _append_log("INFO", message)


def log_error(message: str) -> None:
    _append_log("ERROR", message)


def log_debug(message: str) -> None:
    _append_log("DEBUG", message)
