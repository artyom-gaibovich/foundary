"""Поля, доступные исполнителю после утверждения плана адаптации."""

from collections import defaultdict
from copy import deepcopy

from foundary.common import ApplicationError
from foundary.resumes.domain.adaptation_plan import adapt_lexicon, locations
from foundary.resumes.domain.adaptation_result import entry_key, protected_terms

FIELD_EDITS = "resume_field_edits/1"


def editable_fields(snapshot, plan):
    definition = snapshot["definition"]
    lexicon = adapt_lexicon(definition, snapshot["adaptation"]["lexicon"])
    restricted = protected_terms(plan, lexicon)
    descriptions = set(plan.get("experience_focus", {}).get("descriptions", ()))
    placements = defaultdict(set)
    for item in plan["channel2_terms"] + plan["inject"]:
        if item["channel"] == 2:
            placements[entry_key(item)].add(item["term"])

    fields = []
    for item in locations(plan["generation_document"], definition):
        address = item["entity_id"], item["field"]
        binding = f"{item['entity_type']}.{item['field']}"
        summary = bool(plan.get("target_role")) and binding == plan.get("summary_binding")
        focused = item["entity_id"] in descriptions and item["field"] == "description"
        if not (summary or focused or (item["writable"] and address in placements)):
            continue
        approved = placements.get(address, set())
        fields.append({
            "entity_id": address[0], "field": address[1], "field_type": item["field_type"],
            "purpose": "summary" if summary else "role_focus" if focused else "experience",
            "approved_terms": sorted(approved), "excluded_terms": sorted(restricted - approved),
        })
    return fields


def assemble_document(snapshot, plan, payload):
    fields = {(item["entity_id"], item["field"]): item["field_type"] for item in editable_fields(snapshot, plan)}
    document = deepcopy(plan["generation_document"])
    entities = {item["id"]: item["values"] for item in document["entities"]}
    changes = []
    for edit in payload["edits"]:
        identity, field, value = edit["entity_id"], edit["field"], edit["value"]
        field_type = fields.pop((identity, field), None)
        if field_type is None or (field_type == "text_list") != isinstance(value, list):
            raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Изменение не соответствует полю утверждённого плана.")
        entities[identity][field] = value
        changes.append({"entity_id": identity, "field": field, "reason": edit["reason"]})
    return {"document": document, "changes": changes, "findings": payload["findings"]}
