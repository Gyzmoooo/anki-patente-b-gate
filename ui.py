from __future__ import annotations

import html
import time
from typing import Any, Dict, List, Optional, Tuple

from aqt.qt import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QKeyEvent,
    QLabel,
    QMessageBox,
    QPixmap,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    Qt,
    QTableWidget,
    QTableWidgetItem,
    QTimer,
    QVBoxLayout,
    QWidget,
)

try:
    from aqt.theme import theme_manager

    def _is_dark_mode() -> bool:
        return bool(theme_manager.night_mode)
except Exception:

    def _is_dark_mode() -> bool:
        return False


from .engine import AdaptiveTestGenerator, Dataset, Question, StatsStore, compute_anki_day


def _palette() -> Dict[str, str]:
    if _is_dark_mode():
        return {
            "bg": "#1e1f24",
            "card": "#282a32",
            "card_border": "#3c3f4d",
            "text": "#f1f3f8",
            "muted": "#a6acbd",
            "accent": "#4c8bf5",
            "accent_hover": "#3b7ae0",
            "accent_soft": "#24344d",
            "green": "#2ecc71",
            "green_bg": "#1a3326",
            "green_border": "#2b6b49",
            "red": "#ff6b6b",
            "red_bg": "#381e22",
            "red_border": "#7a323b",
            "hint_bg": "#212a38",
            "hint_border": "#364b68",
            "btn_bg": "#323540",
            "btn_border": "#484c5c",
            "answered_bg": "#2b4263",
            "answered_border": "#4c8bf5",
        }
    return {
        "bg": "#f5f6fa",
        "card": "#ffffff",
        "card_border": "#dcdde6",
        "text": "#1f2330",
        "muted": "#5c6475",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_soft": "#e8f0fe",
        "green": "#15803d",
        "green_bg": "#ecfdf3",
        "green_border": "#86efac",
        "red": "#b91c1c",
        "red_bg": "#fef2f2",
        "red_border": "#fca5a5",
        "hint_bg": "#f0f7ff",
        "hint_border": "#bfdbfe",
        "btn_bg": "#eef0f6",
        "btn_border": "#cbd0dc",
        "answered_bg": "#dbeafe",
        "answered_border": "#3b82f6",
    }


class QuizDialog(QDialog):
    """Modal Patente B exam simulator with post-test explanations for every question."""

    def __init__(
        self,
        dataset: Dataset,
        store: StatsStore,
        config: Dict[str, Any],
        anki_day: str,
        is_daily_gate: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.dataset = dataset
        self.store = store
        self.config = config
        self.anki_day = anki_day
        self.is_daily_gate = is_daily_gate

        self.completed = False
        self._submitted = False
        self._auto_advance_pending = False
        self._pal = _palette()

        self.questions: List[Question] = []
        self.answers: Dict[int, int] = {}  # index -> 0 (FALSO) or 1 (VERO)
        self.current_index = 0
        self.started_at = int(time.time())
        self.remaining_seconds = int(config.get("exam_minutes", 20)) * 60

        self._nav_buttons: List[QPushButton] = []
        self._review_cards: List[Tuple[bool, QWidget]] = []

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick_timer)

        self._setup_window()
        self._build_ui()
        self._start_new_test()

    def _setup_window(self) -> None:
        title = (
            "Quiz Patente B — Scheda Giornaliera"
            if self.is_daily_gate
            else "Quiz Patente B — Scheda di Allenamento"
        )
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(940, 760)
        self.setMinimumSize(780, 620)
        p = self._pal
        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {p["bg"]};
                color: {p["text"]};
            }}
            QLabel {{
                color: {p["text"]};
            }}
            """
        )

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack)

        self._quiz_page = self._build_quiz_page()
        self._review_page = self._build_review_page()
        self.stack.addWidget(self._quiz_page)
        self.stack.addWidget(self._review_page)

    def _build_quiz_page(self) -> QWidget:
        p = self._pal
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # Header bar
        header = QHBoxLayout()
        title_lbl = QLabel(
            "<b>Scheda Patente B</b>"
            + (
                "  <span style='font-weight:normal;'>— Completa la scheda per sbloccare Anki oggi</span>"
                if self.is_daily_gate
                else "  <span style='font-weight:normal;'>— Allenamento extra</span>"
            )
        )
        title_lbl.setStyleSheet("font-size: 15px;")
        header.addWidget(title_lbl, 1)

        self.progress_lbl = QLabel("Risposte: 0 / 30")
        self.progress_lbl.setStyleSheet(f"font-size: 13px; color: {p['muted']}; font-weight: bold;")
        header.addWidget(self.progress_lbl)

        self.timer_lbl = QLabel("20:00")
        self.timer_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: bold; padding: 4px 10px; "
            f"border-radius: 6px; background: {p['card']}; border: 1px solid {p['card_border']};"
        )
        header.addWidget(self.timer_lbl)
        layout.addLayout(header)

        # Question number grid container (built dynamically per test length)
        self.grid_frame = QFrame()
        self.grid_frame.setStyleSheet(
            f"QFrame {{ background: {p['card']}; border: 1px solid {p['card_border']}; border-radius: 8px; }}"
        )
        self.nav_grid = QGridLayout(self.grid_frame)
        self.nav_grid.setContentsMargins(8, 8, 8, 8)
        self.nav_grid.setSpacing(5)
        layout.addWidget(self.grid_frame)

        # Main question card
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: {p['card']}; border: 1px solid {p['card_border']}; border-radius: 10px; }}"
        )
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(24, 18, 24, 20)
        card_layout.setSpacing(14)

        self.q_num_lbl = QLabel("Domanda 1 di 30")
        self.q_num_lbl.setStyleSheet(
            f"font-size: 13px; font-weight: bold; color: {p['muted']}; border: none;"
        )
        card_layout.addWidget(self.q_num_lbl)

        # Image box (white backdrop so GIF signs stay crisp in dark mode too)
        self.img_container = QFrame()
        self.img_container.setStyleSheet(
            "QFrame { background: #ffffff; border: 1px solid #d4d7e0; border-radius: 8px; }"
        )
        img_box_layout = QHBoxLayout(self.img_container)
        img_box_layout.setContentsMargins(10, 10, 10, 10)
        self.img_lbl = QLabel()
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_lbl.setStyleSheet("border: none; background: transparent;")
        img_box_layout.addWidget(self.img_lbl)
        card_layout.addWidget(self.img_container, 0, Qt.AlignmentFlag.AlignHCenter)

        self.q_text_lbl = QLabel("")
        self.q_text_lbl.setWordWrap(True)
        self.q_text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.q_text_lbl.setStyleSheet("font-size: 18px; line-height: 1.4; border: none; padding: 6px;")
        self.q_text_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        card_layout.addWidget(self.q_text_lbl, 1)

        # VERO / FALSO buttons
        vf_row = QHBoxLayout()
        vf_row.setSpacing(18)
        self.btn_vero = QPushButton("VERO   [V]")
        self.btn_falso = QPushButton("FALSO   [F]")
        for btn in (self.btn_vero, self.btn_falso):
            btn.setMinimumHeight(54)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_vero.clicked.connect(lambda: self._choose_answer(1))
        self.btn_falso.clicked.connect(lambda: self._choose_answer(0))
        vf_row.addWidget(self.btn_vero)
        vf_row.addWidget(self.btn_falso)
        card_layout.addLayout(vf_row)

        layout.addWidget(card, 1)

        # Bottom navigation & submit bar
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.btn_prev = QPushButton("← Precedente")
        self.btn_next = QPushButton("Successiva →")
        for b in (self.btn_prev, self.btn_next):
            b.setMinimumHeight(38)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setStyleSheet(
                f"QPushButton {{ background: {p['btn_bg']}; color: {p['text']}; "
                f"border: 1px solid {p['btn_border']}; border-radius: 6px; padding: 6px 14px; font-weight: bold; }}"
                f"QPushButton:hover {{ border-color: {p['accent']}; }}"
            )
        self.btn_prev.clicked.connect(self._go_prev)
        self.btn_next.clicked.connect(self._go_next)
        footer.addWidget(self.btn_prev)
        footer.addWidget(self.btn_next)

        self.chk_auto_advance = QCheckBox("Avanza automaticamente")
        self.chk_auto_advance.setChecked(True)
        self.chk_auto_advance.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chk_auto_advance.setStyleSheet(f"color: {p['muted']}; margin-left: 8px;")
        footer.addWidget(self.chk_auto_advance)

        footer.addStretch(1)

        self.btn_submit = QPushButton("Consegna scheda (0/30)")
        self.btn_submit.setMinimumHeight(40)
        self.btn_submit.setEnabled(False)
        self.btn_submit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_submit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_submit.clicked.connect(self._submit_test)
        footer.addWidget(self.btn_submit)

        layout.addLayout(footer)
        return page

    def _build_review_page(self) -> QWidget:
        p = self._pal
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Result summary banner
        self.summary_frame = QFrame()
        self.summary_frame.setStyleSheet(
            f"QFrame {{ background: {p['card']}; border: 1px solid {p['card_border']}; border-radius: 10px; }}"
        )
        sum_layout = QVBoxLayout(self.summary_frame)
        sum_layout.setContentsMargins(16, 12, 16, 12)
        sum_layout.setSpacing(6)

        self.summary_title_lbl = QLabel("")
        self.summary_title_lbl.setWordWrap(True)
        self.summary_title_lbl.setStyleSheet("font-size: 16px; border: none;")
        sum_layout.addWidget(self.summary_title_lbl)

        self.summary_sub_lbl = QLabel("")
        self.summary_sub_lbl.setWordWrap(True)
        self.summary_sub_lbl.setStyleSheet(f"font-size: 13px; color: {p['muted']}; border: none;")
        sum_layout.addWidget(self.summary_sub_lbl)
        layout.addWidget(self.summary_frame)

        # Filter bar
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_hint = QLabel("Mostra domande e spiegazioni:")
        filter_hint.setStyleSheet(f"color: {p['muted']}; font-weight: bold;")
        filter_row.addWidget(filter_hint)

        self.btn_filter_all = QPushButton("Tutte")
        self.btn_filter_wrong = QPushButton("Solo sbagliate")
        self.btn_filter_correct = QPushButton("Solo corrette")
        for btn, mode in (
            (self.btn_filter_all, "all"),
            (self.btn_filter_wrong, "wrong"),
            (self.btn_filter_correct, "correct"),
        ):
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(32)
            btn.clicked.connect(lambda _checked=False, m=mode: self._apply_review_filter(m))
            filter_row.addWidget(btn)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)

        # Scrollable list of all reviewed questions + explanations
        self.review_scroll = QScrollArea()
        self.review_scroll.setWidgetResizable(True)
        self.review_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.review_container = QWidget()
        self.review_list_layout = QVBoxLayout(self.review_container)
        self.review_list_layout.setContentsMargins(0, 0, 6, 0)
        self.review_list_layout.setSpacing(10)
        self.review_scroll.setWidget(self.review_container)
        layout.addWidget(self.review_scroll, 1)

        # Footer action bar
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.btn_another = QPushButton("Fai un'altra scheda")
        self.btn_another.setMinimumHeight(40)
        self.btn_another.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_another.setStyleSheet(
            f"QPushButton {{ background: {p['btn_bg']}; color: {p['text']}; "
            f"border: 1px solid {p['btn_border']}; border-radius: 6px; padding: 6px 16px; font-weight: bold; }}"
            f"QPushButton:hover {{ border-color: {p['accent']}; }}"
        )
        self.btn_another.clicked.connect(self._start_new_test)
        footer.addWidget(self.btn_another)

        footer.addStretch(1)

        done_text = "Continua su Anki →" if self.is_daily_gate else "Chiudi"
        self.btn_done = QPushButton(done_text)
        self.btn_done.setMinimumHeight(42)
        self.btn_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_done.setStyleSheet(
            f"QPushButton {{ background: {p['accent']}; color: #ffffff; border: none; "
            f"border-radius: 6px; padding: 8px 22px; font-size: 14px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {p['accent_hover']}; }}"
        )
        self.btn_done.clicked.connect(self.accept)
        footer.addWidget(self.btn_done)

        layout.addLayout(footer)
        return page

    def _start_new_test(self) -> None:
        generator = AdaptiveTestGenerator(self.dataset, self.store, self.config)
        self.questions = generator.generate()
        self.answers = {}
        self.current_index = 0
        self._submitted = False
        self._auto_advance_pending = False
        self.started_at = int(time.time())
        self.remaining_seconds = int(self.config.get("exam_minutes", 20)) * 60

        # Rebuild numbered navigation grid
        while self.nav_grid.count():
            item = self.nav_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._nav_buttons.clear()

        cols = 15 if len(self.questions) > 15 else max(1, len(self.questions))
        for idx in range(len(self.questions)):
            btn = QPushButton(str(idx + 1))
            btn.setMinimumHeight(30)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._jump_to(i))
            self.nav_grid.addWidget(btn, idx // cols, idx % cols)
            self._nav_buttons.append(btn)

        self.stack.setCurrentIndex(0)
        self._update_timer_label()
        self._timer.start()
        self._render_current_question()

    def _tick_timer(self) -> None:
        if self._submitted:
            self._timer.stop()
            return
        self.remaining_seconds = max(0, self.remaining_seconds - 1)
        self._update_timer_label()

    def _update_timer_label(self) -> None:
        p = self._pal
        mins, secs = divmod(self.remaining_seconds, 60)
        self.timer_lbl.setText(f"{mins:02d}:{secs:02d}")
        if self.remaining_seconds == 0:
            self.timer_lbl.setStyleSheet(
                f"font-size: 13px; font-weight: bold; padding: 4px 10px; border-radius: 6px; "
                f"background: {p['red_bg']}; color: {p['red']}; border: 1px solid {p['red_border']};"
            )
        else:
            self.timer_lbl.setStyleSheet(
                f"font-size: 13px; font-weight: bold; padding: 4px 10px; border-radius: 6px; "
                f"background: {p['card']}; color: {p['text']}; border: 1px solid {p['card_border']};"
            )

    def _render_current_question(self) -> None:
        p = self._pal
        total = len(self.questions)
        q = self.questions[self.current_index]

        self.q_num_lbl.setText(f"Domanda {self.current_index + 1} di {total}")
        self.q_text_lbl.setText(q.question)

        img_path = self.dataset.image_path(q)
        if img_path:
            pix = QPixmap(img_path)
            if not pix.isNull():
                scaled = pix.scaled(
                    300,
                    220,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.img_lbl.setPixmap(scaled)
                self.img_container.show()
            else:
                self.img_container.hide()
        else:
            self.img_container.hide()

        chosen = self.answers.get(self.current_index)
        self._style_vf_button(self.btn_vero, selected=(chosen == 1))
        self._style_vf_button(self.btn_falso, selected=(chosen == 0))

        self.btn_prev.setEnabled(self.current_index > 0)
        self.btn_next.setEnabled(self.current_index < total - 1)

        answered_count = len(self.answers)
        self.progress_lbl.setText(f"Risposte: {answered_count} / {total}")

        all_done = answered_count == total
        self.btn_submit.setEnabled(all_done)
        self.btn_submit.setText(
            "Consegna scheda ✓" if all_done else f"Consegna scheda ({answered_count}/{total})"
        )
        if all_done:
            self.btn_submit.setStyleSheet(
                f"QPushButton {{ background: {p['green']}; color: #ffffff; border: none; "
                f"border-radius: 6px; padding: 6px 18px; font-weight: bold; font-size: 14px; }}"
            )
        else:
            self.btn_submit.setStyleSheet(
                f"QPushButton {{ background: {p['btn_bg']}; color: {p['muted']}; "
                f"border: 1px solid {p['btn_border']}; border-radius: 6px; padding: 6px 18px; font-weight: bold; }}"
            )

        self._refresh_nav_grid()

    def _style_vf_button(self, btn: QPushButton, selected: bool) -> None:
        p = self._pal
        if selected:
            btn.setStyleSheet(
                f"QPushButton {{ background: {p['accent']}; color: #ffffff; "
                f"border: 2px solid {p['accent']}; border-radius: 8px; font-size: 16px; font-weight: bold; }}"
            )
        else:
            btn.setStyleSheet(
                f"QPushButton {{ background: {p['btn_bg']}; color: {p['text']}; "
                f"border: 2px solid {p['btn_border']}; border-radius: 8px; font-size: 16px; font-weight: bold; }}"
                f"QPushButton:hover {{ border-color: {p['accent']}; }}"
            )

    def _refresh_nav_grid(self) -> None:
        p = self._pal
        for idx, btn in enumerate(self._nav_buttons):
            is_curr = idx == self.current_index
            is_ans = idx in self.answers
            if is_curr:
                bg = p["accent"]
                fg = "#ffffff"
                border = f"2px solid {p['text']}"
            elif is_ans:
                bg = p["answered_bg"]
                fg = p["text"]
                border = f"1px solid {p['answered_border']}"
            else:
                bg = p["btn_bg"]
                fg = p["muted"]
                border = f"1px solid {p['btn_border']}"
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {fg}; border: {border}; "
                f"border-radius: 5px; font-size: 12px; font-weight: bold; }}"
            )

    def _choose_answer(self, value: int) -> None:
        if self._submitted:
            return
        self.answers[self.current_index] = value
        self._render_current_question()

        if self.chk_auto_advance.isChecked() and len(self.answers) < len(self.questions):
            next_unanswered = self._find_next_unanswered(self.current_index)
            if next_unanswered is not None:
                self._auto_advance_pending = True
                QTimer.singleShot(160, lambda target=next_unanswered: self._finish_auto_advance(target))

    def _finish_auto_advance(self, target: int) -> None:
        if self._submitted or not self._auto_advance_pending:
            return
        self._auto_advance_pending = False
        self.current_index = target
        self._render_current_question()

    def _find_next_unanswered(self, start: int) -> Optional[int]:
        total = len(self.questions)
        for offset in range(1, total + 1):
            idx = (start + offset) % total
            if idx not in self.answers:
                return idx
        return None

    def _jump_to(self, idx: int) -> None:
        self._auto_advance_pending = False
        self.current_index = idx
        self._render_current_question()

    def _go_prev(self) -> None:
        if self.current_index > 0:
            self._auto_advance_pending = False
            self.current_index -= 1
            self._render_current_question()

    def _go_next(self) -> None:
        if self.current_index < len(self.questions) - 1:
            self._auto_advance_pending = False
            self.current_index += 1
            self._render_current_question()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.stack.currentIndex() == 0 and not self._submitted:
            key = event.key()
            if key == Qt.Key.Key_V:
                self._choose_answer(1)
                return
            if key == Qt.Key.Key_F:
                self._choose_answer(0)
                return
            if key == Qt.Key.Key_Left:
                self._go_prev()
                return
            if key == Qt.Key.Key_Right:
                self._go_next()
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if len(self.answers) == len(self.questions):
                    self._submit_test()
                else:
                    nxt = self._find_next_unanswered(self.current_index)
                    if nxt is not None:
                        self._jump_to(nxt)
                return
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def _submit_test(self) -> None:
        if self._submitted or len(self.answers) < len(self.questions):
            return
        self._submitted = True
        self._auto_advance_pending = False
        self._timer.stop()

        completed_at = int(time.time())
        results: List[Tuple[Question, int]] = [
            (q, self.answers[idx]) for idx, q in enumerate(self.questions)
        ]
        self.store.record_session(
            anki_day=self.anki_day,
            started_at=self.started_at,
            completed_at=completed_at,
            results=results,
            is_daily_gate=self.is_daily_gate,
        )
        self.completed = True

        self._populate_review(results)
        self.stack.setCurrentIndex(1)

    def _populate_review(self, results: List[Tuple[Question, int]]) -> None:
        p = self._pal
        total = len(results)
        correct_count = sum(1 for q, ua in results if ua == q.answer)
        wrong_count = total - correct_count
        max_err = int(self.config.get("max_errors_to_pass", 3))
        passed = wrong_count <= max_err

        status_color = p["green"] if passed else p["red"]
        status_text = (
            f"IDONEO (≤ {max_err} errori)" if passed else f"NON IDONEO (> {max_err} errori)"
        )
        gate_note = (
            f" &nbsp;•&nbsp; <span style='color:{p['green']};'>Anki sbloccato per oggi!</span>"
            if self.is_daily_gate
            else ""
        )
        self.summary_title_lbl.setText(
            f"<b>Risultato: {correct_count} / {total}</b> ({wrong_count} errori) — "
            f"<b style='color:{status_color};'>{status_text}</b>{gate_note}"
        )

        # Summarize chapters with mistakes in this test
        wrong_by_chapter: Dict[int, int] = {}
        for q, ua in results:
            if ua != q.answer:
                wrong_by_chapter[q.chapter_id] = wrong_by_chapter.get(q.chapter_id, 0) + 1
        if wrong_by_chapter:
            top_wrong = sorted(wrong_by_chapter.items(), key=lambda kv: -kv[1])
            parts = [f"{self.dataset.chapter_name(ch)} ({cnt})" for ch, cnt in top_wrong]
            self.summary_sub_lbl.setText(
                "Errori per argomento (verranno pesati di più nelle prossime schede): "
                + ", ".join(parts)
            )
        else:
            self.summary_sub_lbl.setText("Scheda perfetta, zero errori!")

        self.btn_filter_all.setText(f"Tutte ({total})")
        self.btn_filter_wrong.setText(f"Solo sbagliate ({wrong_count})")
        self.btn_filter_correct.setText(f"Solo corrette ({correct_count})")

        # Clear previous review cards
        while self.review_list_layout.count():
            item = self.review_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._review_cards.clear()

        for idx, (q, ua) in enumerate(results, start=1):
            is_correct = ua == q.answer
            card = self._create_review_card(idx, q, ua, is_correct)
            self.review_list_layout.addWidget(card)
            self._review_cards.append((is_correct, card))

        self.review_list_layout.addStretch(1)
        self._apply_review_filter("all")
        self.review_scroll.verticalScrollBar().setValue(0)

    def _create_review_card(
        self,
        num: int,
        q: Question,
        user_answer: int,
        is_correct: bool,
    ) -> QFrame:
        p = self._pal
        border_col = p["green_border"] if is_correct else p["red_border"]
        badge_bg = p["green_bg"] if is_correct else p["red_bg"]
        badge_fg = p["green"] if is_correct else p["red"]
        badge_text = "CORRETTA" if is_correct else "SBAGLIATA"

        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: {p['card']}; border: 1px solid {border_col}; border-radius: 8px; }}"
        )
        vbox = QVBoxLayout(card)
        vbox.setContentsMargins(14, 12, 14, 12)
        vbox.setSpacing(8)

        # Top meta row
        top_row = QHBoxLayout()
        badge = QLabel(f"#{num}  {badge_text}")
        badge.setStyleSheet(
            f"background: {badge_bg}; color: {badge_fg}; border: 1px solid {border_col}; "
            f"border-radius: 4px; padding: 2px 8px; font-weight: bold; font-size: 12px;"
        )
        top_row.addWidget(badge)

        ch_lbl = QLabel(self.dataset.chapter_name(q.chapter_id))
        ch_lbl.setStyleSheet(f"color: {p['muted']}; font-size: 12px; border: none;")
        top_row.addWidget(ch_lbl, 1)
        vbox.addLayout(top_row)

        # Question image + text
        body_row = QHBoxLayout()
        body_row.setSpacing(12)

        img_path = self.dataset.image_path(q)
        if img_path:
            pix = QPixmap(img_path)
            if not pix.isNull():
                thumb_frame = QFrame()
                thumb_frame.setStyleSheet(
                    "QFrame { background: #ffffff; border: 1px solid #d4d7e0; border-radius: 6px; }"
                )
                tf_layout = QHBoxLayout(thumb_frame)
                tf_layout.setContentsMargins(5, 5, 5, 5)
                img_lbl = QLabel()
                img_lbl.setStyleSheet("border: none; background: transparent;")
                img_lbl.setPixmap(
                    pix.scaled(
                        115,
                        95,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                tf_layout.addWidget(img_lbl)
                body_row.addWidget(thumb_frame, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setSpacing(6)
        q_lbl = QLabel(q.question)
        q_lbl.setWordWrap(True)
        q_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        q_lbl.setStyleSheet("font-size: 14px; font-weight: bold; border: none;")
        text_col.addWidget(q_lbl)

        ua_str = "VERO" if user_answer == 1 else "FALSO"
        ca_str = "VERO" if q.answer == 1 else "FALSO"
        ua_color = p["green"] if is_correct else p["red"]
        ans_lbl = QLabel(
            f"Tua risposta: <b style='color:{ua_color};'>{ua_str}</b>"
            f" &nbsp;&nbsp;|&nbsp;&nbsp; Risposta corretta: <b>{ca_str}</b>"
        )
        ans_lbl.setStyleSheet("font-size: 13px; border: none;")
        text_col.addWidget(ans_lbl)
        body_row.addLayout(text_col, 1)
        vbox.addLayout(body_row)

        # Optional theory explanation (left out cleanly if absent in dataset)
        hint = self.dataset.hint_for(q)
        if hint is not None:
            hint_box = QFrame()
            hint_box.setStyleSheet(
                f"QFrame {{ background: {p['hint_bg']}; border: 1px solid {p['hint_border']}; border-radius: 6px; }}"
            )
            hbox = QVBoxLayout(hint_box)
            hbox.setContentsMargins(10, 8, 10, 8)
            hbox.setSpacing(4)

            title_html = f"<b>{html.escape(hint.title)}</b><br>" if hint.title else ""
            hint_lbl = QLabel(f"{title_html}{hint.description_html()}")
            hint_lbl.setWordWrap(True)
            hint_lbl.setTextFormat(Qt.TextFormat.RichText)
            hint_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            hint_lbl.setStyleSheet("font-size: 13px; border: none; background: transparent;")
            hbox.addWidget(hint_lbl)
            vbox.addWidget(hint_box)

        return card

    def _apply_review_filter(self, mode: str) -> None:
        p = self._pal
        for btn, m in (
            (self.btn_filter_all, "all"),
            (self.btn_filter_wrong, "wrong"),
            (self.btn_filter_correct, "correct"),
        ):
            active = m == mode
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {p['accent']}; color: #ffffff; "
                    f"border: 1px solid {p['accent']}; border-radius: 6px; padding: 4px 12px; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {p['btn_bg']}; color: {p['text']}; "
                    f"border: 1px solid {p['btn_border']}; border-radius: 6px; padding: 4px 12px; }}"
                )

        for is_correct, card in self._review_cards:
            if mode == "all":
                card.show()
            elif mode == "wrong":
                card.setVisible(not is_correct)
            elif mode == "correct":
                card.setVisible(is_correct)

    def closeEvent(self, event) -> None:
        if self.completed or self._submitted:
            self._timer.stop()
            event.accept()
            return

        if self.is_daily_gate:
            reply = QMessageBox.question(
                self,
                "Scheda non completata",
                "Non hai ancora consegnato la scheda di oggi.\n"
                "Chiudendo ora non potrai iniziare le ripetizioni su Anki.\n\n"
                "Vuoi chiudere comunque?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

        self._timer.stop()
        event.accept()


class StatsDialog(QDialog):
    """Displays overall Patente B progress and adaptive chapter weakness rankings."""

    def __init__(
        self,
        dataset: Dataset,
        store: StatsStore,
        config: Dict[str, Any],
        rollover_hour: int,
        on_start_quiz=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.dataset = dataset
        self.store = store
        self.config = config
        self.rollover_hour = rollover_hour
        self.on_start_quiz = on_start_quiz
        self._pal = _palette()

        self.setWindowTitle("Quiz Patente B — Statistiche e Argomenti Deboli")
        self.resize(840, 620)
        self._build_ui()

    def _build_ui(self) -> None:
        p = self._pal
        self.setStyleSheet(
            f"QDialog {{ background-color: {p['bg']}; color: {p['text']}; }}"
            f"QLabel {{ color: {p['text']}; }}"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        today = compute_anki_day(rollover_hour=self.rollover_hour)
        done_today = self.store.has_completed_day(today)
        max_err = int(self.config.get("max_errors_to_pass", 3))
        summary = self.store.get_overall_summary(max_errors_to_pass=max_err)

        status_badge = (
            f"<b style='color:{p['green']};'>Completata</b>"
            if done_today
            else f"<b style='color:{p['red']};'>Da completare</b>"
        )
        total_q = len(self.dataset.questions)
        seen_q = summary["distinct_questions_seen"]
        pct_cov = (seen_q / total_q * 100.0) if total_q else 0.0

        info_box = QFrame()
        info_box.setStyleSheet(
            f"QFrame {{ background: {p['card']}; border: 1px solid {p['card_border']}; border-radius: 8px; }}"
        )
        info_layout = QVBoxLayout(info_box)
        info_layout.setContentsMargins(14, 10, 14, 10)
        lbl = QLabel(
            f"<b>Scheda di oggi ({today}):</b> {status_badge}<br>"
            f"<b>Schede completate:</b> {summary['total_sessions']} "
            f"(idonee ≤ {max_err} errori: {summary['passed_sessions']}) &nbsp;•&nbsp; "
            f"<b>Media errori:</b> {summary['avg_wrong']:.2f} &nbsp;•&nbsp; "
            f"<b>Domande uniche viste:</b> {seen_q} / {total_q} ({pct_cov:.1f}%)"
        )
        lbl.setStyleSheet("font-size: 13px; border: none;")
        info_layout.addWidget(lbl)
        layout.addWidget(info_box)

        sub = QLabel("Capitoli ordinati per priorità adattiva (gli argomenti con più errori compaiono più spesso):")
        sub.setStyleSheet(f"color: {p['muted']}; font-size: 12px;")
        layout.addWidget(sub)

        gen = AdaptiveTestGenerator(self.dataset, self.store, self.config)
        rows = gen.get_chapter_analytics()

        table = QTableWidget(len(rows), 5)
        table.setHorizontalHeaderLabels(
            ["Capitolo", "Risposte", "Errori", "% Errore", "Priorità adattiva"]
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)

        for r_idx, r in enumerate(rows):
            weak = r["weakness"]
            if weak >= 0.30:
                prio = "Alta"
            elif weak >= 0.14:
                prio = "Media"
            elif weak >= 0.08:
                prio = "Leggera"
            else:
                prio = "Normale"

            values = [
                f"{r['chapter_id']}. {r['name']}",
                str(r["times_seen"]),
                str(r["times_wrong"]),
                f"{r['error_pct']:.1f}%" if r["times_seen"] > 0 else "—",
                prio,
            ]
            for c_idx, val in enumerate(values):
                item = QTableWidgetItem(val)
                if c_idx > 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table.setItem(r_idx, c_idx, item)

        layout.addWidget(table, 1)

        footer = QHBoxLayout()
        if self.on_start_quiz is not None:
            btn_quiz = QPushButton("Inizia una scheda ora")
            btn_quiz.setMinimumHeight(38)
            btn_quiz.setStyleSheet(
                f"QPushButton {{ background: {p['accent']}; color: #ffffff; border: none; "
                f"border-radius: 6px; padding: 6px 16px; font-weight: bold; }}"
            )
            btn_quiz.clicked.connect(self._launch_quiz)
            footer.addWidget(btn_quiz)

        footer.addStretch(1)
        btn_close = QPushButton("Chiudi")
        btn_close.setMinimumHeight(38)
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        layout.addLayout(footer)

    def _launch_quiz(self) -> None:
        self.accept()
        if self.on_start_quiz:
            self.on_start_quiz()
