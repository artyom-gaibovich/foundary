"""Два канала адаптации, происхождение спроса и проверяемые ссылки на опыт."""

from collections import defaultdict
from copy import deepcopy

from foundary.common import ApplicationError, checksum
from foundary.resumes.domain.adaptation_focus import project_focus
from foundary.resumes.domain.adaptation_terms import (
    build_whitelist, canonicalize, is_covered, load_skills, load_words, normalize, tokenize,
)
from foundary.settings.domain.rules import JOB_TITLES_RULE

SECONDARY_FIELDS = ("requirements", "responsibilities", "nice_to_have", "description")
OPERATION_KIND = "reviewed_resume_adaptation"
TITLE_WORDS = {
    "developer", "engineer", "programmer", "software", "разработчик", "разработчица",
    "инженер", "программист", "программистка", "специалист",
}
PROFILE_GUIDANCE = {
    "balance": "Сохраняй сбалансированную подачу и исходную детализацию.",
    "techie": "Отдавай приоритет технической точности, конкретным способам выполнения и подтверждённым технологиям.",
    "monster": "Плотнее включай востребованные термины и сокращай повторы. При выборе формулировки учитывай приоритет спроса, соблюдай обязательные правила и утверждённую политику.",
}


def adapt_lexicon(definition, lexicon):
    if definition["profession_key"] == "it":
        return lexicon
    return {**lexicon, "synonyms": {}, "whitelist_extra": []}


def locations(document, definition):
    entities = {entity["id"]: entity for entity in document["entities"]}
    types = {kind: {field["key"]: field for field in schema["fields"]}
             for kind, schema in definition["types"].items()}
    experience_binding = definition["bindings"].get("experience", "").split(".")[0]
    summary = definition["bindings"].get("summary")
    skill = definition["bindings"].get("professional_skills")
    achievements = definition["bindings"].get("achievements")
    experience = set()
    pending = [entity["id"] for entity in entities.values() if entity["type"] == experience_binding]
    while pending:
        item = pending.pop()
        if item in experience:
            continue
        experience.add(item)
        entity = entities[item]
        for key, field in types[entity["type"]].items():
            if field["type"] == "children":
                pending.extend(entity["values"].get(key, ()))

    result = []
    for entity in entities.values():
        identifier, kind = entity["id"], entity["type"]
        for key, field in types[kind].items():
            path = f"{kind}.{key}"
            in_experience = identifier in experience
            if field["type"] not in {"text", "text_list"} or (not in_experience and path not in {skill, summary}):
                continue
            raw = entity["values"].get(key, [] if field["type"] == "text_list" else "")
            result.append({
                "entity_id": identifier, "entity_type": kind, "field": key, "field_type": field["type"],
                "values": raw if isinstance(raw, list) else [raw], "source_refs": entity["source_refs"],
                "experience": in_experience, "skill": path == skill,
                "explicit": path == skill or (in_experience and key in {"technology", "technologies"}),
                "writable": in_experience and (path == achievements or key in {"description", "technologies"}),
            })
    return result


def demand_terms(demand, definition, lexicon):
    niche = demand["mode"] == "niche"
    stopwords, synonyms = set(lexicon["stopwords"]), lexicon["synonyms"]
    selected = set(demand["selected_terms"])
    origins = defaultdict(list)
    for item in demand["terms"]:
        if item["term"] in selected:
            for origin in item["origins"]:
                origins[origin["field"]].append({"word": item["term"], **origin})

    skills = load_skills(origins["key_skills"], synonyms, stopwords)
    if not niche:
        lookup = {item["term"]: item for item in skills}
        original = demand["vacancies"][0]["fields"].get("key_skills") or ""
        order = dict.fromkeys(canonicalize(raw, synonyms) for raw in original.split(","))
        skills = [lookup[term] for term in order if term in lookup] + [item for item in skills if item["term"] not in order]
    whitelist = build_whitelist(skills, lexicon["whitelist_extra"])
    groups = [("key_skills", skills)]
    for field in SECONDARY_FIELDS:
        whitelist_for_field = whitelist
        # Для нетипизированных описаний и пробных направлений оператор явно отбирает термины спроса.
        if field == "description" or definition["profession_key"] != "it":
            whitelist_for_field = {canonicalize(item["word"], synonyms) for item in origins[field]}
        groups.append((field, load_words(origins[field], synonyms, stopwords, whitelist_for_field)))
    entries = []
    for source, group in groups:
        for item in group:
            provenance = [origin for origin in origins[source] if canonicalize(origin["word"], synonyms) == item["term"]]
            entries.append({**item, "channel": 1 if source == "key_skills" else 2, "source_field": source,
                            "origins": provenance, "priority": max(origin.get("priority") or 0 for origin in provenance)})
    return entries


def canonical_tokens(text, synonyms):
    return {part for token in tokenize(text) for part in tokenize(canonicalize(token.strip("./"), synonyms))}


def assess_terms(document, definition, demand, lexicon, confirmations):
    lexicon = adapt_lexicon(definition, lexicon)
    synonyms = lexicon["synonyms"]
    source_locations = locations(document, definition)
    citations = {item["id"]: item for item in document["sources"] if item["kind"] == "candidate_confirmation"}
    indexed = {(item["entity_id"], item["field"]): item for item in source_locations}
    confirmed = defaultdict(list)
    for finding in confirmations:
        item = indexed.get((finding["entity_id"], finding["field"]))
        if not item or not item["experience"] or not any(item["values"]) or not finding["reason"].strip():
            raise ApplicationError("EVIDENCE_INVALID", "Выберите существующее поле опыта и укажите основание связи.")
        confirmed[canonicalize(finding["term"], synonyms)].append((item, finding["reason"]))

    corpus = [(item, canonical_tokens(" ".join(item["values"]), synonyms)) for item in source_locations]
    tokens = set().union(*(tokens for _, tokens in corpus))
    assessments = []
    for term in demand_terms(demand, definition, lexicon):
        keyword = term["term"]
        desired = set(tokenize(keyword))
        matching = [reference(item) for item, item_tokens in corpus if desired & item_tokens]
        lexical = is_covered(keyword, "", tokens)
        evidence = [item for item, _ in corpus if item["explicit"]
                    and keyword in {canonicalize(value, synonyms) for value in item["values"]}
                    and (term["channel"] == 1 or item["experience"])]
        manual = confirmed.get(keyword, [])
        confirmed_facts = []
        for item, item_tokens in corpus:
            if not desired <= item_tokens or not (item["experience"] or term["channel"] == 1 and item["skill"]):
                continue
            for source_id in item["source_refs"]:
                if source_id not in citations:
                    continue
                locator, _, quote = citations[source_id]["locator"].partition(";quote:")
                fields = locator.partition(";fields:")[2].split(",")
                if item["field"] in fields and desired <= canonical_tokens(quote, synonyms):
                    confirmed_facts.append({**reference(item), "source_refs": [source_id]})
                    if item not in evidence:
                        evidence.append(item)
        for item, _ in manual:
            if item not in evidence:
                evidence.append(item)
        reason = ("; ".join(reason for _, reason in manual) if manual else
                  "Сведения подтверждены ответом кандидата в принятой исходной редакции." if confirmed_facts else
                  "Термин указан в структурированных сведениях." if evidence else
                  "Связь с исходными сведениями требует проверки." if lexical else "Совпадений в исходных сведениях нет.")
        assessments.append({
            **term, "lexical_match": {"covered": lexical, "tokens": sorted(desired & tokens), "places": matching},
            "evidence_refs": [reference(item) for item in evidence],
            "candidate_refs": confirmed_facts,
            "semantic_assessment": {"status": "supported" if evidence else "unreviewed" if lexical else "unsupported",
                                    "actor": "local_operator" if manual else "deterministic", "reason": reason},
            "evidence": evidence,
        })
    return assessments, source_locations


def reference(item):
    return {key: item[key] for key in ("entity_id", "field", "source_refs")}


def text_field(definition, kind, key):
    return next((field for field in definition["types"].get(kind, {}).get("fields", ())
                 if field["key"] == key and field["type"] == "text"), None)


def set_title(entity, field, title):
    if len(title) > field.get("max_length", 20000) or any(character in title for character in "\r\n\x00"):
        raise ApplicationError("ADAPTATION_TITLE_INVALID", "Укажите название должности одной строкой допустимой длины.")
    key = field["key"]
    before = entity["values"].get(key)
    entity["values"][key] = title
    return {"entity_id": entity["id"], "field": key, "before": before, "after": title}


def apply_headline(document, definition, title):
    if not title:
        return None
    bindings = definition["bindings"]
    experience = bindings.get("experience", "").partition(".")[0]
    for path in (bindings.get("target_role", ""), "desired_position.title", "resume.desired_title", "person.role"):
        kind, _, key = path.partition(".")
        field = text_field(definition, kind, key)
        if not field or kind in {experience, "job"}:
            continue
        top_level = {identity for part in definition["sections"] if part["entity_type"] == kind and not part["repeatable"]
                     for identity in document["sections"][part["key"]]}
        if len(top_level) == 1:
            entity = next(item for item in document["entities"] if item["id"] in top_level)
            return set_title(entity, field, title)
    return None


def job_title_evidence(document, definition, jobs, source_locations, target_role, lexicon):
    synonyms = lexicon["synonyms"]
    markers = canonical_tokens(target_role, synonyms) - TITLE_WORDS - set(lexicon["stopwords"])
    if not markers:
        return {}

    matches = defaultdict(list)
    for item in source_locations:
        if not item["experience"] or not (item["explicit"] or item["writable"]) or not item["source_refs"]:
            continue
        tokens = markers & canonical_tokens(" ".join(item["values"]), synonyms)
        if tokens:
            matches[item["entity_id"]].append((tokens, reference(item)))

    child_fields = {kind: [field["key"] for field in schema["fields"] if field["type"] == "children"]
                    for kind, schema in definition["types"].items()}
    entities = {item["id"]: item for item in document["entities"]}
    supported = {}
    for identity in jobs:
        pending, seen, covered, refs = [identity], set(), set(), []
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            entity = entities[current]
            for tokens, ref in matches[current]:
                covered.update(tokens)
                refs.append(ref)
            for field in child_fields[entity["type"]]:
                pending.extend(entity["values"].get(field, ()))
        if markers <= covered:
            supported[identity] = refs
    return supported


def apply_job_titles(document, body, source_locations, target_role):
    override = next((entry["rule"]["parameters"]["titles"] for entry in body["effective_rules"]["effective_rules"]
                     if entry["rule"]["rule_id"] == JOB_TITLES_RULE), None)
    if body["demand"]["mode"] != "point" or body["policy"] != "overreach":
        if override:
            raise ApplicationError("ADAPTATION_TITLE_POLICY", "Изменение должностей в опыте доступно в режиме Overreach для одной вакансии.")
        return [], []
    definition = body["definition"]
    experience = definition["bindings"].get("experience", "").partition(".")[0]
    field = text_field(definition, experience, "position")
    jobs = {item["id"]: item for item in document["entities"]
            if field and item["type"] == experience and item["values"].get("position")}
    if override is not None and override.keys() - jobs.keys():
        raise ApplicationError("ADAPTATION_TITLE_INVALID", "Выберите должность из исходного раздела опыта.")
    options = [{"entity_id": identity, "title": item["values"]["position"], "company": item["values"].get("company")}
               for identity, item in jobs.items()]
    if override is not None:
        changes = [set_title(jobs[identity], field, title.strip()) for identity, title in override.items()
                   if title.strip() != jobs[identity]["values"]["position"]]
        return options, changes

    lexicon = adapt_lexicon(definition, body["adaptation"]["lexicon"])
    evidence = job_title_evidence(document, definition, jobs, source_locations, target_role, lexicon)
    changes = [{**set_title(jobs[identity], field, target_role), "evidence_refs": refs}
               for identity, refs in evidence.items() if target_role != jobs[identity]["values"]["position"]]
    return options, changes


def make_plan(plan_id, snapshot_id, snapshot_hash, body, assessments, source_locations, allocate_id, *, operation_id=None):
    mode, policy = body["demand"]["mode"], body["policy"]
    resolution = body["effective_rules"]
    cap = resolution["max_skills"]
    rules = [entry["rule"]["revision_id"] for entry in resolution["effective_rules"]]
    channels = {1: [], 2: []}
    gap, candidates, inject, pending_inject, seen = [], [], [], [], set()
    writable = [item for item in source_locations if item["writable"]]
    skill_document = deepcopy(body["source_document"])
    skills = SkillPlacement(skill_document, body["definition"], body["adaptation"]["lexicon"], cap, allocate_id)
    secondary = [item for item in assessments if item["channel"] == 2]
    secondary.sort(key=(lambda item: item["df_pct"]) if mode == "niche" else
                   (lambda item: (item["priority"], item["term"])), reverse=True)
    for item in [entry for entry in assessments if entry["channel"] == 1] + secondary:
        term, channel = item["term"], item["channel"]
        if term in seen:
            continue
        seen.add(term)
        explicit_skill = next((entry for entry in item["evidence"] if entry["skill"]), None)
        target = (explicit_skill if channel == 1 else
                  next((entry for entry in item["evidence"] if entry["writable"]), None))
        entry = {key: value for key, value in item.items() if key != "evidence"}
        entry.update(target_entity_id=target["entity_id"] if target else None,
                     target_field=target["field"] if target else None, action="leave_gap",
                     rule_refs=rules, enrichment_kind="confirmed" if item["candidate_refs"] else "none")
        if item["evidence"] and (target or channel == 1):
            if channel == 1 and not skills.place(entry):
                entry["action"] = "skill_cap"
            else:
                entry["action"] = "prioritize_skill" if channel == 1 else "rephrase_experience"
                channels[channel].append(entry)
                continue
        gap.append(entry)
        if entry["action"] == "skill_cap":
            continue
        if policy == "augment":
            candidates.append({**entry, "action": "request_candidate_confirmation"})
        elif policy == "overreach":
            location = writable[0] if writable and channel == 2 else None
            proposal = {**entry, "action": "inject", "enrichment_kind": "overreach", "evidence_refs": []}
            if channel == 1:
                pending_inject.append(proposal)
            if channel == 2 and location:
                inject.append({**proposal, "target_entity_id": location["entity_id"], "target_field": location["field"]})
    inject = [proposal for proposal in pending_inject if skills.place(proposal)] + inject
    if mode == "niche":
        gap.sort(key=lambda item: item["df_pct"], reverse=True)

    document = skills.project()
    target_role = (body["adaptation"].get("selection", {}).get("role") or "").strip()
    headline = apply_headline(document, body["definition"], target_role)
    job_options, job_titles = apply_job_titles(document, body, source_locations, target_role)
    focus = {}
    if mode == "point" and policy == "overreach" and body["definition"]["profession_key"] == "it":
        terms = canonical_tokens(target_role, body["adaptation"]["lexicon"]["synonyms"])
        placements = {(item["target_entity_id"], item["target_field"]) for item in channels[2] + inject}
        focus = project_focus(document, body["definition"], terms, placements)
    plan = {
        "plan_id": plan_id, "snapshot_id": snapshot_id, "snapshot_hash": snapshot_hash, "revision": 1,
        "base_version_id": body["source_document"]["version_id"], "mode": mode, "policy": policy,
        "profile": body["profile"], "profile_guidance": PROFILE_GUIDANCE[body["profile"]], "max_skills": cap,
        "channel1_skills": channels[1], "channel2_terms": channels[2], "gap": gap,
        "coverage": {"supported": len(channels[1]) + len(channels[2]), "gap": len(gap),
                     "lexical_matches": sum(item["lexical_match"]["covered"] for item in channels[1] + channels[2] + gap)},
        "candidates": candidates, "inject": inject, "effective_rules": resolution,
        "generation_document": document,
        "evidence_locations": [{**reference(item), "values": item["values"]} for item in source_locations
                               if item["experience"] and (item["writable"] or item["explicit"]) and any(item["values"])],
        "warnings": ["Исходная версия принята с ограничениями."] if body["adaptation"]["source_review"]["gate"] == "weak" else [],
    }
    if target_role:
        plan.update(target_role=target_role, headline=headline, summary_binding=body["definition"]["bindings"].get("summary"))
    if job_options:
        plan.update(operation_id=operation_id, job_options=job_options, job_titles=job_titles)
    if focus:
        plan["experience_focus"] = focus
        if focus["omitted_achievements"]:
            plan["warnings"].append("Отдельные достижения по фронтенду исключены из версии под серверную роль.")
    return {**plan, "approval_hash": checksum({"snapshot_hash": snapshot_hash, "plan_body": plan})}


class SkillPlacement:
    def __init__(self, document, definition, lexicon, cap, allocate_id):
        self.document, self.cap, self.allocate_id = document, cap, allocate_id
        self.synonyms = adapt_lexicon(definition, lexicon)["synonyms"]
        self.kind, _, self.field = definition["bindings"].get("professional_skills", "").partition(".")
        self.sections = [section["key"] for section in definition["sections"]
                         if section["entity_type"] == self.kind and section["repeatable"]]
        self.entities = {item["id"]: item for item in document["entities"] if item["type"] == self.kind}
        fields = {item["key"]: item for item in definition["types"].get(self.kind, {}).get("fields", ())}
        self.list_field = fields.get(self.field, {}).get("type") == "text_list"
        self.can_create = bool(self.sections) and not any(item["required"] for key, item in fields.items() if key != self.field)
        self.selected = []

    def place(self, entry):
        if len(self.selected) >= self.cap:
            return False
        term = entry["term"]
        match = next((item for item in self.entities.values() if term in {
            canonicalize(value, self.synonyms) for value in self.values(item)
        }), None)
        if match is None:
            match = next(iter(self.entities.values()), None) if self.list_field else None
            if match is None:
                if not self.can_create:
                    return False
                identity = self.allocate_id()
                refs = list(dict.fromkeys(ref for evidence in entry["evidence_refs"] for ref in evidence["source_refs"]))
                match = {"id": identity, "type": self.kind, "values": {}, "source_refs": refs}
                self.entities[identity] = match
                self.document["entities"].append(match)
                self.document["sections"][self.sections[0]].append(identity)
            match["values"][self.field] = self.values(match) + [term] if self.list_field else term
        selected_value = next(value for value in self.values(match) if canonicalize(value, self.synonyms) == term)
        self.selected.append((match["id"], selected_value))
        entry.update(target_entity_id=match["id"], target_field=self.field)
        return True

    def values(self, entity):
        value = entity["values"].get(self.field)
        return value if isinstance(value, list) else [value] if value else []

    def project(self):
        order = {identity: index for index, (identity, _) in enumerate(self.selected)}
        if self.list_field:
            for identity, entity in self.entities.items():
                preferred = [value for selected, value in self.selected if selected == identity]
                values = self.values(entity)
                if values:
                    entity["values"][self.field] = list(dict.fromkeys(preferred + values))[:self.cap]
            return self.document
        references = {ref for entity in self.document["entities"] for values in entity["values"].values()
                      if isinstance(values, list) for ref in values if isinstance(ref, str) and ref in self.entities}
        removed = set()
        remaining = self.cap
        for section in self.sections:
            identities = self.document["sections"][section]
            ranked = sorted(identities, key=lambda identity: (identity not in order, order.get(identity, 0)))
            keep = max(remaining, 1)
            removed.update(identity for identity in ranked[keep:] if identity not in references)
            self.document["sections"][section] = [identity for identity in ranked if identity not in removed]
            remaining -= len(self.document["sections"][section])
        self.document["entities"] = [entity for entity in self.document["entities"] if entity["id"] not in removed]
        return self.document
