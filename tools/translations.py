"""Compile the Russian gettext catalog and check placeholder parity."""

import argparse
import ast
import io
from pathlib import Path
from string import Formatter

from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po

ROOT = Path(__file__).resolve().parents[1]
PO = ROOT / "src/zvuk_client/locale/ru/LC_MESSAGES/zvuk_client.po"


def fields(text: str) -> list[str]:
    return sorted(key for _, key, _, _ in Formatter().parse(text) if key is not None)


def public_messages() -> set[str]:
    """Collect all static display strings without importing the installed SDK."""
    keys = set()
    for path in (ROOT / "src/zvuk_client").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Assign) and any(
                isinstance(x, ast.Name) and x.id == "_MESSAGES" for x in node.targets
            ):
                keys.update(ast.literal_eval(node.value).values())
            if not isinstance(node, ast.Call) or not node.args:
                continue
            if (isinstance(node.func, ast.Name) and node.func.id == "tr") or (
                isinstance(node.func, ast.Attribute) and node.func.attr == "ngettext"
            ):
                if isinstance(node.args[0], ast.Constant):
                    keys.add(node.args[0].value)
    return keys


def compile_catalog() -> bytes:
    with PO.open("rb") as source:
        catalog = read_po(source, locale="ru", abort_invalid=True)
    missing = {msg for msg in public_messages() if msg not in catalog}
    if missing:
        raise ValueError(f"Missing Russian translations: {sorted(missing)}")
    for entry in catalog:
        if not entry.id:
            continue
        key = entry.id if isinstance(entry.id, str) else entry.id[0]
        values = (entry.string,) if isinstance(entry.string, str) else entry.string
        if entry.fuzzy or any(not v or fields(v) != fields(key) for v in values):
            raise ValueError(f"Invalid translation for {key}")
    output = io.BytesIO()
    write_mo(output, catalog)
    return output.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    target = PO.with_suffix(".mo")
    compiled = compile_catalog()
    if parser.parse_args().check:
        if target.read_bytes() != compiled:
            raise SystemExit("Run python tools/translations.py")
    else:
        target.write_bytes(compiled)
