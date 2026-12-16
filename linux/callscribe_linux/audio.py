"""Audio/video processing with ffmpeg. No Python audio libraries required."""

from __future__ import annotations

import array
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path

from . import paths

try:  # removed in Python 3.13; used only as a fast path
    import audioop  # type: ignore
except Exception:  # pragma: no cover
    audioop = None


SAMPLE_RATE = 16_000
FRAME_LENGTH = 320  # 20 ms at 16 kHz


class AudioError(RuntimeError):
    pass


@dataclass
class DecodedTrack:
    wav_path: Path
    duration: float  # trimmed duration, seconds
    offset: float  # leading silence removed, seconds
    original_duration: float


def _require_ffmpeg() -> tuple[str, str]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise AudioError("Не найден ffmpeg. Установите пакет ffmpeg.")
    return ffmpeg, ffprobe


def _stderr_tail(data: bytes | str | None, lines: int = 4) -> str:
    if not data:
        return ""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    parts = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return " | ".join(parts[-lines:])


def probe_duration(path: Path) -> float:
    _, ffprobe = _require_ffmpeg()
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return 0.0
    try:
        value = float(result.stdout.strip().splitlines()[0])
        return max(0.0, value)
    except (ValueError, IndexError):
        return 0.0


def track_duration(path: Path) -> float:
    """Duration of the first audio track (format duration fallback)."""
    _, ffprobe = _require_ffmpeg()
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=duration", "-of", "default=nw=1:nk=1", str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        for line in result.stdout.strip().splitlines():
            try:
                value = float(line)
                if value > 0:
                    return value
            except ValueError:
                continue
    return probe_duration(path)


def _frame_rms(samples: array.array, start: int, end: int) -> float:
    if audioop is not None:
        try:
            return float(audioop.rms(samples[start:end].tobytes(), 2))
        except Exception:
            pass
    total = 0
    for value in samples[start:end]:
        total += value * value
    return (total / max(1, end - start)) ** 0.5


def trim_silence(
    samples: array.array,
    sample_rate: int = SAMPLE_RATE,
) -> tuple[array.array, float]:
    """Remove leading/trailing low-energy noise (same idea as the macOS build).

    Returns (trimmed_samples, removed_leading_seconds).
    """
    total = len(samples)
    if total == 0:
        return samples, 0.0

    frame_starts: list[int] = []
    frame_rms: list[float] = []
    peak = 0.0
    index = 0
    while index < total:
        end = min(index + FRAME_LENGTH, total)
        rms = _frame_rms(samples, index, end)
        if rms > peak:
            peak = rms
        frame_starts.append(index)
        frame_rms.append(rms)
        index = end

    # 16-bit scale: 1.0 in float samples == 32768 in int16 samples.
    if peak <= 0.0001 * 32768:
        return array.array("h"), 0.0
    threshold = max(peak * 0.04, 0.0015 * 32768)

    first = None
    last = None
    for i, rms in enumerate(frame_rms):
        if rms > threshold:
            if first is None:
                first = i
            last = i
    if first is None or last is None:
        return array.array("h"), 0.0

    padding = sample_rate // 4  # 250 ms so the speech attack is not clipped
    start = max(0, frame_starts[first] - padding)
    end = min(total, frame_starts[last] + FRAME_LENGTH + padding)
    if end <= start:
        return array.array("h"), 0.0
    return samples[start:end], start / sample_rate


def write_wav16(samples: array.array, destination: Path, sample_rate: int = SAMPLE_RATE) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = samples
    if sys.byteorder != "little":
        data = array.array("h", samples)
        data.byteswap()
    with wave.open(str(destination), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(data.tobytes())


def decode_to_wav(
    source: Path,
    destination: Path,
    trim: bool = True,
    sample_rate: int = SAMPLE_RATE,
) -> DecodedTrack:
    """Decode any audio/video file into 16 kHz mono WAV, trimmed at the edges."""
    ffmpeg, _ = _require_ffmpeg()
    if not source.is_file():
        raise AudioError(f"Файл не найден: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    raw_path = destination.with_suffix(".raw")
    try:
        with open(raw_path, "wb") as raw_file:
            result = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-v", "error", "-y",
                    "-i", str(source),
                    "-vn",
                    "-ac", "1",
                    "-ar", str(sample_rate),
                    "-f", "s16le",
                    "-acodec", "pcm_s16le",
                    "pipe:1",
                ],
                stdout=raw_file,
                stderr=subprocess.PIPE,
            )
        if result.returncode != 0:
            tail = _stderr_tail(result.stderr)
            if "does not contain any stream" in tail or "matches no streams" in tail:
                raise AudioError(f"В файле нет аудиодорожки: {source.name}")
            raise AudioError(
                f"Не удалось прочитать аудио из {source.name}: {tail or 'ошибка ffmpeg'}"
            )
        raw_bytes = raw_path.read_bytes()
        if len(raw_bytes) < 2:
            raise AudioError(f"В файле нет аудиодорожки: {source.name}")
        if len(raw_bytes) % 2:
            raw_bytes = raw_bytes[:-1]
        samples = array.array("h")
        samples.frombytes(raw_bytes)
        if sys.byteorder != "little":
            samples.byteswap()
        original_duration = len(samples) / float(sample_rate)
        if trim:
            trimmed, offset = trim_silence(samples, sample_rate)
        else:
            trimmed, offset = samples, 0.0
        if len(trimmed) == 0:
            write_wav16(array.array("h"), destination, sample_rate)
            return DecodedTrack(destination, 0.0, 0.0, original_duration)
        write_wav16(trimmed, destination, sample_rate)
        return DecodedTrack(
            wav_path=destination,
            duration=len(trimmed) / float(sample_rate),
            offset=offset,
            original_duration=original_duration,
        )
    finally:
        try:
            raw_path.unlink(missing_ok=True)
        except OSError:
            pass


def _run_ffmpeg(args: list[str], what: str) -> None:
    ffmpeg, _ = _require_ffmpeg()
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-y", "-v", "error"] + args,
        capture_output=True,
    )
    if result.returncode != 0:
        tail = _stderr_tail(result.stderr)
        raise AudioError(f"{what}: {tail or 'ошибка ffmpeg'}")


def export_mixed_wav(
    primary: Path,
    microphone: Path | None,
    microphone_offset: float,
    output: Path,
) -> Path:
    """Mix system/track audio and the microphone into one 16 kHz mono WAV."""
    if not primary.is_file():
        raise AudioError(f"Файл не найден: {primary}")
    if microphone is not None and not microphone.is_file():
        raise AudioError(f"Файл не найден: {microphone}")
    output.parent.mkdir(parents=True, exist_ok=True)
    if microphone is None:
        _run_ffmpeg(
            [
                "-i", str(primary),
                "-vn",
                "-ac", "1",
                "-ar", str(SAMPLE_RATE),
                "-c:a", "pcm_s16le",
                str(output),
            ],
            "Не удалось подготовить аудио",
        )
    else:
        delay_ms = max(0, int(round(microphone_offset * 1000)))
        filter_complex = (
            f"[0:a]aresample={SAMPLE_RATE},aformat=sample_fmts=s16:channel_layouts=mono[a0];"
            f"[1:a]aresample={SAMPLE_RATE},aformat=sample_fmts=s16:channel_layouts=mono,"
            f"adelay={delay_ms}|{delay_ms}[a1];"
            f"[a0][a1]amix=inputs=2:normalize=0[a]"
        )
        _run_ffmpeg(
            [
                "-i", str(primary),
                "-i", str(microphone),
                "-filter_complex", filter_complex,
                "-map", "[a]",
                "-ac", "1",
                "-ar", str(SAMPLE_RATE),
                "-c:a", "pcm_s16le",
                str(output),
            ],
            "Не удалось объединить дорожки",
        )
    if not output.is_file() or output.stat().st_size == 0:
        raise AudioError("Не удалось записать объединённый файл")
    paths.log_info(f"Объединённый файл сохранён: {output}")
    return output


def encode_raw_pcm(raw_path: Path, destination: Path, sample_rate: int, channels: int) -> bool:
    """Encode raw s16le PCM recorded by parec into AAC (.m4a)."""
    if not raw_path.is_file() or raw_path.stat().st_size < 640:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "-f", "s16le",
            "-ar", str(sample_rate),
            "-ac", str(channels),
            "-i", str(raw_path),
            "-c:a", "aac",
            "-b:a", "128k",
            str(destination),
        ],
        "Не удалось закодировать запись в AAC",
    )
    if not destination.is_file() or destination.stat().st_size == 0:
        return False
    return True


def mux_video_audio(video: Path, audio: Path | None, output: Path) -> Path:
    """Combine a video-only MP4 with an audio track (copy video stream)."""
    if not video.is_file() or video.stat().st_size == 0:
        raise AudioError("Видеофайл записи пуст")
    output.parent.mkdir(parents=True, exist_ok=True)
    if audio is not None and audio.is_file() and audio.stat().st_size > 0:
        args = [
            "-i", str(video),
            "-i", str(audio),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "128k",
            str(output),
        ]
    else:
        args = [
            "-i", str(video),
            "-map", "0:v:0",
            "-c:v", "copy",
            str(output),
        ]
    _run_ffmpeg(args, "Не удалось собрать видеофайл")
    if not output.is_file() or output.stat().st_size == 0:
        raise AudioError("Не удалось собрать видеофайл")
    return output


def temp_file_path(directory: Path, name: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=name, dir=str(directory)))
