from dataclasses import dataclass
from pathlib import Path
from pypdf import PdfReader


@dataclass
class PdfContent:
    title: str
    page_count: int
    text: str


def extract_pdf_text(file_path: str) -> PdfContent:
    """Extract text and metadata from a local PDF file."""
    path = Path(file_path)
    reader = PdfReader(str(path))
    pages_text: list[str] = []

    for page in reader.pages:
        extracted = page.extract_text() or ""
        cleaned = " ".join(extracted.split())
        if cleaned:
            pages_text.append(cleaned)

    full_text = "\n\n".join(pages_text)
    title = path.stem.replace("_", " ").replace("-", " ").title()
    return PdfContent(title=title, page_count=len(reader.pages), text=full_text)
