"""Черновик исходного резюме, точные цитаты и устойчивые идентификаторы."""

from bisect import bisect_left
from dataclasses import dataclass
import re
from string import punctuation

from foundary.common import ApplicationError, new_id
from foundary.resumes.domain.validation import validate_document

PARSE_OPERATION = "resume_import_parse"
REVIEW_OPERATION = "resume_import_review"
IMPORT_OPERATIONS = {PARSE_OPERATION, REVIEW_OPERATION}
LOCAL_OPERATOR = "local_operator"
PARSE_CONTRACT = "resume-import/parse/1.0"
REVIEW_CONTRACT = "resume-import/review/1.0"
LINK_TYPES = {"children", "reference"}
MONTH_NAMES = (
    ("январь", "января", "jan", "january"), ("февраль", "февраля", "feb", "february"),
    ("март", "марта", "mar", "march"), ("апрель", "апреля", "apr", "april"),
    ("май", "мая", "may"), ("июнь", "июня", "jun", "june"), ("июль", "июля", "jul", "july"),
    ("август", "августа", "aug", "august"), ("сентябрь", "сентября", "sep", "september"),
    ("октябрь", "октября", "oct", "october"), ("ноябрь", "ноября", "nov", "november"),
    ("декабрь", "декабря", "dec", "december"),
)
MONTH_NUMBERS = {form: number for number, names in enumerate(MONTH_NAMES, 1)
                 for name in names for form in (name, name[:3])}
PRESENT_MONTH = ("по настоящее время", "по н.в.", "настоящее время", "present", "current")
MARKDOWN_ESCAPE = re.compile(r"\\([" + re.escape(punctuation) + r"])")


def invalid_parse(reason="structure"):
    return ApplicationError(
        "EXECUTOR_RESPONSE_INVALID",
        "Ответ исполнителя содержит сведения без подтверждения в источнике или нарушает структуру.",
        details=({"resume_parse_failure": reason},),
    )


def require_answer(condition, reason="structure"):
    if not condition:
        raise invalid_parse(reason)


def normalize(text):
    return " ".join(text.casefold().split())


def source_span(text, quote):
    start = text.find(quote)
    if start >= 0:
        return start, quote
    pattern = r"\s+".join(re.escape(part) for part in quote.split())
    match = re.search(pattern, text)
    return (match.start(), match.group()) if match else None


def unescape_markdown(text):
    return MARKDOWN_ESCAPE.sub(r"\1", text)


def markdown_source_span(raw_text, text, escaped_offsets, quote):
    span = source_span(text, unescape_markdown(quote))
    if span is None:
        return None
    start, value = span
    end = start + len(value)
    raw_start = start + bisect_left(escaped_offsets, start)
    raw_end = end + bisect_left(escaped_offsets, end)
    return raw_start, raw_text[raw_start:raw_end]


def contiguous_quotes(text, evidence):
    ordered = sorted(evidence)
    start, first = ordered[0]
    end = start + len(first)
    for next_start, next_quote in ordered[1:]:
        if next_start > end and text[end:next_start].strip():
            yield text[start:end]
            start, end = next_start, next_start + len(next_quote)
        else:
            end = max(end, next_start + len(next_quote))
    yield text[start:end]


def includes(text, item):
    return bool(re.search(r"(?<!\w)" + re.escape(item) + r"(?!\w)", text))


def date_in_source(value, source):
    if value == "present":
        return any(includes(source, phrase) for phrase in PRESENT_MONTH)
    if not re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", value):
        return False
    year, month, *days = value.split("-")
    if days:
        day = days[0]
        return any(includes(source, f"{day}{separator}{month}{separator}{year}") for separator in (".", "/", "-"))
    month_number = int(month)
    if not 1 <= month_number <= 12:
        return False
    alternatives = (f"{month}.{year}", f"{month}/{year}", f"{month}-{year}", f"{year}/{month}")
    if any(includes(source, option) for option in alternatives):
        return True
    names = "|".join(MONTH_NAMES[month_number - 1])
    return bool(re.search(r"\b(?:" + names + r")\.? " + year + r"\b", source))


def canonical_month(value):
    if not isinstance(value, str):
        return None
    text = normalize(value)
    if text in PRESENT_MONTH or re.fullmatch(r"(?:по )?н\.\s*в\.?", text):
        return "present"
    if match := re.fullmatch(r"(\d{4})[-/.](\d{1,2})", text):
        year, month = map(int, match.groups())
    elif match := re.fullmatch(r"(\d{1,2})[-/.](\d{4})", text):
        month, year = map(int, match.groups())
    elif match := re.fullmatch(r"([a-zа-яё]+)\.? (\d{4})(?: г\.?)?", text):
        month, year = MONTH_NUMBERS.get(match[1], 0), int(match[2])
    else:
        return None
    if 1 <= month <= 12 and year > 0:
        return f"{year:04d}-{month:02d}"
    return None


def supported_value(value, field_type, quotes):
    sources = [normalize(quote) for quote in quotes]
    if field_type == "text_list":
        return isinstance(value, list) and bool(value) and all(supported_value(item, "text", quotes) for item in value)
    if type(value) is bool:
        return any(source in ({"true", "да", "yes"} if value else {"false", "нет", "no"}) for source in sources)
    if type(value) in (int, float):
        text = str(value)
        variants = "|".join(re.escape(variant) for variant in {text, text.replace(".", ",")})
        return any(re.search(r"(?<![\w.,+−-])(?:" + variants + r")(?!\d|[.,]\d)", source) for source in sources)
    if not isinstance(value, str) or not value.strip():
        return False
    text = normalize(value)
    return any(includes(source, text) or (field_type in {"date", "month"} and date_in_source(text, source)) for source in sources)


def translate_links(value, identities):
    require_answer(isinstance(value, list) and all(isinstance(key, str) and key in identities for key in value))
    return [identities[key] for key in value]


@dataclass(frozen=True)
class ParsedResume:
    document: dict
    questions: tuple[str, ...]


def gaps(definition, document):
    result = []
    for section in definition["sections"]:
        if section["required"] and not document["sections"][section["key"]]:
            result.append({"path": f"sections.{section['key']}", "entity_id": None,
                           "message": f"Добавьте сведения в раздел «{section['label']}».",
                           "question": f"Какие сведения относятся к разделу «{section['label']}»?"})
    for entity in document["entities"]:
        for field in definition["types"][entity["type"]]["fields"]:
            key = field["key"]
            value = entity["values"].get(key)
            empty = value is None or value == [] or (isinstance(value, str) and not value.strip())
            too_few = isinstance(value, list) and len(value) < field.get("min_items", 0)
            if (field["required"] and empty) or too_few:
                result.append({"path": f"values.{key}", "entity_id": entity["id"],
                               "message": f"Уточните значение «{field['label']}».",
                               "question": f"Что указать в поле «{field['label']}»?"})
    return result


def retain_grounded_entities(document, definition):
    entities = document["entities"]
    link_fields = {kind: {field["key"]: field["type"] for field in schema["fields"] if field["type"] in LINK_TYPES}
                   for kind, schema in definition["types"].items()}
    parents = {child: entity["id"] for entity in entities
               for key, kind in link_fields[entity["type"]].items() if kind == "children"
               for child in entity["values"].get(key, [])}
    retained = {entity["id"] for entity in entities if entity["source_refs"]}
    require_answer(bool(retained) or not entities, "evidence")

    for entity_id in tuple(retained):
        parent = parents.get(entity_id)
        while parent is not None and parent not in retained:
            retained.add(parent)
            parent = parents.get(parent)

    document["entities"] = [entity for entity in entities if entity["id"] in retained]
    for entity in document["entities"]:
        for key in link_fields[entity["type"]].keys() & entity["values"].keys():
            entity["values"][key] = [entry for entry in entity["values"][key] if entry in retained]
    for key, entries in document["sections"].items():
        document["sections"][key] = [entry for entry in entries if entry in retained]


def parse_resume(payload, definition, source_id, provenance, text):
    draft = payload["document"]
    require_answer(set(draft) == {"sections", "entities"} and isinstance(draft["sections"], dict)
                   and isinstance(draft["entities"], list) and len(draft["entities"]) <= 5000)
    entities = draft["entities"]
    identities = {}
    for entity in entities:
        require_answer(isinstance(entity, dict) and set(entity) == {"id", "type", "values"}
                       and isinstance(entity["id"], str) and 0 < len(entity["id"]) <= 100
                       and entity["id"] not in identities and isinstance(entity["type"], str)
                       and entity["type"] in definition["types"] and isinstance(entity["values"], dict))
        identities[entity["id"]] = new_id()

    markdown = provenance.get("file_format") == "md"
    visible_text = unescape_markdown(text) if markdown else text
    escaped_offsets = [match.start() - index for index, match in enumerate(MARKDOWN_ESCAPE.finditer(text))] if markdown else []
    citations = {}
    for citation in payload["sources"]:
        require_answer(set(citation) == {"entity_id", "field", "quote"} and isinstance(citation["entity_id"], str)
                       and citation["entity_id"] in identities and isinstance(citation["field"], str)
                       and isinstance(citation["quote"], str) and 0 < len(citation["quote"].strip()) <= 4000)
        span = source_span(text, citation["quote"])
        if span is None and markdown:
            span = markdown_source_span(text, visible_text, escaped_offsets, citation["quote"])
        citations.setdefault((citation["entity_id"], citation["field"]), []).append(span)

    document = {
        "format_version": "1.0", "document_id": new_id(), "version_id": new_id(),
        "candidate_id": provenance["candidate_id"], "resume_id": provenance["resume_id"],
        "structure_revision_id": definition["revision_id"],
        "sections": {}, "entities": [], "sources": [],
    }
    supported_sections = {section["key"] for section in definition["sections"]}
    require_answer(set(draft["sections"]) <= supported_sections)
    for section in definition["sections"]:
        key = section["key"]
        document["sections"][key] = translate_links(draft["sections"].get(key, []), identities)

    source_ids = {}
    unresolved = []
    for entity in entities:
        values, refs = {}, []
        fields = {field["key"]: field for field in definition["types"][entity["type"]]["fields"]}
        require_answer(set(entity["values"]) <= set(fields))
        for key, value in entity["values"].items():
            field = fields[key]
            if field["type"] in LINK_TYPES:
                values[key] = translate_links(value, identities)
                continue
            evidence = [span for span in citations.pop((entity["id"], key), []) if span is not None]
            parsed_value = canonical_month(value) if field["type"] == "month" else value
            if not evidence or (field["type"] == "month" and parsed_value is None):
                unresolved.append(f"Что указать в поле «{field['label']}»?")
                continue
            quotes = [quote for _, quote in evidence]
            supported = supported_value(value, field["type"], quotes)
            if not supported and markdown:
                supported = supported_value(value, field["type"], [unescape_markdown(quote) for quote in quotes])
            if not supported and field["type"] == "text" and len(evidence) > 1:
                joined = contiguous_quotes(text, evidence)
                supported = supported_value(value, field["type"], map(unescape_markdown, joined) if markdown else joined)
            require_answer(supported, "evidence")
            values[key] = parsed_value
            for start, quote in evidence:
                locator = f"chars:{start}:{start + len(quote)};field:{key}"
                if locator not in source_ids:
                    source_ids[locator] = new_id()
                    document["sources"].append({"id": source_ids[locator], "kind": "import",
                                                "artifact_ref": source_id, "locator": locator})
                if source_ids[locator] not in refs:
                    refs.append(source_ids[locator])
        document["entities"].append({"id": identities[entity["id"]], "type": entity["type"], "values": values,
                                     "source_refs": refs})
    require_answer(not citations)
    try:
        validate_document(definition, document, allow_missing=True)
    except ApplicationError as error:
        if error.code != "DOCUMENT_INVALID":
            raise
        raise invalid_parse() from error
    retain_grounded_entities(document, definition)
    questions = tuple(payload["questions"])
    require_answer(len(questions) <= 100 and all(question.strip() and len(question) <= 1000 and "\x00" not in question for question in questions))
    return ParsedResume(document, tuple(dict.fromkeys((*unresolved, *questions)))[:100])
