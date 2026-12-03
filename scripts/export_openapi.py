"""Export the OpenAPI document (JSON + YAML) for delivery."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# ``python scripts/export_openapi.py`` puts ``scripts/`` on sys.path, not the
# repository root, so make the package importable however the script is run.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import create_app  # noqa: E402

DOCS = ROOT / "docs"


def main() -> None:
    app = create_app()
    spec = app.openapi()
    DOCS.mkdir(exist_ok=True)
    (DOCS / "openapi.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (DOCS / "openapi.yaml").write_text(
        yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    print(f"wrote {DOCS / 'openapi.json'} and {DOCS / 'openapi.yaml'}")


if __name__ == "__main__":
    main()
