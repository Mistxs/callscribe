"""Local transcription engines: GigaAM v3 (gigastt) and Whisper (whisper.cpp)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import models, paths
from .transcripts import TranscriptSegment


class EngineError(RuntimeError):
    pass


@dataclass
class EngineResult:
    segments: list[TranscriptSegment]
    text: str
    language: str
    model_variant: str


_STDERR_TAIL_LINES = 8


def _tail(text: str | bytes | None) -> str:
    if not text:
        return ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return " | ".join(lines[-_STDERR_TAIL_LINES:])


# --- GigaAM -----------------------------------------------------------------


def _segments_from_gigastt_words(words: list, duration: float) -> list[TranscriptSegment]:
    segments: list[TranscriptSegment] = []
    current_words: list[str] = []
    current_start: float | None = None
    current_end: float | None = None
    last_end: float | None = None

    def flush() -> None:
        nonlocal current_words, current_start, current_end, last_end
        if current_words and current_start is not None and current_end is not None:
            text = " ".join(current_words).strip()
            if text:
                segments.append(
                    TranscriptSegment(start=float(current_start), end=float(current_end), text=text)
                )
        current_words = []
        current_start = None
        current_end = None
        last_end = None

    for item in words:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word") or item.get("text") or "").strip()
        if not word:
            continue
        try:
            start = float(item.get("start", 0.0))
            end = float(item.get("end", start))
        except (TypeError, ValueError):
            start, end = (last_end or 0.0), (last_end or 0.0)
        if end < start:
            end = start
        if last_end is not None:
            pause = start - last_end
            if pause > 1.2:
                flush()
        if current_start is None:
            current_start = start
        current_end = end
        last_end = end
        current_words.append(word)
        stripped = word.rstrip()
        if stripped and stripped[-1] in ".!?…" and len(current_words) >= 2:
            flush()
        elif last_end - current_start > 14.0:
            flush()
    flush()
    if not segments and duration > 0:
        text = " ".join(str(w.get("word") or w.get("text") or "").strip() for w in words if isinstance(w, dict)).strip()
        if text:
            segments.append(TranscriptSegment(start=0.0, end=duration, text=text))
    return segments


def transcribe_gigastt(wav_path: Path, models_root: Path | None = None) -> EngineResult:
    binary = models.gigastt_binary()
    model_dir = models.gigastt_model_dir(models_root)
    command = [
        binary,
        "transcribe",
        str(wav_path),
        "--model-dir", str(model_dir),
        "--model-variant", models.GIGAM_MODEL_VARIANT,
        "--format", "json",
        "--log-level", "error",
    ]
    paths.log_info(f"GigaAM: {wav_path.name}")
    result = subprocess.run(command, capture_output=True, text=False)
    stdout = result.stdout.decode("utf-8", "replace")
    stderr = result.stderr.decode("utf-8", "replace")
    if result.returncode != 0:
        raise EngineError(f"Ошибка GigaAM: {_tail(stderr) or 'gigastt завершился с ошибкой'}")
    payload = _extract_json(stdout)
    if payload is None:
        raise EngineError(f"Ошибка GigaAM: не удалось разобрать ответ ({_tail(stderr)})")
    text = str(payload.get("text") or "").strip()
    duration = float(payload.get("duration") or 0.0)
    words = payload.get("words") or []
    segments = _segments_from_gigastt_words(words if isinstance(words, list) else [], duration)
    if not segments and text:
        segments = [TranscriptSegment(start=0.0, end=max(duration, 0.1), text=text)]
    if not text and segments:
        text = " ".join(segment.text for segment in segments)
    return EngineResult(
        segments=segments,
        text=text,
        language="ru",
        model_variant=models.GIGAM_TITLE,
    )


def _extract_json(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


# --- Whisper (whisper.cpp) --------------------------------------------------


def _parse_timestamp(value: str) -> float:
    # "00:01:23,450" or "00:01:23.450"
    match = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", str(value).strip())
    if not match:
        return 0.0
    hours, minutes, seconds, millis = (int(group) for group in match.groups())
    return hours * 3600 + minutes * 60 + seconds + millis / 1000.0


def parse_whisper_json(payload: dict, requested_language: str, model_title: str) -> EngineResult:
    result_info = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    detected = result_info.get("language") or params.get("language") or ""
    language = str(detected).strip()
    if not language or language == "auto":
        language = requested_language if requested_language and requested_language != "auto" else (language or "auto")

    raw_segments = payload.get("transcription") or payload.get("segments") or []
    segments: list[TranscriptSegment] = []
    if isinstance(raw_segments, list):
        for item in raw_segments:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            start = 0.0
            end = 0.0
            offsets = item.get("offsets")
            if isinstance(offsets, dict) and ("from" in offsets or "to" in offsets):
                try:
                    start = float(offsets.get("from", 0)) / 1000.0
                    end = float(offsets.get("to", offsets.get("from", 0))) / 1000.0
                except (TypeError, ValueError):
                    start, end = 0.0, 0.0
            elif isinstance(item.get("timestamps"), dict):
                start = _parse_timestamp(item["timestamps"].get("from", "0"))
                end = _parse_timestamp(item["timestamps"].get("to", "0"))
            elif "start" in item or "end" in item:
                try:
                    start = float(item.get("start", 0.0))
                    end = float(item.get("end", start))
                except (TypeError, ValueError):
                    start, end = 0.0, 0.0
            if end < start:
                end = start
            segments.append(TranscriptSegment(start=start, end=max(end, start + 0.05), text=text))

    text = " ".join(segment.text for segment in segments).strip()
    return EngineResult(
        segments=segments,
        text=text,
        language=language,
        model_variant=model_title,
    )


def transcribe_whisper(
    wav_path: Path,
    language: str,
    model_id: str,
    models_root: Path | None = None,
) -> EngineResult:
    binary = models.whisper_binary()
    model = models.whisper_model(model_id)
    model_path = models.whisper_model_dir(models_root) / model.filename
    if not model_path.is_file():
        raise EngineError(f"Модель Whisper не найдена: {model_path.name}")
    language_arg = language if language and language != "auto" else "auto"
    threads = max(2, os.cpu_count() or 4)
    with tempfile.TemporaryDirectory(prefix="callscribe-whisper-") as tmp:
        output_base = Path(tmp) / "result"
        command = [
            binary,
            "-m", str(model_path),
            "-f", str(wav_path),
            "-l", language_arg,
            "-oj",
            "-of", str(output_base),
            "-np",
            "-t", str(threads),
        ]
        paths.log_info(f"Whisper ({model.id}): {wav_path.name}")
        result = subprocess.run(command, capture_output=True, text=False)
        if result.returncode != 0:
            raise EngineError(
                f"Ошибка Whisper: {_tail(result.stderr) or 'whisper-cli завершился с ошибкой'}"
            )
        json_path = output_base.with_suffix(".json")
        if not json_path.is_file():
            raise EngineError("Ошибка Whisper: whisper-cli не создал JSON с результатом")
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise EngineError(f"Ошибка Whisper: некорректный JSON ({exc})") from exc
        if not isinstance(payload, dict):
            raise EngineError("Ошибка Whisper: неожиданный формат результата")
    return parse_whisper_json(payload, language, model.title)


def transcribe_wav(
    wav_path: Path,
    engine: str,
    language: str,
    model_id: str,
    models_root: Path | None = None,
    progress=None,
) -> EngineResult:
    models.ensure_model(engine, model_id, models_root, progress)
    if engine == "gigaam":
        return transcribe_gigastt(wav_path, models_root)
    return transcribe_whisper(wav_path, language, model_id, models_root)
