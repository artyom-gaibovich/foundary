#!/usr/bin/env python3
"""Однократно готовит отдельные секреты локального приложения."""

import argparse
import os
from pathlib import Path
import secrets
import stat
import sys


def provision(path, create, is_valid):
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600 or not is_valid(stream.read(129)):
                raise ValueError
        return
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(create())
        stream.flush()
        os.fsync(stream.fileno())


def main():
    parser = argparse.ArgumentParser(description="Подготовить master key и токен Codex runner")
    parser.add_argument("--directory", type=Path, default=Path("secrets/admin-runtime"))
    args = parser.parse_args()
    try:
        args.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if args.directory.is_symlink():
            raise ValueError
        provision(args.directory / "master.key", lambda: secrets.token_bytes(32), lambda value: len(value) == 32)
        provision(args.directory / "runner.token", lambda: secrets.token_urlsafe(40).encode("ascii"),
                  lambda value: 40 <= len(value) <= 128 and all(chr(c).isalnum() or c in b"-_" for c in value))
    except (OSError, ValueError):
        print("Проверьте каталог и права 0600 на существующие секреты. Подготовка остановлена.", file=sys.stderr)
        return 1
    print("Файлы локальных секретов готовы.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
