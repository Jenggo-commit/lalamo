import json
import sqlite3
from pathlib import Path
from typing import Any
try:
    from platformdirs import user_data_dir
except ImportError:
    import os

    def user_data_dir(appname: str, appauthor: str) -> str:
        if os.name == "nt":
            return str(Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / appname)
        return str(Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / appname)


DATA_DIR = Path(user_data_dir("Lalamo", "Lalamo"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "reviewer_data.db"


def _read_json(value: str, fallback: Any) -> Any:
    """Keep one damaged deck from preventing the app from opening."""
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS decks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                source_file TEXT NOT NULL,
                page_count INTEGER NOT NULL,
                summary_json TEXT NOT NULL,
                flashcards_json TEXT NOT NULL,
                quiz_json TEXT NOT NULL,
                progress_json TEXT NOT NULL DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(decks)").fetchall()}
        if "progress_json" not in columns:
            conn.execute("ALTER TABLE decks ADD COLUMN progress_json TEXT NOT NULL DEFAULT '{}' ")
        conn.commit()


def save_deck(
    title: str,
    source_file: str,
    page_count: int,
    summary: list[str],
    flashcards: list[dict[str, str]],
    quiz: list[dict[str, Any]],
) -> int:
    init_db()
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO decks (title, source_file, page_count, summary_json, flashcards_json, quiz_json, progress_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                title,
                source_file,
                page_count,
                json.dumps(summary),
                json.dumps(flashcards),
                json.dumps(quiz),
                json.dumps({}),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_decks() -> list[dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, title, source_file, page_count, summary_json, flashcards_json, quiz_json, progress_json, created_at "
            "FROM decks ORDER BY id DESC"
        ).fetchall()

    decks: list[dict[str, Any]] = []
    for row in rows:
        summary = _read_json(row["summary_json"], [])
        flashcards = _read_json(row["flashcards_json"], [])
        quiz = _read_json(row["quiz_json"], [])
        progress = _read_json(row["progress_json"], {})
        if not isinstance(summary, list):
            summary = []
        if not isinstance(flashcards, list):
            flashcards = []
        if not isinstance(quiz, list):
            quiz = []
        decks.append(
            {
                "id": row["id"],
                "title": row["title"],
                "source_file": row["source_file"],
                "page_count": row["page_count"],
                "summary": [str(item) for item in summary],
                "flashcards": [
                    item for item in flashcards
                    if isinstance(item, dict)
                    and isinstance(item.get("question"), str)
                    and isinstance(item.get("answer"), str)
                ],
                "quiz": [
                    item for item in quiz
                    if isinstance(item, dict)
                    and isinstance(item.get("question"), str)
                    and isinstance(item.get("options"), list)
                    and isinstance(item.get("answer"), str)
                    and item["answer"] in item["options"]
                ],
                "progress": progress if isinstance(progress, dict) else {},
                "created_at": row["created_at"],
            }
        )
    return decks


def delete_deck(deck_id: int) -> None:
    init_db()
    with get_connection() as conn:
        conn.execute("DELETE FROM decks WHERE id = ?", (deck_id,))
        conn.commit()


def update_card_progress(deck_id: int, card_index: int, rating: str) -> None:
    init_db()
    with get_connection() as conn:
        row = conn.execute("SELECT progress_json FROM decks WHERE id = ?", (deck_id,)).fetchone()
        progress = _read_json(row["progress_json"], {}) if row else {}
        from datetime import datetime, timedelta
        previous = progress.get(str(card_index), {})
        old_interval = int(previous.get("interval", 0) or 0)
        intervals = {"again": 0, "hard": max(1, old_interval), "good": max(1, old_interval * 2 or 1)}
        interval = intervals.get(rating, 1)
        progress[str(card_index)] = {
            "rating": rating,
            "interval": interval,
            "due": (datetime.now() + timedelta(days=interval)).isoformat(),
            "updated_at": datetime.now().isoformat(),
        }
        conn.execute("UPDATE decks SET progress_json = ? WHERE id = ?", (json.dumps(progress), deck_id))
        conn.commit()


def update_flashcard(deck_id: int, card_index: int, question: str, answer: str) -> None:
    init_db()
    with get_connection() as conn:
        row = conn.execute("SELECT flashcards_json FROM decks WHERE id = ?", (deck_id,)).fetchone()
        cards = _read_json(row["flashcards_json"], []) if row else []
        if not isinstance(cards, list) or not 0 <= card_index < len(cards):
            return
        cards[card_index] = {"question": question.strip(), "answer": answer.strip()}
        conn.execute("UPDATE decks SET flashcards_json = ? WHERE id = ?", (json.dumps(cards), deck_id))
        conn.commit()
