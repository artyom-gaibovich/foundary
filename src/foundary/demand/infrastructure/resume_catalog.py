"""Каталог исходных резюме, история версий и состав выборок PostgreSQL."""

from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation

from foundary.common import ApplicationError, new_id
from foundary.demand.domain.resume_card import months, professional_data, searchable, timestamp

CURRENT = """
    FROM collected_resumes c
    JOIN collected_resume_versions v ON v.hh_id=c.hh_id AND v.version=c.current_version
"""
ORDER = {
    "updated": "c.updated_at", "collected": "c.last_seen", "experience": "v.experience_months",
    "salary": "NULLIF(replace(v.resume#>>'{salary,currency}', 'RUR', 'RUB'), '') ASC NULLS LAST, "
              "(v.resume#>>'{salary,amount}')::bigint",
}
EXPERIENCE = {
    "noExperience": "v.experience_months=0",
    "between1And3": "v.experience_months BETWEEN 12 AND 35",
    "between3And6": "v.experience_months BETWEEN 36 AND 72",
    "moreThan6": "v.experience_months>72",
}


def selection(conn, key, *, lock=False):
    row = conn.execute("SELECT * FROM collected_resume_selections WHERE selection_id=%s" +
                       (" FOR UPDATE" if lock else ""), (key,)).fetchone()
    if not row:
        raise ApplicationError("RESUME_SELECTION_NOT_FOUND", "Выборка не найдена.", 404)
    return row


def predicate(conn, filters, selection_id=None, ids=None):
    clauses, values = ["true"], []

    def add(expr, value):
        clauses.append(expr)
        values.append(value)

    if selection_id:
        item = selection(conn, selection_id)
        if item["kind"] == "manual":
            add("EXISTS (SELECT 1 FROM collected_resume_members m WHERE m.hh_id=c.hh_id AND m.selection_id=%s)",
                selection_id)
        else:
            expr, args = predicate(conn, item["filters"])
            clauses.append(expr)
            values.extend(args)
    if ids is not None:
        add("c.hh_id=ANY(%s::text[])", ids)
    for word in dict.fromkeys(filters.get("query", "").lower().split()):
        add("strpos(v.search_text,%s)>0", word)
    if filters.get("region"):
        add("lower(v.resume->>'region')=lower(%s)", filters["region"])
    if filters.get("experience"):
        clauses.append("(" + " OR ".join(EXPERIENCE[e] for e in filters["experience"]) + ")")
    if filters.get("status"):
        add("v.resume->>'job_search_status'=ANY(%s)", filters["status"])
    if filters.get("work_format"):
        add("(v.resume->'work_format') ?| %s::text[]", filters["work_format"])
    for skill in filters.get("skills", []):
        add("""EXISTS (SELECT 1 FROM jsonb_array_elements(v.resume->'skills') s
                       WHERE lower(s->>'name')=lower(%s))""", skill)
    if filters.get("salary_from") is not None or filters.get("salary_to") is not None:
        clauses.append("(v.resume#>>'{salary,currency}') IN ('RUR','RUB','₽')")
    for key, op in (("salary_from", ">="), ("salary_to", "<=")):
        if filters.get(key) is not None:
            add(f"(v.resume#>>'{{salary,amount}}')::bigint {op} %s", filters[key])
    if filters.get("only_complete"):
        clauses.append("v.complete")
    for key in ("run_id", "job_id"):
        if filters.get(key):
            add(f"""EXISTS (SELECT 1 FROM resume_collection_cards a JOIN resume_collection_runs r USING(run_id)
                       WHERE a.hh_id=c.hh_id AND r.{key}=%s)""", filters[key])
    return " AND ".join(clauses), values


def counts(conn, filters, selection_id=None, ids=None):
    where, args = predicate(conn, filters, selection_id, ids)
    return conn.execute(f"""
        SELECT count(*) AS total, count(*) FILTER(WHERE v.complete) AS complete,
               count(*) FILTER(WHERE NOT v.complete) AS incomplete {CURRENT} WHERE {where}
        """, args).fetchone()


def describe(conn, row):
    row["count"] = counts(conn, {}, row["selection_id"])["total"]
    return row


def set_members(conn, key, add, remove):
    if remove:
        conn.execute("DELETE FROM collected_resume_members WHERE selection_id=%s AND hh_id=ANY(%s)", (key, remove))
    if add:
        count = conn.execute("SELECT count(*) AS n FROM collected_resumes WHERE hh_id=ANY(%s)", (add,)).fetchone()["n"]
        if count != len(set(add)):
            raise ApplicationError("RESUME_NOT_FOUND", "Некоторые резюме не найдены.", 404)
        conn.execute("""INSERT INTO collected_resume_members (selection_id, hh_id)
                        SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING""", (key, add))


class ResumeCatalog:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def unavailable(conn, run_id, hh_id):
        conn.execute("UPDATE collected_resumes SET available=false WHERE hh_id=%s", (hh_id,))

    @staticmethod
    def save(conn, run_id, hh_id, card):
        data = professional_data(card["resume"])
        complete = card["complete"]
        updated, published = timestamp(card.get("updated_at")), timestamp(card.get("published_at"))
        current = conn.execute(f"""
            SELECT c.current_version,v.resume,v.complete {CURRENT} WHERE c.hh_id=%s FOR UPDATE OF c
            """, (hh_id,)).fetchone()
        if current and current["complete"] and not complete:
            conn.execute("UPDATE collected_resumes SET available=true,last_seen=clock_timestamp() WHERE hh_id=%s", (hh_id,))
            return "unchanged"
        changed = not current or current["resume"] != data or current["complete"] != complete
        version = (current["current_version"] if current else 0) + int(changed)
        conn.execute("""
            INSERT INTO collected_resumes (hh_id,current_version,updated_at,published_at)
            VALUES (%s,%s,%s,%s) ON CONFLICT (hh_id) DO UPDATE SET available=true,last_seen=clock_timestamp(),
            current_version=excluded.current_version,updated_at=coalesce(excluded.updated_at,collected_resumes.updated_at),
            published_at=coalesce(excluded.published_at,collected_resumes.published_at)
            """, (hh_id, version, updated, published))
        if not changed:
            return "unchanged"
        conn.execute("""
            INSERT INTO collected_resume_versions
            (hh_id,version,run_id,updated_at,published_at,complete,resume,experience_months,search_text)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (hh_id, version, run_id, updated, published, complete, Jsonb(data),
                  months(data.get("total_experience")), searchable(data)))
        return "updated" if current else "new"

    def search(self, filters, selection_id, sort, limit, offset):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            where, args = predicate(conn, filters, selection_id)
            total = conn.execute(f"SELECT count(*) AS n {CURRENT} WHERE {where}", args).fetchone()["n"]
            rows = conn.execute(f"""
                SELECT c.hh_id,v.resume->>'title' AS title,v.resume->>'region' AS region,
                       v.resume->>'total_experience' AS total_experience, v.complete,
                       c.updated_at,c.last_seen AS collected_at,
                       coalesce(v.resume#>>'{{salary,text}}',
                           (v.resume#>>'{{salary,amount}}')||' '||(v.resume#>>'{{salary,currency}}')) AS salary
                {CURRENT} WHERE {where}
                ORDER BY {ORDER[sort]} DESC NULLS LAST,c.hh_id LIMIT %s OFFSET %s
                """, (*args, limit, offset)).fetchall()
        return {"rows": rows, "total": total}

    def detail(self, hh_id):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            row = conn.execute("SELECT * FROM collected_resumes WHERE hh_id=%s", (hh_id,)).fetchone()
            if not row:
                raise ApplicationError("RESUME_NOT_FOUND", "Резюме не найдено.", 404)
            row["url"] = "https://hh.ru/resume/" + hh_id
            row["versions"] = conn.execute("""
                SELECT version, collected_at, updated_at, published_at, complete, resume
                FROM collected_resume_versions WHERE hh_id=%s ORDER BY version DESC
                """, (hh_id,)).fetchall()
            row["runs"] = conn.execute("""
                SELECT r.run_id,r.name,r.job_id,r.trigger,r.created_at
                FROM resume_collection_cards a JOIN resume_collection_runs r USING(run_id)
                WHERE a.hh_id=%s ORDER BY r.created_at DESC
                """, (hh_id,)).fetchall()
            row["selections"] = [s for s in conn.execute(
                "SELECT selection_id,name,kind FROM collected_resume_selections ORDER BY name").fetchall()
                if counts(conn, {}, s["selection_id"], [hh_id])["total"]]
            return row

    def selections(self):
        with self.db.connection() as conn:
            return [describe(conn, s) for s in conn.execute(
                "SELECT * FROM collected_resume_selections ORDER BY lower(name)").fetchall()]

    def save_selection(self, body, key=None):
        try:
            with self.db.connection(write=True) as conn:
                existing = selection(conn, key, lock=True) if key else None
                if existing and existing["revision"] != body["revision"]:
                    raise ApplicationError("RESUME_SELECTION_CONFLICT", "Выборка изменена. Обновите список.", 409)
                kind = existing["kind"] if existing else body["kind"]
                add = body.get("add") or body.get("ids") or []
                remove = body.get("remove") or []
                if ((kind == "manual" and body.get("filters")) or
                        (kind == "dynamic" and (add or remove)) or set(add).intersection(remove)):
                    raise ApplicationError("RESUME_SELECTION_INVALID", "Проверьте тип и состав выборки.")
                if existing:
                    row = conn.execute("""
                        UPDATE collected_resume_selections SET revision=revision+1,name=coalesce(%s,name),
                        filters=coalesce(%s,filters) WHERE selection_id=%s RETURNING *
                        """, (body.get("name"), Jsonb(body["filters"]) if "filters" in body else None, key)).fetchone()
                else:
                    row = conn.execute("""
                        INSERT INTO collected_resume_selections(selection_id,name,kind,filters)
                        VALUES (%s,%s,%s,%s) RETURNING *
                        """, (new_id(), body["name"], kind, Jsonb(body.get("filters", {})))).fetchone()
                set_members(conn, row["selection_id"], add, remove)
                return describe(conn, row)
        except UniqueViolation:
            raise ApplicationError("RESUME_SELECTION_EXISTS", "Выборка с таким названием уже есть.", 409) from None

    def preview(self, filters, selection_id, ids):
        with self.db.connection() as conn:
            return counts(conn, filters, selection_id, ids)

    def export_rows(self, filters, selection_id, ids, incomplete):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            where, args = predicate(conn, filters, selection_id, ids)
            with conn.cursor(name="export_resumes") as cur:
                cur.execute(f"""SELECT c.hh_id,c.updated_at,c.published_at,v.complete,v.resume
                                {CURRENT} WHERE {where} AND (v.complete OR %s) ORDER BY c.hh_id""",
                            (*args, incomplete))
                yield from cur
