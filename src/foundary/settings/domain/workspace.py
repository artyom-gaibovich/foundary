"""Проверка полных профессиональных черновиков и синтетических примеров."""

from copy import deepcopy

from foundary.common import ApplicationError, canonical, checksum, new_id, require_uuid
from foundary.resumes.domain.validation import validate_definition, validate_document
from foundary.settings.domain.rules import KEY, PROFILES, check, record, strings, text_value, validate_rules

KINDS = ("profession", "profile", "rule_pack")


def checked(call, path):
    try:
        call()
    except ApplicationError as error:
        details = tuple({
            "path": path + (f".{detail['path']}" if detail["path"] != "$" else ""),
            "reason": detail["reason"],
        } for detail in error.details)
        raise ApplicationError(error.code, "Исправьте определение или пример.", details=details or ({"path": path, "reason": error.message},)) from None


def prepare(kind, body, definition_id, revision_id):
    check(kind in KINDS, "kind", "Неизвестный вид настроек.")
    check(isinstance(body, dict), "body", "Ожидается объект.")
    check(len(canonical(body).encode()) <= 8 * 1024 * 1024, "body", "Настройки превышают 8 МиБ.")
    body = deepcopy(body)
    if kind == "profession":
        validate_profession(body, definition_id, revision_id)
        return body, body["structure"]["profession_key"]
    required = ("key", "label", "rules", "placement") if kind == "rule_pack" else ("key", "label", "preset", "rules")
    record(body, required, required, "body")
    text_value(body["key"], "body.key", 80)
    check(KEY.fullmatch(body["key"]), "body.key", "Используйте строчные латинские буквы, цифры и подчёркивание.")
    text_value(body["label"], "body.label", 200)
    if kind == "profile":
        check(isinstance(body["preset"], str) and body["preset"] in PROFILES, "body.preset", "Выберите плотность подачи.")
    else:
        check(body["placement"] in ("general", "platform"), "body.placement", "Выберите общий реестр или площадку.")
        if body["placement"] == "platform":
            for index, rule in enumerate(body["rules"] if isinstance(body["rules"], list) else []):
                check(isinstance(rule, dict) and isinstance(rule.get("scope"), dict) and bool(rule["scope"].get("platform")),
                      f"body.rules.{index}.scope.platform", "Укажите площадку для правила.")
    validate_rules(body["rules"], "body.rules")
    return body, body["key"]


def validate_profession(body, definition_id, revision_id):
    required = ("structure", "examples", "dictionary", "rules", "parent_id")
    record(body, required, required, "body")
    definition = body["structure"]
    check(isinstance(definition, dict), "body.structure", "Ожидается определение структуры.")
    definition["definition_id"] = definition_id
    definition["revision_id"] = revision_id
    checked(lambda: validate_definition(definition), "body.structure")
    text_value(definition["label"], "body.structure.label", 200)
    if body["parent_id"] is not None:
        checked(lambda: require_uuid(body["parent_id"]), "body.parent_id")
        check(body["parent_id"] != definition_id, "body.parent_id", "Направление не может наследовать себя.")
    validate_rules(body["rules"], "body.rules")
    dictionary = body["dictionary"]
    check(isinstance(dictionary, list) and len(dictionary) <= 256, "body.dictionary", "Допустимо до 256 словарных записей.")
    terms = set()
    for index, entry in enumerate(dictionary):
        path = f"body.dictionary.{index}"
        record(entry, ("term", "aliases"), ("term", "aliases"), path)
        text_value(entry["term"], path + ".term", 200)
        strings(entry["aliases"], path + ".aliases")
        term = entry["term"].casefold().strip()
        check(term not in terms, path + ".term", "Термин уже есть в словаре.")
        terms.add(term)
    examples = body["examples"]
    check(isinstance(examples, list) and len(examples) <= 8, "body.examples", "Допустимо до 8 примеров.")
    is_it = definition["profession_key"] == "it" or any(check["rule_id"] in ("CR-006", "LOG-001") for check in definition["checks"])
    if is_it:
        validate_it_structure(definition)
        check(bool(examples), "body.examples", "Добавьте синтетический пример IT-достижения.")
    documents = set()
    for index, example in enumerate(examples):
        path = f"body.examples.{index}"
        record(example, ("label", "document", "achievement_reviews"), ("label", "document", "achievement_reviews"), path)
        text_value(example["label"], path + ".label", 200)
        document = example["document"]
        check(isinstance(document, dict), path + ".document", "Ожидается документ примера.")
        document["structure_revision_id"] = revision_id
        checked(lambda: validate_document(definition, document), path + ".document")
        check(document["document_id"] not in documents, path + ".document.document_id", "Этот пример уже добавлен.")
        documents.add(document["document_id"])
        check(all(source["kind"] == "synthetic" for source in document["sources"]),
              path + ".document.sources", "Используйте только синтетические примеры.")
        if is_it:
            validate_it_examples(definition, example, path)
        else:
            check(example["achievement_reviews"] == {}, path + ".achievement_reviews", "Эта форма проверки применяется к IT-структуре.")


def validate_it_structure(definition):
    sections = {section["key"]: section for section in definition["sections"]}
    for key in ("personal", "experience", "skills", "about", "education", "languages"):
        check(key in sections, f"body.structure.sections.{key}", "Этот профессиональный раздел входит в структуру IT.")
    for key in ("personal", "experience", "skills", "about"):
        check(sections[key]["required"], f"body.structure.sections.{key}.required", "Этот раздел IT обязателен.")
    for role in ("professional_skills", "experience", "achievements", "summary"):
        check(role in definition["bindings"], f"body.structure.bindings.{role}", "Эта роль обязательна для IT.")
    experience, projects = definition["bindings"]["experience"].split(".")
    achievement, achievement_text = definition["bindings"]["achievements"].split(".")
    check(sections["experience"]["entity_type"] == experience and sections["experience"]["repeatable"],
          "body.structure.sections.experience", "Опыт IT содержит повторяемые места работы и их проекты.")
    fields = lambda kind: {field["key"]: field for field in definition["types"][kind]["fields"]}
    project_edge = fields(experience)[projects]
    check(project_edge["type"] == "children" and project_edge["required"],
          f"body.structure.types.{experience}.fields.{projects}", "Место работы должно содержать проекты.")
    project = project_edge["target_type"]
    technologies = fields(project).get("technologies")
    achievement_edge = fields(project).get("achievements")
    check(technologies and technologies["type"] == "text_list" and technologies["required"],
          f"body.structure.types.{project}.fields.technologies", "Проект содержит обязательный список технологий.")
    check(achievement_edge and achievement_edge["type"] == "children" and achievement_edge["target_type"] == achievement and achievement_edge["required"],
          f"body.structure.types.{project}.fields.achievements", "Проект содержит обязательные достижения.")
    field = fields(achievement)[achievement_text]
    check(field["type"] == "text" and field["required"],
          f"body.structure.types.{achievement}.fields.{achievement_text}", "Текст достижения обязателен.")
    for code in ("CR-006", "LOG-001"):
        rule = next((entry for entry in definition["checks"] if entry["rule_id"] == code), None)
        check(rule and rule["method"] in ("llm", "human", "mixed"), f"body.structure.checks.{code}", "Обязательная смысловая проверка IT требует модели или человека.")


def validate_it_examples(definition, example, path):
    kind, field = definition["bindings"]["achievements"].split(".")
    achievements = [(i, e) for i, e in enumerate(example["document"]["entities"]) if e["type"] == kind]
    reviews = example["achievement_reviews"]
    check(isinstance(reviews, dict), path + ".achievement_reviews", "Укажите разбор достижений.")
    check(bool(achievements), path + ".document.entities", "В IT-примере должно быть достижение.")
    for index, entity in achievements:
        review_path = f"{path}.document.entities.{index}.values.{field}"
        review = reviews.get(entity["id"])
        check(isinstance(review, dict), review_path, "Покажите фрагменты «что → как именно → результат».")
        record(review, ("what", "how", "result"), ("what", "how", "result"), review_path)
        text = entity["values"][field]
        offset = 0
        for key in ("what", "how", "result"):
            part = review[key]
            text_value(part, review_path + f".{key}")
            start = text.find(part, offset)
            check(start >= 0, review_path + f".{key}", "Фрагмент должен присутствовать в тексте достижения и идти в указанном порядке.")
            offset = start + len(part)
    check(set(reviews) == {e["id"] for _, e in achievements}, path + ".achievement_reviews", "Проверка ссылается на отсутствующее достижение.")


def validate_inheritance(parents, definition_id, proposed):
    parents = {**parents, definition_id: proposed}
    for root in parents:
        path = {root}
        parent_id = parents[root]
        while parent_id:
            check(parent_id in parents and parent_id not in path and len(path) <= 4,
                  "body.parent_id", "Укажите утверждённого родителя. Допустимо до четырёх родителей без циклов.")
            path.add(parent_id)
            parent_id = parents[parent_id]


def assign_rule_revisions(rules, known_checksums):
    renamed = {}
    for rule in rules:
        if rule["revision_id"] in known_checksums and known_checksums[rule["revision_id"]] != checksum(rule):
            renamed[rule["revision_id"]] = new_id()
    changed = True
    while changed:
        changed = False
        for rule in rules:
            previous = rule.get("overrides_revision_id")
            current = rule["revision_id"]
            if previous in renamed and current in known_checksums and current not in renamed:
                renamed[current] = new_id()
                changed = True
    for rule in rules:
        rule["revision_id"] = renamed.get(rule["revision_id"], rule["revision_id"])
        previous = rule.get("overrides_revision_id")
        if previous in renamed:
            rule["overrides_revision_id"] = renamed[previous]
