#!/usr/bin/env python3
"""Поднять изолированный Foundary и сохранить браузерную проверку расчёта."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / ".local/acceptance-artifacts"
FIXTURE = ROOT / "tests/browser/fixtures/pilot-demand.sql"
BROWSER_TEST = ROOT / "tests/browser/pilot_demand.py"
API = "foundary-admin-api"
VIEWER = "http://127.0.0.1:11282"


def run(*args, capture=False, **kwargs):
    return subprocess.run(
        args, cwd=ROOT, check=True, stdout=subprocess.PIPE if capture else None,
        **kwargs,
    ).stdout


def wait_for_http(url, expected=None, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urlopen(url, timeout=2) as response:
                if expected is None or response.read() == expected:
                    return
        except (OSError, URLError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Проверка HTTP не прошла: {url}")
        time.sleep(0.5)


def publish(screenshot):
    url = f"{VIEWER}/{screenshot.relative_to(ARTIFACTS).as_posix()}"
    expected = screenshot.read_bytes()
    try:
        wait_for_http(url, expected, timeout=0)
    except RuntimeError:
        log_path = ROOT / ".local/acceptance-viewer.log"
        with log_path.open("ab") as log:
            subprocess.Popen(
                [sys.executable, "-m", "http.server", "11282", "--bind", "127.0.0.1",
                 "--directory", str(ARTIFACTS)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            )
        wait_for_http(url, expected, timeout=5)
    return url


def main():
    revision = run("git", "rev-parse", "--short=12", "HEAD", capture=True).decode().strip()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    local = ROOT / ".local"
    local.mkdir(exist_ok=True)
    state = Path(tempfile.mkdtemp(prefix="acceptance-", dir=local))
    project = f"foundary-{state.name}"
    run_id = f"{stamp}-{state.name.removeprefix('acceptance-')}"
    config = state / "compose.yaml"
    config.write_text("".join(
        line for line in (ROOT / "docker-compose.yaml").read_text().splitlines(keepends=True)
        if not line.lstrip().startswith("container_name:")
    ))
    run(sys.executable, "tools/admin/setup_runtime_secrets.py", "--directory", str(state / "secrets"))

    example = ROOT / ".env.example"
    env = os.environ.copy()
    for line in example.read_text().splitlines():
        if line and not line.startswith("#") and "=" in line:
            env.pop(line.split("=", 1)[0].strip(), None)
    env.update(
        ADMIN_APP_IMAGE="foundary-admin:acceptance",
        ADMIN_HTTP_PORT="0", ADMIN_PG_PORT="0",
        CLICKHOUSE_HTTP_PORT="0", CLICKHOUSE_NATIVE_PORT="0",
        ADMIN_RUNTIME_SECRETS_DIR=str(state / "secrets"),
    )
    command = ("docker", "compose", "--project-directory", str(ROOT), "--env-file",
               str(example), "-p", project, "-f", str(config))

    def compose(*args, **kwargs):
        return run(*command, *args, env=env, **kwargs)

    print(f"Compose-проект: {project}. Конфигурация: {config}", flush=True)
    compose("up", "-d", "--build", API, "foundary-clickhouse")
    container = compose("ps", "-q", API, capture=True).decode().strip()
    image = run("docker", "inspect", "--format", "{{.Image}}", container, capture=True).decode().strip()
    address = compose("port", API, "8080", capture=True).decode().strip()
    base_url = f"http://{address}"
    wait_for_http(f"{base_url}/health/ready")
    compose("run", "--rm", "foundary-clickhouse-init", "--schema-only")
    admin = ("exec", "-T", API, "foundary-admin")
    report = json.loads(compose(*admin, "verify", capture=True))
    if report["verified"] is not True or report["rows"] != 0:
        raise RuntimeError("Сверка чистого пилотного хранилища не прошла")
    compose(*admin, "cutover", "--expected-report-hash", report["report_hash"],
            "--confirm-source-quiesced", capture=True)
    compose(
        "exec", "-T", "foundary-clickhouse", "sh", "-c",
        'exec clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD"',
        input=FIXTURE.read_bytes(),
    )
    result = json.loads(compose("exec", "-T", API, "python", "-",
                                input=BROWSER_TEST.read_bytes(), capture=True))
    folder = ARTIFACTS / "pilot-demand" / revision / run_id
    folder.mkdir(parents=True)
    screenshot = folder / "vacancies.png"
    run("docker", "cp", f"{container}:/tmp/pilot-demand.png", str(screenshot))
    report = {
        "task": "pilot-demand", "revision": revision, "image": image,
        "run": run_id, "kind": "infrastructure-smoke", "status": "passed",
        "compose_project": project,
        "expected": "3 заданные тестовые вакансии", "observed": result["result"],
        "stand_url": base_url + result["path"], "fixture": str(FIXTURE.relative_to(ROOT)),
        "browser": result["browser"], "viewport": result["viewport"],
        "vacancies": result["vacancies"], "artifacts": [screenshot.name],
    }
    (folder / "run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    screenshot_url = publish(screenshot)
    print(f"Стенд: {report['stand_url']}")
    print(f"Скриншот: {screenshot_url}")
    print(f"Отчёт: {screenshot_url.rsplit('/', 1)[0]}/run.json")


if __name__ == "__main__":
    main()
