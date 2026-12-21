import flet as ft
import httpx
import webbrowser
from datetime import datetime
from pathlib import Path
from core.pdf_parser import extract_pdf_text
from core.lan_battle import BattleServer, discover_arenas
from core.reviewer_gen import generate_reviewer
from core.storage import delete_deck, init_db, list_decks, replace_deck_content, save_deck, update_card_progress, update_flashcard


BG = "#F7F1EA"
SURFACE = "#FFFDFC"
CARD = "#FFF0E5"
ACCENT = "#E8754A"
TEXT = "#2B2522"
MUTED = "#81736C"
LINE = "#E8D9CE"
APP_VERSION = "1.17.1"
RELEASES_API = "https://api.github.com/repos/Jenggo-commit/lalamo/releases/latest"


def main(page: ft.Page) -> None:
    init_db()
    page.title = "Lalamo"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.fonts = {"LalamoUI": "assets/SegoeUI.ttf"}
    page.theme = ft.Theme(font_family="LalamoUI")
    page.bgcolor = BG
    page.padding = 0
    page.window_width = 1040
    page.window_height = 740
    async def lock_portrait() -> None:
        try:
            await page.set_allowed_device_orientations([ft.DeviceOrientation.PORTRAIT_UP])
        except Exception:
            # Desktop builds do not support mobile orientation APIs.
            pass

    async def check_for_update() -> None:
        try:
            async with httpx.AsyncClient(timeout=4) as client:
                response = await client.get(RELEASES_API, headers={"Accept": "application/vnd.github+json"})
            if response.status_code != 200:
                return
            release = response.json()
            latest = str(release.get("tag_name", "")).lstrip("v")
            current = tuple(int(part) for part in APP_VERSION.split(".") if part.isdigit())
            available = tuple(int(part) for part in latest.split(".") if part.isdigit())
            if latest and available > current:
                release_url = release.get("html_url", "https://github.com/Jenggo-commit/lalamo/releases")
                def open_release(event) -> None:
                    webbrowser.open(release_url)
                    page.pop_dialog()

                page.show_dialog(ft.AlertDialog(
                    modal=False,
                    title=ft.Text("A new Lalamo version is available"),
                    content=ft.Text(f"Lalamo v{latest} is ready. You are using v{APP_VERSION}."),
                    actions=[ft.TextButton("View release", on_click=open_release), ft.TextButton("Later", on_click=lambda e: page.pop_dialog())],
                ))
        except Exception:
            # Update checks are best-effort and must never block offline use.
            return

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
        "cram_mode": False,
    }
    if state["decks"]:
        # Start on the dashboard so a malformed/legacy stored deck cannot blank the shell.
        # Users can select any saved reviewer from the sidebar.
        state["active_deck"] = None

    use_ollama_switch = ft.Switch(label="Local Ollama", value=False)
    item_count_field = ft.TextField(label="Cards / quiz", value="10", width=112, dense=True)
    status_text = ft.Text("Open a PDF to generate an offline reviewer.", color=MUTED, size=13)
    progress_ring = ft.ProgressRing(visible=False, width=18, height=18, color=ACCENT)

    decks_column = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)
    study_area = ft.Column(expand=True, spacing=14)

    def refresh_decks_list() -> None:
        decks_column.controls.clear()
        if not state["decks"]:
            decks_column.controls.append(
                ft.Text("No saved reviewers yet.", color=MUTED, size=13)
            )
        for deck in state["decks"]:
            is_active = state["active_deck"] and state["active_deck"]["id"] == deck["id"]
            now = datetime.now().isoformat()
            due_count = sum(
                1 for item in deck.get("progress", {}).values()
                if not item.get("due") or item.get("due", "") <= now
            )
            decks_column.controls.append(
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        deck["title"],
                                        weight=ft.FontWeight.W_600,
                                        color=TEXT,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        f"{deck['page_count']} pages • {len(deck['flashcards'])} cards • {due_count} due",
                                        size=11,
                                        color=MUTED,
                                    ),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                icon_size=18,
                                icon_color=MUTED,
                                tooltip="Delete",
                                on_click=lambda e, d_id=deck["id"]: on_delete_deck(d_id),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    padding=14,
                    border_radius=14,
                    bgcolor=CARD if is_active else SURFACE,
                    border=ft.Border.all(1, ACCENT if is_active else LINE),
                    on_click=lambda e, d=deck: select_deck(d),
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
        state["cram_mode"] = False
        refresh_decks_list()
        render_study_area()

    def on_delete_deck(deck_id: int) -> None:
        delete_deck(deck_id)
        state["decks"] = list_decks()
        if state["active_deck"] and state["active_deck"]["id"] == deck_id:
            state["active_deck"] = state["decks"][0] if state["decks"] else None
        refresh_decks_list()
        render_study_area()

    def build_summary_tab(deck: dict) -> ft.Control:
        items = [
            ft.Container(
                content=ft.Text(f"• {point}", size=15, color=TEXT),
                padding=12,
                border_radius=10,
                bgcolor=SURFACE,
                border=ft.Border.all(1, "#D2D2D7"),
            )
            for point in deck["summary"]
        ]
        return ft.Column(items, spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def build_flashcards_tab(deck: dict) -> ft.Control:
        cards = deck["flashcards"]
        if not cards:
            return ft.Text("No flashcards generated for this PDF.", color=MUTED)

        now = datetime.now().isoformat()
        due_indices = [
            index for index in range(len(cards))
            if not deck.get("progress", {}).get(str(index), {}).get("due")
            or deck.get("progress", {}).get(str(index), {}).get("due", "") <= now
        ]
        queue = list(range(len(cards))) if state["cram_mode"] else (due_indices or list(range(len(cards))) )
        idx = queue[state["card_index"] % len(queue)]
        card = cards[idx]
        showing_ans = state["show_answer"]
        card_progress = deck.get("progress", {}).get(str(idx), {})
        due_text = "New card" if not card_progress else f"Next review: {card_progress.get('due', 'scheduled')[:10]}"

        def flip_card(e) -> None:
            state["show_answer"] = not state["show_answer"]
            render_study_area(selected_tab=1)

        def prev_card(e) -> None:
            state["card_index"] = (state["card_index"] - 1) % len(queue)
            state["show_answer"] = False
            render_study_area(selected_tab=1)

        def next_card(e) -> None:
            state["card_index"] = (state["card_index"] + 1) % len(queue)
            state["show_answer"] = False
            render_study_area(selected_tab=1)

        def rate_card(rating: str) -> None:
            update_card_progress(deck["id"], idx, rating)
            state["decks"] = list_decks()
            state["active_deck"] = next((item for item in state["decks"] if item["id"] == deck["id"]), deck)
            state["card_index"] = (state["card_index"] + 1) % max(1, len(queue))
            state["show_answer"] = False
            refresh_decks_list()
            render_study_area(selected_tab=1)

        def toggle_cram(e) -> None:
            state["cram_mode"] = not state["cram_mode"]
            state["card_index"] = 0
            render_study_area(selected_tab=1)

        def edit_card(e) -> None:
            question_input = ft.TextField(label="Question", value=card["question"], multiline=True)
            answer_input = ft.TextField(label="Answer", value=card["answer"], multiline=True)

            def save_edit(event) -> None:
                update_flashcard(deck["id"], idx, question_input.value or "", answer_input.value or "")
                state["decks"] = list_decks()
                state["active_deck"] = next(item for item in state["decks"] if item["id"] == deck["id"])
                page.pop_dialog()
                render_study_area(selected_tab=1)

            page.show_dialog(ft.AlertDialog(
                modal=True,
                title=ft.Text("Edit flashcard"),
                content=ft.Column([question_input, answer_input], tight=True, width=520),
                actions=[ft.TextButton("Cancel", on_click=lambda event: page.pop_dialog()), ft.TextButton("Save", on_click=save_edit)],
            ))

        card_box = ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        f"{'ANSWER' if showing_ans else 'QUESTION'}  ·  {due_text}",
                        size=12,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.AMBER_300 if showing_ans else ACCENT,
                    ),
                    ft.Text(
                        card["answer"] if showing_ans else card["question"],
                        size=18,
                        color=TEXT,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text("(Tap card to flip)", size=11, color=MUTED),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=14,
                scroll=ft.ScrollMode.AUTO,
            ),
            height=220,
            padding=24,
            border_radius=14,
            bgcolor=CARD if showing_ans else SURFACE,
            border=ft.Border.all(1, "#D2D2D7"),
            on_click=flip_card,
            alignment=ft.Alignment(0, 0),
        )

        answer_input = ft.TextField(
            label="Type your answer...",
            width=420,
            border_color="#D2D2D7",
            focused_border_color=ACCENT,
            on_submit=lambda e: check_typed_answer(),
        )
        answer_feedback = ft.Text("", size=14)

        def check_typed_answer() -> None:
            typed = (answer_input.value or "").strip().lower()
            expected = card["answer"].strip().lower()
            if not typed:
                answer_feedback.value = "Please type an answer first."
                answer_feedback.color = ft.Colors.AMBER_300
            elif typed in expected or expected in typed:
                answer_feedback.value = f"Correct! Answer: {card['answer']}"
                answer_feedback.color = ft.Colors.GREEN_400
            else:
                answer_feedback.value = f"Not quite. Answer: {card['answer']}"
                answer_feedback.color = ft.Colors.RED_400
            page.update()

        controls = ft.Row(
            [
                ft.Button("Previous", icon=ft.Icons.ARROW_BACK, on_click=prev_card),
                ft.Text(f"Due card {queue.index(idx) + 1} / {len(queue)}", size=14, color=MUTED),
                ft.Button("Next", icon=ft.Icons.ARROW_FORWARD, on_click=next_card),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

        return ft.Column(
            [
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
                        ft.Button("Edit card", icon=ft.Icons.EDIT, on_click=edit_card),
                        ft.Button("Cram all" if not state["cram_mode"] else "Due only", icon=ft.Icons.ALL_INCLUSIVE, on_click=toggle_cram),
                        ft.Button("Again", icon=ft.Icons.REPLAY, on_click=lambda e: rate_card("again")),
                        ft.Button("Hard", icon=ft.Icons.TUNE, on_click=lambda e: rate_card("hard")),
                        ft.Button("Good", icon=ft.Icons.CHECK_CIRCLE, on_click=lambda e: rate_card("good")),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=10,
                    wrap=True,
                ),
                controls,
            ],
            spacing=12,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def build_quiz_tab(deck: dict) -> ft.Control:
        quiz = deck["quiz"]
        if not quiz:
            return ft.Text("Not enough text to generate multiple-choice questions.", color=MUTED)

        if state["quiz_index"] >= len(quiz):
            def restart_quiz(e) -> None:
                state["quiz_index"] = 0
                state["quiz_score"] = 0
                state["quiz_answered"] = False
                render_study_area(selected_tab=2)

            return ft.Column(
                [
                    ft.Text("Quiz Complete!", size=24, weight=ft.FontWeight.BOLD, color=TEXT),
                    ft.Text(f"Score: {state['quiz_score']} / {len(quiz)}", size=18, color=ACCENT),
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
            ft.Button(opt, width=440, on_click=lambda e, o=opt: check_answer(o))
            for opt in q["options"]
        ]

        def open_battle_dialog(e) -> None:
            active_server: dict[str, BattleServer | None] = {"s": None}
            username_field = ft.TextField(label="Your username", hint_text="e.g. Alex", dense=True)
            group_field = ft.TextField(label="Your group", value="Group A", dense=True)
            arena_name_field = ft.TextField(label="Arena name", value="Study Arena", dense=True)
            manual_url_field = ft.TextField(label="Or enter URL / IP:8765", hint_text="http://192.168.43.1:8765", dense=True)
            nearby_col = ft.Column([ft.Text("Tap Scan to find nearby arenas on your hotspot / Wi-Fi.", color=MUTED, size=12)], spacing=6)
            players_col = ft.Column([ft.Text("No one has entered the arena yet.", color=MUTED, size=12)], spacing=4)
            groups_col = ft.Column([ft.Text("Waiting for groups...", color=MUTED, size=12)], spacing=4)
            board_col = ft.Column([ft.Text("Waiting for results...", color=MUTED, size=12)], spacing=4)
            host_info_text = ft.Text("", size=13, color=ACCENT, weight=ft.FontWeight.BOLD)
            status_msg = ft.Text("", size=12, color=MUTED)
            host_section = ft.Column(
                [
                    host_info_text,
                    ft.Divider(height=6, color=LINE),
                    ft.Text("Players in the Arena", size=13, weight=ft.FontWeight.BOLD, color=TEXT),
                    players_col,
                    ft.Divider(height=6, color=LINE),
                    ft.Text("Group Leaderboard", size=13, weight=ft.FontWeight.BOLD, color=TEXT),
                    groups_col,
                    ft.Divider(height=6, color=LINE),
                    ft.Text("Player Leaderboard", size=13, weight=ft.FontWeight.BOLD, color=TEXT),
                    board_col,
                ],
                visible=False,
                spacing=6,
            )

            def open_url(target_url: str) -> None:
                name = (username_field.value or "").strip()
                if len(name) < 2:
                    status_msg.value = "Enter a username (at least 2 characters) first."
                    page.update()
                    return
                group = (group_field.value or "Solo").strip() or "Solo"
                clean = target_url.strip()
                if not clean:
                    return
                if not clean.startswith("http"):
                    clean = f"http://{clean}"
                from urllib.parse import urlencode
                sep = "&" if "?" in clean else "?"
                webbrowser.open(f"{clean}{sep}{urlencode({'name': name, 'group': group})}")

            def refresh_board(ev=None) -> None:
                srv = active_server["s"]
                if not srv:
                    return
                players = srv.list_players()
                players_col.controls.clear()
                if not players:
                    players_col.controls.append(ft.Text("No one has entered the arena yet.", color=MUTED, size=12))
                for p in players:
                    players_col.controls.append(
                        ft.Row(
                            [
                                ft.Text(f"{p['name']} · {p['group']}", weight=ft.FontWeight.W_600, color=TEXT, size=13),
                                ft.Text(p["status"], color=MUTED, size=12),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        )
                    )

                groups = srv.group_leaderboard()
                groups_col.controls.clear()
                if not groups:
                    groups_col.controls.append(ft.Text("Waiting for groups...", color=MUTED, size=12))
                for rank, g in enumerate(groups, start=1):
                    groups_col.controls.append(
                        ft.Row(
                            [
                                ft.Text(f"#{rank} {g['group']} ({g['members']})", weight=ft.FontWeight.BOLD, color=TEXT, size=13),
                                ft.Text(f"{g['score']}/{g['total']}", color=ACCENT, size=13),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        )
                    )

                rows = srv.sorted_leaderboard()
                board_col.controls.clear()
                if not rows:
                    board_col.controls.append(ft.Text("Waiting for results...", color=MUTED, size=12))
                for rank, r in enumerate(rows, start=1):
                    board_col.controls.append(
                        ft.Row(
                            [
                                ft.Text(f"#{rank} {r['name']} ({r.get('group', 'Solo')})", weight=ft.FontWeight.BOLD, color=TEXT, size=13),
                                ft.Text(f"{r['score']}/{r['total']} · {r['time_sec']:.2f}s", color=ACCENT, size=13),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        )
                    )
                page.update()

            def create_arena(ev=None) -> None:
                name = (username_field.value or "").strip()
                if len(name) < 2:
                    status_msg.value = "Enter a username (at least 2 characters) to create an arena."
                    page.update()
                    return
                group = (group_field.value or "Group A").strip() or "Group A"
                if active_server["s"]:
                    refresh_board()
                    return
                srv = BattleServer(quiz, arena_name=arena_name_field.value or "Study Arena")
                url = srv.start()
                srv.register_player(name, group, "Host")
                active_server["s"] = srv
                host_info_text.value = f"Room {srv.room_code} · {url}"
                host_section.visible = True
                status_msg.value = "Arena is live and broadcasting to nearby devices."
                refresh_board()
                page.update()

            def scan_arenas(ev=None) -> None:
                nearby_col.controls.clear()
                nearby_col.controls.append(ft.Text("Scanning for nearby arenas...", color=MUTED, size=12))
                page.update()
                found = discover_arenas(timeout=1.5)
                nearby_col.controls.clear()
                if not found:
                    nearby_col.controls.append(ft.Text("No nearby arenas found. Ask the host to tap Create Arena, or enter the URL below.", color=MUTED, size=12))
                for arena in found:
                    arena_url = arena["url"]
                    nearby_col.controls.append(
                        ft.Row(
                            [
                                ft.Text(f"{arena['name']} ({arena['code']}) · {arena['players']} players", color=TEXT, size=13, expand=True),
                                ft.Button("Join", on_click=lambda e2, u=arena_url: open_url(u)),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        )
                    )
                page.update()

            def close_battle(ev=None) -> None:
                if active_server["s"]:
                    active_server["s"].stop()
                    active_server["s"] = None
                page.pop_dialog()

            page.show_dialog(
                ft.AlertDialog(
                    modal=True,
                    title=ft.Text("Hotspot Battle Arena"),
                    content=ft.Column(
                        [
                            username_field,
                            group_field,
                            ft.Divider(height=6, color=LINE),
                            ft.Text("Create an Arena (Host)", size=13, weight=ft.FontWeight.BOLD, color=TEXT),
                            arena_name_field,
                            ft.Row(
                                [
                                    ft.Button("Create Arena", icon=ft.Icons.ADD_CIRCLE_OUTLINE, on_click=create_arena),
                                    ft.TextButton("Refresh", on_click=refresh_board),
                                ],
                                spacing=8,
                            ),
                            status_msg,
                            host_section,
                            ft.Divider(height=8, color=LINE),
                            ft.Text("Join an Arena (Player)", size=13, weight=ft.FontWeight.BOLD, color=TEXT),
                            ft.Button("Scan Nearby Arenas", icon=ft.Icons.WIFI_FIND, on_click=scan_arenas),
                            nearby_col,
                            ft.Row(
                                [
                                    ft.Container(content=manual_url_field, expand=True),
                                    ft.Button("Join URL", on_click=lambda ev: open_url(manual_url_field.value)),
                                ],
                                spacing=8,
                            ),
                        ],
                        tight=True,
                        scroll=ft.ScrollMode.AUTO,
                        width=420,
                        spacing=8,
                    ),
                    actions=[
                        ft.Button("Close Arena", icon=ft.Icons.CLOSE, on_click=close_battle),
                    ],
                )
            )

        return ft.Column(
            [
                ft.Row(
                    [
                        ft.Text(
                            f"Question {state['quiz_index'] + 1} / {len(quiz)}  •  Score: {state['quiz_score']}",
                            size=13,
                            color=MUTED,
                        ),
                        ft.Button("Battle Arena", icon=ft.Icons.WIFI_TETHERING, on_click=open_battle_dialog),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                ft.Container(
                    content=ft.Text(q["question"], size=16, color=TEXT),
                    padding=16,
                    border_radius=10,
                    bgcolor=SURFACE,
                    border=ft.Border.all(1, "#D2D2D7"),
                ),
                *option_buttons,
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
            return ft.Text("No lines available for script practice.", color=MUTED)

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
                        color=TEXT,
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
            bgcolor=CARD if revealed else SURFACE,
                    border=ft.Border.all(1, "#D2D2D7"),
            alignment=ft.Alignment(0, 0),
        )

        controls = ft.Row(
            [
                ft.Button("Previous", icon=ft.Icons.ARROW_BACK, on_click=prev_line),
                ft.Text(f"Line {idx + 1} / {len(lines)}", size=14, color=MUTED),
                ft.Button("Next", icon=ft.Icons.ARROW_FORWARD, on_click=next_line),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )

        return ft.Column([line_box, controls], spacing=16, expand=True)

    def render_study_area(selected_tab: int = 0) -> None:
        study_area.controls.clear()
        deck = state["active_deck"]
        if not deck:
            now_iso = datetime.now().isoformat()
            total_cards = sum(len(d.get("flashcards", [])) for d in state["decks"])
            total_due = sum(
                1
                for d in state["decks"]
                for item in d.get("progress", {}).values()
                if not item.get("due") or item.get("due", "") <= now_iso
            )
            reviewed_cards = sum(len(d.get("progress", {})) for d in state["decks"])
            mastery_pct = int((reviewed_cards / total_cards) * 100) if total_cards > 0 else 0

            def quick_launch(tab_index: int) -> None:
                if state["decks"]:
                    state["active_deck"] = state["decks"][0]
                    state["card_index"] = 0
                    state["show_answer"] = False
                    state["quiz_index"] = 0
                    state["quiz_score"] = 0
                    state["quiz_answered"] = False
                    refresh_decks_list()
                    render_study_area(selected_tab=tab_index)
                else:
                    on_open_pdf(None)

            study_area.controls.append(
                ft.Column([
                    ft.Row([ft.Column([ft.Text("Good to see you.", size=13, color=ACCENT, weight=ft.FontWeight.BOLD), ft.Text("What will you learn today?", size=30, weight=ft.FontWeight.BOLD, color=TEXT), ft.Text("Build a focused study session from any PDF.", size=15, color=MUTED)], spacing=4, expand=True), ft.Container(ft.Row([ft.Icon(ft.Icons.WIFI_OFF, size=16, color=ACCENT), ft.Text("Offline ready", size=12, color=ACCENT)], spacing=6), padding=10, bgcolor=CARD, border_radius=14)]),
                    ft.Row([
                        ft.Container(ft.Column([ft.Text(str(len(state["decks"])), size=25, weight=ft.FontWeight.BOLD, color=TEXT), ft.Text("Reviewers", size=12, color=MUTED)], spacing=2), bgcolor=SURFACE, padding=18, border_radius=18, border=ft.Border.all(1, LINE), expand=True),
                        ft.Container(ft.Column([ft.Text(str(total_due), size=25, weight=ft.FontWeight.BOLD, color=TEXT), ft.Text("Cards due", size=12, color=MUTED)], spacing=2), bgcolor=SURFACE, padding=18, border_radius=18, border=ft.Border.all(1, LINE), expand=True),
                        ft.Container(ft.Column([ft.Text(f"{mastery_pct}%", size=25, weight=ft.FontWeight.BOLD, color=ACCENT), ft.Text("Mastery", size=12, color=MUTED)], spacing=2), bgcolor=SURFACE, padding=18, border_radius=18, border=ft.Border.all(1, LINE), expand=True),
                    ], spacing=12),
                    ft.Container(content=ft.Column([ft.Container(ft.Icon(ft.Icons.UPLOAD_FILE, size=32, color=ACCENT), padding=14, bgcolor=CARD, border_radius=18), ft.Text("Drop a PDF here or browse", size=21, weight=ft.FontWeight.BOLD, color=TEXT), ft.Text("Lecture notes, textbooks, and reviewer PDFs up to 50 MB", size=13, color=MUTED), ft.Button("Import PDF", icon=ft.Icons.ADD, on_click=on_open_pdf)], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=9), alignment=ft.Alignment(0, 0), padding=30, bgcolor="#FFF4EC", border_radius=22, border=ft.Border.all(1, ACCENT)),
                    ft.Text("Study tools", size=20, weight=ft.FontWeight.BOLD, color=TEXT),
                    ft.Row([
                        ft.Container(ft.Column([ft.Icon(ft.Icons.SUMMARIZE, color=ACCENT), ft.Text("Summary", weight=ft.FontWeight.BOLD), ft.Text("Key ideas and sections", size=12, color=MUTED)], spacing=8), padding=18, bgcolor=SURFACE, border_radius=18, border=ft.Border.all(1, LINE), expand=True, on_click=lambda e: quick_launch(0)),
                        ft.Container(ft.Column([ft.Icon(ft.Icons.STYLE, color=ACCENT), ft.Text("Flashcards", weight=ft.FontWeight.BOLD), ft.Text("Recall what matters", size=12, color=MUTED)], spacing=8), padding=18, bgcolor=SURFACE, border_radius=18, border=ft.Border.all(1, LINE), expand=True, on_click=lambda e: quick_launch(1)),
                        ft.Container(ft.Column([ft.Icon(ft.Icons.QUIZ, color=ACCENT), ft.Text("Quiz · MCQ", weight=ft.FontWeight.BOLD), ft.Text("Test your understanding", size=12, color=MUTED)], spacing=8), padding=18, bgcolor=SURFACE, border_radius=18, border=ft.Border.all(1, LINE), expand=True, on_click=lambda e: quick_launch(2)),
                    ], spacing=12),
                ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True)
            )
            page.update()
            return

        def adjust_generation(e) -> None:
            cards_field = ft.TextField(label="Flashcards", value=str(len(deck["flashcards"])), width=130)
            quiz_field = ft.TextField(label="Quiz questions", value=str(len(deck["quiz"])), width=150)
            progress = ft.Text("", color=MUTED, size=12)

            async def regenerate(event) -> None:
                try:
                    card_count = max(3, min(50, int(cards_field.value or "10")))
                    quiz_count = max(3, min(50, int(quiz_field.value or "10")))
                except ValueError:
                    progress.value = "Use whole numbers between 3 and 50."
                    page.update()
                    return
                progress.value = "Rebuilding grounded study material..."
                page.update()
                try:
                    content = extract_pdf_text(deck["source_file"])
                    reviewer = generate_reviewer(content.text, use_ollama=use_ollama_switch.value, max_items=max(card_count, quiz_count))
                    replace_deck_content(deck["id"], reviewer.summary, reviewer.flashcards[:card_count], reviewer.quiz[:quiz_count])
                    state["decks"] = list_decks()
                    state["active_deck"] = next(item for item in state["decks"] if item["id"] == deck["id"])
                    page.pop_dialog()
                    render_study_area(selected_tab=1)
                except Exception as exc:
                    progress.value = f"Could not regenerate: {exc}"
                    page.update()

            page.show_dialog(ft.AlertDialog(
                modal=True,
                title=ft.Text("Adjust this reviewer"),
                content=ft.Column([
                    ft.Text("Regenerate cards and quiz questions from the original PDF.", color=MUTED),
                    ft.Row([cards_field, quiz_field]),
                    progress,
                ], tight=True, width=420),
                actions=[ft.TextButton("Cancel", on_click=lambda event: page.pop_dialog()), ft.Button("Regenerate", icon=ft.Icons.AUTO_AWESOME, on_click=regenerate)],
            ))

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
                            ft.Tab(label="Quiz · MCQ", icon=ft.Icons.QUIZ),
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
                ft.Row([
                    ft.Column([
                        ft.Text("STUDY REVIEWER", size=11, weight=ft.FontWeight.BOLD, color=ACCENT),
                        ft.Text(deck["title"], size=26, weight=ft.FontWeight.BOLD, color=TEXT),
                        ft.Text(f"{deck['page_count']} pages  ·  {len(deck['flashcards'])} flashcards", size=13, color=MUTED),
                    ], spacing=3, expand=True),
                    ft.Container(ft.Text("Ready to review", color=ACCENT, size=12, weight=ft.FontWeight.BOLD), padding=10, bgcolor=CARD, border_radius=14),
                    ft.Button("Adjust", icon=ft.Icons.TUNE, on_click=adjust_generation),
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                tabs,
            ]
        )
        page.update()

    file_picker = ft.FilePicker()
    page.services.append(file_picker)

    async def on_open_pdf(e) -> None:
        files = await file_picker.pick_files(
            allow_multiple=False,
            allowed_extensions=["pdf"],
        )
        if not files:
            return
        file_path = files[0].path
        if not file_path:
            return

        progress_ring.visible = True
        status_text.value = f"Reading {files[0].name}..."
        page.update()

        try:
            pdf_content = extract_pdf_text(file_path)
            try:
                requested_items = max(3, min(50, int((item_count_field.value or "10").strip())))
            except ValueError:
                requested_items = 10
                item_count_field.value = "10"
            reviewer = generate_reviewer(pdf_content.text, use_ollama=use_ollama_switch.value, max_items=requested_items)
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
            status_text.value = f"Error: {exc}"
        finally:
            progress_ring.visible = False
            page.update()

    def go_home(e) -> None:
        state["active_deck"] = None
        refresh_decks_list()
        render_study_area()

    sidebar_btn = ft.IconButton(
        icon=ft.Icons.MENU_OPEN,
        tooltip="Hide sidebar",
        icon_color=MUTED,
    )

    def toggle_sidebar(e) -> None:
        sidebar.visible = not sidebar.visible
        sidebar_btn.icon = ft.Icons.MENU_OPEN if sidebar.visible else ft.Icons.MENU
        sidebar_btn.tooltip = "Hide sidebar" if sidebar.visible else "Show sidebar"
        page.update()

    sidebar_btn.on_click = toggle_sidebar

    top_bar = ft.Row(
        [
            ft.Row(
                [
                    sidebar_btn,
                    ft.Container(
                        content=ft.Image(
                            src=(Path(__file__).resolve().parent / "assets" / "logo.png").read_bytes(),
                            width=72,
                            height=52,
                            border_radius=8,
                        ),
                        on_click=go_home,
                        tooltip="Home",
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row(
                [
                    item_count_field,
                    ft.Button("Open PDF", icon=ft.Icons.UPLOAD_FILE, on_click=on_open_pdf),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    sidebar = ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Text("Saved Reviewers", size=15, weight=ft.FontWeight.BOLD, color=TEXT),
                        ft.IconButton(
                            icon=ft.Icons.KEYBOARD_DOUBLE_ARROW_LEFT,
                            icon_size=18,
                            icon_color=MUTED,
                            tooltip="Hide sidebar",
                            on_click=toggle_sidebar,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                decks_column,
            ],
            spacing=10,
            expand=True,
        ),
        width=270,
        padding=16,
        border_radius=16,
        bgcolor="#FBF3EC",
        border=ft.Border.all(1, LINE),
    )

    study_area_container = ft.Container(content=study_area, expand=True, padding=10)
    main_content = ft.Container(
        content=ft.Row(
            [sidebar, study_area_container],
            spacing=12,
            expand=True,
        ),
        padding=ft.Padding.symmetric(horizontal=16, vertical=10),
        expand=True,
    )

    def adapt_layout(event=None) -> None:
        mobile = (page.width or 1000) < 700
        if mobile:
            sidebar.width = 200
            sidebar.height = None
        else:
            sidebar.width = 270
            sidebar.height = None
        page.update()

    if (page.width or 1000) < 700:
        sidebar.visible = False
        sidebar_btn.icon = ft.Icons.MENU
        sidebar_btn.tooltip = "Show sidebar"

    page.add(ft.SafeArea(
        content=ft.Column([
            ft.Container(
                content=top_bar,
                padding=ft.Padding.symmetric(horizontal=20, vertical=10),
                bgcolor="#FFF9F4",
                alignment=ft.Alignment(-1, 0),
            ),
            ft.Divider(height=1, color=LINE),
            main_content,
        ], spacing=0, expand=True),
        avoid_intrusions_top=True,
        avoid_intrusions_bottom=True,
        maintain_bottom_view_padding=True,
        expand=True,
    ))
    page.on_resize = adapt_layout
    adapt_layout()
    refresh_decks_list()
    render_study_area()
    page.run_task(check_for_update)
    page.run_task(lock_portrait)


if __name__ == "__main__":
    ft.run(main, assets_dir="assets")
