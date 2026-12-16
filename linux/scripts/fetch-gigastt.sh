#!/usr/bin/env bash
# Downloads the pinned gigastt Linux release for the given Debian architecture.
# Usage: fetch-gigastt.sh <amd64|arm64> <destination-dir>
set -euo pipefail

ARCH="${1:?usage: fetch-gigastt.sh <amd64|arm64> <destination-dir>}"
DEST="${2:?usage: fetch-gigastt.sh <amd64|arm64> <destination-dir>}"
VERSION="${GIGASTT_VERSION:-2.17.0}"

case "$ARCH" in
    amd64)
        TARGET="x86_64-unknown-linux-gnu"
        SHA256="e6854b93358240cdf5c33a2862fd911ddbfcf7d2698577b4d260b79f10440ba0"
        ;;
    arm64)
        TARGET="aarch64-unknown-linux-gnu"
        SHA256="16d0e97a0dd18a9ab3a8486725fa7a919b5d4b016a95592a99f827b8c3411d7c"
        ;;
    *)
        echo "Unknown architecture: $ARCH" >&2
        exit 1
        ;;
esac

MARKER="$DEST/.gigastt-version"
if [ -x "$DEST/gigastt" ] && [ -f "$MARKER" ] && [ "$(cat "$MARKER")" = "$VERSION-$ARCH" ]; then
    exit 0
fi

mkdir -p "$DEST"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

ARCHIVE="gigastt-${VERSION}-${TARGET}.tar.gz"
URL="https://github.com/ekhodzitsky/gigastt/releases/download/v${VERSION}/${ARCHIVE}"
echo "Скачиваю gigastt ${VERSION} (${TARGET})…"
curl -fL --retry 3 --silent --show-error -o "$TMP_DIR/$ARCHIVE" "$URL"
echo "${SHA256}  ${TMP_DIR}/${ARCHIVE}" | sha256sum -c -

tar -xzf "$TMP_DIR/$ARCHIVE" -C "$TMP_DIR"
install -m 755 "$TMP_DIR/gigastt" "$DEST/gigastt"
install -m 644 "$TMP_DIR/LICENSE" "$DEST/LICENSE"
install -m 644 "$TMP_DIR/NOTICE" "$DEST/NOTICE"
printf '%s\n' "${VERSION}-${ARCH}" > "$MARKER"
