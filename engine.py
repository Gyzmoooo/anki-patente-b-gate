from __future__ import annotations

import datetime
import html
import json
import os
import random
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "questions_per_test": 30,
    "max_errors_to_pass": 3,
    "exam_minutes": 20,
    "adaptive_ratio": 0.5,
    "question_cooldown_sessions": 12,
    "question_cooldown_days": 10,
    "max_per_chapter": 4,
    "max_per_argument": 2,
    "daily_rollover_hour": None,
}


@dataclass(frozen=True)
class Hint:
    id: int
    title: str
    description: str

    def description_html(self) -> str:
        """Convert dataset hint markup (<br />) safely to clean HTML."""
        parts = re.split(r"<br\s*/?>", self.description or "", flags=re.IGNORECASE)
        escaped = [html.escape(p.strip()) for p in parts]
        # Collapse runs of empty lines while keeping paragraph breaks
        cleaned: List[str] = []
        empty_run = 0
        for line in escaped:
            if not line:
                empty_run += 1
                if empty_run <= 1 and cleaned:
                    cleaned.append("")
            else:
                empty_run = 0
                cleaned.append(line)
        return "<br>".join(cleaned)


@dataclass(frozen=True)
class Question:
    id: int
    chapter_id: int
    argument_id: str
    question: str
    answer: int  # 1 = VERO, 0 = FALSO
    image: int  # 0 if none
    theory_id: int  # 0 if none


class Dataset:
    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.images_dir = os.path.join(data_dir, "images")

        with open(os.path.join(data_dir, "chapters.json"), encoding="utf-8") as f:
            raw_chapters = json.load(f)
        self.chapters: Dict[int, str] = {
            int(c["id_chapter"]): str(c["descrizione"]) for c in raw_chapters
        }

        with open(os.path.join(data_dir, "hints.json"), encoding="utf-8") as f:
            raw_hints = json.load(f)
        self.hints: Dict[int, Hint] = {}
        for h in raw_hints:
            if not isinstance(h, dict) or h.get("id") is None:
                continue
            hid = int(h["id"])
            desc = (h.get("description") or "").strip()
            title = (h.get("title") or "").strip()
            if desc or title:
                self.hints[hid] = Hint(id=hid, title=title, description=desc)

        with open(os.path.join(data_dir, "questions.json"), encoding="utf-8") as f:
            raw_questions = json.load(f)
        self.questions: List[Question] = []
        self.questions_by_id: Dict[int, Question] = {}
        self.questions_by_chapter: Dict[int, List[Question]] = {}
        self.questions_by_argument: Dict[str, List[Question]] = {}
        self.arguments_by_chapter: Dict[int, List[str]] = {}

        for rq in raw_questions:
            q = Question(
                id=int(rq["id"]),
                chapter_id=int(rq["id_chapter"]),
                argument_id=str(rq["id_argument"]),
                question=str(rq["question"]),
                answer=int(rq["answer"]),
                image=int(rq.get("image") or 0),
                theory_id=int(rq.get("theory") or 0),
            )
            self.questions.append(q)
            self.questions_by_id[q.id] = q
            self.questions_by_chapter.setdefault(q.chapter_id, []).append(q)
            self.questions_by_argument.setdefault(q.argument_id, []).append(q)

        for ch_id, qs in self.questions_by_chapter.items():
            self.arguments_by_chapter[ch_id] = sorted({q.argument_id for q in qs})

        mock_path = os.path.join(data_dir, "mock-test.json")
        if os.path.exists(mock_path):
            with open(mock_path, encoding="utf-8") as f:
                mock_cfg = json.load(f)
            self.core_chapters: List[int] = [int(c) for c in mock_cfg.get("coreChapters", [])]
            self.high_weight_chapters: List[int] = [
                int(c) for c in mock_cfg.get("highWeightChapters", [])
            ]
        else:
            self.core_chapters = sorted(self.chapters.keys())
            self.high_weight_chapters = [2, 3, 4, 5, 6, 7, 8, 11, 12, 15]

    def chapter_name(self, chapter_id: int) -> str:
        return self.chapters.get(chapter_id, f"Capitolo {chapter_id}")

    def hint_for(self, question: Question) -> Optional[Hint]:
        if question.theory_id <= 0:
            return None
        return self.hints.get(question.theory_id)

    def image_path(self, question: Question) -> Optional[str]:
        if question.image <= 0:
            return None
        candidate = os.path.join(self.images_dir, f"{question.image:03d}.gif")
        if os.path.exists(candidate):
            return candidate
        fallback = os.path.join(self.images_dir, f"{question.image}.gif")
        return fallback if os.path.exists(fallback) else None


def compute_anki_day(
    now_ts: Optional[float] = None,
    rollover_hour: int = 4,
) -> str:
    """Return YYYY-MM-DD for the current study day, respecting Anki's rollover hour."""
    dt = (
        datetime.datetime.fromtimestamp(now_ts)
        if now_ts is not None
        else datetime.datetime.now()
    )
    shifted = dt - datetime.timedelta(hours=max(0, min(23, int(rollover_hour))))
    return shifted.strftime("%Y-%m-%d")


class StatsStore:
    CHAPTER_EMA_ALPHA = 0.25
    ARGUMENT_EMA_ALPHA = 0.35
    DEFAULT_EMA = 0.15

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    anki_day TEXT NOT NULL,
                    started_at INTEGER NOT NULL,
                    completed_at INTEGER NOT NULL,
                    total_questions INTEGER NOT NULL,
                    correct_count INTEGER NOT NULL,
                    wrong_count INTEGER NOT NULL,
                    is_daily_gate INTEGER NOT NULL DEFAULT 1
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_day
                    ON sessions(anki_day);

                CREATE TABLE IF NOT EXISTS answers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL REFERENCES sessions(id),
                    question_id INTEGER NOT NULL,
                    chapter_id INTEGER NOT NULL,
                    argument_id TEXT NOT NULL,
                    user_answer INTEGER NOT NULL,
                    correct_answer INTEGER NOT NULL,
                    is_correct INTEGER NOT NULL,
                    answered_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_answers_session
                    ON answers(session_id);

                CREATE TABLE IF NOT EXISTS question_stats (
                    question_id INTEGER PRIMARY KEY,
                    chapter_id INTEGER NOT NULL,
                    argument_id TEXT NOT NULL,
                    times_seen INTEGER NOT NULL DEFAULT 0,
                    times_wrong INTEGER NOT NULL DEFAULT 0,
                    streak_correct INTEGER NOT NULL DEFAULT 0,
                    last_seen_session INTEGER NOT NULL DEFAULT 0,
                    last_seen_ts INTEGER NOT NULL DEFAULT 0,
                    last_wrong_ts INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS chapter_stats (
                    chapter_id INTEGER PRIMARY KEY,
                    times_seen INTEGER NOT NULL DEFAULT 0,
                    times_wrong INTEGER NOT NULL DEFAULT 0,
                    ema_error REAL NOT NULL DEFAULT 0.15,
                    last_seen_session INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS argument_stats (
                    argument_id TEXT PRIMARY KEY,
                    chapter_id INTEGER NOT NULL,
                    times_seen INTEGER NOT NULL DEFAULT 0,
                    times_wrong INTEGER NOT NULL DEFAULT 0,
                    ema_error REAL NOT NULL DEFAULT 0.15,
                    last_seen_session INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    def has_completed_day(self, anki_day: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE anki_day = ? LIMIT 1",
                (anki_day,),
            ).fetchone()
            return row is not None

    def get_session_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()
            return int(row["c"]) if row else 0

    def record_session(
        self,
        anki_day: str,
        started_at: int,
        completed_at: int,
        results: Sequence[Tuple[Question, int]],
        is_daily_gate: bool = True,
    ) -> int:
        """Persist a completed quiz session and update adaptive stats."""
        total = len(results)
        correct_count = sum(1 for q, ua in results if int(ua) == q.answer)
        wrong_count = total - correct_count

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO sessions (
                    anki_day, started_at, completed_at,
                    total_questions, correct_count, wrong_count, is_daily_gate
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    anki_day,
                    int(started_at),
                    int(completed_at),
                    total,
                    correct_count,
                    wrong_count,
                    1 if is_daily_gate else 0,
                ),
            )
            session_id = int(cur.lastrowid)

            for q, ua in results:
                ua_int = int(ua)
                is_correct = 1 if ua_int == q.answer else 0
                err_val = 0.0 if is_correct else 1.0

                conn.execute(
                    """
                    INSERT INTO answers (
                        session_id, question_id, chapter_id, argument_id,
                        user_answer, correct_answer, is_correct, answered_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        q.id,
                        q.chapter_id,
                        q.argument_id,
                        ua_int,
                        q.answer,
                        is_correct,
                        int(completed_at),
                    ),
                )

                # Update question_stats
                qrow = conn.execute(
                    """
                    SELECT times_seen, times_wrong, streak_correct, last_wrong_ts
                    FROM question_stats WHERE question_id = ?
                    """,
                    (q.id,),
                ).fetchone()
                if qrow:
                    times_seen = int(qrow["times_seen"]) + 1
                    times_wrong = int(qrow["times_wrong"]) + (0 if is_correct else 1)
                    streak = (int(qrow["streak_correct"]) + 1) if is_correct else 0
                    last_wrong_ts = int(qrow["last_wrong_ts"]) if is_correct else int(completed_at)
                else:
                    times_seen = 1
                    times_wrong = 0 if is_correct else 1
                    streak = 1 if is_correct else 0
                    last_wrong_ts = 0 if is_correct else int(completed_at)

                conn.execute(
                    """
                    INSERT INTO question_stats (
                        question_id, chapter_id, argument_id,
                        times_seen, times_wrong, streak_correct,
                        last_seen_session, last_seen_ts, last_wrong_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(question_id) DO UPDATE SET
                        times_seen = excluded.times_seen,
                        times_wrong = excluded.times_wrong,
                        streak_correct = excluded.streak_correct,
                        last_seen_session = excluded.last_seen_session,
                        last_seen_ts = excluded.last_seen_ts,
                        last_wrong_ts = excluded.last_wrong_ts
                    """,
                    (
                        q.id,
                        q.chapter_id,
                        q.argument_id,
                        times_seen,
                        times_wrong,
                        streak,
                        session_id,
                        int(completed_at),
                        last_wrong_ts,
                    ),
                )

                # Update chapter_stats
                crow = conn.execute(
                    "SELECT times_seen, times_wrong, ema_error FROM chapter_stats WHERE chapter_id = ?",
                    (q.chapter_id,),
                ).fetchone()
                if crow:
                    c_seen = int(crow["times_seen"]) + 1
                    c_wrong = int(crow["times_wrong"]) + (0 if is_correct else 1)
                    c_ema = (1.0 - self.CHAPTER_EMA_ALPHA) * float(crow["ema_error"]) + self.CHAPTER_EMA_ALPHA * err_val
                else:
                    c_seen = 1
                    c_wrong = 0 if is_correct else 1
                    c_ema = (1.0 - self.CHAPTER_EMA_ALPHA) * self.DEFAULT_EMA + self.CHAPTER_EMA_ALPHA * err_val

                conn.execute(
                    """
                    INSERT INTO chapter_stats (
                        chapter_id, times_seen, times_wrong, ema_error, last_seen_session
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(chapter_id) DO UPDATE SET
                        times_seen = excluded.times_seen,
                        times_wrong = excluded.times_wrong,
                        ema_error = excluded.ema_error,
                        last_seen_session = excluded.last_seen_session
                    """,
                    (q.chapter_id, c_seen, c_wrong, c_ema, session_id),
                )

                # Update argument_stats
                arow = conn.execute(
                    "SELECT times_seen, times_wrong, ema_error FROM argument_stats WHERE argument_id = ?",
                    (q.argument_id,),
                ).fetchone()
                if arow:
                    a_seen = int(arow["times_seen"]) + 1
                    a_wrong = int(arow["times_wrong"]) + (0 if is_correct else 1)
                    a_ema = (1.0 - self.ARGUMENT_EMA_ALPHA) * float(arow["ema_error"]) + self.ARGUMENT_EMA_ALPHA * err_val
                else:
                    a_seen = 1
                    a_wrong = 0 if is_correct else 1
                    a_ema = (1.0 - self.ARGUMENT_EMA_ALPHA) * self.DEFAULT_EMA + self.ARGUMENT_EMA_ALPHA * err_val

                conn.execute(
                    """
                    INSERT INTO argument_stats (
                        argument_id, chapter_id, times_seen, times_wrong, ema_error, last_seen_session
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(argument_id) DO UPDATE SET
                        times_seen = excluded.times_seen,
                        times_wrong = excluded.times_wrong,
                        ema_error = excluded.ema_error,
                        last_seen_session = excluded.last_seen_session
                    """,
                    (q.argument_id, q.chapter_id, a_seen, a_wrong, a_ema, session_id),
                )

        return session_id

    def load_all_stats(
        self,
    ) -> Tuple[int, Dict[int, Dict[str, Any]], Dict[int, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        with self._connect() as conn:
            srow = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM sessions").fetchone()
            last_session = int(srow["m"]) if srow else 0

            q_stats = {
                int(r["question_id"]): dict(r)
                for r in conn.execute("SELECT * FROM question_stats").fetchall()
            }
            c_stats = {
                int(r["chapter_id"]): dict(r)
                for r in conn.execute("SELECT * FROM chapter_stats").fetchall()
            }
            a_stats = {
                str(r["argument_id"]): dict(r)
                for r in conn.execute("SELECT * FROM argument_stats").fetchall()
            }
        return last_session, q_stats, c_stats, a_stats

    def get_overall_summary(self, max_errors_to_pass: int = 3) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_sessions,
                    COALESCE(SUM(total_questions), 0) AS total_answers,
                    COALESCE(SUM(wrong_count), 0) AS total_wrong,
                    COALESCE(AVG(wrong_count), 0.0) AS avg_wrong,
                    COALESCE(SUM(CASE WHEN wrong_count <= ? THEN 1 ELSE 0 END), 0) AS passed_sessions
                FROM sessions
                """,
                (int(max_errors_to_pass),),
            ).fetchone()
            distinct_q = conn.execute("SELECT COUNT(*) AS c FROM question_stats").fetchone()
            recent = conn.execute(
                """
                SELECT anki_day, completed_at, total_questions, correct_count, wrong_count
                FROM sessions ORDER BY id DESC LIMIT 10
                """
            ).fetchall()

        return {
            "total_sessions": int(row["total_sessions"]),
            "total_answers": int(row["total_answers"]),
            "total_wrong": int(row["total_wrong"]),
            "avg_wrong": float(row["avg_wrong"]),
            "passed_sessions": int(row["passed_sessions"]),
            "distinct_questions_seen": int(distinct_q["c"]) if distinct_q else 0,
            "recent_sessions": [dict(r) for r in recent],
        }


def compute_topic_weakness(stat: Optional[Dict[str, Any]]) -> float:
    """Compute a [0..1] weakness score for a chapter or argument.

    Returns 0.0 if the user has never made a mistake on this topic.
    Uses a blend of recency-sensitive EMA and Laplace-smoothed historical error rate
    so recent mistakes ramp up priority quickly and recent mastery decays it smoothly.
    """
    if not stat:
        return 0.0
    times_seen = int(stat.get("times_seen", 0))
    times_wrong = int(stat.get("times_wrong", 0))
    if times_seen <= 0 or times_wrong <= 0:
        return 0.0
    ema = float(stat.get("ema_error", 0.15))
    smoothed_rate = (times_wrong + 0.5) / (times_seen + 3.0)
    return max(0.0, min(1.0, 0.65 * ema + 0.35 * smoothed_rate))


class AdaptiveTestGenerator:
    """Generates 30-question Patente B mock tests with topic-level adaptive weighting
    and strict per-question anti-repetition cooldowns.
    """

    def __init__(
        self,
        dataset: Dataset,
        store: StatsStore,
        config: Optional[Dict[str, Any]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.dataset = dataset
        self.store = store
        self.config = {**DEFAULT_CONFIG, **(config or {})}
        self.rng = rng or random.Random()

    def _weighted_choice(self, items: Sequence[Any], weights: Sequence[float]) -> Any:
        total = sum(weights)
        if total <= 0:
            return self.rng.choice(items)
        r = self.rng.random() * total
        acc = 0.0
        for item, w in zip(items, weights):
            acc += w
            if r <= acc:
                return item
        return items[-1]

    def _pick_question_from_pool(
        self,
        pool: Sequence[Question],
        used_ids: set[int],
        arg_counts: Dict[str, int],
        max_per_argument: int,
        last_session: int,
        q_stats: Dict[int, Dict[str, Any]],
        now_ts: float,
    ) -> Optional[Question]:
        cooldown_sessions = max(1, int(self.config["question_cooldown_sessions"]))
        cooldown_secs = max(0, int(self.config["question_cooldown_days"])) * 86400

        candidates = [
            q for q in pool
            if q.id not in used_ids and arg_counts.get(q.argument_id, 0) < max_per_argument
        ]
        if not candidates:
            # Relax argument cap if needed within the pool
            candidates = [q for q in pool if q.id not in used_ids]
        if not candidates:
            return None

        tier1_unseen: List[Question] = []
        tier2_cooled_wrong: List[Tuple[Question, float]] = []
        tier2_cooled_ok: List[Tuple[Question, float]] = []
        tier3_recent: List[Tuple[Question, int, int]] = []

        for q in candidates:
            st = q_stats.get(q.id)
            if not st or int(st.get("times_seen", 0)) == 0:
                tier1_unseen.append(q)
                continue

            sessions_ago = last_session - int(st.get("last_seen_session", 0))
            secs_ago = now_ts - float(st.get("last_seen_ts", 0))
            is_cooled = (sessions_ago >= cooldown_sessions) and (secs_ago >= cooldown_secs)

            if is_cooled:
                times_wrong = int(st.get("times_wrong", 0))
                streak = int(st.get("streak_correct", 0))
                if times_wrong > 0 and streak == 0:
                    tier2_cooled_wrong.append((q, 1.0 + 0.5 * min(times_wrong, 4)))
                else:
                    tier2_cooled_ok.append((q, 1.0 / (1.0 + streak)))
            else:
                tier3_recent.append((q, int(st.get("last_seen_session", 0)), int(st.get("last_seen_ts", 0))))

        # Prefer unseen questions strongly, while giving a small chance (20%) to revisit
        # a previously missed question ONLY once it is fully past cooldown.
        if tier1_unseen and tier2_cooled_wrong and self.rng.random() < 0.20:
            qs, ws = zip(*tier2_cooled_wrong)
            return self._weighted_choice(qs, ws)

        if tier1_unseen:
            return self.rng.choice(tier1_unseen)

        if tier2_cooled_wrong:
            qs, ws = zip(*tier2_cooled_wrong)
            return self._weighted_choice(qs, ws)

        if tier2_cooled_ok:
            qs, ws = zip(*tier2_cooled_ok)
            return self._weighted_choice(qs, ws)

        # Fallback: pick among the stalest questions in cooldown
        tier3_recent.sort(key=lambda item: (item[1], item[2]))
        stalest_slice = tier3_recent[: max(1, min(5, len(tier3_recent)))]
        return self.rng.choice(stalest_slice)[0]

    def _is_question_in_cooldown(
        self,
        q: Question,
        last_session: int,
        q_stats: Dict[int, Dict[str, Any]],
        now_ts: float,
    ) -> bool:
        st = q_stats.get(q.id)
        if not st or int(st.get("times_seen", 0)) == 0:
            return False
        cooldown_sessions = max(1, int(self.config["question_cooldown_sessions"]))
        cooldown_secs = max(0, int(self.config["question_cooldown_days"])) * 86400
        sessions_ago = last_session - int(st.get("last_seen_session", 0))
        secs_ago = now_ts - float(st.get("last_seen_ts", 0))
        return not ((sessions_ago >= cooldown_sessions) and (secs_ago >= cooldown_secs))

    def _pick_adaptive_question_in_chapter(
        self,
        chapter_id: int,
        used_ids: set[int],
        arg_counts: Dict[str, int],
        max_per_argument: int,
        last_session: int,
        q_stats: Dict[int, Dict[str, Any]],
        a_stats: Dict[str, Dict[str, Any]],
        now_ts: float,
    ) -> Optional[Question]:
        args = self.dataset.arguments_by_chapter.get(chapter_id, [])
        if not args:
            return None

        # Score sub-arguments within the chapter so missed sub-topics are prioritized,
        # but only consider sub-arguments that still have non-cooldown questions available.
        eligible_args: List[str] = []
        arg_weights: List[float] = []
        for arg_id in args:
            if arg_counts.get(arg_id, 0) >= max_per_argument:
                continue
            fresh_pool = [
                q for q in self.dataset.questions_by_argument.get(arg_id, [])
                if q.id not in used_ids
                and not self._is_question_in_cooldown(q, last_session, q_stats, now_ts)
            ]
            if not fresh_pool:
                continue
            w_score = compute_topic_weakness(a_stats.get(arg_id))
            if w_score > 0.0:
                weight = 1.0 + 7.0 * (w_score ** 1.4)
            else:
                # Keep some exploration across sibling sub-topics of the weak chapter
                weight = 0.25
            eligible_args.append(arg_id)
            arg_weights.append(weight)

        if eligible_args:
            chosen_arg = self._weighted_choice(eligible_args, arg_weights)
            q = self._pick_question_from_pool(
                self.dataset.questions_by_argument[chosen_arg],
                used_ids,
                arg_counts,
                max_per_argument,
                last_session,
                q_stats,
                now_ts,
            )
            if q is not None:
                return q

        return self._pick_question_from_pool(
            self.dataset.questions_by_chapter.get(chapter_id, []),
            used_ids,
            arg_counts,
            max_per_argument,
            last_session,
            q_stats,
            now_ts,
        )

    def generate(self, now_ts: Optional[float] = None) -> List[Question]:
        now = time.time() if now_ts is None else now_ts
        total_questions = max(1, int(self.config["questions_per_test"]))
        adaptive_ratio = max(0.0, min(0.8, float(self.config["adaptive_ratio"])))
        max_per_chapter = max(1, int(self.config["max_per_chapter"]))
        max_per_argument = max(1, int(self.config["max_per_argument"]))

        last_session, q_stats, c_stats, a_stats = self.store.load_all_stats()

        all_chapters = sorted(self.dataset.questions_by_chapter.keys())
        chapter_weakness: Dict[int, float] = {
            ch: compute_topic_weakness(c_stats.get(ch)) for ch in all_chapters
        }

        # Boost chapter weakness if it contains specific very weak sub-arguments
        for ch in all_chapters:
            sub_weaknesses = [
                compute_topic_weakness(a_stats.get(arg_id))
                for arg_id in self.dataset.arguments_by_chapter.get(ch, [])
            ]
            if sub_weaknesses:
                top_sub = max(sub_weaknesses)
                chapter_weakness[ch] = max(chapter_weakness[ch], 0.7 * top_sub)

        weak_chapters = {ch: w for ch, w in chapter_weakness.items() if w >= 0.08}
        max_adaptive_slots = int(round(total_questions * adaptive_ratio))

        if weak_chapters and max_adaptive_slots > 0:
            weakness_signal = sum(weak_chapters.values())
            # Scale smoothly from 2 up to max_adaptive_slots based on accumulated weakness
            adaptive_slots = min(
                max_adaptive_slots,
                max(2, int(round(weakness_signal * 8.0))),
            )
        else:
            adaptive_slots = 0

        selected: List[Question] = []
        used_ids: set[int] = set()
        chapter_counts: Dict[int, int] = {}
        arg_counts: Dict[str, int] = {}

        def add_question(q: Question) -> None:
            selected.append(q)
            used_ids.add(q.id)
            chapter_counts[q.chapter_id] = chapter_counts.get(q.chapter_id, 0) + 1
            arg_counts[q.argument_id] = arg_counts.get(q.argument_id, 0) + 1

        # Phase 1: Adaptive topic-focused slots (weighted toward weak chapters & sub-arguments)
        for _ in range(adaptive_slots):
            avail_weak = [
                ch for ch in weak_chapters
                if chapter_counts.get(ch, 0) < max_per_chapter
            ]
            if not avail_weak:
                break
            # Slightly damp weight for chapters already picked multiple times in this test
            weights = [
                (weak_chapters[ch] ** 1.5) / (1.0 + 0.45 * chapter_counts.get(ch, 0))
                for ch in avail_weak
            ]
            chosen_ch = self._weighted_choice(avail_weak, weights)
            q = self._pick_adaptive_question_in_chapter(
                chosen_ch,
                used_ids,
                arg_counts,
                max_per_argument,
                last_session,
                q_stats,
                a_stats,
                now,
            )
            if q is not None:
                add_question(q)

        # Phase 2: Balanced coverage across remaining chapters (exam-like breadth)
        remaining_slots = total_questions - len(selected)
        if remaining_slots > 0:
            uncovered = [ch for ch in all_chapters if chapter_counts.get(ch, 0) == 0]
            # Order/weight uncovered chapters: favor high-weight and less-recently-seen chapters
            high_set = set(self.dataset.high_weight_chapters)
            uncovered_weights = []
            for ch in uncovered:
                cst = c_stats.get(ch)
                sessions_ago = (
                    (last_session - int(cst["last_seen_session"]))
                    if cst
                    else (last_session + 5)
                )
                recency_factor = 1.0 + 0.15 * min(sessions_ago, 10)
                hw_factor = 1.35 if ch in high_set else 1.0
                uncovered_weights.append(recency_factor * hw_factor)

            while remaining_slots > 0 and uncovered:
                idx = self._weighted_choice(list(range(len(uncovered))), uncovered_weights)
                ch = uncovered.pop(idx)
                uncovered_weights.pop(idx)
                q = self._pick_question_from_pool(
                    self.dataset.questions_by_chapter.get(ch, []),
                    used_ids,
                    arg_counts,
                    max_per_argument,
                    last_session,
                    q_stats,
                    now,
                )
                if q is not None:
                    add_question(q)
                    remaining_slots -= 1

        # Phase 3: Fill any leftover slots (e.g., first test with 0 errors: 25 core + 5 high-weight)
        high_chapters = [
            ch for ch in self.dataset.high_weight_chapters if ch in self.dataset.questions_by_chapter
        ]
        fallback_chapters = high_chapters or all_chapters
        guard = 0
        while len(selected) < total_questions and guard < total_questions * 5:
            guard += 1
            avail = [ch for ch in fallback_chapters if chapter_counts.get(ch, 0) < max_per_chapter]
            if not avail:
                avail = [ch for ch in all_chapters if chapter_counts.get(ch, 0) < max_per_chapter]
            if not avail:
                avail = all_chapters
            weights = [
                1.0 + 3.0 * chapter_weakness.get(ch, 0.0) for ch in avail
            ]
            ch = self._weighted_choice(avail, weights)
            q = self._pick_question_from_pool(
                self.dataset.questions_by_chapter.get(ch, []),
                used_ids,
                arg_counts,
                max_per_argument,
                last_session,
                q_stats,
                now,
            )
            if q is not None:
                add_question(q)

        self.rng.shuffle(selected)
        return selected

    def get_chapter_analytics(self) -> List[Dict[str, Any]]:
        """Return per-chapter stats sorted by weakness (worst first) for the stats dialog."""
        _, _, c_stats, a_stats = self.store.load_all_stats()
        rows: List[Dict[str, Any]] = []
        for ch_id in sorted(self.dataset.chapters.keys()):
            st = c_stats.get(ch_id)
            seen = int(st["times_seen"]) if st else 0
            wrong = int(st["times_wrong"]) if st else 0
            err_pct = (wrong / seen * 100.0) if seen > 0 else 0.0
            weakness = compute_topic_weakness(st)
            sub_weak = [
                compute_topic_weakness(a_stats.get(aid))
                for aid in self.dataset.arguments_by_chapter.get(ch_id, [])
            ]
            if sub_weak:
                weakness = max(weakness, 0.7 * max(sub_weak))
            rows.append(
                {
                    "chapter_id": ch_id,
                    "name": self.dataset.chapter_name(ch_id),
                    "times_seen": seen,
                    "times_wrong": wrong,
                    "error_pct": err_pct,
                    "weakness": weakness,
                }
            )
        rows.sort(key=lambda r: (-r["weakness"], -r["times_wrong"], r["chapter_id"]))
        return rows
