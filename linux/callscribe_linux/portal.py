"""Minimal xdg-desktop-portal ScreenCast client (Wayland screen capture).

Uses Gio's D-Bus API directly via PyGObject, which is already required by the
GTK UI (python3-gi). No extra Python packages are needed.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass


class PortalError(RuntimeError):
    pass


@dataclass
class PortalStream:
    node_id: int
    size: tuple[int, int] | None = None
    source_type: int | None = None


def _unwrap(value):
    """Recursively convert GLib.Variant containers to plain Python values."""
    try:
        from gi.repository import GLib
    except Exception:
        GLib = None  # type: ignore
    if GLib is not None and isinstance(value, GLib.Variant):
        return _unwrap(value.unpack())
    if isinstance(value, dict):
        return {key: _unwrap(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_unwrap(item) for item in value]
    return value


class ScreenCastPortal:
    PORTAL_BUS = "org.freedesktop.portal.Desktop"
    PORTAL_PATH = "/org/freedesktop/portal/desktop"
    SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
    REQUEST_IFACE = "org.freedesktop.portal.Request"
    SESSION_IFACE = "org.freedesktop.portal.Session"

    def __init__(self, timeout: float = 180.0):
        self.timeout = timeout
        self._counter = 0
        self.stream = None
        self.fd = None
        self._closed = False
        self._gi = None
        self._ctx = None
        self._conn = None
        self._sender = ""
        self.session_handle = ""
        self._token_prefix = secrets.token_hex(3)

    def _import_gi(self):
        import gi

        gi.require_version("Gio", "2.0")
        gi.require_version("GLib", "2.0")
        from gi.repository import Gio, GLib

        self._gi = (Gio, GLib)
        return Gio, GLib

    def connect(self) -> None:
        Gio, GLib = self._import_gi()
        try:
            address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
            if not address:
                address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            if not address:
                raise PortalError(
                    "Не удалось подключиться к сессионной шине D-Bus. Запись экрана на Wayland невозможна."
                )
            self._ctx = GLib.MainContext.new()
            self._ctx.push_thread_default()
            flags = (
                Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            )
            self._conn = Gio.DBusConnection.new_for_address_sync(
                address, flags, None, None
            )
            unique = self._conn.get_unique_name() or ""
            self._sender = unique.lstrip(":").replace(".", "_")
        except PortalError:
            raise
        except Exception as exc:
            raise PortalError(
                "Не удалось подключиться к xdg-desktop-portal. "
                "Установите xdg-desktop-portal и бэкенд для вашего окружения "
                f"(GNOME/KDE/wlroots). Детали: {exc}"
            ) from exc

    def _next_token(self, name: str) -> str:
        self._counter += 1
        return f"{name}_{self._token_prefix}_{self._counter}"

    def _request(self, method: str, make_params, timeout: float | None = None):
        Gio, GLib = self._gi
        token = self._next_token(method.lower())
        request_path = (
            f"/org/freedesktop/portal/desktop/request/{self._sender}/{token}"
        )
        holder: dict = {}
        loop = GLib.MainLoop.new(self._ctx, False)

        def on_response(connection, sender_name, object_path, interface_name, signal_name, parameters):
            try:
                code, results = parameters.unpack()
            except Exception as exc:  # pragma: no cover - defensive
                holder["error"] = exc
                code, results = 2, {}
            holder["code"] = int(code)
            holder["results"] = _unwrap(results)
            loop.quit()

        subscription = self._conn.signal_subscribe(
            None,
            self.REQUEST_IFACE,
            "Response",
            request_path,
            None,
            Gio.DBusSignalFlags.NONE,
            on_response,
        )

        timed_out = {"value": False}

        def on_timeout():
            timed_out["value"] = True
            loop.quit()
            return False

        timeout_seconds = int(timeout or self.timeout)
        timeout_source = GLib.timeout_source_new_seconds(timeout_seconds)
        timeout_source.set_callback(on_timeout)
        timeout_source.attach(self._ctx)

        try:
            params = make_params(token)
            try:
                self._conn.call_sync(
                    self.PORTAL_BUS,
                    self.PORTAL_PATH,
                    self.SCREENCAST_IFACE,
                    method,
                    params,
                    GLib.VariantType("(o)"),
                    Gio.DBusCallFlags.NONE,
                    30_000,
                    None,
                )
            except Exception as exc:
                raise PortalError(
                    f"Не удалось вызвать xdg-desktop-portal ({method}): {exc}. "
                    "Проверьте, что установлены xdg-desktop-portal и бэкенд вашего окружения."
                ) from exc
            loop.run()
        finally:
            timeout_source.destroy()
            self._conn.signal_unsubscribe(subscription)

        if timed_out["value"]:
            raise PortalError(
                "Истекло время ожидания выбора экрана. Подтвердите запись в системном окне."
            )
        if "error" in holder:
            raise PortalError(f"Ошибка ответа xdg-desktop-portal: {holder['error']}")
        code = holder.get("code", 2)
        if code == 1:
            raise PortalError("Запись экрана отменена пользователем.")
        if code != 0:
            raise PortalError(
                f"xdg-desktop-portal отклонил запрос (код {code}). "
                "Проверьте, что установлен бэкенд портала (xdg-desktop-portal-gnome / -kde / -wlr)."
            )
        return holder.get("results", {}) or {}

    def open(self) -> PortalStream:
        """Show the portal picker and open a PipeWire remote. Returns the stream."""
        self.connect()
        Gio, GLib = self._gi

        # 1. CreateSession
        session_token = self._next_token("session")

        def create_params(handle_token: str):
            options = {
                "handle_token": GLib.Variant("s", handle_token),
                "session_handle_token": GLib.Variant("s", session_token),
            }
            return GLib.Variant("(a{sv})", (options,))

        results = self._request("CreateSession", create_params)
        self.session_handle = str(
            results.get("session_handle")
            or f"/org/freedesktop/portal/desktop/session/{self._sender}/{session_token}"
        )

        # 2. SelectSources: monitors (1) + windows (2), single source, embedded cursor
        def select_params(handle_token: str):
            options = {
                "handle_token": GLib.Variant("s", handle_token),
                "types": GLib.Variant("u", 3),
                "multiple": GLib.Variant("b", False),
                "cursor_mode": GLib.Variant("u", 1),
            }
            return GLib.Variant("(oa{sv})", (self.session_handle, options))

        self._request("SelectSources", select_params)

        # 3. Start
        def start_params(handle_token: str):
            options = {"handle_token": GLib.Variant("s", handle_token)}
            return GLib.Variant("(osa{sv})", (self.session_handle, "", options))

        start_results = self._request("Start", start_params)
        streams = start_results.get("streams") or []
        if not streams:
            raise PortalError("xdg-desktop-portal не вернул поток экрана.")
        first = streams[0]
        try:
            node_id = int(first[0])
            props = first[1] if len(first) > 1 and isinstance(first[1], dict) else {}
        except (TypeError, ValueError, IndexError) as exc:
            raise PortalError(f"Неожиданный формат потока экрана: {first!r}") from exc
        size = props.get("size")
        parsed_size = None
        if isinstance(size, (list, tuple)) and len(size) >= 2:
            try:
                parsed_size = (int(size[0]), int(size[1]))
            except (TypeError, ValueError):
                parsed_size = None
        source_type = props.get("source_type")
        self.stream = PortalStream(
            node_id=node_id,
            size=parsed_size,
            source_type=int(source_type) if isinstance(source_type, (int, float)) else None,
        )

        # 4. OpenPipeWireRemote (returns a Unix file descriptor through D-Bus)
        try:
            params = GLib.Variant("(oa{sv})", (self.session_handle, {}))
            reply, out_fds = self._conn.call_with_unix_fd_list_sync(
                self.PORTAL_BUS,
                self.PORTAL_PATH,
                self.SCREENCAST_IFACE,
                "OpenPipeWireRemote",
                params,
                GLib.VariantType("(h)"),
                Gio.DBusCallFlags.NONE,
                30_000,
                None,
                None,
            )
            handle_index = int(reply.unpack()[0])
            self.fd = out_fds.get(handle_index)
        except Exception as exc:
            raise PortalError(f"Не удалось открыть PipeWire-поток экрана: {exc}") from exc

        if self.fd is None or self.fd < 0:
            raise PortalError("xdg-desktop-portal вернул некорректный PipeWire-дескриптор.")
        return self.stream

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.fd is not None and self.fd >= 0:
                try:
                    os.close(self.fd)
                except OSError:
                    pass
        finally:
            self.fd = None
        if self._conn is not None and self.session_handle:
            try:
                Gio, GLib = self._gi
                self._conn.call_sync(
                    self.PORTAL_BUS,
                    self.session_handle,
                    self.SESSION_IFACE,
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    2_000,
                    None,
                )
            except Exception:
                pass
        if self._conn is not None:
            try:
                self._conn.close_sync(None)
            except Exception:
                pass
            self._conn = None
        if self._ctx is not None:
            try:
                self._ctx.pop_thread_default()
            except Exception:
                pass
            self._ctx = None
