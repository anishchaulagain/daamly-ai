#!/usr/bin/env python
"""Write the API's OpenAPI document to packages/api-schema/openapi.json.

The document is committed rather than generated at build time, for two
reasons. The dashboard builds without a running API, which it would not if
the types came from a live server. And a schema change then shows up in a
diff -- a field removed from a response appears in review next to the
dashboard code that still reads it, instead of appearing in production.

Run after changing anything under ``bhau.api.schemas``:

    uv run python scripts/export-openapi.py
    npm run web:types

The CI check is the pair of them: if either output differs from what is
committed, the schema and the client have drifted.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "packages" / "api-schema" / "openapi.json"

sys.path.insert(0, str(ROOT / "apps" / "api" / "src"))


def main() -> int:
    from bhau.api.app import create_app
    from bhau.core.settings import Settings

    # An in-memory database and no key: this builds the document, it does not
    # serve anything, and it must not need a container to run.
    app = create_app(Settings(database_url="sqlite://", openrouter_api_key=""))

    document = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    unchanged = OUTPUT.exists() and OUTPUT.read_text(encoding="utf-8") == document
    OUTPUT.write_text(document, encoding="utf-8")

    print(f"{'unchanged' if unchanged else 'wrote'} {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
