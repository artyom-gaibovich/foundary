"""Узкое решение оператора FNDR-009 для конкретного исходного снимка."""

from foundary.common import checksum

# Согласованный манифест версионируется рядом с миграциями. Изменение любой записи
# требует нового решения и изменения этого закреплённого checksum.
APPROVED_MANIFEST_HASH = "d255b9102b02df3335f349c2f829eb61e89a480a0547b0ae2a3420bf748cc36c"


def resolve_unavailable(report, index, manifest):
    if manifest is None:
        report["unavailable_references"] = []
        return
    if checksum(manifest) != APPROVED_MANIFEST_HASH or report["source_hash"] != manifest.get("source_hash"):
        report["issues"].append({"code": "approval_manifest_or_source_mismatch"})
        report["unavailable_references"] = []
        return
    expected, allowed_issue_keys = [], set()
    for issue in report["issues"]:
        if issue["code"] != "broken_or_ambiguous_version":
            continue
        rows = [row for (table, key), row in index.items() if table == issue["table"] and checksum(key) == issue["key_hash"]]
        if len(rows) != 1:
            continue
        label = rows[0][issue["field"]]
        # Совпадение с другой кандидатской версией — неоднозначность, а не
        # подтверждённое отсутствие. Такой случай никогда не разрешается манифестом.
        if any(row["version_label"] == label for (table, _), row in index.items() if table == "resume.resume"):
            continue
        expected.append({"table": issue["table"], "key_hash": issue["key_hash"], "field": issue["field"], "source_version_label": label, "status": "unavailable", "reason": "source_version_missing"})
        allowed_issue_keys.add((issue["table"], issue["key_hash"], issue["field"]))
    from foundary.common import canonical
    if sorted(expected, key=canonical) != manifest["entries"] or len(expected) != 13:
        report["issues"].append({"code": "approval_reference_set_mismatch"})
        report["unavailable_references"] = []
        return
    report["issues"] = [i for i in report["issues"] if (i.get("table"), i.get("key_hash"), i.get("field")) not in allowed_issue_keys]
    report["unavailable_references"] = sorted(expected, key=canonical)
    report["approval_hash"] = APPROVED_MANIFEST_HASH
