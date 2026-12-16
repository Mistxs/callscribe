#!/usr/bin/env bash
# Builds the CallScribe .deb package for the host Debian architecture.
# Works on Ubuntu/Debian (also inside Docker).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LINUX_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$LINUX_DIR/.." && pwd)"

VERSION="${CALLSCRIBE_VERSION:-$(python3 - "$REPO_ROOT/Resources/Info.plist" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    print(plistlib.load(handle)["CFBundleShortVersionString"])
PY
)}"
REVISION="${DEB_REVISION:-1}"
ARCH="${DEB_ARCH:-$(dpkg --print-architecture)}"
OUT_DIR="${OUT_DIR:-$REPO_ROOT/dist/linux}"
CACHE_DIR="${CALLSCRIBE_CACHE_DIR:-$LINUX_DIR/.cache}"
BUILD_DIR="${BUILD_DIR:-$LINUX_DIR/build}"
STAGE="$BUILD_DIR/deb-$ARCH"
GIGASTT_VERSION="${GIGASTT_VERSION:-2.17.0}"
WHISPER_VERSION="${WHISPER_CPP_VERSION:-v1.9.6}"

echo "Сборка CallScribe ${VERSION}-${REVISION} для ${ARCH}"

mkdir -p "$CACHE_DIR" "$BUILD_DIR" "$OUT_DIR"

# 1. Third-party engines (cached between builds).
GIGASTT_DIR="$CACHE_DIR/gigastt-$GIGASTT_VERSION-$ARCH"
GIGASTT_VERSION="$GIGASTT_VERSION" "$SCRIPT_DIR/fetch-gigastt.sh" "$ARCH" "$GIGASTT_DIR"

WHISPER_DIR="$CACHE_DIR/whisper-$WHISPER_VERSION-$ARCH"
if [ -x "$WHISPER_DIR/whisper-cli" ] && [ -f "$WHISPER_DIR/.whisper-version" ] \
    && [ "$(cat "$WHISPER_DIR/.whisper-version")" = "$WHISPER_VERSION" ]; then
    echo "Использую собранный whisper-cli из кэша"
else
    "$SCRIPT_DIR/build-whisper.sh" "$WHISPER_DIR" "$CACHE_DIR" "$BUILD_DIR"
fi

# 2. Stage the package tree.
rm -rf "$STAGE"
mkdir -p \
    "$STAGE/DEBIAN" \
    "$STAGE/usr/bin" \
    "$STAGE/usr/lib/callscribe/bin" \
    "$STAGE/usr/lib/callscribe/callscribe_linux" \
    "$STAGE/usr/lib/callscribe/assets" \
    "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/icons/hicolor/512x512/apps" \
    "$STAGE/usr/share/doc/callscribe/third-party/gigastt" \
    "$STAGE/usr/share/doc/callscribe/third-party/whisper.cpp"

cp -a "$LINUX_DIR/callscribe_linux"/*.py "$STAGE/usr/lib/callscribe/callscribe_linux/"
find "$STAGE/usr/lib/callscribe" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

install -m 755 "$LINUX_DIR/bin/callscribe" "$STAGE/usr/bin/callscribe"
install -m 755 "$LINUX_DIR/bin/callscribe-cli" "$STAGE/usr/bin/callscribe-cli"
install -m 644 "$LINUX_DIR/assets/callscribe.desktop" "$STAGE/usr/share/applications/callscribe.desktop"
install -m 644 "$LINUX_DIR/assets/callscribe.png" "$STAGE/usr/share/icons/hicolor/512x512/apps/callscribe.png"
install -m 644 "$LINUX_DIR/assets/callscribe.png" "$STAGE/usr/lib/callscribe/assets/callscribe.png"

install -m 755 "$GIGASTT_DIR/gigastt" "$STAGE/usr/lib/callscribe/bin/gigastt"
install -m 644 "$GIGASTT_DIR/LICENSE" "$STAGE/usr/share/doc/callscribe/third-party/gigastt/LICENSE"
install -m 644 "$GIGASTT_DIR/NOTICE" "$STAGE/usr/share/doc/callscribe/third-party/gigastt/NOTICE"

install -m 755 "$WHISPER_DIR/whisper-cli" "$STAGE/usr/lib/callscribe/bin/whisper-cli"
if [ -f "$WHISPER_DIR/LICENSE" ]; then
    install -m 644 "$WHISPER_DIR/LICENSE" "$STAGE/usr/share/doc/callscribe/third-party/whisper.cpp/LICENSE"
fi

install -m 644 "$REPO_ROOT/README.md" "$STAGE/usr/share/doc/callscribe/README.md"
cat > "$STAGE/usr/share/doc/callscribe/copyright" <<'COPYRIGHT'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: CallScribe
Source: https://github.com/Mistxs/callscribe

Files: *
Copyright: 2026 Anatoliy F
License: MIT

Files: usr/lib/callscribe/bin/gigastt
Copyright: ekhodzitsky
License: MIT

Files: usr/lib/callscribe/bin/whisper-cli
Copyright: ggml-org and whisper.cpp contributors
License: MIT
COPYRIGHT

cat > "$STAGE/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
    fi
fi
exit 0
POSTINST
chmod 755 "$STAGE/DEBIAN/postinst"

cat > "$STAGE/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
    fi
fi
exit 0
POSTRM
chmod 755 "$STAGE/DEBIAN/postrm"

INSTALLED_SIZE="$(du -sk "$STAGE/usr" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: callscribe
Version: ${VERSION}-${REVISION}
Architecture: ${ARCH}
Maintainer: Anatoliy F <mistxs@yandex.ru>
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1, ffmpeg, pulseaudio-utils, gstreamer1.0-tools, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-plugins-ugly, gstreamer1.0-x, libnotify-bin, xdg-utils, ca-certificates, libgomp1, libstdc++6
Recommends: gstreamer1.0-pipewire, xdg-desktop-portal, xdg-desktop-portal-gnome | xdg-desktop-portal-kde | xdg-desktop-portal-wlr, pipewire-pulse | pulseaudio
Section: sound
Priority: optional
Homepage: https://github.com/Mistxs/callscribe
Description: локальная запись звонков и экрана с расшифровкой в текст
 CallScribe записывает системный звук, микрофон и экран, затем локально
 расшифровывает речь моделями GigaAM v3 (русский) или Whisper (whisper.cpp).
 Аудио, видео и текст не покидают компьютер. Интерфейс — GTK 3 с иконкой
 в системном трее и CLI callscribe-cli.
CONTROL

# 3. Build the .deb.
DEB_PATH="$OUT_DIR/callscribe_${VERSION}-${REVISION}_${ARCH}.deb"
rm -f "$DEB_PATH"
dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$DEB_PATH" >/dev/null
( cd "$OUT_DIR" && sha256sum "$(basename "$DEB_PATH")" > "$(basename "$DEB_PATH").sha256" )

echo "Готово: $DEB_PATH"
ls -lh "$DEB_PATH"
