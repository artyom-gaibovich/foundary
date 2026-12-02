"""Пакет частот выбранных вакансий для адаптации резюме."""

import csv
from io import BytesIO, StringIO
from zipfile import ZIP_DEFLATED, ZipFile

from foundary.demand.domain.frequency import analyze_skills, analyze_words, build_lemmatizer


def frequency_archive(prefix, sections, vacancies, extractions, options):
    output = BytesIO()
    lemmatize = None
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for section in dict.fromkeys(sections):
            if section == "skills":
                rows = [(row["fields"]["key_skills"],) for row in vacancies]
                counts = analyze_skills(rows, options.min_df)
                columns = ("skill", "df", "df_pct")
                filename = "skills.csv"
            else:
                if lemmatize is None:
                    lemmatize = build_lemmatizer()
                rows = []
                for vacancy in vacancies:
                    extraction = extractions.get(int(vacancy["key"])) if vacancy["source"] == "clickhouse" else None
                    rows.append((extraction.get(section) if extraction else None,))
                counts = analyze_words(rows, lemmatize, options.min_token_len, options.min_df)
                columns = ("word", "df", "df_pct", "tf", "tf_per_doc")
                filename = "words.csv"

            with StringIO(newline="") as content:
                writer = csv.DictWriter(content, fieldnames=columns)
                writer.writeheader()
                writer.writerows(counts)
                archive.writestr(f"{prefix}_{section}/{filename}", content.getvalue().encode("utf-8-sig"))
    return output.getvalue()
