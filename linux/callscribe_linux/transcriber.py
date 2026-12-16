"""Two-track transcription orchestration (system audio + microphone)."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import audio, engines, models, paths, transcripts


class TranscriptionError(RuntimeError):
    pass


@dataclass
class TrackInput:
    url: Path
    offset: float = 0.0
    speaker: str | None = None
    kind: str = "other"  # system | microphone | other


@dataclass
class TranscriptionOutcome:
    data: transcripts.TranscriptionData
    files: list[Path] | None = None


StageCallback = Callable[[str], None]
ProgressCallback = Callable[[float], None]


def sidecar_microphone(path: Path) -> Path | None:
    """Paired microphone track next to the recording (name.mic.m4a)."""
    candidate = path.with_name(path.stem + ".mic.m4a")
    if candidate != path and candidate.is_file():
        return candidate
    alternate = path.with_name(path.stem + ".mic" + path.suffix)
    if alternate != path and alternate.is_file():
        return alternate
    return None


def recording_tracks(
    primary: Path,
    microphone: Path | None,
    microphone_offset: float,
    user_name: str,
) -> list[TrackInput]:
    if microphone is not None:
        return [
            TrackInput(url=primary, offset=0.0, speaker="Собеседник", kind="system"),
            TrackInput(url=microphone, offset=microphone_offset, speaker=user_name or "Вы", kind="microphone"),
        ]
    return [TrackInput(url=primary, offset=0.0, speaker=None, kind="other")]


def transcribe(
    tracks: list[TrackInput],
    engine: str,
    language: str,
    model_id: str,
    models_root: Path | None = None,
    stage: StageCallback | None = None,
    model_progress: ProgressCallback | None = None,
    progress: ProgressCallback | None = None,
) -> transcripts.TranscriptionData:
    if engine not in ("gigaam", "whisper"):
        raise TranscriptionError(f"Неизвестный движок: {engine}")
    if not tracks:
        raise TranscriptionError("Нет дорожек для расшифровки")

    already_available = (
        models.is_gigastt_model_available(models_root)
        if engine == "gigaam"
        else models.is_whisper_model_available(model_id, models_root)
    )
    if not already_available:
        if stage:
            stage("downloadingModel")
        try:
            models.ensure_model(engine, model_id, models_root, model_progress)
        except models.ModelError as exc:
            raise TranscriptionError(str(exc)) from exc
    if stage:
        stage("loadingModel")

    all_segments: list[transcripts.TranscriptSegment] = []
    detected_language = "ru" if engine == "gigaam" else language
    model_variant = models.model_title(engine, model_id)
    original_duration = 0.0

    with tempfile.TemporaryDirectory(prefix="callscribe-work-") as tmp_name:
        tmp = Path(tmp_name)
        if stage:
            stage("transcribing")
        playable_tracks = [
            track for track in tracks if Path(track.url).is_file()
        ]
        if not playable_tracks:
            raise TranscriptionError("Файл не найден")

        for index, track in enumerate(playable_tracks):
            wav_path = tmp / f"track{index}.wav"
            try:
                decoded = audio.decode_to_wav(Path(track.url), wav_path, trim=True)
            except audio.AudioError as exc:
                if len(playable_tracks) == 1 or index == 0:
                    raise TranscriptionError(str(exc)) from exc
                paths.log_error(f"Дорожка пропущена ({track.url}): {exc}")
                continue
            original_duration = max(original_duration, track.offset + decoded.original_duration)
            if decoded.duration < 0.05:
                paths.log_info(f"Дорожка пустая после обрезки тишины: {track.url}")
                continue
            try:
                result = engines.transcribe_wav(
                    wav_path,
                    engine=engine,
                    language=language,
                    model_id=model_id,
                    models_root=models_root,
                )
            except (engines.EngineError, models.ModelError) as exc:
                raise TranscriptionError(str(exc)) from exc
            if result.model_variant:
                model_variant = result.model_variant
            if engine == "whisper" and result.language:
                detected_language = result.language
            shift = track.offset + decoded.offset
            for segment in result.segments:
                text = segment.text.strip()
                if not text:
                    continue
                all_segments.append(
                    transcripts.TranscriptSegment(
                        start=max(0.0, segment.start + shift),
                        end=max(0.0, segment.end + shift),
                        text=text,
                        speaker=track.speaker,
                    )
                )
            if progress:
                progress(min(1.0, (index + 1) / len(playable_tracks)))

    if not all_segments:
        raise TranscriptionError("Не удалось найти речь в записи.")

    all_segments.sort(key=lambda segment: (segment.start, segment.end))
    duration = max(original_duration, max(segment.end for segment in all_segments))
    if engine == "gigaam":
        detected_language = "ru"
    elif language and language != "auto":
        detected_language = language

    data = transcripts.TranscriptionData(
        text=" ".join(segment.text for segment in all_segments),
        segments=all_segments,
        language=detected_language,
        duration=duration,
        model_variant=model_variant,
    )
    return data


def metadata_language(engine: str, language: str) -> str:
    return "ru" if engine == "gigaam" else language


def write_transcript(
    data: transcripts.TranscriptionData,
    title: str,
    date: datetime,
    recording_url: Path,
    transcript_folder: Path,
    base_name: str,
    engine: str,
    language: str,
    include_timestamps: bool,
    save_srt: bool,
) -> list[Path]:
    metadata = transcripts.TranscriptMetadata(
        title=title,
        date=date,
        duration=data.duration,
        model_title=data.model_variant,
        language=metadata_language(engine, language),
        recording_name=recording_url.name,
    )
    return transcripts.write_transcript(
        data=data,
        metadata=metadata,
        transcript_folder=transcript_folder,
        base_name=base_name,
        include_timestamps=include_timestamps,
        save_srt=save_srt,
    )
