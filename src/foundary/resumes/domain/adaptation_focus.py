"""Отбор достижений для резюме с фокусом на серверной разработке."""

from foundary.resumes.domain.adaptation_terms import tokenize

FRONTEND_STACK = {
    "react", "react.js", "next.js", "nextjs", "redux", "toolkit", "tailwind", "css", "scss", "sass", "ssr", "seo",
    "vite", "vue", "vue.js", "angular", "svelte", "html", "spa",
}
BACKEND_STACK = {
    "go", "golang", "grpc", "node.js", "nodejs", "nestjs", "express", "postgresql", "postgres", "clickhouse", "redis",
    "kafka", "rabbitmq", "bullmq", "fastapi", "laravel", "mongodb", "greenplum",
}


def terms(value):
    if not isinstance(value, str):
        return set()
    return {part.strip(".") for token in tokenize(value) for part in token.split("/")}


def frontend_terms(tokens):
    return bool(tokens & (FRONTEND_STACK - {"toolkit"})) or any(
        token.startswith(("фронтенд", "фронтэнд", "вёрстк", "верстк")) for token in tokens
    )


def backend_terms(tokens):
    return bool(tokens & BACKEND_STACK or {"backend", "back-end"} & tokens) or any(
        token.startswith(("бэкенд", "бекенд", "серверн")) for token in tokens
    )


def project_focus(document, definition, role_tokens, placements):
    if not role_tokens & {"golang", "go", "backend", "бэкенд", "бекенд"} or role_tokens & {"fullstack", "frontend"}:
        return {}
    bindings = definition["bindings"]
    job_type, _, projects_field = bindings.get("experience", "").partition(".")
    achievement_type, _, text_field = bindings.get("achievements", "").partition(".")
    if not projects_field or not text_field:
        return {}
    types = definition["types"]
    if not any(field["type"] == "children" and field["key"] == projects_field for field in types[job_type]["fields"]):
        return {}
    entities = {item["id"]: item for item in document["entities"]}
    projects = {identity for job in document["entities"] if job["type"] == job_type
                for identity in job["values"].get(projects_field, [])}
    referenced = {identity for item in document["entities"] for field in types[item["type"]]["fields"]
                  if field["type"] == "reference" for identity in item["values"].get(field["key"], [])}
    owners = {item["id"] for item in document["entities"] if item["type"] == achievement_type
              and any(field["type"] == "children" and item["values"].get(field["key"])
                      for field in types[achievement_type]["fields"])}
    protected = referenced | owners
    removed, descriptions, ordered_fields = [], [], []
    direct_terms = {"go", "golang"} if role_tokens & {"go", "golang"} else BACKEND_STACK

    for identity in sorted(projects):
        project = entities[identity]
        values = project["values"]
        fields = types[project["type"]]["fields"]
        if frontend_terms(terms(values.get("description", ""))):
            descriptions.append(identity)
        technologies = values.get("technologies")
        stack_field = next((field for field in fields if field["key"] == "technologies" and field["type"] == "text_list"), None)
        if stack_field and technologies and (identity, "technologies") not in placements:
            selected = [name for name in technologies if not terms(name) <= FRONTEND_STACK]
            if len(selected) >= max(stack_field.get("min_items", 0), int(stack_field["required"])):
                values["technologies"] = selected

        for field in fields:
            key = field["key"]
            if field["type"] != "children" or field["target_type"] != achievement_type or not values.get(key):
                continue
            children = values[key]
            words = {child: terms(entities[child]["values"].get(text_field, "")) for child in children}
            eligible = [child for child in children if child not in protected and (child, text_field) not in placements
                        and frontend_terms(words[child]) and not backend_terms(words[child])]
            minimum = max(field.get("min_items", 0), int(field["required"]))
            omitted = set(eligible[:max(0, len(children) - minimum)])
            selected = sorted((child for child in children if child not in omitted),
                              key=lambda child: not bool(words[child] & direct_terms))
            if children == selected:
                continue
            values[key] = selected
            ordered_fields.append({"entity_id": identity, "field": key})
            removed.extend({"entity_id": child, "field": text_field, "text": entities[child]["values"][text_field],
                            "source_refs": entities[child]["source_refs"]} for child in children if child in omitted)

    if removed:
        removed_ids = {item["entity_id"] for item in removed}
        document["entities"] = [item for item in document["entities"] if item["id"] not in removed_ids]
    return {"descriptions": descriptions, "omitted_achievements": removed, "ordered_fields": ordered_fields}
