"""Command line interface for CallScribe on Linux."""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__, audio, models, paths, recorder, transcriber, transcripts
from .audio import AudioError
from .engines import EngineError
from .models import ModelError
from .recorder import Recorder, RecorderError
from .transcriber import TrackInput, TranscriptionError


ENGINE_TITLES = {
    "gigaam": "GigaAM v3 (русский)",
    "whisper": "Whisper large-v3 (универсальный)",
}


class CLIError(RuntimeError):
    pass


class StepPrinter:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.last_step = -1

    def report(self, value: float, label: str) -> None:
        if not self.enabled:
            return
        percent = int(max(0.0, min(1.0, value)) * 100)
        step = percent // 10
        if step == self.last_step:
            return
        self.last_step = step
        sys.stderr.write(f"  {label}: {percent}%\n")
        sys.stderr.flush()


def normalize_model_id(value: str) -> str:
    ids = {model.id for model in models.WHISPER_MODELS}
    if value in ids:
        return value
    lowered = value.lower()
    if "turbo" in lowered and "632" not in lowered and "full" not in lowered:
        return "large-v3-turbo"
    if "turbo" in lowered:
        return "large-v3-turbo"
    if "large" in lowered:
        return "large-v3"
    return "large-v3-turbo"


def _expand(value: str) -> Path:
    return Path(value).expanduser()


def _cli_transcribe(arguments: list[str]) -> int:
    if not arguments or arguments[0].startswith("--"):
        print_usage()
        return 2
    input_arg = arguments[0]

    engine = "gigaam"
    model_id = "large-v3-turbo"
    language = "ru"
    output_path: str | None = None
    include_timestamps = False
    save_srt = False
    quiet = False
    microphone_path: str | None = None
    microphone_offset = 0.0
    my_name = "Вы"

    index = 1
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--model":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --model нужно значение")
            model_id = normalize_model_id(arguments[index])
        elif argument == "--engine":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --engine нужно значение")
            engine = arguments[index]
            if engine not in ("gigaam", "whisper"):
                raise CLIError(f"Неизвестный аргумент: {engine}")
        elif argument == "--language":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --language нужно значение")
            language = arguments[index]
        elif argument == "--out":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --out нужно значение")
            output_path = arguments[index]
        elif argument == "--mic":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --mic нужно значение")
            microphone_path = arguments[index]
        elif argument == "--offset":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --offset нужно значение")
            try:
                microphone_offset = float(arguments[index])
            except ValueError as exc:
                raise CLIError("Для --offset нужно число секунд") from exc
        elif argument == "--my-name":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --my-name нужно значение")
            my_name = arguments[index]
        elif argument == "--timestamps":
            include_timestamps = True
        elif argument == "--srt":
            save_srt = True
        elif argument == "--quiet":
            quiet = True
        else:
            raise CLIError(f"Неизвестный аргумент: {argument}")
        index += 1

    url = _expand(input_arg)
    if not url.is_file():
        raise CLIError(f"Файл не найден: {input_arg}")

    tracks = [
        TrackInput(
            url=url,
            offset=0.0,
            speaker="Собеседник" if microphone_path else None,
            kind="system" if microphone_path else "other",
        )
    ]
    mic_url: Path | None = None
    if microphone_path:
        mic_url = _expand(microphone_path)
        if not mic_url.is_file():
            raise CLIError(f"Файл не найден: {microphone_path}")
        tracks.append(
            TrackInput(
                url=mic_url,
                offset=microphone_offset,
                speaker=my_name or "Вы",
                kind="microphone",
            )
        )

    model = models.whisper_model(model_id)
    sys.stderr.write(f"Движок: {ENGINE_TITLES[engine]}\n")
    if engine == "whisper":
        sys.stderr.write(f"Модель: {model.title} ({model.id})\n")
    sys.stderr.write(f"Файл: {url}\n")
    if microphone_path:
        sys.stderr.write(f"Микрофон: {microphone_path}\n")
    sys.stderr.flush()

    model_printer = StepPrinter(not quiet)
    transcribe_printer = StepPrinter(not quiet)
    started = time.monotonic()

    def on_stage(stage: str) -> None:
        if stage == "downloadingModel":
            sys.stderr.write("Скачиваю модель…\n")
        elif stage == "loadingModel":
            sys.stderr.write("Загружаю модель…\n")
        elif stage == "transcribing":
            sys.stderr.write("Расшифровываю…\n")
        sys.stderr.flush()

    data = transcriber.transcribe(
        tracks,
        engine=engine,
        language=language,
        model_id=model.id,
        stage=on_stage,
        model_progress=lambda value: model_printer.report(value, "модель"),
        progress=lambda value: transcribe_printer.report(value, "расшифровка"),
    )
    elapsed = time.monotonic() - started

    recording_date = datetime.fromtimestamp(url.stat().st_mtime)
    metadata = transcripts.TranscriptMetadata(
        title=url.stem,
        date=recording_date,
        duration=data.duration,
        model_title=data.model_variant,
        language=transcriber.metadata_language(engine, language),
        recording_name=url.name,
    )

    if output_path:
        output_url = _expand(output_path)
        written = transcriber.write_transcript(
            data=data,
            title=url.stem,
            date=recording_date,
            recording_url=url,
            transcript_folder=output_url.parent,
            base_name=output_url.stem,
            engine=engine,
            language=language,
            include_timestamps=include_timestamps,
            save_srt=save_srt,
        )
        sys.stderr.write("Сохранено: " + ", ".join(str(p) for p in written) + "\n")
    else:
        sys.stdout.write(transcripts.make_text(data, metadata, include_timestamps))

    sys.stderr.write(
        "Готово за "
        f"{elapsed:.1f} с, аудио {transcripts.format_duration(data.duration)}, язык {data.language}\n"
    )
    return 0


def _cli_record(arguments: list[str]) -> int:
    seconds = 10.0
    kind = "call"
    include_microphone = False
    library = paths.default_library_folder()

    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--seconds":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --seconds нужно значение")
            try:
                seconds = float(arguments[index])
            except ValueError as exc:
                raise CLIError("Для --seconds нужно число") from exc
        elif argument == "--video":
            kind = "screen"
        elif argument == "--mic":
            include_microphone = True
        elif argument == "--out":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --out нужно значение")
            library = _expand(arguments[index])
        else:
            raise CLIError(f"Неизвестный аргумент: {argument}")
        index += 1

    controller = Recorder()
    active = controller.start(kind, include_microphone, library)
    sys.stderr.write(f"Запись {int(seconds)} c → {active.primary_url}\n")
    if active.warning:
        sys.stderr.write(f"Предупреждение: {active.warning}\n")
    sys.stderr.flush()
    try:
        time.sleep(max(0.2, seconds))
    except KeyboardInterrupt:
        sys.stderr.write("\nОстанавливаю запись…\n")
    output = controller.stop()
    print(output.primary_url)
    if output.warning:
        sys.stderr.write(f"Предупреждение: {output.warning}\n")
    sys.stderr.write(
        f"Готово: {transcripts.format_duration(output.duration)} аудио/видео\n"
    )
    return 0


def _cli_mix(arguments: list[str]) -> int:
    if not arguments or arguments[0].startswith("--"):
        print_usage()
        return 2
    primary_arg = arguments[0]
    microphone_arg: str | None = None
    offset = 0.0
    output_arg: str | None = None
    index = 1
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--mic":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --mic нужно значение")
            microphone_arg = arguments[index]
        elif argument == "--offset":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --offset нужно значение")
            try:
                offset = float(arguments[index])
            except ValueError as exc:
                raise CLIError("Для --offset нужно число") from exc
        elif argument == "--out":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --out нужно значение")
            output_arg = arguments[index]
        else:
            raise CLIError(f"Неизвестный аргумент: {argument}")
        index += 1

    primary = _expand(primary_arg)
    if not primary.is_file():
        raise CLIError(f"Файл не найден: {primary_arg}")
    microphone = _expand(microphone_arg) if microphone_arg else None
    if microphone is not None and not microphone.is_file():
        raise CLIError(f"Файл не найден: {microphone_arg}")
    output = (
        _expand(output_arg)
        if output_arg
        else primary.with_name(primary.stem + ".mixed.wav")
    )
    result = audio.export_mixed_wav(primary, microphone, offset, output)
    print(result)
    return 0


def _cli_models(arguments: list[str]) -> int:
    del arguments
    giga = models.is_gigastt_model_available()
    print(f"gigaam\t{models.GIGAM_TITLE}\t~221 МБ\t{'загружена' if giga else 'нет'}")
    for model in models.WHISPER_MODELS:
        available = models.is_whisper_model_available(model.id)
        print(
            f"{model.id}\t{model.title}\t{model.approximate_size}\t"
            f"{'загружена' if available else 'нет'}"
        )
    return 0


def _cli_download_model(arguments: list[str]) -> int:
    from .settings import Settings

    settings = Settings.load()
    engine = settings.engine
    model_id = settings.model_id
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--engine":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --engine нужно значение")
            engine = arguments[index]
        elif argument == "--model":
            index += 1
            if index >= len(arguments):
                raise CLIError("Для --model нужно значение")
            model_id = normalize_model_id(arguments[index])
        else:
            raise CLIError(f"Неизвестный аргумент: {argument}")
        index += 1
    printer = StepPrinter(True)
    models.ensure_model(
        engine,
        model_id,
        progress=lambda value: printer.report(value, "модель"),
    )
    print(f"Модель готова: {models.model_title(engine, model_id)}")
    return 0


def print_usage() -> None:
    print(
        """CallScribe CLI — локальная расшифровка аудио и видео.

Использование:
  callscribe-cli transcribe <файл> [опции]
  callscribe-cli record [опции]
  callscribe-cli mix <файл> [опции]
  callscribe-cli models
  callscribe-cli download-model [--engine gigaam|whisper] [--model id]

Опции transcribe:
  --engine <gigaam|whisper>  движок (по умолчанию GigaAM для русского)
  --model <id>        модель Whisper: large-v3-turbo, large-v3 или large-v3-turbo-f16
  --language <ru|auto>
  --mic <файл>        отдельная дорожка микрофона (для подписей спикеров)
  --offset <сек>      смещение микрофона относительно основного файла
  --my-name <имя>     как подписывать ваш голос (по умолчанию «Вы»)
  --out <файл.txt>    сохранить текст в файл (рядом появится .srt при --srt)
  --timestamps        добавить таймкоды в текст
  --srt               сохранить субтитры
  --quiet             меньше вывода

Опции record:
  --seconds <n>       длительность записи (по умолчанию 10)
  --video             записать экран вместо аудио
  --mic               добавить микрофон
  --out <папка>       базовая папка (по умолчанию ~/Documents/CallScribe)

Опции mix:
  --mic <файл>        дорожка микрофона (.mic.m4a)
  --offset <сек>      смещение микрофона относительно системного звука
  --out <файл.wav>    куда сохранить (по умолчанию <запись>.mixed.wav)"""
    )


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        print_usage()
        return 0
    command = arguments[0]
    rest = arguments[1:]
    try:
        if command == "transcribe":
            return _cli_transcribe(rest)
        if command == "record":
            return _cli_record(rest)
        if command == "mix":
            return _cli_mix(rest)
        if command == "models":
            return _cli_models(rest)
        if command == "download-model":
            return _cli_download_model(rest)
        if command in ("-h", "--help", "help"):
            print_usage()
            return 0
        if command in ("-V", "--version", "version"):
            print(f"CallScribe {__version__} (Linux)")
            return 0
        print_usage()
        return 2
    except (
        CLIError,
        ModelError,
        EngineError,
        RecorderError,
        AudioError,
        TranscriptionError,
        OSError,
    ) as exc:
        sys.stderr.write(f"Ошибка: {exc}\n")
        return 1
    except Exception as exc:  # keep CLI output clean even for unexpected errors
        sys.stderr.write(f"Ошибка: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
