"""Проверяем направление зависимостей по всем производственным предметным модулям."""

import ast
from pathlib import Path


def test_dependencies_point_inward():
    root = Path("src/foundary")
    violations = []
    for file in root.rglob("*.py"):
        parts = file.relative_to(root).parts
        if len(parts) < 3 or parts[1] not in {"domain", "application", "infrastructure"}:
            continue
        layer = parts[1]
        tree = ast.parse(file.read_text())
        for node in ast.walk(tree):
            modules = [node.module or ""] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names] if isinstance(node, ast.Import) else []
            for module in modules:
                if layer == "domain" and (".application" in module or ".infrastructure" in module or module.split(".")[0] in {"psycopg", "fastapi", "clickhouse_connect", "pathlib", "subprocess"}):
                    violations.append(f"{file}:{node.lineno}: {module}")
                if layer == "application" and (".infrastructure" in module or module.split(".")[0] in {"psycopg", "fastapi", "clickhouse_connect", "pathlib", "subprocess"}):
                    violations.append(f"{file}:{node.lineno}: {module}")
                if module.startswith("foundary."):
                    target = module.split(".")
                    if len(target) > 2 and target[1] != parts[0] and target[2] in {"application", "infrastructure"}:
                        # Legacy-перенос — отдельный инфраструктурный ACL из storage;
                        # производственные предметные модули не используют соседние реализации.
                        if not (parts[0] == "resumes" and file.name == "legacy.py" and target[1] == "storage"):
                            violations.append(f"cross-module {file}:{node.lineno}: {module}")
    assert not violations, "\n".join(violations)
