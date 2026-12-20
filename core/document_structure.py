"""Optional layout-aware PDF extraction with a safe pypdf fallback.

The app remains fully offline and installable without these larger packages.
When installed, callers can request structured elements for section-aware
review generation and source citations.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class DocumentElement:
    kind: str
    text: str
    page: int | None = None


def extract_elements(file_path: str) -> list[DocumentElement]:
    try:
        from unstructured.partition.pdf import partition_pdf

        elements = partition_pdf(filename=file_path, strategy="fast")
        result = []
        for element in elements:
            text = str(element).strip()
            if not text:
                continue
            metadata: Any = getattr(element, "metadata", None)
            page = getattr(metadata, "page_number", None)
            result.append(DocumentElement(type(element).__name__, text, page))
        if result:
            return result
    except Exception:
        pass

    from pypdf import PdfReader
    reader = PdfReader(str(Path(file_path)))
    return [
        DocumentElement("NarrativeText", page.extract_text() or "", index + 1)
        for index, page in enumerate(reader.pages)
        if (page.extract_text() or "").strip()
    ]


def sections(elements: list[DocumentElement]) -> list[dict[str, Any]]:
    """Group extracted elements by headings when layout extraction is present."""
    output: list[dict[str, Any]] = []
    current = {"title": "Introduction", "page": None, "content": []}
    for element in elements:
        if element.kind.lower() in {"title", "header", "heading", "heading1", "heading2"}:
            if current["content"]:
                output.append(current)
            current = {"title": element.text, "page": element.page, "content": []}
        else:
            current["content"].append(element.text)
    if current["content"]:
        output.append(current)
    return output
