"""GTK3 user interface with a tray icon (Ayatana AppIndicator).

Everything network/model related runs in background threads; GTK is only
touched on the main loop via GLib.idle_add.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import __version__, audio, models, paths, recorder, transcriber, transcripts
from .recorder import Recorder
from .settings import Settings

Gtk = None
Gio = None
GLib = None
AppIndicator = None


def _load_gtk() -> None:
    global Gtk, Gio, GLib, AppIndicator
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gio as _Gio, GLib as _GLib, Gtk as _Gtk

    Gtk, Gio, GLib = _Gtk, _Gio, _GLib
    indicator_module = None
    for namespace, version in (
        ("AyatanaAppIndicator3", "0.1"),
        ("AppIndicator3", "0.1"),
    ):
        try:
            gi.require_version(namespace, version)
            module = __import__("gi.repository", fromlist=[namespace])
            indicator_module = getattr(module, namespace)
            break
        except Exception:
            continue
    AppIndicator = indicator_module


def _notify(title: str, body: str) -> None:
    import shutil
    import subprocess

    binary = shutil.which("notify-send")
    if not binary:
        return
    try:
        subprocess.Popen(
            [binary, "-a", "CallScribe", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def _open_path(target: Path) -> None:
    import shutil
    import subprocess

    binary = shutil.which("xdg-open")
    if not binary:
        return
    try:
        subprocess.Popen(
            [binary, str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


class CallScribeUI:
    def __init__(self, gtk_app) -> None:
        self.gtk_app = gtk_app
        self.settings = Settings.load()
        self.recorder = Recorder()
        self.active: recorder.ActiveRecording | None = None
        self.busy = False
        self.busy_text = ""
        self.progress_fraction: float | None = None
        self.idle_status = "Готово"
        self.last_error: str | None = None
        self.warning: str | None = None
        self.last_transcript: Path | None = None
        self.last_recording: recorder.RecordingOutput | None = None
        self.last_mixed: Path | None = None
        self.settings_window = None
        self.settings_progress = None
        self.settings_status_label = None
        self.settings_download_button = None
        self.settings_model_combo = None
        self._closing = False

        self._build_window()
        self._build_tray()
        self._refresh()
        GLib.timeout_add(500, self._on_tick)

    # --- Window -------------------------------------------------------------

    def _build_window(self) -> None:
        self.window = Gtk.ApplicationWindow(application=self.gtk_app, title="CallScribe")
        self.window.set_default_size(420, -1)
        icon_path = paths.bundled_assets_dir() / "callscribe.png"
        if icon_path.is_file():
            try:
                self.window.set_icon_from_file(str(icon_path))
            except Exception:
                pass
        self.window.connect("delete-event", self._on_window_delete)

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title("CallScribe")
        header.set_subtitle(f"Локальная расшифровка · v{__version__}")
        self.window.set_titlebar(header)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(16)
        self.window.add(outer)

        self.status_label = Gtk.Label(label="Готово")
        self.status_label.set_xalign(0)
        self.status_label.set_line_wrap(True)
        outer.pack_start(self.status_label, False, False, 0)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_no_show_all(True)
        outer.pack_start(self.progress_bar, False, False, 0)

        self.warning_label = Gtk.Label(label="")
        self.warning_label.set_xalign(0)
        self.warning_label.set_line_wrap(True)
        self.warning_label.set_no_show_all(True)
        outer.pack_start(self.warning_label, False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        outer.pack_start(grid, False, False, 4)

        self.btn_call = Gtk.Button(label="Записать звонок (аудио)")
        self.btn_call.connect("clicked", lambda *_: self.start_recording("call"))
        grid.attach(self.btn_call, 0, 0, 1, 1)

        self.btn_screen = Gtk.Button(label="Записать экран (видео)")
        self.btn_screen.connect("clicked", lambda *_: self.start_recording("screen"))
        grid.attach(self.btn_screen, 0, 1, 1, 1)

        self.btn_stop = Gtk.Button(label="Остановить запись")
        self.btn_stop.get_style_context().add_class("destructive-action")
        self.btn_stop.connect("clicked", lambda *_: self.stop_recording())
        grid.attach(self.btn_stop, 0, 2, 1, 1)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        outer.pack_start(separator, False, False, 2)

        self.btn_transcribe = Gtk.Button(label="Расшифровать файл…")
        self.btn_transcribe.connect("clicked", lambda *_: self.choose_file_for_transcription())
        outer.pack_start(self.btn_transcribe, False, False, 0)

        self.btn_mix = Gtk.Button(label="Сделать один аудиофайл (.wav)")
        self.btn_mix.connect("clicked", lambda *_: self.choose_file_for_mix())
        outer.pack_start(self.btn_mix, False, False, 0)

        self.btn_open_transcript = Gtk.Button(label="Открыть последнюю расшифровку")
        self.btn_open_transcript.connect("clicked", lambda *_: self.open_last_transcript())
        outer.pack_start(self.btn_open_transcript, False, False, 0)

        self.btn_open_transcripts_folder = Gtk.Button(label="Открыть папку расшифровок")
        self.btn_open_transcripts_folder.connect(
            "clicked", lambda *_: self.open_transcripts_folder()
        )
        outer.pack_start(self.btn_open_transcripts_folder, False, False, 0)

        separator2 = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        outer.pack_start(separator2, False, False, 2)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_settings = Gtk.Button(label="Настройки…")
        self.btn_settings.connect("clicked", lambda *_: self.open_settings())
        bottom.pack_start(self.btn_settings, True, True, 0)
        self.btn_quit = Gtk.Button(label="Выйти")
        self.btn_quit.connect("clicked", lambda *_: self.quit())
        bottom.pack_start(self.btn_quit, True, True, 0)
        outer.pack_start(bottom, False, False, 0)

        self.window.show_all()
        self.progress_bar.hide()
        self.warning_label.hide()

    def _on_window_delete(self, widget, event):
        if self._closing:
            return False
        if self.indicator is not None:
            self.window.hide()
            return True
        self.quit()
        return True

    def present(self) -> None:
        self.window.show_all()
        self.window.present()
        self._refresh()

    # --- Tray ---------------------------------------------------------------

    def _build_tray(self) -> None:
        self.indicator = None
        if AppIndicator is None:
            return
        try:
            icon = paths.bundled_assets_dir() / "callscribe.png"
            icon_name = str(icon) if icon.is_file() else "audio-input-microphone"
            indicator = AppIndicator.Indicator.new(
                "callscribe", icon_name, AppIndicator.IndicatorCategory.APPLICATION_STATUS
            )
            indicator.set_title("CallScribe")
            menu = Gtk.Menu()
            self.tray_status = Gtk.MenuItem(label="Готово")
            self.tray_status.set_sensitive(False)
            menu.append(self.tray_status)
            menu.append(Gtk.SeparatorMenuItem())
            self.tray_call = Gtk.MenuItem(label="Записать звонок (аудио)")
            self.tray_call.connect("activate", lambda *_: self.start_recording("call"))
            menu.append(self.tray_call)
            self.tray_screen = Gtk.MenuItem(label="Записать экран (видео)")
            self.tray_screen.connect("activate", lambda *_: self.start_recording("screen"))
            menu.append(self.tray_screen)
            self.tray_stop = Gtk.MenuItem(label="Остановить запись")
            self.tray_stop.connect("activate", lambda *_: self.stop_recording())
            menu.append(self.tray_stop)
            menu.append(Gtk.SeparatorMenuItem())
            self.tray_transcribe = Gtk.MenuItem(label="Расшифровать файл…")
            self.tray_transcribe.connect(
                "activate", lambda *_: self.choose_file_for_transcription()
            )
            menu.append(self.tray_transcribe)
            tray_open_transcript = Gtk.MenuItem(label="Открыть последнюю расшифровку")
            tray_open_transcript.connect("activate", lambda *_: self.open_last_transcript())
            self.tray_open_transcript = tray_open_transcript
            menu.append(tray_open_transcript)
            tray_folder = Gtk.MenuItem(label="Открыть папку расшифровок")
            tray_folder.connect("activate", lambda *_: self.open_transcripts_folder())
            menu.append(tray_folder)
            menu.append(Gtk.SeparatorMenuItem())
            tray_settings = Gtk.MenuItem(label="Настройки…")
            tray_settings.connect("activate", lambda *_: self.open_settings())
            menu.append(tray_settings)
            tray_quit = Gtk.MenuItem(label="Выйти")
            tray_quit.connect("activate", lambda *_: self.quit())
            menu.append(tray_quit)
            menu.show_all()
            indicator.set_menu(menu)
            indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.indicator = indicator
            self.tray_menu = menu
        except Exception as exc:
            paths.log_error(f"Не удалось создать индикатор трея: {exc}")
            self.indicator = None

    # --- State refresh ------------------------------------------------------

    def _current_status(self) -> str:
        if self.active is not None:
            elapsed = time.monotonic() - self.active.started_monotonic
            return f"Идёт запись: {self.active.title} — {transcripts.format_duration(elapsed)}"
        if self.busy:
            return self.busy_text or "Обработка…"
        return self.idle_status

    def _refresh(self) -> None:
        status = self._current_status()
        if self.status_label is not None:
            self.status_label.set_text(status)
        if hasattr(self, "tray_status"):
            self.tray_status.set_label(status[:80])
        recording = self.active is not None
        allow_actions = not recording and not self.busy
        if hasattr(self, "btn_call"):
            self.btn_call.set_sensitive(allow_actions)
            self.btn_screen.set_sensitive(allow_actions)
            self.btn_stop.set_sensitive(recording and not self.busy)
            self.btn_transcribe.set_sensitive(allow_actions)
            self.btn_mix.set_sensitive(allow_actions)
            self.btn_settings.set_sensitive(not self.busy)
            self.btn_open_transcript.set_sensitive(
                self.last_transcript is not None and self.last_transcript.is_file()
            )
        if hasattr(self, "tray_call"):
            self.tray_call.set_sensitive(allow_actions)
            self.tray_screen.set_sensitive(allow_actions)
            self.tray_stop.set_sensitive(recording and not self.busy)
            self.tray_transcribe.set_sensitive(allow_actions)
            self.tray_open_transcript.set_sensitive(
                self.last_transcript is not None and self.last_transcript.is_file()
            )
        if self.progress_bar is not None:
            if self.busy:
                self.progress_bar.show()
                if self.progress_fraction is not None:
                    self.progress_bar.set_fraction(
                        max(0.0, min(1.0, self.progress_fraction))
                    )
                    self.progress_bar.set_text(f"{int(self.progress_fraction * 100)}%")
                    self.progress_bar.set_show_text(True)
                else:
                    self.progress_bar.set_show_text(False)
            else:
                self.progress_bar.hide()
        if self.warning_label is not None:
            text = self.warning or ""
            if text:
                self.warning_label.set_text("⚠ " + text)
                self.warning_label.show()
            else:
                self.warning_label.set_text("")
                self.warning_label.hide()

    def _on_tick(self) -> bool:
        if self._closing:
            return False
        if self.busy and self.progress_fraction is None and self.progress_bar is not None:
            self.progress_bar.pulse()
        if self.active is not None or self.busy:
            self._refresh()
        else:
            # status may have changed from a callback; cheap to keep in sync
            status = self._current_status()
            if self.status_label is not None and self.status_label.get_text() != status:
                self._refresh()
        return True

    def _set_busy(self, busy: bool, text: str = "", fraction: float | None = None) -> None:
        self.busy = busy
        self.busy_text = text
        self.progress_fraction = fraction
        self._refresh()

    def _fail(self, message: str, title: str = "Ошибка") -> None:
        paths.log_error(message)
        self.busy = False
        self.busy_text = ""
        self.progress_fraction = None
        self.last_error = message
        self.idle_status = f"{title}: {message}"
        self._refresh()
        _notify("CallScribe", f"{title}: {message}")

    def _run_background(self, work, on_success) -> None:
        def runner():
            try:
                result = work()
            except Exception as exc:
                GLib.idle_add(self._fail, str(exc))
            else:
                GLib.idle_add(on_success, result)

        threading.Thread(target=runner, daemon=True).start()

    # --- Recording ----------------------------------------------------------

    def start_recording(self, kind: str) -> None:
        if self.active is not None or self.busy:
            return
        self.last_error = None
        self.warning = None
        self.idle_status = "Готово"
        self._set_busy(True, "Запускаю запись…", None)
        settings = self.settings
        library = settings.library_url
        include_mic = settings.include_microphone

        def work():
            return self.recorder.start(kind, include_mic, library)

        def done(active: recorder.ActiveRecording) -> None:
            self.busy = False
            self.busy_text = ""
            self.progress_fraction = None
            self.active = active
            self.warning = active.warning
            _notify("CallScribe", f"Запись начата: {active.title}")
            paths.log_info(f"Запись начата: {active.primary_url}")
            self._refresh()

        self._run_background(work, done)

    def stop_recording(self) -> None:
        if self.active is None or self.busy:
            return
        self._set_busy(True, "Останавливаю запись…", None)
        settings = self.settings

        def work():
            return self.recorder.stop()

        def done(output: recorder.RecordingOutput) -> None:
            self.active = None
            self.last_recording = output
            self.warning = output.warning
            if output.warning:
                _notify("CallScribe", output.warning)
            if settings.auto_transcribe:
                self._transcribe_recording(output, auto=True)
            else:
                self.busy = False
                self.busy_text = ""
                self.progress_fraction = None
                self.idle_status = f"Запись сохранена: {output.primary_url.name}"
                _notify("Запись сохранена", output.primary_url.name)
                self._refresh()

        self._run_background(work, done)

    def _transcribe_recording(self, output: recorder.RecordingOutput, auto: bool = False) -> None:
        settings = self.settings
        self.busy = True
        self.busy_text = "Расшифровываю…"
        self.progress_fraction = None
        self._refresh()
        tracks = transcriber.recording_tracks(
            output.primary_url,
            output.microphone_url,
            output.microphone_offset,
            settings.speaker_name,
        )
        engine = settings.engine
        language = settings.language
        model_id = settings.model_id
        include_timestamps = settings.include_timestamps
        save_srt = settings.save_srt
        folder = settings.transcripts_url
        base_name = output.base_name
        title = output.title

        def on_stage(stage: str) -> None:
            if stage == "downloadingModel":
                GLib.idle_add(self._apply_progress, "Скачиваю модель…", None)
            elif stage == "loadingModel":
                GLib.idle_add(self._apply_progress, "Загружаю модель…", None)
            elif stage == "transcribing":
                GLib.idle_add(self._apply_progress, "Расшифровываю…", None)

        def on_model_progress(value: float) -> None:
            GLib.idle_add(self._apply_progress, "Скачиваю модель…", value)

        def on_progress(value: float) -> None:
            GLib.idle_add(self._apply_progress, "Расшифровываю…", value)

        def work():
            data = transcriber.transcribe(
                tracks,
                engine=engine,
                language=language,
                model_id=model_id,
                stage=on_stage,
                model_progress=on_model_progress,
                progress=on_progress,
            )
            return transcriber.write_transcript(
                data=data,
                title=title,
                date=output.started_at,
                recording_url=output.primary_url,
                transcript_folder=folder,
                base_name=base_name,
                engine=engine,
                language=language,
                include_timestamps=include_timestamps,
                save_srt=save_srt,
            )

        def done(files: list[Path]) -> None:
            self.busy = False
            self.busy_text = ""
            self.progress_fraction = None
            if files:
                self.last_transcript = files[0]
                self.idle_status = f"Готово: {files[0].name}"
                _notify("Расшифровка готова", files[0].name)
                paths.log_info("Расшифровка сохранена: " + ", ".join(str(p) for p in files))
            self._refresh()

        def fail(exc) -> None:
            if auto:
                self._fail(
                    f"запись сохранена ({output.primary_url.name}), расшифровка не удалась: {exc}",
                    title="Ошибка расшифровки",
                )
            else:
                self._fail(str(exc), title="Ошибка расшифровки")

        def runner():
            try:
                result = work()
            except Exception as exc:
                GLib.idle_add(fail, exc)
            else:
                GLib.idle_add(done, result)

        threading.Thread(target=runner, daemon=True).start()

    def _apply_progress(self, text: str, fraction: float | None) -> None:
        self.busy_text = text
        self.progress_fraction = fraction
        self._refresh()

    # --- Existing files -----------------------------------------------------

    def _choose_media_file(self, title: str, action_label: str, action: str) -> str | None:
        dialog = Gtk.FileChooserDialog(
            title=title, transient_for=self.window, action=Gtk.FileChooserAction.OPEN
        )
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL, action_label, Gtk.ResponseType.OK)
        filters = ["*.m4a", "*.wav", "*.mp3", "*.ogg", "*.opus", "*.flac", "*.aac", "*.mp4", "*.mov", "*.mkv", "*.webm", "*.m4v"]
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Аудио и видео")
        for pattern in filters:
            file_filter.add_pattern(pattern)
        dialog.add_filter(file_filter)
        all_filter = Gtk.FileFilter()
        all_filter.set_name("Все файлы")
        all_filter.add_pattern("*")
        dialog.add_filter(all_filter)
        path = None
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                path = dialog.get_filename()
        finally:
            dialog.destroy()
        return path

    def choose_file_for_transcription(self) -> None:
        if self.active is not None or self.busy:
            return
        chosen = self._choose_media_file(
            "Выберите аудио или видео", "Расшифровать", "transcribe"
        )
        if not chosen:
            return
        self._transcribe_external(Path(chosen))

    def _transcribe_external(self, path: Path) -> None:
        if not path.is_file():
            self._fail(f"Файл не найден: {path}", title="Ошибка")
            return
        settings = self.settings
        self.last_error = None
        self.warning = None
        self.busy = True
        self.busy_text = "Расшифровываю…"
        self.progress_fraction = None
        self._refresh()

        mic = transcriber.sidecar_microphone(path)
        tracks = transcriber.recording_tracks(path, mic, 0.0, settings.speaker_name)
        engine = settings.engine
        language = settings.language
        model_id = settings.model_id
        include_timestamps = settings.include_timestamps
        save_srt = settings.save_srt
        folder = settings.transcripts_url
        base_name = path.stem
        date = datetime.fromtimestamp(path.stat().st_mtime)

        def on_stage(stage: str) -> None:
            if stage == "downloadingModel":
                GLib.idle_add(self._apply_progress, "Скачиваю модель…", None)
            elif stage == "loadingModel":
                GLib.idle_add(self._apply_progress, "Загружаю модель…", None)
            elif stage == "transcribing":
                GLib.idle_add(self._apply_progress, "Расшифровываю…", None)

        def on_model_progress(value: float) -> None:
            GLib.idle_add(self._apply_progress, "Скачиваю модель…", value)

        def on_progress(value: float) -> None:
            GLib.idle_add(self._apply_progress, "Расшифровываю…", value)

        def work():
            data = transcriber.transcribe(
                tracks,
                engine=engine,
                language=language,
                model_id=model_id,
                stage=on_stage,
                model_progress=on_model_progress,
                progress=on_progress,
            )
            return transcriber.write_transcript(
                data=data,
                title=path.stem,
                date=date,
                recording_url=path,
                transcript_folder=folder,
                base_name=base_name,
                engine=engine,
                language=language,
                include_timestamps=include_timestamps,
                save_srt=save_srt,
            )

        def done(files: list[Path]) -> None:
            self.busy = False
            self.busy_text = ""
            self.progress_fraction = None
            if files:
                self.last_transcript = files[0]
                self.idle_status = f"Готово: {files[0].name}"
                _notify("Расшифровка готова", files[0].name)
                paths.log_info("Расшифровка сохранена: " + ", ".join(str(p) for p in files))
            self._refresh()

        self._run_background(work, done)

    def choose_file_for_mix(self) -> None:
        if self.active is not None or self.busy:
            return
        chosen = self._choose_media_file(
            "Выберите аудио или видео", "Сделать WAV", "mix"
        )
        if not chosen:
            return
        path = Path(chosen)
        if not path.is_file():
            self._fail(f"Файл не найден: {path}")
            return
        mic = transcriber.sidecar_microphone(path)
        output = path.with_name(path.stem + ".mixed.wav")
        self.busy = True
        self.busy_text = "Объединяю дорожки в один файл…"
        self.progress_fraction = None
        self._refresh()

        def work():
            return audio.export_mixed_wav(path, mic, 0.0, output)

        def done(result: Path) -> None:
            self.busy = False
            self.busy_text = ""
            self.progress_fraction = None
            self.last_mixed = result
            self.idle_status = f"Один файл готов: {result.name}"
            _notify("CallScribe", f"Один файл готов: {result.name}")
            self._refresh()

        self._run_background(work, done)

    def open_transcripts_folder(self) -> None:
        try:
            paths.ensure_dir(self.settings.transcripts_url)
            _open_path(self.settings.transcripts_url)
        except Exception as exc:
            self._fail(str(exc))

    def open_last_transcript(self) -> None:
        if self.last_transcript is not None and self.last_transcript.is_file():
            _open_path(self.last_transcript)
        else:
            self.open_transcripts_folder()

    # --- Settings -----------------------------------------------------------

    def open_settings(self) -> None:
        if self.settings_window is not None:
            self.settings_window.present()
            return
        window = Gtk.Window(title="Настройки CallScribe")
        window.set_transient_for(self.window)
        window.set_default_size(560, -1)
        window.connect("delete-event", self._on_settings_closed)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_border_width(16)
        window.add(outer)

        grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        outer.pack_start(grid, False, False, 0)
        row = 0

        # Library folder
        grid.attach(self._label("Папка записей:"), 0, row, 1, 1)
        folder_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        folder_entry = Gtk.Entry()
        folder_entry.set_hexpand(True)
        folder_entry.set_text(self.settings.library_folder)
        folder_entry.connect("changed", self._on_library_changed)
        folder_box.pack_start(folder_entry, True, True, 0)
        choose_button = Gtk.Button(label="Выбрать…")
        choose_button.connect("clicked", lambda *_: self._choose_folder(folder_entry))
        folder_box.pack_start(choose_button, False, False, 0)
        grid.attach(folder_box, 1, row, 2, 1)
        row += 1

        # Engine
        grid.attach(self._label("Движок распознавания:"), 0, row, 1, 1)
        engine_combo = Gtk.ComboBoxText()
        engine_combo.append("gigaam", "GigaAM v3 (русский)")
        engine_combo.append("whisper", "Whisper large-v3 (универсальный)")
        engine_combo.set_active_id(self.settings.engine)
        engine_combo.set_hexpand(True)
        grid.attach(engine_combo, 1, row, 2, 1)
        row += 1

        # Whisper model
        grid.attach(self._label("Модель Whisper:"), 0, row, 1, 1)
        model_combo = Gtk.ComboBoxText()
        for model in models.WHISPER_MODELS:
            model_combo.append(model.id, f"{model.title} (~{model.approximate_size})")
        model_combo.set_active_id(self.settings.model_id)
        model_combo.set_hexpand(True)
        grid.attach(model_combo, 1, row, 2, 1)
        self.settings_model_combo = model_combo
        row += 1

        # Language
        grid.attach(self._label("Язык Whisper:"), 0, row, 1, 1)
        language_combo = Gtk.ComboBoxText()
        language_combo.append("ru", "Русский (ru)")
        language_combo.append("auto", "Определять автоматически")
        language_combo.set_active_id(self.settings.language if self.settings.language in ("ru", "auto") else "ru")
        language_combo.set_hexpand(True)
        grid.attach(language_combo, 1, row, 2, 1)
        row += 1

        # User name
        grid.attach(self._label("Ваше имя в расшифровке:"), 0, row, 1, 1)
        name_entry = Gtk.Entry()
        name_entry.set_text(self.settings.user_name)
        name_entry.set_hexpand(True)
        name_entry.connect("changed", self._on_name_changed)
        grid.attach(name_entry, 1, row, 2, 1)
        row += 1

        outer.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 4)

        mic_check = Gtk.CheckButton(label="Записывать микрофон вместе с системным звуком")
        mic_check.set_active(self.settings.include_microphone)
        mic_check.connect("toggled", lambda w: self._set_setting("include_microphone", w.get_active()))
        outer.pack_start(mic_check, False, False, 0)

        auto_check = Gtk.CheckButton(label="Автоматически расшифровывать после остановки записи")
        auto_check.set_active(self.settings.auto_transcribe)
        auto_check.connect("toggled", lambda w: self._set_setting("auto_transcribe", w.get_active()))
        outer.pack_start(auto_check, False, False, 0)

        timestamps_check = Gtk.CheckButton(label="Добавлять таймкоды в текст")
        timestamps_check.set_active(self.settings.include_timestamps)
        timestamps_check.connect(
            "toggled", lambda w: self._set_setting("include_timestamps", w.get_active())
        )
        outer.pack_start(timestamps_check, False, False, 0)

        srt_check = Gtk.CheckButton(label="Сохранять субтитры .srt")
        srt_check.set_active(self.settings.save_srt)
        srt_check.connect("toggled", lambda w: self._set_setting("save_srt", w.get_active()))
        outer.pack_start(srt_check, False, False, 0)

        outer.pack_start(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL), False, False, 4)

        model_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.settings_status_label = Gtk.Label(label="")
        self.settings_status_label.set_xalign(0)
        self.settings_status_label.set_line_wrap(True)
        model_box.pack_start(self.settings_status_label, True, True, 0)
        self.settings_download_button = Gtk.Button(label="Скачать модель")
        self.settings_download_button.connect("clicked", lambda *_: self._download_model())
        model_box.pack_start(self.settings_download_button, False, False, 0)
        outer.pack_start(model_box, False, False, 0)
        self.settings_progress = Gtk.ProgressBar()
        self.settings_progress.set_no_show_all(True)
        outer.pack_start(self.settings_progress, False, False, 0)

        note = Gtk.Label(
            label=(
                "Модели скачиваются один раз с Hugging Face и работают офлайн. "
                "Записи и текст остаются на компьютере."
            )
        )
        note.set_xalign(0)
        note.set_line_wrap(True)
        note.get_style_context().add_class("dim-label")
        outer.pack_start(note, False, False, 0)

        close_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        close_box.set_halign(Gtk.Align.END)
        close_button = Gtk.Button(label="Закрыть")
        close_button.connect("clicked", lambda *_: window.close())
        close_box.pack_start(close_button, False, False, 0)
        outer.pack_start(close_box, False, False, 0)

        engine_combo.connect(
            "changed",
            lambda w: self._on_engine_changed(w.get_active_id(), model_combo),
        )
        model_combo.connect(
            "changed", lambda w: self._on_model_changed(w.get_active_id())
        )
        language_combo.connect(
            "changed", lambda w: self._on_language_changed(w.get_active_id())
        )

        self.settings_window = window
        self._on_engine_changed(self.settings.engine, model_combo)
        window.show_all()
        self.settings_progress.hide()
        window.present()

    def _label(self, text: str):
        label = Gtk.Label(label=text)
        label.set_xalign(0)
        return label

    def _on_settings_closed(self, *args):
        if self.settings_window is not None:
            self.settings_window.destroy()
        self.settings_window = None
        self.settings_progress = None
        self.settings_status_label = None
        self.settings_download_button = None
        self.settings_model_combo = None
        return True

    def _set_setting(self, key: str, value) -> None:
        self.settings.set(key, value)

    def _on_library_changed(self, entry) -> None:
        text = entry.get_text().strip()
        if not text:
            return
        self.settings.library_folder = text

    def _choose_folder(self, entry) -> None:
        dialog = Gtk.FileChooserDialog(
            title="Выберите папку записей",
            transient_for=self.settings_window or self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Выбрать", Gtk.ResponseType.OK)
        if self.settings.library_url.is_dir():
            try:
                dialog.set_current_folder(str(self.settings.library_url))
            except Exception:
                pass
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                folder = dialog.get_filename()
                if folder:
                    entry.set_text(folder)
        finally:
            dialog.destroy()

    def _on_name_changed(self, entry) -> None:
        value = entry.get_text()
        self.settings.set("user_name", value if value.strip() else "Вы")

    def _on_engine_changed(self, engine_id: str | None, model_combo=None) -> None:
        if not engine_id:
            return
        self.settings.engine = engine_id
        if model_combo is not None:
            model_combo.set_sensitive(engine_id == "whisper")
        self._refresh_model_status()

    def _on_model_changed(self, model_id: str | None) -> None:
        if not model_id:
            return
        self.settings.model_id = model_id
        self._refresh_model_status()

    def _on_language_changed(self, language: str | None) -> None:
        if language:
            self.settings.language = language

    def _refresh_model_status(self) -> None:
        if self.settings_status_label is None:
            return
        engine = self.settings.engine
        model_id = self.settings.model_id
        if engine == "gigaam":
            available = models.is_gigastt_model_available()
            text = f"GigaAM v3 (~221 МБ): {'загружена' if available else 'не загружена'}"
        else:
            model = models.whisper_model(model_id)
            available = models.is_whisper_model_available(model.id)
            text = f"{model.title} (~{model.approximate_size}): {'загружена' if available else 'не загружена'}"
        self.settings_status_label.set_text(text)
        if self.settings_download_button is not None:
            self.settings_download_button.set_sensitive(not self.busy)
            self.settings_download_button.set_label("Скачать модель")

    def _download_model(self) -> None:
        if self.busy:
            return
        settings = self.settings
        engine = settings.engine
        model_id = settings.model_id
        self.last_error = None
        self.busy = True
        self.busy_text = "Скачиваю модель…"
        self.progress_fraction = None
        self._refresh()
        if self.settings_status_label is not None:
            self.settings_status_label.set_text("Скачивание модели…")
        if self.settings_download_button is not None:
            self.settings_download_button.set_sensitive(False)
        if self.settings_progress is not None:
            self.settings_progress.show()
            self.settings_progress.pulse()

        def on_progress(value: float) -> None:
            GLib.idle_add(self._on_download_progress, value)

        def work():
            models.ensure_model(engine, model_id, progress=on_progress)

        def done(_result) -> None:
            self.busy = False
            self.busy_text = ""
            self.progress_fraction = None
            self.idle_status = "Модель загружена"
            if self.settings_progress is not None:
                self.settings_progress.hide()
            if self.settings_download_button is not None:
                self.settings_download_button.set_sensitive(True)
            self._refresh()
            self._refresh_model_status()
            _notify("CallScribe", "Модель загружена")

        def fail(exc) -> None:
            self._fail(str(exc), title="Ошибка загрузки модели")
            if self.settings_progress is not None:
                self.settings_progress.hide()
            if self.settings_download_button is not None:
                self.settings_download_button.set_sensitive(True)
            self._refresh_model_status()

        def runner():
            try:
                result = work()
            except Exception as exc:
                GLib.idle_add(fail, exc)
            else:
                GLib.idle_add(done, result)

        threading.Thread(target=runner, daemon=True).start()

    def _on_download_progress(self, value: float) -> None:
        self.progress_fraction = value
        self._refresh()
        if self.settings_progress is not None:
            self.settings_progress.set_fraction(max(0.0, min(1.0, value)))
            self.settings_progress.set_text(f"{int(value * 100)}%")
            self.settings_progress.set_show_text(True)

    # --- Quit ---------------------------------------------------------------

    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self.recorder.is_recording:
            try:
                output = self.recorder.stop()
                paths.log_info(f"Запись остановлена при выходе: {output.primary_url}")
            except Exception as exc:
                paths.log_error(f"Не удалось остановить запись при выходе: {exc}")
        if self.indicator is not None:
            try:
                self.indicator.set_status(AppIndicator.IndicatorStatus.PASSIVE)
            except Exception:
                pass
        self.gtk_app.quit()


def _merge_warning(existing: str | None, new: str | None) -> str | None:
    if not new:
        return existing
    if not existing:
        return new
    return f"{existing} {new}"


def main(argv: list[str] | None = None) -> int:
    try:
        _load_gtk()
    except Exception as exc:
        sys.stderr.write(
            "Не удалось загрузить GTK 3. Установите python3-gi и gir1.2-gtk-3.0.\n"
            f"Детали: {exc}\n"
            "CLI доступен как callscribe-cli.\n"
        )
        return 1

    class Application(Gtk.Application):
        def __init__(self):
            super().__init__(
                application_id="com.mistxs.callscribe",
                flags=Gio.ApplicationFlags.FLAGS_NONE,
            )
            self.ui = None

        def do_activate(self):
            if self.ui is None:
                self.ui = CallScribeUI(self)
            self.ui.present()

    app = Application()
    args = [sys.argv[0]] + (argv if argv is not None else sys.argv[1:])
    return app.run(args)


if __name__ == "__main__":
    sys.exit(main())
