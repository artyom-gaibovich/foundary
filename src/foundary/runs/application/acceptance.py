"""Повторяемая доставка события в контекст версий резюме."""

from typing import Protocol

from foundary.common import ApplicationError
from foundary.runs.domain.acceptance import ResumeResultAccepted


class AcceptanceOutbox(Protocol):
    def pending(self, limit: int) -> tuple[ResumeResultAccepted, ...]: ...
    def delivered(self, event: ResumeResultAccepted, version_id: str) -> None: ...
    def failed(self, event: ResumeResultAccepted, *, permanent: bool) -> None: ...


class ResumeAcceptanceConsumer(Protocol):
    def execute(self, event: ResumeResultAccepted) -> str: ...


class DeliverAcceptanceEventsUseCase:
    def __init__(self, outbox: AcceptanceOutbox, consumer: ResumeAcceptanceConsumer):
        self.outbox = outbox
        self.consumer = consumer

    def execute(self, limit: int = 20) -> int:
        delivered = 0
        for event in self.outbox.pending(limit):
            try:
                version_id = self.consumer.execute(event)
            except ApplicationError as error:
                self.outbox.failed(event, permanent=error.status < 500)
            except ConnectionError:
                self.outbox.failed(event, permanent=False)
            else:
                # Подтверждение может потеряться после сохранения версии.
                self.outbox.delivered(event, version_id)
                delivered += 1
        return delivered
