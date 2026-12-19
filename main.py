import asyncio
import json
import re
from pathlib import Path

import flet as ft
from core.pdf_parser import extract_pdf_text
from core.reviewer_gen import generate_reviewer
from core.storage import delete_deck, init_db, list_decks, save_deck


def main(page: ft.Page) -> None:
    APPLE_BLUE = "#0071e3"
    APPLE_TEXT = "#1d1d1f"
    APPLE_SECONDARY = "#6e6e73"
    APPLE_BG = "#f5f5f7"
    APPLE_SURFACE = "#ffffff"
    init_db()
    page.title = "Lalamo"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.expand = True
    page.padding = 0
    page.window_width = 1000
    page.window_height = 720

    state = {
        "decks": list_decks(),
        "active_deck": None,
        "card_index": 0,
        "show_answer": False,
        "quiz_index": 0,
        "quiz_score": 0,
        "quiz_answered": False,
        "script_index": 0,
        "script_revealed": False,
        "processing": False,
        "cards_rated": 0,
        "cards_known": 0,
    }
    if state["decks"]:
        state["active_deck"] = state["decks"][0]

    use_ollama_switch = ft.Switch(label="Use Local Ollama (if running)", value=False)
    status_text = ft.Text("Drop or pick a PDF to generate an offline reviewer.", color=APPLE_SECONDARY)
    progress_ring = ft.ProgressRing(visible=False, width=20, height=20)

    decks_column = ft.Column(spacing=6, scroll=ft.ScrollMode.AUTO, expand=True)
    study_area = ft.Column(expand=True, spacing=12)
    mobile_nav = ft.Container(
        visible=False,
        height=76,
        bgcolor="#f5f5f7",
        border=ft.Border.only(top=ft.BorderSide(1, "#e9dfd2")),
        content=ft.Row(
            [
                ft.TextButton("⌂\nLibrary", on_click=lambda e: render_study_area()),
                ft.TextButton("☆\nSaved", on_click=lambda e: refresh_decks_list()),
                ft.TextButton("✎\nNotes", on_click=lambda e: render_study_area()),
            ],
            alignment=ft.MainAxisAlignment.SPACE_AROUND,
        ),
    )
    search_field = ft.TextField(
        hint_text="Search reviewers",
        prefix_icon=ft.Icons.SEARCH,
        dense=True,
        on_change=lambda e: refresh_decks_list(),
    )
    theme_button = ft.IconButton(
        icon=ft.Icons.LIGHT_MODE,
        tooltip="Toggle theme",
        on_click=lambda e: toggle_theme(),
    )

    def toggle_theme() -> None:
        page.theme_mode = (
            ft.ThemeMode.LIGHT if page.theme_mode == ft.ThemeMode.DARK else ft.ThemeMode.DARK
        )
        theme_button.icon = ft.Icons.DARK_MODE if page.theme_mode == ft.ThemeMode.LIGHT else ft.Icons.LIGHT_MODE
        page.update()

    def dashboard_message(message: str) -> None:
        status_text.value = message
        status_text.color = APPLE_SECONDARY
        page.update()

    def card_hover(e) -> None:
        e.control.bgcolor = "#e8f2ff" if e.data == "true" else APPLE_SURFACE
        e.control.update()

    def refresh_decks_list() -> None:
        decks_column.controls.clear()
        if not state["decks"]:
            decks_column.controls.append(
                ft.Text("No saved reviewers yet.", color=ft.Colors.GREY_500, size=13)
            )
        query = (search_field.value or "").strip().lower()
        visible_decks = [
            deck for deck in state["decks"]
            if not query
            or query in deck["title"].lower()
            or query in deck["source_file"].lower()
            or any(query in item.lower() for item in deck["summary"])
        ]
        if not visible_decks:
            decks_column.controls.append(ft.Text("No matching reviewers.", color=ft.Colors.GREY_500, size=13))
        for deck in visible_decks:
            is_active = state["active_deck"] and state["active_deck"]["id"] == deck["id"]
            decks_column.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        deck["title"],
                                        weight=ft.FontWeight.BOLD,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        f"{deck['page_count']} pages • {len(deck['flashcards'])} cards",
                                        size=11,
                                        color=APPLE_SECONDARY,
                                    ),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                icon_size=18,
                                tooltip="Delete",
                                on_click=lambda e, d_id=deck["id"]: on_delete_deck(d_id),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    padding=10,
                    border_radius=8,
                    bgcolor="#e8f2ff" if is_active else "#ffffff",
                    border=ft.Border.all(1, "#0071e3" if is_active else "#d2d2d7"),
                    on_click=lambda e, d=deck: select_deck(d),
                    on_hover=card_hover,
                    animate=ft.Animation(180, "easeOutCubic"),
                )
            )
        page.update()

    def select_deck(deck: dict) -> None:
        state["active_deck"] = deck
        state["card_index"] = 0
        state["show_answer"] = False
        state["quiz_index"] = 0
        state["quiz_score"] = 0
        state["quiz_answered"] = False
        state["script_index"] = 0
        state["script_revealed"] = False
        state["cards_rated"] = 0
        state["cards_known"] = 0
        export_button.disabled = False
        refresh_decks_list()
        render_study_area()

    def on_delete_deck(deck_id: int) -> None:
        def confirm_delete(e) -> None:
            page.pop_dialog()
            delete_deck(deck_id)
            state["decks"] = list_decks()
            if state["active_deck"] and state["active_deck"]["id"] == deck_id:
                state["active_deck"] = state["decks"][0] if state["decks"] else None
            refresh_decks_list()
            render_study_area()

        page.show_dialog(
            ft.AlertDialog(
                modal=True,
                title=ft.Text("Delete reviewer?"),
                content=ft.Text("This saved reviewer will be permanently removed."),
                actions=[
                    ft.TextButton("Cancel", on_click=lambda e: page.pop_dialog()),
                    ft.TextButton("Delete", on_click=confirm_delete),
                ],
            )
        )

    def build_summary_tab(deck: dict) -> ft.Control:
        stats = ft.Text(
            f"{deck['page_count']} pages • {len(deck['flashcards'])} flashcards • {len(deck['quiz'])} quiz questions",
            size=12,
            color=APPLE_SECONDARY,
        )
        items = [
            ft.Container(
                content=ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE, size=18, color=APPLE_BLUE), ft.Text(point, size=15, color=APPLE_TEXT)], spacing=10),
                padding=14,
                border_radius=12,
                border=ft.Border.all(1, "#d2d2d7"),
                bgcolor=APPLE_SURFACE,
            )
            for point in deck["summary"]
        ]
        return ft.Column([stats, *items], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def build_flashcards_tab(deck: dict) -> ft.Control:
        cards = deck["flashcards"]
        if not cards:
            return ft.Text("No flashcards generated for this PDF.")

        idx = state["card_index"] % len(cards)
        card = cards[idx]
        showing_ans = state["show_answer"]

        def flip_card(e) -> None:
            state["show_answer"] = not state["show_answer"]
            render_study_area(selected_tab=1)

        def prev_card(e) -> None:
            state["card_index"] = (state["card_index"] - 1) % len(cards)
            state["show_answer"] = False
            render_study_area(selected_tab=1)

        def next_card(e) -> None:
            state["card_index"] = (state["card_index"] + 1) % len(cards)
            state["show_answer"] = False
            render_study_area(selected_tab=1)

        card_box = ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        "ANSWER" if showing_ans else "QUESTION",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color="#ff9f0a" if showing_ans else APPLE_BLUE,
                    ),
                    ft.Text(
                        card["answer"] if showing_ans else card["question"],
                        size=18,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        "(Tap card to flip)",
                        size=11,
                        color=ft.Colors.GREY_500,
                    ),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=14,
            ),
            height=340,
            padding=24,
            border_radius=14,
                bgcolor="#e8f2ff" if showing_ans else APPLE_SURFACE,
            on_click=flip_card,
            alignment=ft.Alignment(0, 0),
        )

        answer_input = ft.TextField(
            label="Type your answer...",
            expand=True,
            on_submit=lambda e: check_typed_answer(),
        )
        answer_feedback = ft.Text("", size=14)

        def rate_card(known: bool) -> None:
            state["cards_rated"] += 1
            if known:
                state["cards_known"] += 1
            next_card(None)

        def check_typed_answer() -> None:
            typed = (answer_input.value or "").strip().lower()
            expected = card["answer"].strip().lower()
            if not typed:
                answer_feedback.value = "Please type an answer first."
                answer_feedback.color = ft.Colors.AMBER_300
            elif re.sub(r"\s+", " ", typed) == re.sub(r"\s+", " ", expected):
                answer_feedback.value = f"Correct! Answer: {card['answer']}"
                answer_feedback.color = ft.Colors.GREEN_400
            else:
                answer_feedback.value = f"Not quite. Answer: {card['answer']}"
                answer_feedback.color = ft.Colors.RED_400
            page.update()

        controls = ft.Row(
            [
                ft.Button("Previous", icon=ft.Icons.ARROW_BACK, on_click=prev_card),
                ft.Text(f"Card {idx + 1} / {len(cards)}", size=14),
                ft.Button("Next", icon=ft.Icons.ARROW_FORWARD, on_click=next_card),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

        return ft.Column(
            [
                ft.Row(
                    [
                        ft.Text(f"Flashcards  ·  {idx + 1} of {len(cards)}", size=14, weight=ft.FontWeight.BOLD, color=APPLE_TEXT),
                        ft.Container(expand=True),
                        ft.Text(f"{state['cards_known']} known this session", size=12, color=APPLE_SECONDARY),
                    ],
                ),
                ft.Container(
                    content=ft.Container(width=max(8, int(520 * ((idx + 1) / len(cards)))), height=6, bgcolor=APPLE_BLUE, border_radius=3),
                    height=6,
                    bgcolor="#e5e5ea",
                    border_radius=3,
                    width=520,
                ),
                card_box,
                ft.Row(
                    [
                        answer_input,
                        ft.Button("Check Answer", icon=ft.Icons.CHECK, on_click=lambda e: check_typed_answer()),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    wrap=True,
                ),
                answer_feedback,
                ft.Row(
                    [
                        ft.Text(
                            f"Session: {state['cards_known']} known / {state['cards_rated']} rated",
                            size=12,
                            color=APPLE_SECONDARY,
                        ),
                        ft.Button("Review Again", on_click=lambda e: rate_card(False)),
                        ft.Button("Got It", on_click=lambda e: rate_card(True)),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    wrap=True,
                ),
                controls,
            ],
            spacing=12,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
            alignment=ft.MainAxisAlignment.CENTER,
        )

    def build_quiz_tab(deck: dict) -> ft.Control:
        quiz = deck["quiz"]
        if not quiz:
            return ft.Text("Not enough text to generate multiple-choice questions.")

        if state["quiz_index"] >= len(quiz):
            def restart_quiz(e) -> None:
                state["quiz_index"] = 0
                state["quiz_score"] = 0
                state["quiz_answered"] = False
                render_study_area(selected_tab=2)

            return ft.Column(
                [
                    ft.Text("Quiz Complete!", size=24, weight=ft.FontWeight.BOLD),
                    ft.Text(f"Score: {state['quiz_score']} / {len(quiz)}", size=18),
                    ft.Button("Restart Quiz", icon=ft.Icons.REFRESH, on_click=restart_quiz),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=14,
                expand=True,
            )

        q = quiz[state["quiz_index"]]
        feedback = ft.Text("", size=14)

        def check_answer(option: str) -> None:
            if state["quiz_answered"]:
                return
            state["quiz_answered"] = True
            if option == q["answer"]:
                state["quiz_score"] += 1
                feedback.value = "Correct!"
                feedback.color = ft.Colors.GREEN_400
            else:
                feedback.value = f"Incorrect. Answer: {q['answer']}"
                feedback.color = ft.Colors.RED_400
            page.update()

        def next_question(e) -> None:
            state["quiz_index"] += 1
            state["quiz_answered"] = False
            render_study_area(selected_tab=2)

        option_buttons = [
            ft.Button(
                opt,
                expand=True,
                on_click=lambda e, o=opt: check_answer(o),
            )
            for opt in q["options"]
        ]

        return ft.Column(
            [
                ft.Text(
                    f"Question {state['quiz_index'] + 1} / {len(quiz)}  •  Score: {state['quiz_score']}",
                    size=13,
                    color=APPLE_SECONDARY,
                ),
                ft.Container(
                    content=ft.Text(q["question"], size=16),
                    padding=16,
                    border_radius=10,
                    bgcolor="#fffdfa",
                ),
                ft.Column(option_buttons, spacing=8, expand=True),
                feedback,
                ft.Button("Next Question", on_click=next_question),
            ],
            spacing=10,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def build_script_tab(deck: dict) -> ft.Control:
        lines = deck.get("summary") or []
        if not lines:
            return ft.Text("No lines available for script practice.")

        idx = state["script_index"] % len(lines)
        full_line = lines[idx]
        words = full_line.split()
        cue = " ".join(words[:5]) + ("..." if len(words) > 5 else "")
        revealed = state["script_revealed"]

        def toggle_reveal(e) -> None:
            state["script_revealed"] = not state["script_revealed"]
            render_study_area(selected_tab=3)

        def prev_line(e) -> None:
            state["script_index"] = (state["script_index"] - 1) % len(lines)
            state["script_revealed"] = False
            render_study_area(selected_tab=3)

        def next_line(e) -> None:
            state["script_index"] = (state["script_index"] + 1) % len(lines)
            state["script_revealed"] = False
            render_study_area(selected_tab=3)

        line_box = ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        "FULL LINE" if revealed else "CUE (RECALL THE REST)",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.GREEN_300 if revealed else ft.Colors.AMBER_300,
                    ),
                    ft.Text(
                        full_line if revealed else cue,
                        size=18,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Button(
                        "Hide Line" if revealed else "Reveal Line",
                        icon=ft.Icons.VISIBILITY_OFF if revealed else ft.Icons.VISIBILITY,
                        on_click=toggle_reveal,
                    ),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=14,
            ),
            height=240,
            padding=24,
            border_radius=14,
            bgcolor="#eadbd5" if revealed else "#fffdfa",
            alignment=ft.Alignment(0, 0),
        )

        controls = ft.Row(
            [
                ft.Button("Previous", icon=ft.Icons.ARROW_BACK, on_click=prev_line),
                ft.Text(f"Line {idx + 1} / {len(lines)}", size=14),
                ft.Button("Next", icon=ft.Icons.ARROW_FORWARD, on_click=next_line),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

        return ft.Column([line_box, controls], spacing=16, expand=True)

    def render_study_area(selected_tab: int = 0) -> None:
        study_area.controls.clear()
        deck = state["active_deck"]
        if not deck:
            study_area.controls.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Row([ft.Column([ft.Text("Welcome back, keep learning.", size=27, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Your study dashboard is up to date.", color="#6e6e73")], spacing=4), ft.Container(expand=True), ft.Container(content=ft.Text("🔥  5 day streak · 14 cards due", color="#1d1d1f"), padding=12, border_radius=12, bgcolor="#ffffff", border=ft.Border.all(1, "#d2d2d7"))], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            ft.Row([ft.Container(content=ft.Column([ft.Text("0", size=22, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Reviewers", size=12, color="#6e6e73")], spacing=2), padding=14, border_radius=14, bgcolor="#ffffff", border=ft.Border.all(1, "#d2d2d7"), expand=True), ft.Container(content=ft.Column([ft.Text("0", size=22, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Cards due", size=12, color="#6e6e73")], spacing=2), padding=14, border_radius=14, bgcolor="#ffffff", border=ft.Border.all(1, "#d2d2d7"), expand=True), ft.Container(content=ft.Column([ft.Text("0%", size=22, weight=ft.FontWeight.BOLD, color="#0071e3"), ft.Text("Weekly progress", size=12, color="#6e6e73")], spacing=2), padding=14, border_radius=14, bgcolor="#ffffff", border=ft.Border.all(1, "#d2d2d7"), expand=True)], spacing=12),
                            ft.Container(content=ft.Column([ft.Icon(ft.Icons.UPLOAD_FILE, size=30, color="#0071e3"), ft.Text("Drop a PDF here or browse", size=20, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Supports lecture notes, textbooks, and scripts up to 50MB", color="#6e6e73")], horizontal_alignment=ft.CrossAxisAlignment.CENTER, alignment=ft.MainAxisAlignment.CENTER, spacing=8), height=130, border=ft.Border.all(1, "#0071e3"), border_radius=16, bgcolor="#ffffff", animate=ft.Animation(250, "easeOutCubic"), on_hover=card_hover, on_click=on_open_pdf),
                            ft.Container(content=ft.Row([ft.Column([ft.Text("CONTINUE STUDYING", size=12, color="#0071e3"), ft.Text("No reviewer selected", size=22, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Open a PDF to start your first session", color="#6e6e73")], spacing=7), ft.Container(expand=True), ft.Button("Open PDF", icon=ft.Icons.ARROW_FORWARD, on_click=on_open_pdf)], spacing=20, vertical_alignment=ft.CrossAxisAlignment.CENTER), padding=24, border_radius=16, bgcolor="#ffffff"),
                            ft.Text("Study tools", size=20, weight=ft.FontWeight.BOLD),
                            ft.Row([ft.Container(content=ft.Column([ft.Icon(ft.Icons.SUMMARIZE, color="#0071e3"), ft.Text("Summary", size=17, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Key takeaways & structured notes", color="#6e6e73"), ft.Text("Open →", color="#0071e3", weight=ft.FontWeight.BOLD)], spacing=9), padding=20, border=ft.Border.all(1, "#d2d2d7"), border_radius=16, bgcolor="#ffffff", expand=True, animate=ft.Animation(250, "easeOutCubic"), on_click=lambda e: dashboard_message("Open a PDF first to generate a summary.")), ft.Container(content=ft.Column([ft.Icon(ft.Icons.STYLE, color="#0071e3"), ft.Text("Flashcards", size=17, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Spaced repetition active recall", color="#6e6e73"), ft.Text("Start →", color="#0071e3", weight=ft.FontWeight.BOLD)], spacing=9), padding=20, border=ft.Border.all(1, "#d2d2d7"), border_radius=16, bgcolor="#ffffff", expand=True, animate=ft.Animation(250, "easeOutCubic"), on_click=lambda e: dashboard_message("Import a PDF to create flashcards.")), ft.Container(content=ft.Column([ft.Icon(ft.Icons.QUIZ, color="#0071e3"), ft.Text("Quiz", size=17, weight=ft.FontWeight.BOLD, color="#1d1d1f"), ft.Text("Test knowledge with smart MCQs", color="#6e6e73"), ft.Text("Take quiz →", color="#0071e3", weight=ft.FontWeight.BOLD)], spacing=9), padding=20, border=ft.Border.all(1, "#d2d2d7"), border_radius=16, bgcolor="#ffffff", expand=True, animate=ft.Animation(250, "easeOutCubic"), on_click=lambda e: dashboard_message("Import a PDF to build a quiz."))], spacing=14),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=10,
                    ),
                    alignment=ft.Alignment(0, 0),
                    expand=True,
                )
            )
            page.update()
            return

        tabs = ft.Tabs(
            length=4,
            selected_index=selected_tab,
            animation_duration=200,
            expand=True,
            content=ft.Column(
                [
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label="Summary", icon=ft.Icons.SUMMARIZE),
                            ft.Tab(label="Flashcards", icon=ft.Icons.STYLE),
                            ft.Tab(label="Quiz", icon=ft.Icons.QUIZ),
                            ft.Tab(label="Script", icon=ft.Icons.RECORD_VOICE_OVER),
                        ]
                    ),
                    ft.TabBarView(
                        controls=[
                            build_summary_tab(deck),
                            build_flashcards_tab(deck),
                            build_quiz_tab(deck),
                            build_script_tab(deck),
                        ],
                        expand=True,
                    ),
                ],
                expand=True,
            ),
        )

        study_area.controls.extend(
            [
                ft.Text(deck["title"], size=22, weight=ft.FontWeight.BOLD),
                tabs,
            ]
        )
        page.update()

    file_picker = ft.FilePicker()
    page.services.append(file_picker)

    async def on_open_pdf(e) -> None:
        if state["processing"]:
            return
        files = await file_picker.pick_files(
            allow_multiple=False,
            allowed_extensions=["pdf"],
        )
        if not files:
            return
        file_path = files[0].path
        if not file_path:
            return

        state["processing"] = True
        open_button.disabled = True
        progress_ring.visible = True
        status_text.color = APPLE_SECONDARY
        status_text.value = f"Reading {files[0].name}..."
        page.update()

        try:
            pdf_content, reviewer = await asyncio.to_thread(
                _generate_from_pdf,
                file_path,
                use_ollama_switch.value,
            )
            deck_id = save_deck(
                title=pdf_content.title,
                source_file=file_path,
                page_count=pdf_content.page_count,
                summary=reviewer.summary,
                flashcards=reviewer.flashcards,
                quiz=reviewer.quiz,
            )
            state["decks"] = list_decks()
            new_deck = next((d for d in state["decks"] if d["id"] == deck_id), state["decks"][0])
            status_text.value = f"Generated '{pdf_content.title}' using {reviewer.engine}."
            select_deck(new_deck)
        except Exception as exc:
            status_text.value = f"Could not create reviewer: {exc}"
            status_text.color = ft.Colors.RED_300
        finally:
            state["processing"] = False
            open_button.disabled = False
            progress_ring.visible = False
            page.update()

    async def on_export_deck(e) -> None:
        deck = state["active_deck"]
        if not deck:
            status_text.value = "Select a reviewer before exporting."
            page.update()
            return
        target = await file_picker.save_file(
            file_name=f"{deck['title']}.lalamo.json",
            allowed_extensions=["json"],
        )
        if not target or not target.path:
            return
        payload = {
            "format": "lalamo-reviewer",
            "version": 1,
            "title": deck["title"],
            "source_file": deck["source_file"],
            "page_count": deck["page_count"],
            "summary": deck["summary"],
            "flashcards": deck["flashcards"],
            "quiz": deck["quiz"],
        }
        Path(target.path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        status_text.value = f"Exported '{deck['title']}'."
        page.update()

    async def on_import_deck(e) -> None:
        files = await file_picker.pick_files(allow_multiple=False, allowed_extensions=["json"])
        if not files or not files[0].path:
            return
        try:
            payload = json.loads(Path(files[0].path).read_text(encoding="utf-8"))
            required = ("title", "page_count", "summary", "flashcards", "quiz")
            if payload.get("format") != "lalamo-reviewer" or any(key not in payload for key in required):
                raise ValueError("Not a valid Lalamo reviewer export")
            if (
                not isinstance(payload["summary"], list)
                or not isinstance(payload["flashcards"], list)
                or not isinstance(payload["quiz"], list)
                or not all(
                    isinstance(card, dict)
                    and isinstance(card.get("question"), str)
                    and isinstance(card.get("answer"), str)
                    for card in payload["flashcards"]
                )
                or not all(
                    isinstance(question, dict)
                    and isinstance(question.get("question"), str)
                    and isinstance(question.get("options"), list)
                    and isinstance(question.get("answer"), str)
                    and question["answer"] in question["options"]
                    for question in payload["quiz"]
                )
            ):
                raise ValueError("Reviewer backup contains invalid cards or quiz questions")
            existing = next(
                (
                    deck for deck in state["decks"]
                    if deck["title"] == str(payload["title"])
                    and deck["source_file"] == str(payload.get("source_file", "Imported reviewer"))
                ),
                None,
            )
            if existing:
                status_text.value = f"'{existing['title']}' is already imported."
                select_deck(existing)
                return
            deck_id = save_deck(
                title=str(payload["title"]),
                source_file=str(payload.get("source_file", "Imported reviewer")),
                page_count=int(payload["page_count"]),
                summary=[str(item) for item in payload["summary"]],
                flashcards=list(payload["flashcards"]),
                quiz=list(payload["quiz"]),
            )
            state["decks"] = list_decks()
            imported = next(deck for deck in state["decks"] if deck["id"] == deck_id)
            status_text.value = f"Imported '{imported['title']}'."
            select_deck(imported)
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            status_text.value = f"Could not import reviewer: {exc}"
            status_text.color = ft.Colors.RED_300
            page.update()

    def _generate_from_pdf(file_path: str, use_ollama: bool):
        pdf_content = extract_pdf_text(file_path)
        if not pdf_content.text.strip():
            raise ValueError("This PDF contains no selectable text. Try an OCR-processed PDF.")
        reviewer = generate_reviewer(pdf_content.text, use_ollama=use_ollama)
        return pdf_content, reviewer

    open_button = ft.Button(
        "Open PDF",
        icon=ft.Icons.UPLOAD_FILE,
        on_click=on_open_pdf,
    )
    import_button = ft.IconButton(
        icon=ft.Icons.FILE_OPEN,
        tooltip="Import reviewer backup",
        on_click=on_import_deck,
    )
    export_button = ft.IconButton(
        icon=ft.Icons.DOWNLOAD,
        tooltip="Export selected reviewer",
        disabled=state["active_deck"] is None,
        on_click=on_export_deck,
    )

    top_bar = ft.Container(
        height=78,
        padding=ft.Padding(28, 0, 28, 0),
        bgcolor="#fffdfa",
        content=ft.Row(
        [
            ft.Row([ft.Icon(ft.Icons.AUTO_AWESOME, color=APPLE_BLUE), ft.Text("Lalamo", size=25, weight=ft.FontWeight.BOLD, color=APPLE_TEXT), ft.Text("v1.8", size=11, color=APPLE_SECONDARY)], spacing=8),
            ft.Container(content=search_field, width=390),
            ft.Container(width=12),
            open_button,
            import_button,
            export_button,
            theme_button,
        ],
        spacing=14,
        wrap=False,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    sidebar = ft.Container(
        content=ft.Column(
            [
                ft.Row([ft.Text("Saved Reviewers", size=16, weight=ft.FontWeight.BOLD), theme_button],
                       alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                decks_column,
            ],
            spacing=10,
            expand=True,
        ),
        width=272,
        padding=12,
        border_radius=0,
        bgcolor="#f5f5f7",
        animate=ft.Animation(300, "easeOutCubic"),
    )

    main_content = ft.Row(
        [
            sidebar,
            ft.VerticalDivider(width=1),
            ft.Container(content=ft.Column([study_area], expand=True, spacing=0), expand=True, bgcolor="#f5f5f7", padding=10, animate=ft.Animation(350, "easeOutCubic")),
        ],
        expand=True,
    )

    def adapt_layout(e=None) -> None:
        compact = (page.width or 1000) < 700
        content_height = max(320, (page.height or 720) - 90)
        page.bgcolor = "#f5f5f7"
        sidebar.visible = not compact
        mobile_nav.visible = compact
        sidebar.width = min(260, max(180, (page.width or 1000) * 0.28))
        main_content.controls[2].padding = 4 if compact else 10
        main_content.height = content_height
        study_area.height = content_height - 20
        main_content.expand = True
        page.update()

    page.on_resized = adapt_layout

    refresh_decks_list()
    render_study_area()
    root_layout = ft.Column(
        [
            top_bar,
            ft.Divider(height=1, color="#d2d2d7"),
            ft.Container(content=main_content, expand=True),
            mobile_nav,
        ],
        expand=True,
        spacing=0,
    )
    page.add(root_layout)
    adapt_layout()
    # The initial controls are built before page.add() so the callbacks exist;
    # render once more after attachment to ensure the first frame contains content.
    refresh_decks_list()
    render_study_area()


if __name__ == "__main__":
    ft.run(main)
