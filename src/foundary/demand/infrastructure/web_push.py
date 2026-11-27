"""Доставка Web Push через разрешённые адреса поставщиков."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error
from functools import cached_property
import os
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey, SECP256R1
from foundary.common import ApplicationError, canonical
from foundary.runtime_logging import provider_call


def validate_device(endpoint, keys):
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        if (url.scheme != "https" or not url.path or url.port not in {None, 443}
                or url.username is not None or url.fragment or any(char.isspace() for char in endpoint)
                or "\\" in endpoint or not (
                    host in {"fcm.googleapis.com", "updates.push.services.mozilla.com"}
                    or host.endswith(".push.apple.com"))):
            raise ValueError
        for name, length in (("p256dh", 65), ("auth", 16)):
            raw = b64decode(keys[name] + "=" * (-len(keys[name]) % 4), altchars=b"-_", validate=True)
            if len(raw) != length or name == "p256dh" and raw[0] != 4:
                raise ValueError
    except (ValueError, Error):
        raise ApplicationError("VACANCY_PUSH_DEVICE_INVALID", "Браузер вернул неподдерживаемую подписку.") from None


class WebPush:
    def __init__(self, key_file=None, contact=None):
        self.key_file = key_file
        self.contact = contact

    @classmethod
    def from_environment(cls):
        return cls(os.getenv("FOUNDARY_PUSH_VAPID_KEY_FILE"), os.getenv("FOUNDARY_PUSH_VAPID_CONTACT"))

    @cached_property
    def public_key(self):
        if not self.key_file or not self.contact:
            return None
        try:
            key = serialization.load_pem_private_key(Path(self.key_file).read_bytes(), password=None)
            if not isinstance(key, EllipticCurvePrivateKey) or not isinstance(key.curve, SECP256R1):
                return None
        except (OSError, ValueError, TypeError):
            return None
        point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        return urlsafe_b64encode(point).rstrip(b"=").decode("ascii")

    def send(self, device, hh_id=None):
        from pywebpush import WebPushException, webpush
        from requests import RequestException, Session

        if not self.public_key:
            raise ApplicationError("VACANCY_PUSH_UNCONFIGURED", "Настройте Web Push на сервере.", 503)
        validate_device(device["endpoint"], device["keys"])
        message = ({"title": "Найдена подходящая вакансия", "path": "/vacancy-matches?match=" + hh_id,
                    "tag": "vacancy-" + hh_id} if hh_id else
                   {"title": "Уведомления Foundary работают", "path": "/vacancy-matches", "tag": "foundary-test"})

        class DirectSession(Session):
            def request(self, *args, **kwargs):
                return super().request(*args, **{**kwargs, "allow_redirects": False})

        with DirectSession() as session, provider_call("web-push") as exchange:
            session.trust_env = False
            try:
                response = webpush(
                    {"endpoint": device["endpoint"], "keys": device["keys"]}, data=canonical(message),
                    vapid_private_key=self.key_file, vapid_claims={"sub": self.contact}, ttl=3600,
                    timeout=10, requests_session=session,
                )
                exchange.status = response.status_code
                if not 200 <= response.status_code < 300:
                    raise WebPushException("Unexpected status", response=response)
            except (WebPushException, RequestException, ValueError, OSError) as error:
                response = getattr(error, "response", None)
                exchange.status = response.status_code if response is not None else None
                if exchange.status in {404, 410}:
                    raise ApplicationError("VACANCY_PUSH_EXPIRED", "Подключите уведомления на устройстве снова.", 410) from None
                raise ApplicationError("VACANCY_PUSH_FAILED", "Push-служба не приняла уведомление.", 502) from None
