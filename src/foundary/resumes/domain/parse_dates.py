"""Подтверждение незавершённого периода по дословному диапазону из исходника."""

import re

from foundary.resumes.domain.intake import source_span, supported_value


CURRENT_RANGE = re.compile(
    r"\s{0,10}[-–—−]\s{0,10}(?P<end>по\s+настоящее\s+время|настоящее\s+время|по\s+н\.в\.)(?!\w)",
    re.IGNORECASE,
)


def current_end_quote(text, values, start_quote, company_quotes):
    start_pattern = r"\s+".join(re.escape(part) for part in start_quote.split())
    starts = [match for match in re.finditer(start_pattern, text)
              if supported_value(values.get("start"), "month", [match[0]])]
    if len(starts) > 1:
        if len(company_quotes) != 1 or not supported_value(values.get("company"), "text", company_quotes):
            return None
        company = company_quotes[0]
        starts = [match for match in starts
                  if source_span("\n".join(text[match.end():match.end() + 200].split("\n")[:4]), company)]
    if len(starts) != 1:
        return None
    end = CURRENT_RANGE.match(text, starts[0].end())
    return end["end"] if end else None


def add_current_job_end(payload, definition, text):
    job = definition["types"].get("job", {})
    date_fields = {field["key"] for field in job.get("fields", ()) if field["type"] == "month"}
    if not {"start", "end"} <= date_fields:
        return False
    document = payload.get("document")
    sources = payload.get("sources")
    if not isinstance(document, dict) or not isinstance(document.get("entities"), list) or not isinstance(sources, list):
        return False
    citations = {}
    cited_ends = set()
    for source in sources:
        if not isinstance(source, dict):
            continue
        entity_id = source.get("entity_id")
        if not isinstance(entity_id, str):
            continue
        field = source.get("field")
        quote = source.get("quote")
        if field in ("start", "company") and isinstance(quote, str) and quote.strip():
            citations.setdefault((entity_id, field), []).append(quote)
        elif field == "end":
            cited_ends.add(entity_id)

    changed = False
    for entity in document["entities"]:
        if not isinstance(entity, dict) or entity.get("type") != "job":
            continue
        identity, values = entity.get("id"), entity.get("values")
        if (not isinstance(identity, str) or not isinstance(values, dict) or "end" in values
                or identity in cited_ends):
            continue
        starts = citations.get((identity, "start"), ())
        if len(starts) != 1:
            continue
        quote = current_end_quote(text, values, starts[0], citations.get((identity, "company"), ()))
        if quote is None:
            continue
        values["end"] = "present"
        sources.append({"entity_id": identity, "field": "end", "quote": quote})
        changed = True
    return changed
