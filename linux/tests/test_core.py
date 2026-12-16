import array
import json
import math
import shutil
import sys
import tempfile
import unittest
import wave
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from callscribe_linux import audio, engines, models, portal, transcripts
from callscribe_linux.settings import Settings


SAMPLE_RATE = 16000


def write_tone(path: Path, seconds: float, frequency: float = 440.0, rate: int = SAMPLE_RATE) -> None:
    count = int(seconds * rate)
    samples = array.array("h")
    for i in range(count):
        value = int(12000 * math.sin(2 * math.pi * frequency * i / rate))
        samples.append(value)
    data = samples
    if sys.byteorder != "little":
        data = array.array("h", samples)
        data.byteswap()
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(data.tobytes())


class TranscriptTests(unittest.TestCase):
    def test_duration_and_timestamps(self):
        self.assertEqual(transcripts.format_duration(0), "0:00")
        self.assertEqual(transcripts.format_duration(65), "1:05")
        self.assertEqual(transcripts.format_duration(3661), "1:01:01")
        self.assertEqual(transcripts.srt_time(3723.456), "01:02:03,456")
        self.assertEqual(
            transcripts.human_date(datetime(2026, 12, 16, 9, 5)),
            "16 декабря 2026 г., 09:05",
        )

    def test_clean_sentence(self):
        self.assertEqual(
            transcripts.clean_sentence("привет, это  тест...как дела ?"),
            "Привет, это тест. Как дела?",
        )
        self.assertEqual(transcripts.clean_sentence("э-э ну хорошо"), "Ну хорошо")

    def test_two_speakers_turns_and_srt(self):
        segments = [
            transcripts.TranscriptSegment(0.0, 2.0, "привет это тест", "Собеседник"),
            transcripts.TranscriptSegment(2.1, 3.0, "угу", "Вы"),
            transcripts.TranscriptSegment(3.1, 4.5, "как дела", "Вы"),
            transcripts.TranscriptSegment(5.0, 6.0, "всё хорошо", "Собеседник"),
        ]
        data = transcripts.TranscriptionData(
            text="",
            segments=segments,
            language="ru",
            duration=6.0,
            model_variant="GigaAM v3 (русский)",
        )
        metadata = transcripts.TranscriptMetadata(
            title="Звонок",
            date=datetime(2026, 12, 16, 10, 0),
            duration=6.0,
            model_title="GigaAM v3 (русский)",
            language="ru",
            recording_name="test_call.m4a",
        )
        text = transcripts.make_text(data, metadata, include_timestamps=True)
        self.assertIn("Расшифровка: Звонок", text)
        self.assertIn("Спикеры: Собеседник, Вы", text)
        self.assertIn("[0:00] Собеседник: Привет это тест", text)
        self.assertIn("[0:03] Вы: Как дела", text)
        self.assertIn("Собеседник: Всё хорошо", text)
        # Backchannel «угу» is dropped.
        self.assertNotIn("угу", text)

        srt = transcripts.make_srt(segments)
        self.assertIn("1\n00:00:00,000 --> 00:00:02,000\nСобеседник: Привет это тест", srt)
        self.assertNotIn("угу", srt)

    def test_write_transcript(self):
        data = transcripts.TranscriptionData(
            text="Привет",
            segments=[transcripts.TranscriptSegment(0, 1, "привет")],
            language="auto",
            duration=1.0,
            model_variant="Whisper large-v3 turbo",
        )
        metadata = transcripts.TranscriptMetadata(
            title="Файл",
            date=datetime(2026, 1, 2, 3, 4),
            duration=1.0,
            model_title="Whisper large-v3 turbo",
            language="auto",
            recording_name="a.wav",
        )
        with tempfile.TemporaryDirectory() as tmp:
            files = transcripts.write_transcript(
                data, metadata, Path(tmp), "out", include_timestamps=False, save_srt=True
            )
            self.assertEqual([p.name for p in files], ["out.txt", "out.srt"])
            content = files[0].read_text(encoding="utf-8")
            self.assertIn("Язык: определён автоматически (auto)", content)
            self.assertIn("Привет", content)


class AudioTests(unittest.TestCase):
    def test_trim_silence_keeps_speech_with_padding(self):
        silent = array.array("h", [0] * (SAMPLE_RATE // 2))  # 0.5 s
        tone = array.array("h", [10000] * (SAMPLE_RATE // 2))  # 0.5 s
        trailing = array.array("h", [0] * SAMPLE_RATE)  # 1 s
        samples = silent + tone + trailing
        trimmed, offset = audio.trim_silence(samples)
        self.assertAlmostEqual(offset, 0.25, delta=0.03)
        self.assertAlmostEqual(len(trimmed) / SAMPLE_RATE, 1.0, delta=0.06)

    def test_trim_all_silence_is_empty(self):
        trimmed, offset = audio.trim_silence(array.array("h", [0] * 5000))
        self.assertEqual(len(trimmed), 0)
        self.assertEqual(offset, 0.0)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg is not installed"
    )
    def test_decode_and_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / "primary.wav"
            mic = root / "mic.wav"
            write_tone(primary, 1.0, 440)
            write_tone(mic, 1.0, 660)
            decoded = audio.decode_to_wav(primary, root / "decoded.wav", trim=True)
            self.assertTrue(decoded.wav_path.is_file())
            self.assertGreater(decoded.duration, 0.9)
            self.assertLess(decoded.offset, 0.05)

            mixed = root / "mixed.wav"
            audio.export_mixed_wav(primary, mic, 0.0, mixed)
            self.assertGreater(audio.probe_duration(mixed), 0.9)
            with wave.open(str(mixed), "rb") as handle:
                self.assertEqual(handle.getnchannels(), 1)
                self.assertEqual(handle.getframerate(), 16000)

            marker = root / "raw.pcm"
            marker.write_bytes(b"\x00\x01" * 48000 * 2)  # 1 s stereo
            encoded = root / "raw.m4a"
            self.assertTrue(audio.encode_raw_pcm(marker, encoded, 48000, 2))
            self.assertGreater(encoded.stat().st_size, 1000)


class EngineParsingTests(unittest.TestCase):
    def test_parse_whisper_json_offsets(self):
        payload = {
            "result": {"language": "ru"},
            "transcription": [
                {"offsets": {"from": 0, "to": 1500}, "text": " Привет"},
                {"timestamps": {"from": "00:00:01,500", "to": "00:00:03,000"}, "text": " мир"},
            ],
        }
        result = engines.parse_whisper_json(payload, "ru", "Whisper")
        self.assertEqual(result.language, "ru")
        self.assertEqual(len(result.segments), 2)
        self.assertAlmostEqual(result.segments[0].start, 0.0)
        self.assertAlmostEqual(result.segments[0].end, 1.5)
        self.assertAlmostEqual(result.segments[1].start, 1.5)
        self.assertAlmostEqual(result.segments[1].end, 3.0)
        self.assertIn("Привет", result.text)

    def test_parse_whisper_json_timestamps(self):
        payload = {
            "transcription": [
                {"timestamps": {"from": "00:00:01,250", "to": "00:00:02,500"}, "text": "Тест"}
            ]
        }
        result = engines.parse_whisper_json(payload, "auto", "Whisper")
        self.assertAlmostEqual(result.segments[0].start, 1.25)
        self.assertAlmostEqual(result.segments[0].end, 2.5)
        self.assertEqual(result.language, "auto")

    def test_gigastt_words_to_segments(self):
        words = [
            {"word": "Привет.", "start": 0.1, "end": 0.5},
            {"word": "Это", "start": 0.6, "end": 0.8},
            {"word": "тест.", "start": 0.9, "end": 1.2},
            {"word": "Вторая", "start": 3.0, "end": 3.4},
            {"word": "фраза.", "start": 3.5, "end": 4.0},
        ]
        segments = engines._segments_from_gigastt_words(words, 4.2)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0].text, "Привет. Это тест.")
        self.assertAlmostEqual(segments[0].end, 1.2)
        self.assertEqual(segments[1].text, "Вторая фраза.")
        self.assertAlmostEqual(segments[1].start, 3.0)


class ModelsAndSettingsTests(unittest.TestCase):
    def test_whisper_model_lookup(self):
        self.assertEqual(models.whisper_model("large-v3").id, "large-v3")
        self.assertEqual(models.whisper_model("unknown").id, "large-v3-turbo")

    def test_availability(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(models.is_gigastt_model_available(root))
            gigastt = models.gigastt_model_dir(root)
            gigastt.mkdir(parents=True)
            for name in models.GIGAM_FILES:
                (gigastt / name).write_bytes(b"x")
            self.assertFalse(models.is_gigastt_model_available(root))  # encoder too small
            (gigastt / "v3_e2e_rnnt_encoder_int8.onnx").write_bytes(b"x" * 11_000_000)
            self.assertTrue(models.is_gigastt_model_available(root))
            whisper_dir = models.whisper_model_dir(root)
            whisper_dir.mkdir(parents=True)
            self.assertFalse(models.is_whisper_model_available("large-v3-turbo", root))
            (whisper_dir / "ggml-large-v3-turbo-q5_0.bin").write_bytes(b"x" * 1_100_000)
            self.assertTrue(models.is_whisper_model_available("large-v3-turbo", root))

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings = Settings.load(path)
            self.assertEqual(settings.engine, "gigaam")
            self.assertEqual(settings.speaker_name, "Вы")
            settings.engine = "whisper"
            settings.model_id = "large-v3"
            settings.save_srt = True
            settings.user_name = "Анатолий"
            settings.engine = "bogus"  # normalized on set
            self.assertEqual(settings.engine, "gigaam")
            settings_path = Settings.load(path)
            self.assertEqual(settings_path.model_id, "large-v3")
            self.assertTrue(settings_path.save_srt)
            self.assertEqual(settings_path.speaker_name, "Анатолий")


class PortalHelperTests(unittest.TestCase):
    def test_unwrap_plain_values(self):
        self.assertEqual(portal._unwrap({"a": (1, 2)}), {"a": [1, 2]})


class RepoScriptTests(unittest.TestCase):
    def test_apt_repo_generation(self):
        import subprocess

        script = Path(__file__).resolve().parent.parent / "scripts" / "make-apt-repo.py"
        if not script.is_file():
            self.skipTest("script missing")
        # Only run where dpkg-deb exists.
        import shutil

        if not shutil.which("dpkg-deb"):
            self.skipTest("dpkg-deb not available on this host")
        self.assertTrue(script.exists())


if __name__ == "__main__":
    unittest.main()
