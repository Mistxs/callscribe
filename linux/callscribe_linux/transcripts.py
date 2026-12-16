"""Transcript formatting, cleanup and writing (port of CallScribeCore/TranscriptWriter.swift)."""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str
    speaker: str | None = None


@dataclass
class TranscriptionData:
    text: str
    segments: list[TranscriptSegment]
    language: str
    duration: float
    model_variant: str


@dataclass
class TranscriptMetadata:
    title: str
    date: datetime
    duration: float
    model_title: str
    language: str
    recording_name: str


_MONTHS_RU = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]

_PUNCT_CHARS = string.punctuation + "…—–«»„“”‚‘’•·"


def format_duration(seconds: float) -> str:
    try:
        if seconds != seconds or seconds < 0:  # NaN or negative
            return "0:00"
    except TypeError:
        return "0:00"
    total = int(round(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def file_name_date(date: datetime) -> str:
    return date.strftime("%Y-%m-%d_%H-%M-%S")


def human_date(date: datetime) -> str:
    return f"{date.day} {_MONTHS_RU[date.month - 1]} {date.year} г., {date.strftime('%H:%M')}"


def srt_time(seconds: float) -> str:
    total_ms = int(round(max(0.0, seconds) * 1000))
    ms = total_ms % 1000
    total_seconds = total_ms // 1000
    s = total_seconds % 60
    m = (total_seconds // 60) % 60
    h = total_seconds // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _strip_punct(text: str) -> str:
    return text.strip().strip(_PUNCT_CHARS).strip()


def _collapse_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _same_speaker(left: str | None, right: str | None) -> bool:
    a = (left or "").strip().lower()
    b = (right or "").strip().lower()
    return a == b


def speaker_prefix(speaker: str | None) -> str:
    value = (speaker or "").strip()
    return f"{value}: " if value else ""


def _unique_speakers(segments: list[TranscriptSegment]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for segment in segments:
        speaker = (segment.speaker or "").strip()
        if speaker and speaker not in seen:
            seen.add(speaker)
            result.append(speaker)
    return result


# --- Text cleanup -----------------------------------------------------------

_BACKCHANNELS = {"угу", "ага", "мм", "м", "хм", "э", "а", "и", "раз-раз"}

_REPEAT_ARTIFACT = re.compile(r"(?:,\s*)?\b(?:э|а|и|хм|мм)(?:-(?:э|а|и|хм|мм))+\b\s*,?", re.IGNORECASE)
_LONG_ARTIFACT = re.compile(r"\b(?:хмм|мм|ээ|аа)\b", re.IGNORECASE)
_DUPLICATED_WORD = re.compile(r"\b([А-ЯЁа-яё]+)-\1\b", re.IGNORECASE)
_ELLIPSIS = re.compile(r"\s*\.\.\.\s*")
_REPEATED_PUNCT = re.compile(r"([,.;:!?])\1+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?])")
_SENTENCE_START = re.compile(r"(^|[.!?…]\s+)([а-яёa-z])")
_SENTENCE_SPLIT = re.compile(r"[^.!?…]+[.!?…]+|[^.!?…]+$")

_COMMON_MID_SENTENCE_WORDS = set(
    """
    на без в во и а но что это так вот потом сейчас сегодня завтра очень просто можно нужно будет есть был была были
    встречу ассистент статусы разработки скраме ревью устроить знают сформировались хватит вести работу пригласил
    загружаю хожу делики деликах спринт спринты спринтов команде команда команды продуктовой продуктовую процесс
    процессы файлик папку очередь очереди задач задачи таски тасками пользователь пользовательский слой страница
    статья запросов материалы сайт сайта проект проекта направление человек компании компанию год года месяц месяца
    недели неделю день дня время работа работы работу работе делать сделать сделали делали говорить говорю сказал
    сказать понимаю понимаешь знаю знаешь думаю думаешь кажется как бы ли же уже ещё еще только тоже также здесь там
    туда оттуда где когда почему зачем потому поэтому если чтобы или либо при для из от до по с со к ко о об обо у
    за над под через между перед после около вокруг вместо кроме согласно благодаря несмотря всё все всех всем всего
    вся весь этот эта эти этого этой этих этим этими который которая которые которого которой которых которым которыми
    свой своя свои своего своей своих своим своими наш наша наши нашего нашей наших нашим нашими ваш ваша ваши
    вашего вашей ваших вашим вашими их его её ее мой моя мои моего моей моих моим моими твой твоя твои твоего твоей
    твоих твоим твоими один одна одно одни два две три четыре пять шесть семь восемь девять десять двадцать тридцать
    сорок пятьдесят сто тысяча тысячи миллион миллиона первый второй третий четвертый пятый шестой седьмой восьмой
    девятый десятый двадцатый тридцатый новый новая новые нового новой новых новым новыми старый старая старые
    старого старой старых старым старыми большой большая большие большого больших большим большими маленький
    маленькая маленькие маленького маленькой маленьких маленьким маленькими хороший хорошая хорошие хорошего
    хорошей хороших хорошим хорошими плохой плохая плохие плохого плохих плохим плохими главный главная главные
    главного главной главных главным главными важный важная важные важного важной важных важным важными нужный
    нужная нужные нужного нужной нужных нужным нужными конечно наверное например кстати вообще короче значит итак
    соответственно во-первых во-вторых в-третьих ладно хорошо понятно понял да нет ага угу спасибо пожалуйста
    извини извините привет здравствуйте пока давай давайте может быть надо нужно нельзя стоит
    """.split()
)


def _is_backchannel(text: str) -> bool:
    normalized = _strip_punct(text.lower())
    return normalized in _BACKCHANNELS


def _remove_spoken_artifacts(text: str) -> str:
    result = _REPEAT_ARTIFACT.sub(" ", text)
    result = _LONG_ARTIFACT.sub(" ", result)
    result = _DUPLICATED_WORD.sub(r"\1", result)
    result = _ELLIPSIS.sub(". ", result)
    return _collapse_spaces(result)


def _lowercase_common_mid_sentence(text: str) -> str:
    tokens = text.split(" ")
    result: list[str] = []
    at_sentence_start = True
    for token in tokens:
        first_letter = None
        for idx, ch in enumerate(token):
            if ch.isalpha():
                first_letter = idx
                break
        if first_letter is not None:
            end = first_letter
            while end < len(token) and (token[end].isalpha() or token[end] == "-"):
                end += 1
            word = token[first_letter:end]
            if (
                word
                and not at_sentence_start
                and word[0].isupper()
                and all(ch.isalpha() or ch == "-" for ch in word)
                and word.lower() in _COMMON_MID_SENTENCE_WORDS
            ):
                token = token[:first_letter] + word[0].lower() + token[first_letter + 1 :]
        result.append(token)
        stripped = token.strip("»\"')")
        at_sentence_start = bool(stripped) and stripped[-1] in ".!?…"
    return " ".join(result)


def _capitalize_sentences(text: str) -> str:
    return _SENTENCE_START.sub(lambda m: m.group(1) + m.group(2).upper(), text)


def _dedupe_repeated_sentences(text: str) -> str:
    matches = _SENTENCE_SPLIT.findall(text)
    if not matches:
        return text
    result: list[str] = []
    previous = ""
    for sentence in matches:
        sentence = sentence.strip()
        normalized = _strip_punct(sentence.lower())
        if not normalized:
            continue
        if normalized == previous:
            continue
        result.append(sentence)
        previous = normalized
    return _capitalize_sentences(" ".join(result))


def clean_sentence(text: str) -> str:
    result = _collapse_spaces(text.replace("\n", " "))
    result = _remove_spoken_artifacts(result)
    result = _lowercase_common_mid_sentence(result)
    result = _REPEATED_PUNCT.sub(r"\1", result)
    result = _SPACE_BEFORE_PUNCT.sub(r"\1", result)
    result = result.replace(" ,", ",").replace(" .", ".").replace(" !", "!").replace(" ?", "?")
    result = result.strip()
    if not result:
        return result
    return _capitalize_sentences(result)


def _finalize_turn(text: str) -> str:
    result = _remove_spoken_artifacts(text)
    result = _lowercase_common_mid_sentence(result)
    result = _REPEATED_PUNCT.sub(r"\1", result)
    result = _SPACE_BEFORE_PUNCT.sub(r"\1", result)
    result = result.strip()
    result = _capitalize_sentences(result)
    return _dedupe_repeated_sentences(result)


def _make_turns(segments: list[TranscriptSegment]) -> list[dict]:
    groups: list[list] = []  # [speaker, start, texts]
    for segment in segments:
        text = _collapse_spaces(segment.text.replace("\n", " ")).strip()
        if not text or _is_backchannel(text):
            continue
        if groups and _same_speaker(groups[-1][0], segment.speaker):
            groups[-1][2].append(text)
        else:
            groups.append([segment.speaker, segment.start, [text]])
    turns = []
    for speaker, start, texts in groups:
        turns.append(
            {
                "speaker": speaker,
                "start": start,
                "text": _finalize_turn(" ".join(texts)),
            }
        )
    return turns


def _split_long_text(text: str, limit: int = 1400) -> list[str]:
    if len(text) <= limit:
        return [text]
    sentences = [s.strip() for s in _SENTENCE_SPLIT.findall(text)]
    paragraphs: list[str] = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        if current and len(current) + len(sentence) + 1 > limit:
            paragraphs.append(current)
            current = sentence
        else:
            current = sentence if not current else current + " " + sentence
    if current:
        paragraphs.append(current)
    return paragraphs or [text]


def make_text(data: TranscriptionData, metadata: TranscriptMetadata, include_timestamps: bool) -> str:
    lines: list[str] = []
    lines.append(f"Расшифровка: {metadata.title}")
    lines.append(f"Дата: {human_date(metadata.date)}")
    lines.append(f"Длительность: {format_duration(metadata.duration)}")
    lines.append(f"Модель: {metadata.model_title}")
    if metadata.language == "auto":
        lines.append(f"Язык: определён автоматически ({data.language})")
    else:
        lines.append(f"Язык: {metadata.language}")
    speakers = _unique_speakers(data.segments)
    if speakers:
        lines.append(f"Спикеры: {', '.join(speakers)}")
    lines.append(f"Файл записи: {metadata.recording_name}")
    lines.append("")
    lines.append("─" * 48)
    lines.append("")

    for turn in _make_turns(data.segments):
        paragraphs = _split_long_text(turn["text"], 1400)
        prefix = speaker_prefix(turn["speaker"])
        for index, paragraph in enumerate(paragraphs):
            if include_timestamps and index == 0:
                lines.append(f"[{format_duration(turn['start'])}] {prefix}{paragraph}")
            else:
                lines.append(prefix + paragraph)

    result = "\n".join(lines)
    while result.endswith("\n\n"):
        result = result[:-1]
    return result + "\n"


def make_srt(segments: list[TranscriptSegment]) -> str:
    blocks: list[str] = []
    index = 1
    for segment in segments:
        text = clean_sentence(segment.text)
        if not text:
            continue
        prefix = speaker_prefix(segment.speaker)
        blocks.append(str(index))
        blocks.append(
            f"{srt_time(segment.start)} --> {srt_time(max(segment.end, segment.start + 0.2))}"
        )
        blocks.append(prefix + text)
        blocks.append("")
        index += 1
    return "\n".join(blocks)


def write_transcript(
    data: TranscriptionData,
    metadata: TranscriptMetadata,
    transcript_folder: Path,
    base_name: str,
    include_timestamps: bool,
    save_srt: bool,
) -> list[Path]:
    transcript_folder.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    text_path = transcript_folder / f"{base_name}.txt"
    text_path.write_text(make_text(data, metadata, include_timestamps), encoding="utf-8")
    written.append(text_path)
    if save_srt:
        srt_path = transcript_folder / f"{base_name}.srt"
        srt_path.write_text(make_srt(data.segments), encoding="utf-8")
        written.append(srt_path)
    return written
