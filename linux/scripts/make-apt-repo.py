#!/usr/bin/env python3
"""Creates a Debian APT repository (flat dists/stable layout) from .deb files.

Usage: make-apt-repo.py <packages-dir> <repo-dir> [--gpg-key <keyfile>]

Without --gpg-key the repository is unsigned (use [trusted=yes] in sources).
With --gpg-key it creates InRelease and Release.gpg and exports key.gpg.
"""

from __future__ import annotations

import email.utils
import gzip
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def deb_control(deb: Path) -> dict[str, str]:
    result = subprocess.run(
        ["dpkg-deb", "-f", str(deb)],
        capture_output=True,
        text=True,
        check=True,
    )
    fields: dict[str, str] = {}
    current = None
    for line in result.stdout.splitlines():
        if line[:1] in (" ", "\t") and current:
            fields[current] += "\n" + line
        elif ":" in line:
            current, value = line.split(":", 1)
            current = current.strip()
            fields[current] = value.strip()
    return fields


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: make-apt-repo.py <packages-dir> <repo-dir> [--gpg-key <keyfile>]", file=sys.stderr)
        return 2
    packages_dir = Path(argv[1])
    repo_dir = Path(argv[2])
    gpg_key = None
    if "--gpg-key" in argv:
        index = argv.index("--gpg-key")
        if index + 1 < len(argv):
            gpg_key = argv[index + 1]

    debs = sorted(p for p in packages_dir.rglob("*.deb") if p.is_file())
    if not debs:
        print("Нет .deb файлов для публикации", file=sys.stderr)
        return 1

    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    (repo_dir / "pool" / "main").mkdir(parents=True)

    entries_by_arch: dict[str, list[str]] = {}
    for deb in debs:
        fields = deb_control(deb)
        package = fields.get("Package", "callscribe")
        arch = fields.get("Architecture", "all")
        letter = package[:1] or "c"
        pool_dir = repo_dir / "pool" / "main" / letter / package
        pool_dir.mkdir(parents=True, exist_ok=True)
        destination = pool_dir / deb.name
        shutil.copy2(deb, destination)
        relative = destination.relative_to(repo_dir).as_posix()
        control_text = subprocess.run(
            ["dpkg-deb", "-f", str(deb)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.rstrip()
        entry = (
            control_text
            + "\n"
            + f"Filename: {relative}\n"
            + f"Size: {destination.stat().st_size}\n"
            + f"MD5sum: {md5(destination)}\n"
            + f"SHA256: {sha256(destination)}\n"
        )
        entries_by_arch.setdefault(arch, []).append(entry)

    architectures = sorted(entries_by_arch)
    for arch in architectures:
        binary_dir = repo_dir / "dists" / "stable" / "main" / f"binary-{arch}"
        binary_dir.mkdir(parents=True, exist_ok=True)
        packages_content = "\n".join(entries_by_arch[arch]) + "\n"
        packages_path = binary_dir / "Packages"
        packages_path.write_text(packages_content, encoding="utf-8")
        with open(packages_path, "rb") as source, open(binary_dir / "Packages.gz", "wb") as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as target:
                shutil.copyfileobj(source, target)
        os.chmod(packages_path, 0o644)

    # Top-level Release with checksums.
    dist_dir = repo_dir / "dists" / "stable"
    release_lines = [
        "Origin: CallScribe",
        "Label: CallScribe",
        "Suite: stable",
        "Codename: stable",
        "Architectures: " + " ".join(architectures),
        "Components: main",
        f"Date: {email.utils.format_datetime(datetime.now(timezone.utc))}",
        "Acquire-By-Hash: no",
    ]
    files: list[tuple[str, Path]] = []
    for path in sorted(dist_dir.rglob("*")):
        if path.is_file() and path.name != "Release" and not path.name.endswith(".gpg"):
            if path.name == "InRelease":
                continue
            files.append((path.relative_to(dist_dir).as_posix(), path))
    for algorithm, hash_func in (
        ("MD5Sum", md5),
        ("SHA1", lambda p: hashlib.sha1(p.read_bytes()).hexdigest()),
        ("SHA256", sha256),
        ("SHA512", lambda p: hashlib.sha512(p.read_bytes()).hexdigest()),
    ):
        release_lines.append(f"{algorithm}:")
        for relative, path in files:
            release_lines.append(
                f" {hash_func(path)} {path.stat().st_size:>8} {relative}"
            )
    release_text = "\n".join(release_lines) + "\n"
    release_path = dist_dir / "Release"
    release_path.write_text(release_text, encoding="utf-8")

    if gpg_key:
        key_path = Path(gpg_key)
        if not key_path.is_file():
            print(f"GPG ключ не найден: {key_path}", file=sys.stderr)
            return 1
        with tempfile.TemporaryDirectory() as gnupg_home:
            env = dict(os.environ, GNUPGHOME=gnupg_home)
            subprocess.run(["gpg", "--batch", "--import", str(key_path)], check=True, env=env)
            subprocess.run(
                [
                    "gpg", "--batch", "--yes", "--armor", "--detach-sign",
                    "--output", str(dist_dir / "Release.gpg"),
                    str(release_path),
                ],
                check=True,
                env=env,
            )
            subprocess.run(
                [
                    "gpg", "--batch", "--yes", "--clearsign",
                    "--output", str(dist_dir / "InRelease"),
                    str(release_path),
                ],
                check=True,
                env=env,
            )
            subprocess.run(
                [
                    "gpg", "--batch", "--yes", "--export",
                    "--output", str(repo_dir / "key.gpg"),
                ],
                check=True,
                env=env,
            )
        # InRelease is not listed inside Release; Release itself is signed.
        print("Репозиторий подписан GPG: InRelease, Release.gpg, key.gpg")
    else:
        print("Внимание: репозиторий не подписан (нужен секрет APT_GPG_PRIVATE_KEY для подписи).")

    print(f"Готово: {repo_dir} ({', '.join(architectures)})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
