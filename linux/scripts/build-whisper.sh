#!/usr/bin/env bash
# Builds whisper-cli (whisper.cpp) natively and installs it into the given dir.
# Usage: build-whisper.sh <destination-dir> [cache-dir] [build-dir]
set -euo pipefail

DEST="${1:?usage: build-whisper.sh <destination-dir> [cache-dir] [build-dir]}"
VERSION="${WHISPER_CPP_VERSION:-v1.9.6}"
CACHE_DIR="${2:-}"
BUILD_DIR="${3:-}"

if [ -x "$DEST/whisper-cli" ] && [ -f "$DEST/.whisper-version" ] \
    && [ "$(cat "$DEST/.whisper-version")" = "$VERSION" ]; then
    exit 0
fi

TMP_ROOT=""
if [ -z "$BUILD_DIR" ]; then
    TMP_ROOT="$(mktemp -d)"
    trap 'rm -rf "$TMP_ROOT"' EXIT
    BUILD_DIR="$TMP_ROOT"
fi
mkdir -p "$BUILD_DIR"

SRC_DIR="$BUILD_DIR/whisper.cpp-src"
CMAKE_BUILD="$BUILD_DIR/whisper.cpp-build"

if [ ! -d "$SRC_DIR/.git" ]; then
    rm -rf "$SRC_DIR"
    echo "Клонирую whisper.cpp ${VERSION}…"
    git clone --depth 1 --branch "$VERSION" https://github.com/ggml-org/whisper.cpp.git "$SRC_DIR"
else
    echo "Использую исходники whisper.cpp из $SRC_DIR"
fi

cmake -S "$SRC_DIR" -B "$CMAKE_BUILD" \
    -DCMAKE_BUILD_TYPE=Release \
    -DGGML_NATIVE=OFF \
    -DBUILD_SHARED_LIBS=OFF \
    -DGGML_OPENMP=ON \
    -DGGML_CUDA=OFF \
    -DWHISPER_BUILD_TESTS=OFF \
    -DWHISPER_BUILD_SERVER=OFF \
    -DWHISPER_BUILD_EXAMPLES=ON
cmake --build "$CMAKE_BUILD" --target whisper-cli --parallel "$(nproc)"

BINARY="$CMAKE_BUILD/bin/whisper-cli"
if [ ! -x "$BINARY" ]; then
    echo "whisper-cli не найден после сборки: $BINARY" >&2
    exit 1
fi

mkdir -p "$DEST"
install -m 755 "$BINARY" "$DEST/whisper-cli"
if [ -f "$SRC_DIR/LICENSE" ]; then
    install -m 644 "$SRC_DIR/LICENSE" "$DEST/LICENSE"
fi
strip "$DEST/whisper-cli" 2>/dev/null || true
printf '%s\n' "$VERSION" > "$DEST/.whisper-version"
if [ -n "$CACHE_DIR" ]; then
    mkdir -p "$CACHE_DIR"
    cp -f "$DEST/.whisper-version" "$CACHE_DIR/.whisper-version" 2>/dev/null || true
fi
