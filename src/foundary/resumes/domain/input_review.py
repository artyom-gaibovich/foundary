"""Структурный отчёт, смысловые оценки и входной гейт редакции резюме."""

from datetime import date

from foundary.common import ApplicationError, checksum
from foundary.resumes.domain.intake import gaps
from foundary.resumes.domain.it_review import build_report, review_achievement

STATUSES = ("pass", "weak", "fail")
METHODS = ("deterministic", "llm", "human")
SOURCE_QUALITY = {
    "rule_id": "SOURCE-QUALITY", "revision_id": "source-quality:1", "method": "llm",
    "statement": "Оцените ясность и достаточность фактов для выбранного направления. Укажите конкретные пробелы и ограничения.",
    "severity": "advisory", "detector": None, "parameters": {},
}


def finding(rule_id, severity, message, path=None, entity_id=None):
    return {"rule_id": rule_id, "severity": severity, "message": message, "path": path, "entity_id": entity_id}


def severity(values):
    return max(values, key=STATUSES.index, default="pass")


def binding_values(definition, document, name):
    binding = definition["bindings"].get(name)
    if not binding:
        return
    kind, key = binding.split(".")
    for entity in document["entities"]:
        if entity["type"] == kind and key in entity["values"]:
            yield entity, entity["values"][key]


def it_signals(definition, document, skills):
    by_id = {entity["id"]: entity for entity in document["entities"]}
    achievements = dict((entity["id"], text) for entity, text in binding_values(definition, document, "achievements"))
    experience = []
    for entity, children in binding_values(definition, document, "experience"):
        projects = []
        for project_id in children if isinstance(children, list) else ():
            project = by_id[project_id]["values"]
            projects.append({"achievements": [achievements[identity] for identity in project.get("achievements", [])
                                              if identity in achievements],
                             "technologies": project.get("technologies", [])})
        experience.append({"projects": projects, "company": entity["values"].get("company")})
    report = build_report({"skills": {"professional": skills}, "experience": experience})
    findings = [
        finding(item["rule"], "weak", item["note"], "achievements", identity)
        for identity, text in achievements.items() for item in review_achievement(text)["findings"]
    ]
    findings.extend(finding(item["rule"], "weak", item["note"]) for item in report["sections"]["skills_and_stack_findings"])
    outcome = report["summary"]["overall_prelim"]
    if outcome == "fail":
        findings.append(finding("FX", "fail", report["gate"]["reason"].capitalize()))
    elif outcome == "weak" and not findings:
        findings.append(finding("FX", "weak", "Проверьте предметную конкретику достижений и различия технологий по проектам."))
    return findings


def date_key(value):
    if value == "present":
        return date.max
    if not value:
        return None
    return date.fromisoformat(value + "-01" if len(value) == 7 else value)


def period_findings(definition, document, rule_id, criticality):
    findings = []
    for entity in document["entities"]:
        fields = {field["key"]: field["type"] for field in definition["types"][entity["type"]]["fields"]}
        if not all(fields.get(key) in {"date", "month"} for key in ("start", "end")):
            continue
        start, end = (date_key(entity["values"].get(key)) for key in ("start", "end"))
        if start == date.max or (start and end and start > end):
            findings.append(finding(rule_id, criticality, "Конец периода должен следовать за его началом.",
                                    "values.end", entity["id"]))
    return findings


def deterministic_review(definition, document, rules, missing_pages):
    findings = [finding("STRUCT-001", "fail", gap["message"], gap["path"], gap["entity_id"])
                for gap in gaps(definition, document)]
    skills = [skill for _, value in binding_values(definition, document, "professional_skills")
              for skill in (value if isinstance(value, list) else [value]) if isinstance(skill, str)]
    periods_checked = False
    for rule in rules:
        criticality = "fail" if rule["severity"] == "required" else "weak"
        if rule["detector"] == "skill_cap":
            limit = rule["parameters"]["max_skills"]
            if len(skills) > limit:
                findings.append(finding(rule["rule_id"], criticality, f"Указано навыков {len(skills)}. Допустимо до {limit}.", "professional_skills"))
        if rule["detector"] == "date_order":
            findings.extend(period_findings(definition, document, rule["rule_id"], criticality))
            periods_checked = True
    if definition["profession_key"] == "it":
        if not periods_checked:
            findings.extend(period_findings(definition, document, "DATE-ORDER", "fail"))
        findings.extend(it_signals(definition, document, skills))
    if missing_pages:
        pages = ", ".join(map(str, missing_pages))
        findings.append(finding("TEXT_INCOMPLETE", "weak", f"Текст не извлечён со страниц {pages}. Проверьте исходник."))
    return {
        "method": "deterministic", "detector": "foundary/input-review/1", "target_hash": checksum(document),
        "status": severity(item["severity"] for item in findings), "findings": findings,
        "rule_revisions": {rule["rule_id"]: rule["revision_id"] for rule in rules if rule["detector"]},
    }


def semantic_rules(rules, method):
    return [rule for rule in rules if rule["method"] == method or (method == "llm" and rule["method"] == "mixed")]


def semantic_review(document, rules, payload, method):
    code = "EXECUTOR_RESPONSE_INVALID" if method == "llm" else "SEMANTIC_REVIEW_INVALID"

    def require(condition):
        if not condition:
            raise ApplicationError(code, "Для каждого правила укажите оценку и объяснение замечаний.")

    selected = {rule["rule_id"]: rule for rule in semantic_rules(rules, method)}
    require(bool(selected))
    entities = {entity["id"]: entity for entity in document["entities"]}
    scores, findings = {}, []
    require(len(payload["scores"]) == len(selected) and len(payload["findings"]) <= 500)
    for score in payload["scores"]:
        require(set(score) == {"rule_id", "status"} and isinstance(score["rule_id"], str)
                and score["rule_id"] in selected and score["rule_id"] not in scores and score["status"] in STATUSES)
        scores[score["rule_id"]] = score["status"]
    for item in payload["findings"]:
        require(set(item) <= {"rule_id", "message", "entity_id", "field"} and {"rule_id", "message"} <= set(item)
                and isinstance(item["rule_id"], str) and item["rule_id"] in selected
                and isinstance(item["message"], str) and 0 < len(item["message"].strip()) <= 2000
                and "\x00" not in item["message"])
        entity_id, field = item.get("entity_id"), item.get("field")
        require(entity_id is None or (isinstance(entity_id, str) and entity_id in entities))
        require(field is None or (entity_id is not None and isinstance(field, str) and field in entities[entity_id]["values"]))
        rating = scores[item["rule_id"]]
        if rating == "fail" and selected[item["rule_id"]]["severity"] == "advisory":
            rating = "weak"
        findings.append(finding(item["rule_id"], rating, item["message"].strip(), field, entity_id))
    require({key for key, status in scores.items() if status != "pass"} <= {item["rule_id"] for item in findings})
    return {
        "method": method, "target_hash": checksum(document), "status": severity(item["severity"] for item in findings),
        "findings": findings, "scores": scores, "rule_revisions": {key: rule["revision_id"] for key, rule in selected.items()},
    }


def review_gate(rules, reports):
    if any(report["body"]["status"] == "fail" for report in reports.values()):
        return "fail"
    if any(semantic_rules(rules, method) and method not in reports for method in ("llm", "human")):
        return "not_run"
    if "deterministic" not in reports:
        return "not_run"
    return severity(report["body"]["status"] for report in reports.values())
