"""Предварительный план и отдельные действия отправки, отмены и сверки."""

from dataclasses import dataclass

from foundary.common import ApplicationError, checksum, new_id
from foundary.employer.domain.publication import assert_confirmed, build_plan


@dataclass(frozen=True)
class PublicationInput:
    version_id: str
    target: str
    visibility: str
    placement: str


class PreparePublicationUseCase:
    def __init__(self, versions, settings, writer):
        self.versions, self.settings, self.writer = versions, settings, writer

    def execute(self, value: PublicationInput):
        version = self.versions.get(value.version_id)
        definition = self.settings.get(version["structure_revision_id"])["body"]
        plan = build_plan(version, definition, value.target, value.visibility, value.placement)
        return self.writer.prepare(new_id(), version["resume_id"], plan, checksum(plan))


class SendPublicationUseCase:
    def __init__(self, reader, writer, browser):
        self.reader, self.writer, self.browser = reader, writer, browser

    def execute(self, plan_id, digest):
        plan = self.reader.get(plan_id)
        assert_confirmed(plan, digest)
        with self.browser.authorize(plan["target"]) as session:
            # Запись о начале отправки зафиксирована до первого внешнего изменения.
            claimed = self.writer.start(plan_id, digest)
            try:
                outcome = session.publish(claimed["body"])
            except Exception:
                outcome = {"status": "unknown", "steps": [], "code": "HH_RESPONSE_UNKNOWN"}
            return self.writer.finish(plan_id, outcome)


class ReviewPublicationUseCase:
    def __init__(self, reader, writer, browser):
        self.reader, self.writer, self.browser = reader, writer, browser

    def execute(self, plan_id, visibility, observations):
        plan = self.reader.get(plan_id)
        if plan["status"] != "unknown":
            raise ApplicationError("HH_REVIEW_UNAVAILABLE", "Сверка доступна для неопределённого исхода.", 409)
        if set(observations) != set(plan["body"]["fields"]):
            raise ApplicationError("HH_REVIEW_INCOMPLETE", "Укажите проверенные значения всех полей плана.")
        with self.browser.authorize(plan["target"]):
            applied = all(observations[key] == text for key, text in plan["body"]["fields"].items())
            applied = applied and (plan["body"]["visibility"] == "preserve" or visibility == "employers")
            return self.writer.reconcile(plan_id, applied, {
                "fields_match": {key: observations[key] == text for key, text in plan["body"]["fields"].items()},
                "observed_visibility": visibility, "source": "operator_readback",
            })
