import json
import re
import sys
from pathlib import Path

import tomllib

PYPROJECT = Path("pyproject.toml")
FLEX_JSON = Path("flex.json")


def main() -> int:
    upstream_version = json.loads(FLEX_JSON.read_text(encoding="utf-8"))["version"]
    with PYPROJECT.open("rb") as f:
        project_version = tomllib.load(f)["project"]["version"]

    match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:\.(\d+))?", project_version)
    if match is None:
        print(f"Unexpected project version format: {project_version}", file=sys.stderr)
        return 1

    current_upstream, build = match.group(1), match.group(2) or "0"
    if current_upstream == upstream_version:
        new_project_version = f"{upstream_version}.{build}"
    else:
        new_project_version = f"{upstream_version}.0"

    if project_version == new_project_version:
        print(f"project.version already matches: {project_version}")
        return 0

    print(f"Updating project.version: {project_version} -> {new_project_version}")
    content = PYPROJECT.read_text(encoding="utf-8")
    needle = f'version = "{project_version}"'
    candidate = content.replace(needle, f'version = "{new_project_version}"', 1)
    if tomllib.loads(candidate)["project"]["version"] != new_project_version:
        print(f"Error: failed to replace {needle}", file=sys.stderr)
        return 1

    PYPROJECT.write_text(candidate, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
