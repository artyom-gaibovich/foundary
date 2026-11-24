"""Доставка копий технических событий без ожидания сети в рабочих потоках."""

from http.client import HTTPException
import json
import logging
from queue import Empty, Full, Queue
from threading import Event, Thread
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LokiHandler(logging.Handler):
    def __init__(self, url, service, *, opener=None):
        super().__init__(logging.INFO)
        self.url = url
        self.labels = {"app": "foundary", "service": service}
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        self.pending = Queue(maxsize=256)
        self.stopping = Event()
        self.sender = Thread(target=self._send, name="foundary-loki", daemon=True)
        self.sender.start()

    def emit(self, record):
        if self.stopping.is_set():
            return
        try:
            self.pending.put_nowait([str(record.runtime_timestamp_ns), self.format(record)])
        except Full:
            # Запись уже опубликована в стандартный поток процесса.
            pass

    def _send(self):
        while not self.stopping.is_set() or not self.pending.empty():
            try:
                batch = [self.pending.get(timeout=0.2)]
            except Empty:
                continue
            for _ in range(49):
                try:
                    batch.append(self.pending.get_nowait())
                except Empty:
                    break
            self._publish(batch)

    def _publish(self, batch):
        payload = json.dumps({"streams": [{"stream": self.labels, "values": batch}]}).encode("utf-8")
        for delay in (0.25, 0.5, None):
            try:
                request = Request(self.url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
                with self.opener.open(request, timeout=1.0):
                    return
            except (OSError, ValueError, HTTPException):
                if delay is None or self.stopping.wait(delay):
                    return

    def close(self):
        self.stopping.set()
        self.sender.join(timeout=1.2)
        super().close()
