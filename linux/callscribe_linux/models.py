"""Model metadata, availability checks and downloads."""

from __future__ import annotations

import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import paths


class ModelError(RuntimeError):
    pass


ProgressCallback = Callable[[float], None]


@dataclass(frozen=True)
class WhisperModel:
    id: str
    title: str
    detail: str
    filename: str
    url: str
    approximate_size: str
    expected_bytes: int


WHISPER_MODELS: list[WhisperModel] = [
    WhisperModel(
        id="large-v3-turbo",
        title="Whisper large-v3 turbo",
        detail="Почти как large-v3, но заметно быстрее (квантованная q5_0)",
        filename="ggml-large-v3-turbo-q5_0.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
        approximate_size="574 МБ",
        expected_bytes=574_041_195,
    ),
    WhisperModel(
        id="large-v3",
        title="Whisper large-v3",
        detail="Максимальная точность, рекомендуется для русского языка (q5_0)",
        filename="ggml-large-v3-q5_0.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-q5_0.bin",
        approximate_size="1.1 ГБ",
        expected_bytes=1_081_140_203,
    ),
    WhisperModel(
        id="large-v3-turbo-f16",
        title="Whisper large-v3 turbo (полная)",
        detail="Полная точность turbo-модели, больше места на диске",
        filename="ggml-large-v3-turbo.bin",
        url="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin",
        approximate_size="1.6 ГБ",
        expected_bytes=1_624_555_275,
    ),
]

GIGAM_DEFAULT_MODEL_ID = "large-v3-turbo"
GIGAM_TITLE = "GigaAM v3 (русский)"
GIGAM_MODEL_VARIANT = "e2e_rnnt"
GIGAM_FILES = [
    "v3_e2e_rnnt_encoder_int8.onnx",
    "v3_e2e_rnnt_decoder.onnx",
    "v3_e2e_rnnt_joint.onnx",
    "v3_e2e_rnnt_vocab.txt",
]


def whisper_model(model_id: str) -> WhisperModel:
    for model in WHISPER_MODELS:
        if model.id == model_id:
            return model
    return WHISPER_MODELS[0]


def gigastt_model_dir(models_root: Path | None = None) -> Path:
    return (models_root or paths.models_dir()) / "gigastt"


def whisper_model_dir(models_root: Path | None = None) -> Path:
    return (models_root or paths.models_dir()) / "whisper"


def is_gigastt_model_available(models_root: Path | None = None) -> bool:
    directory = gigastt_model_dir(models_root)
    for name in GIGAM_FILES:
        file = directory / name
        if not file.is_file():
            return False
        if name.endswith("_encoder_int8.onnx") and file.stat().st_size < 10_000_000:
            return False
    return True


def is_whisper_model_available(model_id: str, models_root: Path | None = None) -> bool:
    model = whisper_model(model_id)
    file = whisper_model_dir(models_root) / model.filename
    try:
        return file.is_file() and file.stat().st_size > 1_000_000
    except OSError:
        return False


def gigastt_binary() -> str:
    override = os.environ.get("CALLSCRIBE_GIGASTT")
    if override:
        return override
    bundled = paths.bundled_bin_dir() / "gigastt"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    found = shutil.which("gigastt")
    if found:
        return found
    raise ModelError(
        "Не найден движок GigaAM (gigastt). Переустановите пакет callscribe."
    )


def whisper_binary() -> str:
    override = os.environ.get("CALLSCRIBE_WHISPER_CLI")
    if override:
        return override
    bundled = paths.bundled_bin_dir() / "whisper-cli"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    for name in ("whisper-cli", "whisper-cpp", "main"):
        found = shutil.which(name)
        if found:
            return found
    raise ModelError(
        "Не найден движок Whisper (whisper-cli). Переустановите пакет callscribe."
    )


def download_gigastt_model(
    models_root: Path | None = None,
    progress: ProgressCallback | None = None,
) -> Path:
    directory = paths.ensure_dir(gigastt_model_dir(models_root))
    try:
        binary = gigastt_binary()
    except ModelError:
        raise
    paths.log_info(f"Скачивание модели GigaAM в {directory}")
    if progress:
        progress(0.0)
    command = [
        binary,
        "download",
        "--model-dir",
        str(directory),
        "--model-variant",
        GIGAM_MODEL_VARIANT,
        "--skip-diarization",
    ]
    env = dict(os.environ)
    env.setdefault("RUST_LOG", "error")
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        env=env,
    )
    tail: list[str] = []
    last_step = -1
    assert process.stdout is not None
    for line in process.stdout:
        clean = line.strip()
        if clean:
            tail.append(clean)
            if len(tail) > 25:
                tail.pop(0)
        # gigastt reports "Downloading... N%" per file; keep progress monotonic
        # and stop at 99% until the whole download has finished.
        percent_index = line.rfind("%")
        if percent_index > 0:
            start = max(line.rfind(" ", 0, percent_index), line.rfind("\r", 0, percent_index))
            chunk = line[start + 1 : percent_index].strip()
            if chunk.isdigit():
                percent = int(chunk)
                step = percent // 10
                if percent < 100 and step > last_step and progress:
                    last_step = step
                    progress(min(0.99, max(0.0, percent / 100.0)))
    code = process.wait()
    if code != 0 or not is_gigastt_model_available(models_root):
        detail = "\n".join(tail[-5:])
        raise ModelError(f"Не удалось скачать модель GigaAM.\n{detail}".strip())
    if progress:
        progress(1.0)
    paths.log_info(f"Модель GigaAM готова: {directory}")
    return directory


def download_whisper_model(
    model_id: str,
    models_root: Path | None = None,
    progress: ProgressCallback | None = None,
) -> Path:
    model = whisper_model(model_id)
    directory = paths.ensure_dir(whisper_model_dir(models_root))
    destination = directory / model.filename
    if is_whisper_model_available(model_id, models_root):
        if progress:
            progress(1.0)
        return destination

    part = destination.with_name(destination.name + ".part")
    paths.log_info(f"Скачивание {model.filename} ({model.approximate_size})")
    if progress:
        progress(0.0)
    request = urllib.request.Request(
        model.url,
        headers={"User-Agent": "CallScribe/1.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total_header = response.headers.get("Content-Length")
            total = int(total_header) if total_header and total_header.isdigit() else model.expected_bytes
            downloaded = 0
            last_reported = -1
            with open(part, "wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    downloaded += len(chunk)
                    if progress and total > 0:
                        percent = int(downloaded * 100 / total)
                        if percent != last_reported:
                            last_reported = percent
                            progress(min(0.99, downloaded / total))
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise ModelError(f"Не удалось скачать модель Whisper: {exc}") from exc

    size = part.stat().st_size
    if model.expected_bytes and abs(size - model.expected_bytes) > model.expected_bytes * 0.02:
        # Hugging Face models occasionally get re-uploaded; accept only plausible files.
        if size < 1_000_000:
            part.unlink(missing_ok=True)
            raise ModelError("Файл модели Whisper скачался повреждённым (слишком маленький).")
    os.replace(part, destination)
    if progress:
        progress(1.0)
    paths.log_info(f"Модель Whisper готова: {destination}")
    return destination


def ensure_model(
    engine: str,
    model_id: str,
    models_root: Path | None = None,
    progress: ProgressCallback | None = None,
) -> None:
    if engine == "gigaam":
        if not is_gigastt_model_available(models_root):
            download_gigastt_model(models_root, progress)
    else:
        if not is_whisper_model_available(model_id, models_root):
            download_whisper_model(model_id, models_root, progress)


def model_title(engine: str, model_id: str) -> str:
    if engine == "gigaam":
        return GIGAM_TITLE
    return whisper_model(model_id).title


def model_label(engine: str, model_id: str, models_root: Path | None = None) -> str:
    if engine == "gigaam":
        available = is_gigastt_model_available(models_root)
        return f"{GIGAM_TITLE} (~221 МБ): {'загружена' if available else 'нет'}"
    model = whisper_model(model_id)
    available = is_whisper_model_available(model.id, models_root)
    return f"{model.title} ({model.approximate_size}): {'загружена' if available else 'нет'}"
