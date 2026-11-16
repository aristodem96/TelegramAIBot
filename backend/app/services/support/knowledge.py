"""What the support AI knows about the service: the FAQ, the menu and the landing page texts, copied from the
frontend's Ukrainian translations into `knowledge.uk.txt` (the backend image does not carry the frontend).
After changing those texts: `python -m app.services.support.knowledge ../frontend/src/i18n/locales`
(a test fails while the copy is out of date)."""

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

FILE = Path(__file__).with_name("knowledge.uk.txt")
# Parts of the translations that describe the service; the landing page's head tags, mock screens and footer do not.
SECTIONS = ("nav", "faq", "landing")
SKIP = {"landing.meta", "landing.mock", "landing.footer", "nav.admin"}


def _flatten(prefix: str, value: Any) -> list[str]:
    if prefix in SKIP:
        return []
    if isinstance(value, dict):
        return [line for key, item in value.items() for line in _flatten(f"{prefix}.{key}", item)]
    if isinstance(value, list):
        return [line for i, item in enumerate(value) for line in _flatten(f"{prefix}.{i}", item)]
    text = " ".join(str(value).split())
    return [f"{prefix}: {text}"] if text else []


def build(locale: dict[str, Any], others: dict[str, dict[str, Any]] | None = None) -> str:
    """The Ukrainian texts, plus the menu names of the other languages (`nav_en.*`, `nav_ru.*`), so the AI names the
    sections as the visitor sees them."""
    lines = [line for section in SECTIONS for line in _flatten(section, locale.get(section, {}))]
    for code, other in sorted((others or {}).items()):
        lines += [line.replace("nav.", f"nav_{code}.", 1) for line in _flatten("nav", other.get("nav", {}))]
    return "\n".join(lines) + "\n"


def build_from(folder: Path) -> str:
    """From the frontend's `locales` folder."""

    def read(code: str) -> dict[str, Any]:
        return json.loads((folder / f"{code}.json").read_text(encoding="utf-8"))

    return build(read("uk"), {code: read(code) for code in ("en", "ru")})


@lru_cache
def load() -> str:
    return FILE.read_text(encoding="utf-8") if FILE.exists() else ""


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "../frontend/src/i18n/locales")
    FILE.write_text(build_from(folder), encoding="utf-8")
    print(f"{FILE.name}: {len(FILE.read_text(encoding='utf-8'))} characters")
