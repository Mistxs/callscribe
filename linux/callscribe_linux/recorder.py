"""Recording system audio, microphone and screen on Linux.

Audio uses PulseAudio/PipeWire-Pulse tools (pactl/parec); screen video uses
GStreamer with xdg-desktop-portal (Wayland) or X11 ximagesrc fallback.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import audio, paths
from .portal import PortalError, ScreenCastPortal


class RecorderError(RuntimeError):
    pass


PCM_RATE = 48_000
SYSTEM_CHANNELS = 2
MIC_CHANNELS = 1

TITLES = {"call": "Звонок", "screen": "Видео экрана"}


@dataclass
class ActiveRecording:
    kind: str
    primary_url: Path
    microphone_url: Path | None
    started_at: datetime
    started_monotonic: float
    warning: str | None = None

    @property
    def title(self) -> str:
        return TITLES.get(self.kind, self.kind)


@dataclass
class RecordingOutput:
    kind: str
    primary_url: Path
    microphone_url: Path | None
    microphone_offset: float
    started_at: datetime
    ended_at: datetime
    warning: str | None = None

    @property
    def duration(self) -> float:
        return max(0.0, (self.ended_at - self.started_at).total_seconds())

    @property
    def base_name(self) -> str:
        return self.primary_url.stem

    @property
    def title(self) -> str:
        return TITLES.get(self.kind, self.kind)


def _pactl_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    return env


def _run_pactl(*args: str) -> tuple[int, str]:
    binary = shutil.which("pactl")
    if not binary:
        raise RecorderError(
            "Не найден pactl. Установите пакет pulseaudio-utils (и pipewire-pulse для PipeWire)."
        )
    try:
        result = subprocess.run(
            [binary, *args], capture_output=True, text=True, env=_pactl_env(), timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RecorderError(f"Не удалось выполнить pactl: {exc}") from exc
    return result.returncode, (result.stdout or "").strip()


def _parse_pactl_info(field: str) -> str | None:
    code, output = _run_pactl("info")
    if code != 0:
        raise RecorderError(
            "Звуковой сервер PulseAudio/PipeWire не запущен или недоступен. "
            "Проверьте, что pipewire-pulse (или pulseaudio) работает."
        )
    prefix = field.lower() + ":"
    for line in output.splitlines():
        if line.strip().lower().startswith(prefix):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def default_sink() -> str | None:
    code, output = _run_pactl("get-default-sink")
    if code == 0 and output:
        value = output.splitlines()[0].strip()
        if value and not value.startswith("@"):
            return value
    value = _parse_pactl_info("Default Sink")
    if value and not value.startswith("@"):
        return value
    # Fallback: first real sink (useful when WirePlumber/pulse isn't managing defaults).
    code, output = _run_pactl("list", "short", "sinks")
    if code == 0:
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                return parts[1]
    return None


def default_source() -> str | None:
    code, output = _run_pactl("get-default-source")
    if code == 0 and output:
        value = output.splitlines()[0].strip()
        if value and not value.startswith("@"):
            return value
    value = _parse_pactl_info("Default Source")
    if value and not value.startswith("@"):
        return value
    code, output = _run_pactl("list", "short", "sources")
    if code == 0:
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 2 and not parts[1].endswith(".monitor"):
                return parts[1]
    return None


def monitor_source_for_sink(sink: str) -> str:
    if sink.endswith(".monitor"):
        return sink
    return f"{sink}.monitor"


def _read_tail(path: Path, limit: int = 2000) -> str:
    try:
        data = path.read_bytes()[-limit:]
        text = data.decode("utf-8", "replace")
        lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
        return " | ".join(lines[-5:])
    except Exception:
        return ""


class Recorder:
    def __init__(self) -> None:
        self._state: dict | None = None
        self._active: ActiveRecording | None = None

    @property
    def is_recording(self) -> bool:
        return self._state is not None

    @property
    def active(self) -> ActiveRecording | None:
        return self._active

    def _stop_process(self, proc: subprocess.Popen | None, timeout: float) -> None:
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            proc.send_signal(signal.SIGINT)
        except OSError:
            return
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass

    def _cleanup_failed(self) -> None:
        state = self._state
        self._state = None
        self._active = None
        if not state:
            return
        for proc in state.get("processes", []):
            self._stop_process(proc, 2.0)
        for handle in state.get("handles", []):
            try:
                handle.close()
            except Exception:
                pass
        portal = state.get("portal")
        if portal is not None:
            try:
                portal.close()
            except Exception:
                pass
        tmpdir = state.get("tmpdir")
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def _start_parec(
        self,
        device: str,
        channels: int,
        raw_path: Path,
        log_handle,
    ) -> tuple[subprocess.Popen, object, float]:
        binary = shutil.which("parec")
        if not binary:
            raise RecorderError(
                "Не найден parec. Установите пакет pulseaudio-utils (и pipewire-pulse для PipeWire)."
            )
        raw_handle = open(raw_path, "wb")
        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                [
                    binary,
                    f"--device={device}",
                    "--format=s16le",
                    f"--rate={PCM_RATE}",
                    f"--channels={channels}",
                    "--latency-msec=20",
                ],
                stdout=raw_handle,
                stderr=log_handle,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            raw_handle.close()
            raise RecorderError(f"Не удалось запустить parec: {exc}") from exc
        return proc, raw_handle, started

    def _check_alive(self, proc: subprocess.Popen, log_path: Path, what: str, delay: float = 0.3) -> None:
        time.sleep(delay)
        if proc.poll() is not None:
            detail = _read_tail(log_path)
            raise RecorderError(f"{what} не запустился. {detail}".strip())

    def _require_gst(self, element: str, package: str) -> None:
        inspect = shutil.which("gst-inspect-1.0")
        if not inspect:
            raise RecorderError(
                "Не найден GStreamer (gst-inspect-1.0). Установите gstreamer1.0-tools."
            )
        result = subprocess.run(
            [inspect, element], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        if result.returncode != 0:
            raise RecorderError(
                f"В GStreamer отсутствует элемент {element}. Установите пакет {package}."
            )

    @staticmethod
    def _gst_quote(path: Path) -> str:
        value = str(path).replace("\\", "\\\\").replace('"', '\\"')
        return f'"{value}"'

    def _start_screen_video(self, tmpdir: Path, log_handle) -> tuple[subprocess.Popen, object]:
        gst = shutil.which("gst-launch-1.0")
        if not gst:
            raise RecorderError(
                "Не найден gst-launch-1.0. Установите пакет gstreamer1.0-tools."
            )
        video_path = tmpdir / "video.mp4"
        for element, package in (
            ("videorate", "gstreamer1.0-plugins-good"),
            ("videoconvert", "gstreamer1.0-plugins-base"),
            ("x264enc", "gstreamer1.0-plugins-ugly"),
            ("h264parse", "gstreamer1.0-plugins-bad"),
            ("mp4mux", "gstreamer1.0-plugins-good"),
        ):
            self._require_gst(element, package)

        session_type = (os.environ.get("XDG_SESSION_TYPE") or "").lower()
        is_wayland = session_type == "wayland" or (
            not session_type and bool(os.environ.get("WAYLAND_DISPLAY"))
        )
        portal = None
        pass_fds: tuple[int, ...] = ()
        if is_wayland:
            self._require_gst("pipewiresrc", "gstreamer1.0-pipewire")
            portal = ScreenCastPortal()
            try:
                stream = portal.open()
            except PortalError as exc:
                portal.close()
                raise RecorderError(str(exc)) from exc
            tokens = [
                gst, "-e", "-q",
                "pipewiresrc",
                f"path={stream.node_id}",
                f"fd={portal.fd}",
                "do-timestamp=true",
                "!",
            ]
            pass_fds = (int(portal.fd),)
        else:
            if not os.environ.get("DISPLAY"):
                raise RecorderError(
                    "Нет графической сессии (ни Wayland, ни X11). Запись экрана невозможна."
                )
            self._require_gst("ximagesrc", "gstreamer1.0-x")
            tokens = [gst, "-e", "-q", "ximagesrc", "use-damage=false", "show-pointer=true", "!"]

        tokens += [
            "videorate", "!",
            "video/x-raw,framerate=30/1", "!",
            "queue", "max-size-buffers=2", "leaky=downstream", "!",
            "videoconvert", "!",
            "video/x-raw,format=I420", "!",
            "x264enc", "tune=zerolatency", "speed-preset=veryfast",
            "bitrate=3000", "key-int-max=60", "!",
            "h264parse", "config-interval=1", "!",
            "mp4mux", "!",
            "filesink", f"location={self._gst_quote(video_path)}",
        ]
        try:
            proc = subprocess.Popen(
                tokens,
                stdout=log_handle,
                stderr=log_handle,
                stdin=subprocess.DEVNULL,
                pass_fds=pass_fds,
            )
        except OSError as exc:
            if portal is not None:
                portal.close()
            raise RecorderError(f"Не удалось запустить захват экрана: {exc}") from exc
        return proc, portal

    def start(
        self,
        kind: str,
        include_microphone: bool,
        library: Path,
    ) -> ActiveRecording:
        if self._state is not None:
            raise RecorderError("Запись уже идёт.")
        if kind not in ("call", "screen"):
            raise RecorderError(f"Неизвестный тип записи: {kind}")

        recordings = paths.ensure_dir(paths.recordings_folder(library))
        now = datetime.now()
        name = f"{now.strftime('%Y-%m-%d_%H-%M-%S')}_{kind}"
        tmpdir = Path(tempfile.mkdtemp(prefix=".callscribe-", dir=str(recordings)))
        log_path = tmpdir / "capture.log"
        log_handle = open(log_path, "wb")
        state: dict = {
            "kind": kind,
            "tmpdir": tmpdir,
            "log_path": log_path,
            "log_handle": log_handle,
            "processes": [],
            "handles": [log_handle],
            "portal": None,
            "name": name,
            "recordings": recordings,
            "warning": None,
            "mic_offset": 0.0,
        }
        self._state = state

        try:
            if kind == "screen":
                proc_video, portal = self._start_screen_video(tmpdir, log_handle)
                state["processes"].append(proc_video)
                state["video_proc"] = proc_video
                state["portal"] = portal
                self._check_alive(proc_video, log_path, "Захват экрана", 0.4)

            sink = default_sink()
            if not sink:
                raise RecorderError(
                    "Не найден звуковой вывод (sink). Проверьте PipeWire/PulseAudio."
                )
            device = monitor_source_for_sink(sink)
            sys_raw = tmpdir / "system.pcm"
            proc_sys, handle_sys, sys_started = self._start_parec(
                device, SYSTEM_CHANNELS, sys_raw, log_handle
            )
            state["processes"].append(proc_sys)
            state["handles"].append(handle_sys)
            state["sys_raw"] = sys_raw
            state["sys_proc"] = proc_sys
            self._check_alive(proc_sys, log_path, "Запись системного звука", 0.25)

            started_monotonic = time.monotonic()
            recording_started_at = datetime.now()
            if include_microphone:
                source = default_source()
                warning = None
                if not source:
                    warning = "Микрофон не найден: запись только системного звука."
                else:
                    mic_raw = tmpdir / "microphone.pcm"
                    proc_mic, handle_mic, mic_started = self._start_parec(
                        source, MIC_CHANNELS, mic_raw, log_handle
                    )
                    state["processes"].append(proc_mic)
                    state["handles"].append(handle_mic)
                    state["mic_raw"] = mic_raw
                    state["mic_proc"] = proc_mic
                    try:
                        self._check_alive(proc_mic, log_path, "Запись микрофона", 0.2)
                        state["mic_offset"] = max(0.0, mic_started - sys_started)
                    except RecorderError:
                        self._stop_process(proc_mic, 1.0)
                        state["mic_proc"] = None
                        state["mic_raw"] = None
                        warning = "Микрофон не запустился: запись только системного звука."
                state["warning"] = warning

            if kind == "call":
                primary = recordings / f"{name}.m4a"
            else:
                primary = recordings / f"{name}.mp4"
            mic_url = recordings / f"{name}.mic.m4a" if state.get("mic_proc") else None
            active = ActiveRecording(
                kind=kind,
                primary_url=primary,
                microphone_url=mic_url,
                started_at=recording_started_at,
                started_monotonic=started_monotonic,
                warning=state.get("warning"),
            )
            self._active = active
            paths.log_info(f"Запись начата: {kind}, {primary.name}")
            return active
        except Exception:
            self._cleanup_failed()
            raise

    def stop(self) -> RecordingOutput:
        state = self._state
        active = self._active
        if state is None or active is None:
            raise RecorderError("Запись не идёт.")
        self._state = None
        self._active = None
        ended_at = datetime.now()
        tmpdir: Path = state["tmpdir"]
        log_path: Path = state["log_path"]
        warning = state.get("warning")
        name: str = state["name"]
        recordings: Path = state["recordings"]
        kind: str = state["kind"]

        output: RecordingOutput | None = None
        try:
            # Stop captures first.
            for proc in reversed(state.get("processes", [])):
                self._stop_process(proc, 4.0 if proc is not state.get("video_proc") else 12.0)
            portal = state.get("portal")
            if portal is not None:
                try:
                    portal.close()
                except Exception:
                    pass
            for handle in state.get("handles", []):
                try:
                    handle.close()
                except Exception:
                    pass

            sys_raw: Path | None = state.get("sys_raw")
            mic_raw: Path | None = state.get("mic_raw")
            sys_temp = tmpdir / "system.m4a"
            mic_temp = tmpdir / "microphone.m4a"
            sys_ok = False
            mic_ok = False
            try:
                sys_ok = bool(sys_raw) and audio.encode_raw_pcm(
                    sys_raw, sys_temp, PCM_RATE, SYSTEM_CHANNELS
                )
            except audio.AudioError as exc:
                warning = _merge_warning(warning, f"Системный звук не сохранён: {exc}")
            try:
                mic_ok = bool(mic_raw) and audio.encode_raw_pcm(
                    mic_raw, mic_temp, PCM_RATE, MIC_CHANNELS
                )
            except audio.AudioError as exc:
                warning = _merge_warning(warning, f"Микрофон не сохранён: {exc}")

            mic_final: Path | None = None
            primary_final: Path

            if kind == "call":
                primary_final = recordings / f"{name}.m4a"
                if sys_ok:
                    os.replace(sys_temp, primary_final)
                    if mic_ok:
                        mic_final = recordings / f"{name}.mic.m4a"
                        os.replace(mic_temp, mic_final)
                elif mic_ok:
                    os.replace(mic_temp, primary_final)
                    warning = _merge_warning(
                        warning,
                        "Системный звук не записался: сохранён только микрофон.",
                    )
                else:
                    raise RecorderError(
                        "Запись не содержит аудио. Проверьте PipeWire/PulseAudio (parec, monitor-источник)."
                    )
                paths.log_info(f"Запись сохранена: {primary_final}")
            else:
                primary_final = recordings / f"{name}.mp4"
                video_path = tmpdir / "video.mp4"
                if not video_path.is_file() or video_path.stat().st_size == 0:
                    detail = _read_tail(log_path)
                    raise RecorderError(
                        f"Видео не записалось. {detail or 'Проверьте GStreamer и xdg-desktop-portal.'}"
                    )
                if sys_ok and mic_ok:
                    audio.mux_video_audio(video_path, sys_temp, primary_final)
                    mic_final = recordings / f"{name}.mic.m4a"
                    os.replace(mic_temp, mic_final)
                elif sys_ok:
                    audio.mux_video_audio(video_path, sys_temp, primary_final)
                elif mic_ok:
                    audio.mux_video_audio(video_path, mic_temp, primary_final)
                    warning = _merge_warning(
                        warning,
                        "Системный звук не записался: в видео только микрофон.",
                    )
                else:
                    audio.mux_video_audio(video_path, None, primary_final)
                    warning = _merge_warning(warning, "Видео записано без звука.")
                paths.log_info(f"Видео сохранено: {primary_final}")

            output = RecordingOutput(
                kind=kind,
                primary_url=primary_final,
                microphone_url=mic_final,
                microphone_offset=float(state.get("mic_offset", 0.0)),
                started_at=active.started_at,
                ended_at=ended_at,
                warning=warning,
            )
            return output
        except audio.AudioError as exc:
            raise RecorderError(str(exc)) from exc
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
            if output is None:
                paths.log_error(f"Ошибка остановки записи: {_read_tail(log_path)}")


def _merge_warning(existing: str | None, new: str | None) -> str | None:
    if not new:
        return existing
    if not existing:
        return new
    return f"{existing} {new}"


# Recording kind helpers (compatible with the macOS titles).
def kind_title(kind: str) -> str:
    return TITLES.get(kind, kind)
