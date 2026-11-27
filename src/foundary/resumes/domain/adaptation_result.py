"""Проверка результата и сравнение по устойчивым идентификаторам."""

from collections import defaultdict
import re

from foundary.common import ApplicationError, checksum
from foundary.resumes.domain.adaptation_plan import adapt_lexicon, canonical_tokens, locations
from foundary.resumes.domain.adaptation_terms import canonicalize, is_covered
from foundary.resumes.domain.input_review import STATUSES, deterministic_review, finding, severity
from foundary.resumes.domain.validation import validate_document

NUMBER = re.compile(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?%?")
SYSTEM_CHECKS = {"ACCEPT-001", "COMMIT-001", "SECRETS-001"}


def entry_key(item):
    return item["target_entity_id"], item["target_field"]


def text(value):
    return " ".join(value) if isinstance(value, list) else value if isinstance(value, str) else ""


def has_term(term, value, synonyms):
    content = text(value)
    return is_covered(term, content.casefold(), canonical_tokens(content, synonyms))


def protected_terms(plan, lexicon):
    return {item["term"] for item in plan["gap"]} | set(lexicon["whitelist_extra"])


def checks_for(body):
    rules = {entry["rule"]["rule_id"]: {**entry["rule"], "method": entry["rule"]["check_method"],
                                       "detector": entry["rule"].get("detector")}
             for entry in body["effective_rules"]["effective_rules"]}
    for check in body["definition"]["checks"]:
        key = check["rule_id"]
        rule = rules.get(key, {"rule_id": key, "statement": key, "severity": "required",
                               "revision_id": body["definition"]["revision_id"], "parameters": {}})
        rules[key] = {**rule, "method": check["method"], "detector": check.get("detector")}
    return rules


def model_assessments(findings, rules):
    assessments = {}
    for item in findings:
        key, status, message = item.get("rule_id"), item.get("status"), item.get("message")
        if (not isinstance(key, str) or key not in rules or rules[key]["method"] not in {"llm", "mixed"}
                or not isinstance(message, str) or not message.strip()):
            continue
        if status == "warning" and key not in assessments:
            status = "weak"
        if status in STATUSES:
            assessments[key] = {"rule_id": key, "status": status, "message": message[:2000],
                                "revision_id": rules[key]["revision_id"], "verification": "unreviewed"}
    return assessments


def review_status(findings, semantic, rules, *, manual=False):
    if not manual and any(item["status"] in {"fail", "not_run"} and rules[item["rule_id"]]["severity"] == "required"
                          for item in semantic):
        return "fail"
    statuses = [item["severity"] for item in findings]
    statuses.extend(item["status"] for item in semantic if item["status"] == "weak")
    return severity(statuses)


def restore_semantic_warnings(body, report, findings):
    warnings = [item for item in findings if item.get("status") == "warning"]
    if not warnings:
        return report
    rules = checks_for(body)
    assessments = model_assessments(warnings, rules)
    semantic = [assessments.get(item["rule_id"], item) if item["status"] == "not_run" else item
                for item in report["semantic"]]
    if semantic == report["semantic"]:
        return report
    return {**report, "semantic": semantic, "status": review_status(report["findings"], semantic, rules)}


def compare_documents(body, document, plan, payload):
    base, definition = body["source_document"], body["definition"]
    lexicon = adapt_lexicon(definition, body["adaptation"]["lexicon"])
    synonyms = lexicon["synonyms"]
    sinks = {(entry["entity_id"], entry["field"]): entry for entry in locations(base, definition)}
    placements = defaultdict(list)
    for item in plan["channel1_skills"] + plan["channel2_terms"] + plan["inject"]:
        placements[entry_key(item)].append(item)
    original = {item["id"]: item for item in base["entities"]}
    revised = {item["id"]: item for item in document["entities"]}
    issues, changes, additions = [], [], []

    def fail(rule, message, field=None, entity_id=None):
        issues.append(finding(rule, "fail", message, field, entity_id))

    prepared = plan.get("generation_document", base)
    title_evidence = {(item["entity_id"], item["field"]): item.get("evidence_refs", [])
                      for item in plan.get("job_titles", [])}
    focus = plan.get("experience_focus", {})
    omitted = {item["entity_id"]: item for item in focus.get("omitted_achievements", [])}
    ordered = {(item["entity_id"], item["field"]) for item in focus.get("ordered_fields", [])}
    expected = {item["id"]: item for item in prepared["entities"]}
    for key in base.keys() - {"entities"}:
        if prepared[key] != document[key]:
            fail("EV-002", "Изменён защищённый состав документа или его источники.", key)
    if list(expected) != list(revised):
        fail("EV-002", "Изменён состав или порядок связанных элементов опыта и разделов.", "entities")

    model_changes = {(item.get("entity_id"), item.get("field")): item["reason"] for item in payload["changes"]
                     if isinstance(item.get("entity_id"), str) and isinstance(item.get("field"), str)
                     and isinstance(item.get("reason"), str)}
    target = body["adaptation"].get("refinement")
    off_limits = protected_terms(plan, lexicon)
    for identity, entity in expected.items():
        after = revised.get(identity)
        if not after:
            continue
        before = original.get(identity, {"values": {}})
        if (entity["type"], entity["source_refs"]) != (after["type"], after["source_refs"]):
            fail("EV-002", "Изменён тип элемента или происхождение его сведений.", "source_refs", identity)
        for key in sorted(entity["values"].keys() | after["values"].keys() | before["values"].keys()):
            old, new = before["values"].get(key), after["values"].get(key)
            projected = entity["values"].get(key)
            if old == new and projected == new:
                continue
            address = identity, key
            sink = sinks.get(address)
            options = placements[address]
            approved = {item["term"] for item in options}
            kind = "skills" if sink and sink["skill"] else "experience" if sink and sink["writable"] else "facts"
            if sink and f"{sink['entity_type']}.{key}" == definition["bindings"].get("summary"):
                kind = "wording"
            if not sink and identity not in original:
                kind = "skills"
            writable = sink and (sink["writable"] or kind == "wording")
            if target and address != (target["entity_id"], target["field"]):
                writable = False
            elif target and kind == "skills":
                original_terms = old if isinstance(old, list) else [old or ""]
                revised_terms = new if isinstance(new, list) else [new or ""]
                writable = {canonicalize(item, synonyms) for item in original_terms} == {
                    canonicalize(item, synonyms) for item in revised_terms}
            if projected != new and not writable:
                fail("EV-002", "Изменено поле вне разрешённого элемента или защищённый факт.", key, identity)
            if projected != new and writable:
                if kind == "experience" and old and new in (None, "", []):
                    fail("EV-002", "Удалено исходное содержание опыта.", key, identity)
                if set(NUMBER.findall(text(old))) != set(NUMBER.findall(text(new))):
                    fail("EV-002", "Изменены исходные числа или добавлены новые.", key, identity)
                if isinstance(new, list):
                    removed = set(old or ()) - set(new)
                    added = {canonicalize(term, synonyms) for term in set(new) - set(old or ())}
                    if removed or added - approved:
                        fail("EV-003", "Изменён список технологий вне утверждённых размещений.", key, identity)
                else:
                    unapproved = sorted(term for term in off_limits - approved if has_term(term, new, synonyms)
                                        and not has_term(term, old, synonyms))
                    if unapproved:
                        fail("EV-003", "Неподтверждённое размещение: " + ", ".join(unapproved), key, identity)
            applied = [item for item in options if has_term(item["term"], new, synonyms)]
            for item in applied:
                if item["enrichment_kind"] == "overreach" and not has_term(item["term"], old, synonyms):
                    additions.append({"term": item["term"], "entity_id": identity, "field": key,
                                      "kind": "overreach", "source_field": item["source_field"]})
            if old != new:
                if address in ordered and projected == new:
                    continue
                explanation = model_changes.get(address)
                changes.append({
                    "entity_id": identity, "field": key, "category": kind, "before": old, "after": new,
                    "origin": "manual" if target and target["method"] == "manual" else "plan" if projected == new else "executor",
                    "plan_terms": [item["term"] for item in applied],
                    "rule_refs": sorted({ref for item in applied for ref in item["rule_refs"]}),
                    "evidence_refs": [ref for item in applied for ref in item["evidence_refs"]]
                                     + (title_evidence.get(address, []) if projected == new else []),
                    "model_explanation": {"status": "unreviewed", "text": explanation} if explanation else None,
                })
    for identity in original.keys() - revised.keys():
        if identity in omitted and identity not in expected:
            item = omitted[identity]
            changes.append({"entity_id": identity, "field": item["field"], "category": "experience",
                            "before": item["text"], "after": None, "origin": "plan", "plan_terms": [],
                            "rule_refs": [], "evidence_refs": [
                                {"entity_id": identity, "field": item["field"], "source_refs": item["source_refs"]},
                            ] if item["source_refs"] else [], "model_explanation": None})
            continue
        changes.append({"entity_id": identity, "field": None, "category": "skills" if identity not in expected else "facts",
                        "before": original[identity]["values"], "after": None, "origin": "plan" if identity not in expected else "executor",
                        "plan_terms": [], "rule_refs": [], "evidence_refs": [], "model_explanation": None})
    for section, initial_order in base["sections"].items():
        current_order = document["sections"][section]
        if initial_order != current_order and current_order == prepared["sections"][section]:
            def ordered_values(order, entities):
                field = definition["bindings"]["professional_skills"].split(".")[1]
                return [text(entities[identity]["values"].get(field)) for identity in order]

            changes.append({"entity_id": "", "field": section, "category": "skills", "origin": "plan",
                            "before": ordered_values(initial_order, original), "after": ordered_values(current_order, revised),
                            "plan_terms": [item["term"] for item in plan["channel1_skills"]], "rule_refs": ["MAX-SKILLS"],
                            "evidence_refs": [], "model_explanation": None})
    previous_additions = plan.get("prior_additions", [])
    for entry in plan["channel1_skills"] + plan["channel2_terms"]:
        if entry["enrichment_kind"] != "confirmed":
            continue
        identity, field = entry_key(entry)
        current = revised.get(identity, {}).get("values", {}).get(field)
        if has_term(entry["term"], current, synonyms):
            additions.append({"term": entry["term"], "entity_id": identity, "field": field, "kind": "confirmed",
                              "source_field": entry["source_field"], "evidence_refs": entry["candidate_refs"]})
    for item in previous_additions:
        current = revised.get(item["entity_id"], {}).get("values", {}).get(item["field"])
        if item not in additions and has_term(item["term"], current, synonyms):
            additions.append(item)
    return issues, changes, additions


def adaptation_result(body, plan, payload):
    document = payload["document"]
    definition = body["definition"]
    rules = checks_for(body)
    manual = body["adaptation"].get("refinement", {}).get("method") == "manual"
    findings, changes, additions, coverage = [], [], [], []
    try:
        validate_document(definition, document)
    except ApplicationError as error:
        findings = [finding("STRUCT-001", "fail", item["reason"], item["path"]) for item in error.details]
        if not findings:
            findings.append(finding("STRUCT-001", "fail", str(error)))
    else:
        findings, changes, additions = compare_documents(body, document, plan, payload)
        deterministic = deterministic_review(definition, document, rules.values(), ())
        findings.extend(deterministic["findings"])
        current = locations(document, definition)
        synonyms = adapt_lexicon(definition, body["adaptation"]["lexicon"])["synonyms"]
        for entry in plan["channel1_skills"] + plan["channel2_terms"] + plan["gap"]:
            matches = [{key: item[key] for key in ("entity_id", "field")}
                       for item in current if has_term(entry["term"], item["values"], synonyms)]
            coverage.append({"term": entry["term"], "channel": entry["channel"], "locations": matches,
                             "covered": bool(matches), "evidence_refs": entry["evidence_refs"]})

    llm = {key: rule for key, rule in rules.items() if rule["method"] in {"llm", "mixed"}}
    model = model_assessments(payload["findings"], rules)
    semantic = [model.get(key, {"rule_id": key, "status": "not_run", "revision_id": rule["revision_id"],
                                "verification": "unreviewed"}) for key, rule in llm.items()]
    human_rules = {key: rule["statement"] for key, rule in rules.items()
                   if (rule["method"] == "human" and key not in SYSTEM_CHECKS) or (manual and key in llm)}
    return {
        "document_hash": checksum(document), "plan_id": plan["plan_id"], "approval_hash": plan["approval_hash"],
        "status": review_status(findings, semantic, rules, manual=manual),
        "findings": findings, "semantic": semantic, "human_rules": human_rules,
        "changes": changes, "additions": additions, "coverage": coverage,
    }
