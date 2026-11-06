"""Write the OpenAPI schema to a file (input of the TS client generator): `python -m app.api.export_openapi <path>`."""

import json
import sys
from pathlib import Path

from app.main import create_app


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json")
    path.write_text(json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"OpenAPI schema written to {path}")


if __name__ == "__main__":
    main()
