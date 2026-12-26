import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest


_PLAYWRIGHT = """
from contextlib import nullcontext
import json
import os
from pathlib import Path
from unittest.mock import Mock

def launch(user_data_dir, *, headless, **kwargs):
    assert not headless
    Path("profile").write_text(str(Path(user_data_dir).resolve()))
    state = json.loads(os.environ["BROWSER_STATE"])
    page = Mock(url=os.environ["PAGE_URL"])
    context = Mock(pages=[page])
    context.new_page.return_value = page
    context.cookies.return_value = state["cookies"]
    context.storage_state.return_value = state
    return context

def sync_playwright():
    browser = Mock()
    browser.chromium.launch_persistent_context = launch
    return nullcontext(browser)
"""


@pytest.fixture
def login_project(tmp_path):
    root = Path(__file__).resolve().parents[2]
    shutil.copy(root / "Makefile", tmp_path)
    (tmp_path / ".env").touch()
    scripts = tmp_path / "tools/publish"
    scripts.mkdir(parents=True)
    for source in (root / "tools/publish").glob("*.py"):
        shutil.copy(source, scripts)
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    stub = tmp_path / "playwright"
    stub.mkdir()
    (stub / "__init__.py").touch()
    (stub / "sync_api.py").write_text(_PLAYWRIGHT)

    secrets = tmp_path / "secrets"
    applicant = secrets / "hh_session.json"
    admin = secrets / "admin-runtime/hh_session.json"
    employer = secrets / "hh_employer_session.json"
    admin.parent.mkdir(parents=True)
    for path in (applicant, admin, employer):
        path.write_text("previous")
    return applicant, admin, employer


def _login(tmp_path, target, role, token_domain, page, **env):
    state = {
        "cookies": [{"name": "hhrole", "value": role, "domain": ".hh.ru", "path": "/"}],
        "origins": [{"origin": "https://hh.ru", "localStorage": [{"name": "key", "value": "test"}]}],
    }
    if token_domain:
        state["cookies"].append({"name": "hhtoken", "value": "test-token", "domain": token_domain, "path": "/"})
    browser_state = {
        "cookies": [*state["cookies"], {"name": "id", "value": "external", "domain": "otherhh.ru", "path": "/"}],
        "origins": [*state["origins"], {"origin": "https://otherhh.ru", "localStorage": []}],
    }
    result = subprocess.run(
        ["make", target], cwd=tmp_path, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=10,
        env={
            "PATH": os.environ["PATH"], "PYTHONPATH": str(tmp_path),
            "BROWSER_STATE": json.dumps(browser_state), "PAGE_URL": "https://hh.ru" + page,
            "HH_LOGIN_TIMEOUT": "1", **env,
        },
    )
    output = result.stdout + result.stderr
    assert "Traceback" not in output and "test-token" not in output
    return result.returncode, output, browser_state if target == "hh-login" else state


@pytest.mark.parametrize(
    "target, role, token_domain, page, success",
    [
        ("hh-login", "applicant", ".hh.ru", "/", True),
        ("hh-employer-login", "employer", ".hh.ru", "/employer", True),
        ("hh-employer-login", "applicant", ".hh.ru", "/", False),
        ("hh-employer-login", "anonymous", ".hh.ru", "/", False),
        ("hh-employer-login", "employer", ".hh.ru", "/account/login", False),
        ("hh-employer-login", "employer", ".hh.ru", "/account/captcha", False),
        ("hh-employer-login", "employer", "otherhh.ru", "/employer", False),
        ("hh-employer-login", "employer", None, "/employer", False),
    ],
)
def test_hh_login_isolates_sessions(tmp_path, login_project, target, role, token_domain, page, success):
    applicant, admin, employer = login_project
    code, output, state = _login(tmp_path, target, role, token_domain, page)
    assert (code == 0) == success, output
    profile = "hh_browser_profile" if target == "hh-login" else "hh_employer_browser_profile"
    assert (tmp_path / "profile").is_file(), output
    assert (tmp_path / "profile").read_text() == str((tmp_path / "secrets" / profile).resolve())
    destinations = (applicant, admin) if target == "hh-login" else (employer,)
    for path in (applicant, admin, employer):
        if success and path in destinations:
            assert json.loads(path.read_text()) == state
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        else:
            assert path.read_text() == "previous"


def test_employer_login_rejects_applicant_session_path_collision(tmp_path, login_project):
    code, output, _ = _login(
        tmp_path, "hh-employer-login", "employer", ".hh.ru", "/employer",
        HH_SESSION_FILE="secrets/hh_employer_session.json",
    )
    assert code != 0, output
    assert "сесси" in output.lower() or "HH_SESSION_FILE" in output, output
    for path in login_project:
        assert path.read_text() == "previous"
