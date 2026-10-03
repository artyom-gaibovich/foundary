"""Обратная сборка канонического резюме из нормализованного домена resume.

Команды cv-system (tools/review, tools/adapt, ...) ждут на входе резюме в канонической
JSON-структуре (cv-system/tools/resume/schema.json). В ClickHouse оно разложено по таблицам
resume.* — здесь выполняется сборка обратно в тот же JSON по натуральному ключу version_label.
"""

from __future__ import annotations

import datetime as _dt

from .client import next_id


def _rows(client, sql, params):
    """Строки запроса как список словарей (по именам колонок)."""
    return list(client.query(sql, parameters=params).named_results())


def _s(value):
    """Строковое представление или None (для Date/DateTime из драйвера)."""
    return None if value is None else str(value)


def read_resume_canonical(client, version_label, candidate_slug=None, variant=None):
    """resume.* → каноническая JSON-структура резюме.

    version_label — метка версии (resume.resume.version_label, напр. Version20260912121500).
    candidate_slug / variant — уточнители, если одной метке соответствует несколько строк.
    Возвращает dict в форме cv-system/tools/resume/schema.json. Бросает LookupError, если
    версия не найдена или найдена неоднозначно.
    """
    conds = ["version_label = {v:String}"]
    params = {"v": version_label}
    if candidate_slug:
        conds.append("candidate_slug = {c:String}")
        params["c"] = candidate_slug
    if variant:
        conds.append("variant = {var:String}")
        params["var"] = variant

    head = _rows(client, f"SELECT * FROM resume.resume WHERE {' AND '.join(conds)}", params)
    if not head:
        raise LookupError(f"резюме с version_label={version_label!r} не найдено в resume.resume")
    if len(head) > 1:
        raise LookupError(
            f"version_label={version_label!r} неоднозначен ({len(head)} строк) — "
            f"уточните --candidate/--variant"
        )
    r = head[0]
    rid = r["id"]

    other = _rows(client, "SELECT value FROM resume.contact_other WHERE resume_id={id:UInt64} ORDER BY position", {"id": rid})
    specs = _rows(client, "SELECT value FROM resume.resume_specialization WHERE resume_id={id:UInt64} ORDER BY position", {"id": rid})
    emps = _rows(client, "SELECT value FROM resume.resume_employment_type WHERE resume_id={id:UInt64} ORDER BY position", {"id": rid})
    langs = _rows(client, "SELECT language, level FROM resume.language WHERE resume_id={id:UInt64} ORDER BY position", {"id": rid})
    skills = _rows(client, "SELECT skill FROM resume.skill WHERE resume_id={id:UInt64} ORDER BY position", {"id": rid})
    edu = _rows(client, "SELECT level, institution, graduation_year, specialty FROM resume.education WHERE resume_id={id:UInt64} ORDER BY ord", {"id": rid})

    experience = []
    for e in _rows(client, "SELECT * FROM resume.experience WHERE resume_id={id:UInt64} ORDER BY ord", {"id": rid}):
        projects = []
        for p in _rows(client, "SELECT * FROM resume.project WHERE experience_id={id:UInt64} ORDER BY ord", {"id": e["id"]}):
            ach = _rows(client, "SELECT text FROM resume.project_achievement WHERE project_id={id:UInt64} ORDER BY position", {"id": p["id"]})
            tech = _rows(client, "SELECT technology FROM resume.project_technology WHERE project_id={id:UInt64} ORDER BY position", {"id": p["id"]})
            projects.append({
                "name": p["name"],
                "description": p["description"],
                "contractor": p["contractor"],
                "achievements": [a["text"] for a in ach],
                "technologies": [t["technology"] for t in tech],
            })
        experience.append({
            "company": e["company"],
            "industry": e["industry"],
            "period": {"start": e["period_start"], "end": e["period_end"], "duration_months": e["duration_months"]},
            "position": e["position"],
            "projects": projects,
        })

    return {
        "meta": {
            "schema_version": r["schema_version"],
            "source_format": r["source_format"],
            "parsed_at": _s(r["parsed_at"]),
            "candidate_slug": r["candidate_slug"],
            "target_role": r["target_role"],
        },
        "personal": {
            "full_name": r["full_name"],
            "gender": r["gender"],
            "age": r["age"],
            "birth_date": _s(r["birth_date"]),
            "contacts": {
                "phone": r["phone"],
                "email": r["email"],
                "telegram": r["telegram"],
                "other": [o["value"] for o in other],
            },
            "location": {"city": r["city"], "metro": r["metro"]},
            "citizenship": r["citizenship"],
            "work_permit": r["work_permit"],
            "relocation": r["relocation"],
            "business_trips": r["business_trips"],
        },
        "desired_position": {
            "title": r["desired_title"],
            "specializations": [s["value"] for s in specs],
            "employment_type": [s["value"] for s in emps],
            "work_format": r["desired_work_format"],
            "commute_time": r["desired_commute_time"],
        },
        "experience": experience,
        "education": [
            {"level": x["level"], "institution": x["institution"],
             "graduation_year": x["graduation_year"], "specialty": x["specialty"]}
            for x in edu
        ],
        "skills": {
            "languages": [{"language": l["language"], "level": l["level"]} for l in langs],
            "professional": [s["skill"] for s in skills],
        },
        "about": {
            "summary": r["about_summary"],
            "motivation": r["about_motivation"],
            "extra_contacts": r["about_extra_contacts"],
        },
    }


def _to_date(value):
    """'YYYY-MM-DD' → date; пусто → None."""
    return _dt.date.fromisoformat(str(value)) if value else None


def _to_dt(value):
    """ISO-строка → aware datetime (UTC); пусто → None."""
    if not value:
        return None
    d = _dt.datetime.fromisoformat(str(value))
    return d if d.tzinfo else d.replace(tzinfo=_dt.timezone.utc)


def _flag(value):
    """relocation/business_trips: bool/str/None → строка или None (колонка Nullable(String))."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def save_resume_canonical(client, resume, version_label=None, variant=None):
    """Каноническое резюме (dict) → новая версия в домене resume (resume.resume + дети).

    Прямая операция к read_resume_canonical: раскладывает canonical JSON по таблицам resume.*.
    Кандидат (resume.candidate) заводится, только если слага ещё нет. Суррогатные id — max(id)+1.
    Возвращает (resume_id, version_label); version_label генерируется, если не передан.
    """
    meta = resume.get("meta") or {}
    personal = resume.get("personal") or {}
    contacts = personal.get("contacts") or {}
    location = personal.get("location") or {}
    desired = resume.get("desired_position") or {}
    about = resume.get("about") or {}
    skills = resume.get("skills") or {}

    slug = meta.get("candidate_slug")
    if not slug:
        raise ValueError("meta.candidate_slug обязателен для записи резюме")
    full_name = personal.get("full_name") or ""
    if version_label is None:
        version_label = "Version" + _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d%H%M%S")

    exists = client.query(
        "SELECT count() FROM resume.candidate WHERE slug = {s:String}", parameters={"s": slug}
    ).result_rows[0][0]
    if not exists:
        client.insert("resume.candidate", [[slug, full_name]], column_names=["slug", "full_name"])

    rid = next_id(client, "resume.resume")
    client.insert(
        "resume.resume",
        [[
            rid, slug, version_label, variant,
            meta.get("schema_version"), meta.get("source_format"), _to_dt(meta.get("parsed_at")),
            meta.get("target_role"), full_name, personal.get("gender"), personal.get("age"),
            _to_date(personal.get("birth_date")), contacts.get("phone"), contacts.get("email"),
            contacts.get("telegram"), location.get("city"), location.get("metro"),
            personal.get("citizenship"), personal.get("work_permit"),
            _flag(personal.get("relocation")), _flag(personal.get("business_trips")),
            desired.get("title"), desired.get("work_format"), desired.get("commute_time"),
            about.get("summary"), about.get("motivation"), about.get("extra_contacts"),
        ]],
        column_names=[
            "id", "candidate_slug", "version_label", "variant", "schema_version", "source_format",
            "parsed_at", "target_role", "full_name", "gender", "age", "birth_date", "phone", "email",
            "telegram", "city", "metro", "citizenship", "work_permit", "relocation", "business_trips",
            "desired_title", "desired_work_format", "desired_commute_time",
            "about_summary", "about_motivation", "about_extra_contacts",
        ],
    )

    def _child(table, cols, rows):
        if rows:
            client.insert(table, rows, column_names=cols)

    _child("resume.contact_other", ["resume_id", "value", "position"],
           [[rid, v, i] for i, v in enumerate(contacts.get("other") or [])])
    _child("resume.resume_specialization", ["resume_id", "value", "position"],
           [[rid, v, i] for i, v in enumerate(desired.get("specializations") or [])])
    _child("resume.resume_employment_type", ["resume_id", "value", "position"],
           [[rid, v, i] for i, v in enumerate(desired.get("employment_type") or [])])
    _child("resume.language", ["resume_id", "language", "level", "position"],
           [[rid, (l or {}).get("language"), (l or {}).get("level"), i]
            for i, l in enumerate(skills.get("languages") or [])])
    _child("resume.skill", ["resume_id", "skill", "position"],
           [[rid, s, i] for i, s in enumerate(skills.get("professional") or [])])

    exp_rows, proj_rows, ach_rows, tech_rows = [], [], [], []
    eid = next_id(client, "resume.experience")
    pid = next_id(client, "resume.project")
    for eo, e in enumerate(resume.get("experience") or []):
        e = e or {}
        period = e.get("period") or {}
        exp_rows.append([eid, rid, e.get("company") or "", e.get("industry"),
                         period.get("start"), period.get("end"), period.get("duration_months"),
                         e.get("position"), eo])
        for po, p in enumerate(e.get("projects") or []):
            p = p or {}
            proj_rows.append([pid, eid, p.get("name"), p.get("description"), p.get("contractor"), po])
            for ao, a in enumerate(p.get("achievements") or []):
                ach_rows.append([pid, a, ao])
            for to, t in enumerate(p.get("technologies") or []):
                tech_rows.append([pid, t, to])
            pid += 1
        eid += 1
    _child("resume.experience",
           ["id", "resume_id", "company", "industry", "period_start", "period_end",
            "duration_months", "position", "ord"], exp_rows)
    _child("resume.project", ["id", "experience_id", "name", "description", "contractor", "ord"], proj_rows)
    _child("resume.project_achievement", ["project_id", "text", "position"], ach_rows)
    _child("resume.project_technology", ["project_id", "technology", "position"], tech_rows)

    edu_rows = []
    edid = next_id(client, "resume.education")
    for eo, ed in enumerate(resume.get("education") or []):
        ed = ed or {}
        edu_rows.append([edid, rid, ed.get("level"), ed.get("institution") or "",
                         ed.get("graduation_year"), ed.get("specialty"), eo])
        edid += 1
    _child("resume.education",
           ["id", "resume_id", "level", "institution", "graduation_year", "specialty", "ord"], edu_rows)

    return rid, version_label
