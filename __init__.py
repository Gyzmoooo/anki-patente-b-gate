from __future__ import annotations

import os
from typing import Any, Dict, Optional

from aqt import mw
from aqt.main import AnkiQt
from aqt.qt import QAction, QMenu
from aqt.utils import showWarning, tooltip
from anki.hooks import wrap

from .engine import DEFAULT_CONFIG, Dataset, StatsStore, compute_anki_day
from .ui import QuizDialog, StatsDialog

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ADDON_DIR, "data")
DB_PATH = os.path.join(ADDON_DIR, "user_files", "stats.db")

_dataset_cache: Optional[Dataset] = None
_store_cache: Optional[StatsStore] = None
_gate_in_progress = False


def _get_config() -> Dict[str, Any]:
    raw = mw.addonManager.getConfig(__name__) if mw else None
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        cfg.update(raw)
    return cfg


def _get_rollover_hour(cfg: Dict[str, Any]) -> int:
    override = cfg.get("daily_rollover_hour")
    if override is not None:
        try:
            return max(0, min(23, int(override)))
        except (TypeError, ValueError):
            pass
    try:
        if mw and mw.col is not None:
            return max(0, min(23, int(mw.col.get_config("rollover", 4))))
    except Exception:
        pass
    return 4


def _get_dataset() -> Dataset:
    global _dataset_cache
    if _dataset_cache is None:
        _dataset_cache = Dataset(DATA_DIR)
    return _dataset_cache


def _get_store() -> StatsStore:
    global _store_cache
    if _store_cache is None:
        _store_cache = StatsStore(DB_PATH)
    return _store_cache


def open_quiz_dialog(is_daily_gate: bool = False) -> bool:
    global _gate_in_progress
    if _gate_in_progress:
        return False
    _gate_in_progress = True
    try:
        cfg = _get_config()
        dataset = _get_dataset()
        store = _get_store()
        today = compute_anki_day(rollover_hour=_get_rollover_hour(cfg))
        dlg = QuizDialog(
            dataset=dataset,
            store=store,
            config=cfg,
            anki_day=today,
            is_daily_gate=is_daily_gate,
            parent=mw,
        )
        dlg.exec()
        return dlg.completed or store.has_completed_day(today)
    except Exception as exc:
        showWarning(f"Errore nell'add-on Quiz Patente B:\n{exc}")
        # Do not permanently lock the user out of Anki if the addon fails unexpectedly
        return True
    finally:
        _gate_in_progress = False


def open_stats_dialog() -> None:
    try:
        cfg = _get_config()
        dataset = _get_dataset()
        store = _get_store()
        rollover = _get_rollover_hour(cfg)
        dlg = StatsDialog(
            dataset=dataset,
            store=store,
            config=cfg,
            rollover_hour=rollover,
            on_start_quiz=lambda: open_quiz_dialog(is_daily_gate=False),
            parent=mw,
        )
        dlg.exec()
    except Exception as exc:
        showWarning(f"Errore nell'apertura statistiche Quiz Patente B:\n{exc}")


def _around_move_to_state(self: AnkiQt, state: str, *args: Any, _old: Any) -> None:
    if state != "review" or _gate_in_progress:
        _old(self, state, *args)
        return

    cfg = _get_config()
    if not cfg.get("enabled", True):
        _old(self, state, *args)
        return

    try:
        store = _get_store()
        today = compute_anki_day(rollover_hour=_get_rollover_hour(cfg))
        if store.has_completed_day(today):
            _old(self, state, *args)
            return
    except Exception:
        _old(self, state, *args)
        return

    unlocked = open_quiz_dialog(is_daily_gate=True)
    if unlocked:
        _old(self, state, *args)
    else:
        tooltip(
            "Completa una scheda di Quiz Patente B per sbloccare le ripetizioni di oggi.",
            period=4000,
        )


def _setup_menu() -> None:
    if mw is None or getattr(mw, "_patente_b_gate_installed", False):
        return
    mw._patente_b_gate_installed = True

    menu = QMenu("Quiz Patente B", mw)
    act_quiz = QAction("Fai una scheda ora", mw)
    act_quiz.triggered.connect(lambda: open_quiz_dialog(is_daily_gate=False))
    menu.addAction(act_quiz)

    act_stats = QAction("Statistiche e argomenti deboli", mw)
    act_stats.triggered.connect(open_stats_dialog)
    menu.addAction(act_stats)

    mw.form.menuTools.addMenu(menu)


AnkiQt.moveToState = wrap(AnkiQt.moveToState, _around_move_to_state, "around")
_setup_menu()
