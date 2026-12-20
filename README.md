# Lalamo

Lalamo is an offline-first PDF study workspace for turning lecture notes, textbooks, and reviewer PDFs into focused study material.

## What it does

- Extracts readable content from PDFs locally.
- Builds structured summaries from the document.
- Generates flashcards and multiple-choice quizzes from the source material.
- Recognizes reviewer-style sections, definitions, exam alerts, and concept tables.
- Lets you choose how many flashcards and quiz questions to generate.
- Supports spaced review, cram mode, typed answers, editing cards, and script practice.
- Can optionally use a locally running Ollama model; otherwise it uses the built-in offline generator.

## Running Lalamo

The packaged Windows app is available at `build/windows/lalamo.exe` after building with Flet. Open a PDF, choose the desired card/quiz count, and import it to create a reviewer.

## Project status

Lalamo is an actively developed desktop and mobile study app. It is designed to keep source documents local and make review sessions faster, more organized, and grounded in the imported PDF.

## Optional quality upgrades

For layout-aware PDFs and FSRS scheduling, install the optional quality stack:

```bash
pip install -e ".[quality]"
```

This enables `unstructured`/`Docling` extraction and the open-source FSRS scheduler when available. Lalamo keeps a lightweight built-in fallback so PDF import still works offline without those larger packages.
