"""User settings stored as JSON (similar to macOS UserDefaults)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import paths


DEFAULTS: dict[str, Any] = {
    "library_folder": None,  # resolved lazily from XDG Documents
    "engine": "gigaam",
    "language": "ru",
    "model_id": "large-v3-turbo",
    "include_microphone": True,
    "auto_transcribe": True,
    "include_timestamps": False,
    "save_srt": False,
    "user_name": "Вы",
}


class Settings:
    def __init__(self, path: Path | None = None, data: dict[str, Any] | None = None):
        self.path = path or paths.settings_file()
        values = dict(DEFAULTS)
        values["library_folder"] = str(paths.default_library_folder())
        if data:
            values.update({k: v for k, v in data.items() if k in DEFAULTS and v is not None})
        self._values = values
        self._normalize()

    def _normalize(self) -> None:
        if self._values.get("engine") not in ("gigaam", "whisper"):
            self._values["engine"] = "gigaam"
        if self._values.get("model_id") not in ("large-v3-turbo", "large-v3", "large-v3-turbo-f16"):
            self._values["model_id"] = "large-v3-turbo"
        for key in ("include_microphone", "auto_transcribe", "include_timestamps", "save_srt"):
            self._values[key] = bool(self._values.get(key))
        library = str(self._values.get("library_folder") or "").strip()
        if not library:
            library = str(paths.default_library_folder())
        self._values["library_folder"] = library
        self._values["language"] = str(self._values.get("language") or "ru")
        name = str(self._values.get("user_name") or "").strip()
        self._values["user_name"] = name or "Вы"

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        target = path or paths.settings_file()
        data: dict[str, Any] = {}
        try:
            if target.exists():
                data = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        return cls(path=target, data=data)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(
                json.dumps(self._values, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except Exception as exc:  # settings must never crash the app
            paths.log_error(f"Не удалось сохранить настройки: {exc}")

    def get(self, key: str) -> Any:
        return self._values.get(key)

    def set(self, key: str, value: Any) -> None:
        if key in DEFAULTS:
            self._values[key] = value
            self._normalize()
            self.save()

    @property
    def library_folder(self) -> str:
        return self._values["library_folder"]

    @library_folder.setter
    def library_folder(self, value: str) -> None:
        self.set("library_folder", value)

    @property
    def library_url(self) -> Path:
        return Path(str(self._values["library_folder"])).expanduser()

    @property
    def recordings_url(self) -> Path:
        return paths.recordings_folder(self.library_url)

    @property
    def transcripts_url(self) -> Path:
        return paths.transcripts_folder(self.library_url)

    @property
    def engine(self) -> str:
        return self._values["engine"]

    @engine.setter
    def engine(self, value: str) -> None:
        self.set("engine", value)

    @property
    def language(self) -> str:
        return self._values["language"]

    @language.setter
    def language(self, value: str) -> None:
        self.set("language", value)

    @property
    def model_id(self) -> str:
        return self._values["model_id"]

    @model_id.setter
    def model_id(self, value: str) -> None:
        self.set("model_id", value)

    @property
    def include_microphone(self) -> bool:
        return bool(self._values["include_microphone"])

    @include_microphone.setter
    def include_microphone(self, value: bool) -> None:
        self.set("include_microphone", value)

    @property
    def auto_transcribe(self) -> bool:
        return bool(self._values["auto_transcribe"])

    @auto_transcribe.setter
    def auto_transcribe(self, value: bool) -> None:
        self.set("auto_transcribe", value)

    @property
    def include_timestamps(self) -> bool:
        return bool(self._values["include_timestamps"])

    @include_timestamps.setter
    def include_timestamps(self, value: bool) -> None:
        self.set("include_timestamps", value)

    @property
    def save_srt(self) -> bool:
        return bool(self._values["save_srt"])

    @save_srt.setter
    def save_srt(self, value: bool) -> None:
        self.set("save_srt", value)

    @property
    def user_name(self) -> str:
        return self._values["user_name"]

    @user_name.setter
    def user_name(self, value: str) -> None:
        self.set("user_name", value)

    @property
    def speaker_name(self) -> str:
        name = str(self._values.get("user_name") or "").strip()
        return name or "Вы"

    def as_dict(self) -> dict[str, Any]:
        return dict(self._values)
