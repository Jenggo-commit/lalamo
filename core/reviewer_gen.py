import json
import random
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
import httpx

STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "they", "their", "there", "which",
    "will", "would", "can", "could", "should", "into", "about", "than", "then",
    "them", "these", "those", "such", "also", "more", "most", "other", "some",
    "only", "over", "each", "when", "where", "while", "what", "who", "how",
    "been", "being", "its", "one", "two", "use", "used", "using", "may",
    "many", "much", "often", "why", "how", "when", "where", "what", "which",
    "section", "chapter", "figure", "table", "example", "following",
}
BAD_TERMS = {"that", "this", "these", "those", "either", "what", "which", "there", "they", "someone", "something", "how many", "how much"}


@dataclass
class ReviewerData:
    summary: list[str]
    flashcards: list[dict[str, str]]
    quiz: list[dict[str, Any]]
    engine: str


def _is_boilerplate(sent: str) -> bool:
    """Filter out page headers, footers, and table-of-contents lines."""
    lower = sent.lower()
    if re.search(r"\bpage\s+\d+\b", lower):
        return True
    if re.search(r"\bsy\s*\d{4}", lower):
        return True
    if sent.count("•") >= 2 or sent.count("|") >= 2:
        return True
    # PDFs exported from reviewer/assignment templates often merge table labels
    # into the first paragraph. Those labels are structure, not study content.
    if re.search(r"\b(question|model answer|answer key|notebook assignments)\b", lower) and len(sent.split()) < 45:
        return True
    if re.search(r"\b(table of contents|all rights reserved|www\.|http)\b", lower):
        return True
    if re.search(r"^(part\s+[a-z]|[a-f]\d?\.?\s|term\s+definition|question\s+answer|core definitions)\b", lower):
        return True
    if re.search(r"\b(main function|single-line comment|multi-line comment|semicolon)\b", lower) and len(sent.split()) > 28:
        return True
    return False


def _split_sentences(text: str) -> list[str]:
    raw = re.split(r"(?<=[.!?])\s+", text)
    cleaned = []
    for value in raw:
        sentence = re.sub(r"[\x00-\x1f\x7f]", " ", value).strip(" •-\t")
        sentence = re.sub(r"\s+", " ", sentence)
        sentence = re.sub(r"^(?:[A-Z]\d?\.?\s+|Part\s+[A-F]\s*[—:-]\s*)", "", sentence, flags=re.I)
        if 45 < len(sentence) < 360 and not _is_boilerplate(sentence):
            if not re.search(r"\b(term|definition|meaning|question|answer)\s+(term|definition|meaning|question|answer)\b", sentence, re.I):
                cleaned.append(sentence)
    return cleaned


def _dedupe_sentences(sentences: list[str]) -> list[str]:
    """Remove near-duplicates caused by repeated PDF headers and recap sections."""
    result: list[str] = []
    fingerprints: list[set[str]] = []
    for sentence in sentences:
        words = set(re.findall(r"\b[a-zA-Z]{4,}\b", sentence.lower())) - STOPWORDS
        if not words:
            continue
        duplicate = any(
            len(words & prior) / max(1, len(words | prior)) >= 0.72
            for prior in fingerprints
        )
        if not duplicate:
            result.append(sentence)
            fingerprints.append(words)
    return result


def _word_frequencies(text: str) -> Counter[str]:
    words = re.findall(r"\b[a-zA-Z]{4,}\b", text.lower())
    return Counter(w for w in words if w not in STOPWORDS)


def _extract_definition_pairs(text: str) -> list[tuple[str, str]]:
    """Extract clean Term/Definition rows from reviewer PDFs before NLP fallback."""
    lines = [re.sub(r"\s+", " ", line).strip(" •\t") for line in text.splitlines()]
    lines = [line for line in lines if line]
    pairs: list[tuple[str, str]] = []
    ignored = {"term", "definition", "meaning", "question", "model answer", "answer"}
    for index in range(len(lines) - 1):
        term = lines[index].strip(" :")
        definition = lines[index + 1].strip()
        if term.lower() in ignored or definition.lower() in ignored:
            continue
        if not 2 <= len(term) <= 58 or len(definition) < 30:
            continue
        if not term[0].isupper() or len(term.split()) > 6 or re.search(r"[.!?;{}()=]", term):
            continue
        if definition.endswith("?") or re.search(r"\b(do|does|did|how|why|which|what)\b", term, re.I):
            continue
        if len(definition) < 70 and not definition.endswith((".", ":", ";")):
            continue
        if term.lower().startswith(("part ", "exam alert", "how to ", "why ", "a ", "an ", "the ")):
            continue
        if not re.match(r"(?:a|an|the|writing|someone|where|used|is|are|has|contains|describes|provides)\b", definition, re.I):
            continue
        if any(term.lower() == existing[0].lower() for existing in pairs):
            continue
        pairs.append((term, definition[:420]))
    return pairs


def _generate_offline_nlp(text: str, max_items: int = 10) -> ReviewerData:
    sentences = _dedupe_sentences(_split_sentences(text))
    if not sentences:
        return ReviewerData(
            summary=["Not enough readable text found in this PDF."],
            flashcards=[{"question": "No content", "answer": "Try a text-based PDF."}],
            quiz=[],
            engine="Offline NLP",
        )

    structured_pairs = _extract_definition_pairs(text)

    freq = _word_frequencies(text)
    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(sentences):
        words = re.findall(r"\b[a-zA-Z]{4,}\b", sent.lower())
        if not words:
            continue
        score = sum(freq[w] for w in words if w not in STOPWORDS) / (len(words) ** 0.6)
        scored.append((score, idx, sent))

    scored.sort(key=lambda x: x[0], reverse=True)
    # Cover the entire document. The old hard cap of 24 made a 100-page PDF
    # look summarized even though most pages were never represented. Use one
    # to two meaningful points per document slice and scale up to 80 points.
    summary_limit = min(80, max(10, (len(sentences) + 4) // 5))
    chunk_size = max(1, (len(sentences) + summary_limit - 1) // summary_limit)
    selected: list[tuple[float, int, str]] = []
    for start in range(0, len(sentences), chunk_size):
        chunk = [item for item in scored if start <= item[1] < start + chunk_size]
        if chunk:
            # Keep the strongest point from every slice, preserving chronology.
            selected.append(max(chunk, key=lambda item: item[0]))
    selected.sort(key=lambda item: item[1])
    top_summary_indices = [idx for _, idx, _ in selected[:summary_limit]]
    summary = []
    for index in top_summary_indices:
        point = sentences[index]
        # Present a clean study bullet, not a raw PDF line with layout debris.
        point = re.sub(r"\s{2,}", " ", point).strip(" .")
        if len(point) > 260:
            point = point[:257].rsplit(" ", 1)[0] + "..."
        if point and point not in summary:
            summary.append(point + ("." if point[-1] not in ".!?" else ""))
    rng = random.Random()
    candidate_pool = list(scored)
    rng.shuffle(candidate_pool)

    # Flashcards: prioritize actual Term/Definition rows from reviewer PDFs.
    flashcards: list[dict[str, str]] = []
    used_sentences: set[str] = set()
    for term, definition in structured_pairs:
        if len(flashcards) >= max_items:
            break
        if term.lower() in BAD_TERMS:
            continue
        flashcards.append({"question": f"What is {term}?", "answer": definition})
    def_pattern = re.compile(
        r"^([A-Z][A-Za-z0-9\-]{1,25}(?:\s+[A-Za-z0-9\-]{1,20}){0,3})\s+"
        r"(?:is defined as|refers to|means|is a|is an|is the|are|:)\s+(.+)$"
    )
    reviewer_pattern = re.compile(
        r"^([A-Z][A-Za-z0-9&/\-]*(?:\s+[A-Za-z][A-Za-z0-9&/\-]*){0,4})\s+"
        r"((?:A|An|The)\s+.{20,})$"
    )

    for _, _, sent in candidate_pool:
        if len(flashcards) >= max_items:
            break
        match = def_pattern.match(sent)
        if not match:
            match = reviewer_pattern.match(sent)
        if match:
            term = match.group(1).strip()
            definition = match.group(2).strip()
            if term.lower() in BAD_TERMS or any(word.lower() in BAD_TERMS for word in term.split()):
                continue
            # Clean heading+article collisions like "Flowchart A flowchart" -> "Flowchart"
            words = term.split()
            if len(words) >= 2 and (
                words[0].lower() in {w.lower() for w in words[1:]}
                or words[1].lower() in {"a", "an", "the"}
            ):
                term = words[0]
            if len(definition) < 15 or len(term) < 3:
                continue
            flashcards.append({"question": f"What is {term}?", "answer": definition})
            used_sentences.add(sent)

    # Fill remaining flashcards with key-concept cloze cards
    vocab_pool = [w for w, _ in freq.most_common(60)]
    for _, _, sent in candidate_pool:
        if len(flashcards) >= max_items:
            break
        if sent in used_sentences:
            continue
        candidates = [
            w for w in re.findall(r"\b[a-zA-Z]{5,}\b", sent)
            if w.lower() not in STOPWORDS and w.lower() in freq
        ]
        if not candidates:
            continue
        target = max(candidates, key=lambda w: freq[w.lower()])
        masked = re.sub(rf"\b{re.escape(target)}\b", "_____", sent, count=1)
        flashcards.append({"question": f"Fill in the blank:\n{masked}", "answer": target})
        used_sentences.add(sent)

    # Multiple-choice quiz
    quiz: list[dict[str, Any]] = []
    # For structured reviewers, definitions are much better quiz anchors than
    # arbitrary frequent words. Turn the extracted cards into concept questions.
    definition_cards = [
        card for card in flashcards
        if card["question"].lower().startswith("what is ")
    ]
    if len(definition_cards) >= 4:
        for card in definition_cards:
            answer = card["question"][8:].rstrip("?")
            distractors = [
                other["question"][8:].rstrip("?")
                for other in definition_cards
                if other is not card
            ]
            if len(distractors) < 3:
                continue
            options = [answer] + rng.sample(distractors, 3)
            rng.shuffle(options)
            quiz.append({
                "question": f"Which concept matches this definition?\n{card['answer']}",
                "options": options,
                "answer": answer,
            })
            if len(quiz) >= max_items:
                break
    quiz_pool = list(candidate_pool)
    rng.shuffle(quiz_pool)
    for _, _, sent in quiz_pool:
        if len(quiz) >= max_items:
            break
        candidates = [
            w for w in re.findall(r"\b[a-zA-Z]{5,}\b", sent)
            if w.lower() not in STOPWORDS
        ]
        if not candidates:
            continue
        answer = max(candidates, key=lambda w: freq.get(w.lower(), 0))
        distractors = [
            w for w in vocab_pool
            if w.lower() != answer.lower() and abs(len(w) - len(answer)) <= 4
        ]
        if len(distractors) < 3:
            distractors = [w for w in vocab_pool if w.lower() != answer.lower()]
        if len(distractors) < 3:
            continue

        chosen_distractors = rng.sample(distractors, 3)
        options = [answer] + [d.capitalize() if answer[0].isupper() else d for d in chosen_distractors]
        rng.shuffle(options)
        prompt = re.sub(rf"\b{re.escape(answer)}\b", "_____", sent, count=1)
        quiz.append(
            {
                "question": prompt,
                "options": options,
                "answer": answer,
            }
        )

    return ReviewerData(
        summary=summary,
        flashcards=flashcards,
        quiz=quiz,
        engine="Offline NLP",
    )


def _try_ollama(text: str, model: str = "llama3.2", max_items: int = 10) -> ReviewerData | None:
    """Optionally use a local Ollama instance if running; return None otherwise."""
    if len(text) <= 12000:
        snippet = text
    else:
        # Give the local model representative context from the whole document.
        third = 4000
        snippet = text[:third] + "\n[...middle of document... ]\n" + text[len(text) // 2 - third // 2:len(text) // 2 + third // 2] + "\n[...end of document... ]\n" + text[-third:]
    prompt = (
        "You are a study assistant. Based ONLY on the text below, return valid JSON with keys: "
        '"summary" (list of 5 concise bullet strings), '
        '"flashcards" (list of 6 objects with "question" and "answer"), and '
        '"quiz" (list of 5 objects with "question", "options" (4 strings), and "answer" (must match one option)).\n\n'
        f"TEXT:\n{snippet}"
    )
    try:
        resp = httpx.post(
            "http://localhost:11434/api/generate",
            json={"model": model, "prompt": prompt, "stream": False, "format": "json"},
            timeout=25.0,
        )
        if resp.status_code != 200:
            return None
        raw = resp.json().get("response", "")
        data = json.loads(raw)
        if not all(k in data for k in ("summary", "flashcards", "quiz")):
            return None
        summary = data["summary"]
        flashcards = data["flashcards"]
        quiz = data["quiz"]
        if (
            not isinstance(summary, list)
            or not all(isinstance(item, str) and item.strip() for item in summary)
            or not isinstance(flashcards, list)
            or not all(
                isinstance(item, dict)
                and isinstance(item.get("question"), str)
                and isinstance(item.get("answer"), str)
                and item["question"].strip()
                and item["answer"].strip()
                for item in flashcards
            )
            or not isinstance(quiz, list)
            or not all(
                isinstance(item, dict)
                and isinstance(item.get("question"), str)
                and isinstance(item.get("options"), list)
                and len(item["options"]) >= 2
                and all(isinstance(option, str) and option.strip() for option in item["options"])
                and item.get("answer") in item["options"]
                for item in quiz
            )
        ):
            return None
        return ReviewerData(
            summary=summary,
            flashcards=flashcards,
            quiz=quiz,
            engine=f"Local Ollama ({model})",
        )
    except Exception:
        return None


def generate_reviewer(text: str, use_ollama: bool = False, max_items: int = 10) -> ReviewerData:
    """Generate a reviewer offline using Ollama (if enabled & running) or built-in NLP."""
    max_items = max(3, min(50, int(max_items)))
    if use_ollama:
        ollama_result = _try_ollama(text, max_items=max_items)
        if ollama_result is not None:
            return ollama_result
    return _generate_offline_nlp(text, max_items=max_items)
