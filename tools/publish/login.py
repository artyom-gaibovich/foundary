#!/usr/bin/env python3
"""Интерактивный вход на hh.ru → сохранение сессии (storage_state).

hh не выдаёт API-токен для этого сценария — авторизация держится на cookie-сессии
браузера. Скрипт открывает НАСТОЯЩИЙ Chrome (headful, с постоянным профилем) на
странице входа hh и ждёт, пока ты залогинишься РУКАМИ: телефон/email, капча, код —
всё вводится в самом окне браузера. Как только в куках появляется `hhtoken`, весь
сеанс (куки + localStorage) сохраняется в `HH_SESSION_FILE` для локальной публикации
и в каталоге секретов админки для сборщика вакансий.

Почему вход РУЧНОЙ, а не автоматический. hh закрыт антифродом: если скрипт сам
заполняет форму в headless-Chromium, hh распознаёт автоматизацию (`navigator.webdriver`,
CDP, встроенный Chromium, «мгновенный» ввод) и заворачивает капчу — она не проходит,
сколько ни вводи правильно. Настоящий Chrome + человек за клавиатурой этих сигналов
не даёт. Логин делается редко — только когда сессия протухла.

Запуск:
    make hh-login                      # обёртка над python3 tools/publish/login.py
    python3 tools/publish/login.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SESSION = os.path.join(ROOT, "secrets", "hh_session.json")
SESSION_FILE = os.environ.get("HH_SESSION_FILE", DEFAULT_SESSION)
# Постоянный профиль браузера: между запусками сохраняются куки и «история»,
# поэтому окно выглядит как обычный возвращающийся браузер, а не свежий бот.
PROFILE_DIR = os.path.join(ROOT, "secrets", "hh_browser_profile")
_ERROR_SHOT = os.path.join(ROOT, "secrets", "login_error.png")
# Скрыть флаг автоматизации до загрузки страницы hh.
_STEALTH = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
# Ждём ручного входа: сколько секунд держать окно открытым в ожидании hhtoken.
_LOGIN_TIMEOUT = int(os.environ.get("HH_LOGIN_TIMEOUT", "300"))
_CAPTCHA_PATHS = {"/account/captcha", "/captcha"}
# UA для отката на встроенный Chromium (когда настоящего Chrome в системе нет).
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


def _open_context(p):
    """Открыть постоянный контекст: сначала настоящий Chrome, иначе встроенный Chromium.

    Настоящий Chrome предпочтителен — у него подлинный UA под реальную ОС, что для
    антифрода hh выглядит легитимнее встроенного Chromium. UA подменяем только на
    откате, чтобы не создавать рассинхрон «UA Windows ↔ платформа macOS».
    """
    args = ["--disable-blink-features=AutomationControlled", "--start-maximized"]
    try:
        context = p.chromium.launch_persistent_context(
            PROFILE_DIR, channel="chrome", headless=False,
            args=args, no_viewport=True, locale="ru-RU", timezone_id="Europe/Moscow",
        )
        print("✓ Открыт системный Chrome (channel=chrome)")
        return context
    except Exception:
        print("· Системный Chrome не найден — открываю встроенный Chromium")
        return p.chromium.launch_persistent_context(
            PROFILE_DIR, headless=False, args=args, no_viewport=True,
            user_agent=_UA, locale="ru-RU", timezone_id="Europe/Moscow",
        )


def _is_authed(context) -> bool:
    """Вход соискателя завершён: есть hhtoken И hhrole не anonymous.

    hh ставит cookie `hhtoken` и анонимному посетителю, поэтому одного токена мало —
    по нему скрипт сохранил бы анонимную сессию. Признак завершённого входа соискателя —
    cookie `hhrole` со значением, отличным от `anonymous` (после логина — `applicant`).
    """
    has_token = False
    role = None
    for c in context.cookies():
        if c["name"] == "hhtoken":
            has_token = bool(c.get("value"))
        elif c["name"] == "hhrole":
            role = c.get("value")
    return has_token and role not in (None, "", "anonymous")


def _admin_session_path():
    mount = Path("/run/foundary-secrets")
    configured = os.environ.get("ADMIN_HH_SESSION_PATH_IN_CONTAINER") or str(mount / "hh_session.json")
    try:
        relative = Path(configured).relative_to(mount)
    except ValueError:
        return None
    if not relative.parts or ".." in relative.parts:
        return None
    directory = os.environ.get("ADMIN_RUNTIME_SECRETS_DIR") or "secrets/admin-runtime"
    return Path(ROOT) / directory / relative


def save_session(state, *, sync_admin=True):
    paths = [Path(SESSION_FILE).absolute()]
    admin_path = _admin_session_path() if sync_admin else None
    if admin_path is not None and admin_path not in paths:
        paths.append(admin_path)
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
            try:
                json.dump(state, temporary, ensure_ascii=False)
                temporary.close()
                os.replace(temporary.name, path)
            finally:
                Path(temporary.name).unlink(missing_ok=True)


def _check_existing_session(page):
    page.goto("https://hh.ru/search/vacancy", wait_until="domcontentloaded")
    if urlsplit(page.url).path.rstrip("/") in _CAPTCHA_PATHS:
        print("hh.ru запросил проверку. Пройди её в открытом браузере.")
        page.wait_for_url(lambda url: urlsplit(url).path.rstrip("/") not in _CAPTCHA_PATHS,
                          timeout=_LOGIN_TIMEOUT * 1000)


def main() -> int:
    os.makedirs(PROFILE_DIR, exist_ok=True)
    with sync_playwright() as p:
        context = _open_context(p)
        context.add_init_script(_STEALTH)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            print("=" * 60)
            print("Вход на hh.ru — залогинься РУКАМИ в открывшемся окне браузера.")
            print("Телефон/email, капчу и код вводи прямо в окне hh.")
            print(f"Сессия сохранится в: {SESSION_FILE}")
            print("=" * 60)

            if _is_authed(context):
                _check_existing_session(page)
            if not _is_authed(context) or urlsplit(page.url).path.rstrip("/") == "/account/login":
                page.goto("https://hh.ru/account/login", wait_until="domcontentloaded")
                print(
                    f"\nЖду входа до {_LOGIN_TIMEOUT} c. Войди ДО КОНЦА (телефон/код) — "
                    "сохраню сессию автоматически, как только роль станет «соискатель».\n"
                    "Можно нажать Enter здесь, когда закончишь, чтобы не ждать таймаут."
                )
                _wait_for_login(context)

            authenticated = _is_authed(context)
            if not authenticated:
                print("⚠️  Вход соискателя не завершён (hhrole=anonymous). Сессию всё равно "
                      "сохраняю, но живая публикация с ней не сработает — перезапусти вход.")
            else:
                print("✓ Авторизация соискателя успешна (hhrole=applicant)")

            save_session(context.storage_state(), sync_admin=authenticated)
            print(f"\n✓ Сессия сохранена: {SESSION_FILE}")
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"\n[ОШИБКА] Не удалось сохранить сессию ({type(e).__name__}).")
            try:
                os.makedirs(os.path.dirname(_ERROR_SHOT), exist_ok=True)
                page.screenshot(path=_ERROR_SHOT)
                print(f"Скриншот: {_ERROR_SHOT}")
            except Exception:
                pass
            return 1
        finally:
            context.close()


def _wait_for_login(context) -> None:
    """Ждать появления hhtoken, опрашивая куки; ранний выход по Enter в терминале.

    Enter обрабатываем в отдельном потоке, чтобы не блокировать опрос куков: как
    только пользователь подтвердит завершение или появится hhtoken — выходим.
    """
    import threading

    done = threading.Event()

    def _wait_enter():
        try:
            input()
        except Exception:
            pass
        done.set()

    threading.Thread(target=_wait_enter, daemon=True).start()

    deadline = time.time() + _LOGIN_TIMEOUT
    while time.time() < deadline and not done.is_set():
        if _is_authed(context):
            print("✓ Вход соискателя обнаружен.")
            return
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
