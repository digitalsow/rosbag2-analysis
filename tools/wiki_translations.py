"""Check complete, current developer-wiki translations without application imports."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re


def developer_sources(root):
    docs = Path(root) / "docs"
    return sorted(path for path in docs.rglob("*.md")
                  if not {"reports", "benchmarks"}.intersection(path.relative_to(docs).parts)
                  and not path.name.endswith(".en.md")
                  and path.name not in {"publication.md", "publication.de.md"})


def body(text):
    if text.startswith("---\n"):
        return text.split("---\n", 2)[-1]
    return text


def code_blocks(text):
    return [match[0] for match in re.finditer(r"^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", body(text), re.M | re.S)]


def inline_identifiers(text):
    text = re.sub(r"^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", body(text), flags=re.M | re.S)
    # Natural-language labels may be translated; technical expressions remain literal.
    return {value for value in re.findall(r"(?<!`)`([^`\n]+)`(?!`)", text)
            if re.search(r"[_.=/<>\[\]()]|\d", value)}


def validate_translations(root):
    root = Path(root)
    sources = developer_sources(root)
    for source in sources:
        translation = source.with_name(source.stem + ".en.md")
        if not translation.is_file():
            raise ValueError("Missing English translation: " + source.relative_to(root).as_posix())
        de, en = source.read_text(encoding="utf-8-sig"), translation.read_text(encoding="utf-8-sig")
        header = en.split("---\n", 2)[1] if en.startswith("---\n") else ""
        canonical = source.relative_to(root).as_posix()
        digest = hashlib.sha256(de.encode("utf-8")).hexdigest()
        if f"translation_of: {canonical}\n" not in header + "\n" or f"translation_source_sha256: {digest}" not in header:
            raise ValueError("Stale or missing translation metadata: " + translation.relative_to(root).as_posix())
        if code_blocks(de) != code_blocks(en):
            raise ValueError("Code examples differ between languages: " + canonical)
        de_images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", de)
        en_images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", en)
        if de_images != en_images:
            raise ValueError("Visualizations differ between languages: " + canonical)
    return len(sources)


if __name__ == "__main__":
    print(f"Wiki translations: OK ({validate_translations(Path(__file__).resolve().parents[1])} DE/EN pairs)")
