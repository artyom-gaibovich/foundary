#!/usr/bin/env python3
"""Запускает тесты на изолированных базах локального PostgreSQL без вывода секретов."""

import os
from pathlib import Path
import subprocess
import sys
from psycopg.conninfo import make_conninfo

root = Path(__file__).resolve().parents[2]
env = dict(os.environ)
for line in (root / ".env").read_text().splitlines():
    if "=" not in line or line.lstrip().startswith("#"):
        continue
    name, value = line.split("=", 1)
    if name.startswith("ADMIN_"):
        env[name] = value.strip().strip('"').strip("'")
env["FOUNDARY_TEST_DATABASE_URL"] = make_conninfo(host="127.0.0.1", port=env["ADMIN_PG_PORT"], dbname=env["ADMIN_PG_DATABASE"], user=env["ADMIN_PG_USER"], password=env["ADMIN_PG_PASSWORD"])
env["PYTHONPATH"] = str(root / "src")
raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "tests/admin", "-q", *sys.argv[1:]], cwd=root, env=env))
