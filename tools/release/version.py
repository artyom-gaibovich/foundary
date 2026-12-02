import argparse
import json
import re
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
PACKAGE = ROOT / "frontend/package.json"
LOCK = ROOT / "frontend/package-lock.json"
VERSION = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def main() -> None:
    parser = argparse.ArgumentParser(description="Сверка и повышение версии Foundary.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bump", choices=("major", "minor", "patch"))
    mode.add_argument("--expect", metavar="X.Y.Z")
    args = parser.parse_args()

    pyproject = PYPROJECT.read_text(encoding="utf-8")
    package = json.loads(PACKAGE.read_text(encoding="utf-8"))
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    root_package = lock["packages"][""]
    version = tomllib.loads(pyproject)["project"]["version"]
    versions = {
        "pyproject.toml": version,
        "frontend/package.json": package["version"],
        "frontend/package-lock.json": lock["version"],
        'frontend/package-lock.json packages[""]': root_package["version"],
    }
    if not re.fullmatch(VERSION, version) or len(set(versions.values())) != 1:
        parser.exit(1, f"Некорректная или несогласованная версия: {versions}\n")
    if args.expect is not None and version != args.expect:
        parser.exit(1, f"Ожидалась версия {args.expect}, в файлах указана {version}.\n")

    if args.bump:
        parts = [int(part) for part in version.split(".")]
        index = ("major", "minor", "patch").index(args.bump)
        parts[index] += 1
        parts[index + 1 :] = [0] * (2 - index)
        next_version = ".".join(map(str, parts))

        updated_pyproject, count = re.subn(
            rf'^version = "{re.escape(version)}"$',
            f'version = "{next_version}"',
            pyproject,
            flags=re.MULTILINE,
        )
        if count != 1 or tomllib.loads(updated_pyproject)["project"]["version"] != next_version:
            parser.exit(1, "Не найдена единственная строка версии проекта в pyproject.toml.\n")
        package["version"] = lock["version"] = root_package["version"] = next_version
        PYPROJECT.write_text(updated_pyproject, encoding="utf-8")
        PACKAGE.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        LOCK.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        version = next_version

    print(version)


if __name__ == "__main__":
    main()
