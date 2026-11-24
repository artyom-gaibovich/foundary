"""Фактический состав выборки, доступность полей и происхождение частот."""

from collections import defaultdict
from dataclasses import dataclass, field

from foundary.demand.domain.frequency import analyze_skills, analyze_words, build_lemmatizer, skill_terms, word_tokens

FIELD_PRIORITY = {"key_skills": 4, "requirements": 3, "nice_to_have": 2, "responsibilities": 1}
SOURCES = (*FIELD_PRIORITY, "description")
MAX_SAMPLE = 1500


@dataclass(frozen=True)
class VacancyFilters:
    search_query: str = ""
    experience: tuple[str, ...] = ()
    prompt_id: int | None = None
    limit: int | None = 100
    collection_query: str = ""
    publication_days: int | None = 30
    unknown_publication: str = "include"
    collection_run_id: str | None = None


@dataclass(frozen=True)
class FrequencyOptions:
    sources: tuple[str, ...] = tuple(FIELD_PRIORITY)
    min_df: int = 2
    min_token_len: int = 3


@dataclass(frozen=True)
class DemandInput:
    filters: VacancyFilters = field(default_factory=VacancyFilters)
    frequency: FrequencyOptions = field(default_factory=FrequencyOptions)
    source: str = "niche"
    value: str = ""


def vacancy_record(source, key, vacancy_id, title, employer, url, fields, *,
                   extraction=None, updated_at=None, experience=None, search_query=None,
                   published_at=None, archived=None):
    values = {name: fields.get(name) for name in SOURCES}
    availability = [name for name, value in values.items() if value and value.strip()]
    if source != "clickhouse":
        quality = "unstructured"
    elif extraction is None:
        quality = "missing"
    elif all(name in availability for name in ("requirements", "responsibilities", "nice_to_have")):
        quality = "complete"
    else:
        quality = "partial"
    record = {
        "key": key, "source": source, "vacancy_id": vacancy_id, "title": title, "employer": employer,
        "url": url, "updated_at": updated_at, "search_query": search_query, "experience": experience,
        "fields": values, "quality": quality, "available_fields": availability, "extraction": extraction,
    }
    if source == "clickhouse":
        record.update(published_at=published_at, archived=archived)
    return record


def calculate(vacancies, excluded, deselected, options: FrequencyOptions, *, point=False):
    included = [row for row in vacancies if row["key"] not in excluded]
    lemmatize = None
    terms = defaultdict(list)
    field_counts = {}
    for name in options.sources:
        # Для полей извлечения знаменатель включает вакансии с извлечением, даже если поле пустое.
        corpus = included
        if name not in {"key_skills", "description"}:
            corpus = [row for row in included if row["extraction"]]
        rows = [(row["fields"][name],) for row in corpus]
        field_counts[name] = {"denominator": len(rows), "filled": sum(name in row["available_fields"] for row in corpus)}
        if not rows:
            continue
        provenance = defaultdict(list)
        if name == "key_skills":
            counts = analyze_skills(rows, options.min_df)
            term_key = "skill"
            for row in corpus:
                for term in skill_terms(row["fields"][name]):
                    provenance[term].append(row["key"])
        else:
            if lemmatize is None:
                lemmatize = build_lemmatizer()
            counts = analyze_words(rows, lemmatize, options.min_token_len, options.min_df)
            term_key = "word"
            for row in corpus:
                for term in set(word_tokens(row["fields"][name], lemmatize, options.min_token_len)):
                    provenance[term].append(row["key"])
        for count in counts:
            term = count.pop(term_key)
            terms[term].append({
                "field": name, "vacancy_keys": provenance[term], **count,
                "denominator": len(rows), "priority": FIELD_PRIORITY.get(name, 3) if point else None,
            })
    results = [{"term": term, "selected": term not in deselected, "origins": origins}
               for term, origins in terms.items()]
    results.sort(key=lambda item: (
        -max((origin["priority"] if point else origin["df_pct"]) for origin in item["origins"]),
        -max(origin["df"] for origin in item["origins"]),
        item["term"],
    ))
    return {"included_count": len(included), "field_counts": field_counts, "terms": results}
