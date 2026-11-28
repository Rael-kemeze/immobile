"""Indicateurs de chargement : trait orange en haut (style Facebook) + voile "Connexion en cours...".

- start(page) / done(page)  : trait orange. Il demarre vite puis ralentit (6 s pour atteindre 90 %),
  et saute a 100 % puis s'efface des que l'ecran est pret. Appels imbriques autorises.
- busy(page, "message") / idle(page) : voile avec roue de chargement (connexion, creation de compte...).
- install(page) : branche le voile sur les appels reseau de connexion / inscription.
Aucune erreur ici ne doit jamais bloquer la navigation : tout est protege par try/except.
"""
from __future__ import annotations

import threading
import time

import flet as ft

try:
    from services.config import COLORS
    ORANGE = COLORS.get("accent", "#F2A900")
except Exception:  # pragma: no cover
    ORANGE = "#F2A900"

BAR_H = 4
SLOW_MS = 6000          # duree pour que le trait atteigne 90 % si le chargement traine
NAV_LOCK = threading.RLock()     # un seul verrou : navigation + indicateurs (evite d'envoyer une pile d'ecrans VIDE)
_lock = NAV_LOCK
_nav = {"t": 0.0}
_page_ref = {"p": None}
_bar_state = {"depth": 0, "bar": None, "gen": 0, "dirty": False}
_busy_state = {"depth": 0, "ov": None, "gen": 0, "label": None}


def mark_nav() -> None:
    _nav["t"] = time.time()


def recent_nav(seconds: float = 1.5) -> bool:
    """Vrai si une navigation vient d'avoir lieu (evite de prendre un retrait d'ecran automatique pour un appui sur Retour)."""
    return (time.time() - _nav["t"]) < seconds


def _upd(page, ctrl=None) -> None:
    """Met a jour l'ecran SANS jamais envoyer une pile d'ecrans vide (cela fermait l'application sous Android)."""
    try:
        if not page.views:
            return
    except Exception:
        return
    (ctrl if ctrl is not None else page).update()


def _width(page) -> float:
    cands = [getattr(page, "width", None), getattr(page, "window_width", None)]
    win = getattr(page, "window", None)
    cands.append(getattr(win, "width", None) if win else None)
    for w in cands:
        try:
            if w and float(w) > 50:
                return float(w)
        except (TypeError, ValueError):
            pass
    return 400.0


def _anim(ms, curve):
    return ft.Animation(ms, curve)


def _bar(page):
    bar = _bar_state["bar"]
    if bar is None:
        bar = ft.Container(left=0, top=0, height=BAR_H, width=0, opacity=0, bgcolor=ORANGE,
                           border_radius=ft.border_radius.only(top_right=3, bottom_right=3))
        _bar_state["bar"] = bar
    if bar not in page.overlay:
        page.overlay.append(bar)
        _upd(page)
    return bar


def _reset(bar):
    bar.animate = None
    bar.animate_opacity = None
    bar.width = 0
    bar.opacity = 0
    _upd(_page_ref["p"], bar)
    _bar_state["dirty"] = False


def start(page) -> None:
    try:
        with _lock:
            _page_ref["p"] = page
            _bar_state["depth"] += 1
            if _bar_state["depth"] > 1:
                return
            if str(getattr(page, "route", "") or "").startswith("/splash"):
                return
            _bar_state["gen"] += 1
            bar = _bar(page)
            if _bar_state["dirty"]:
                _reset(bar)
            bar.opacity = 1
            bar.animate = _anim(SLOW_MS, ft.AnimationCurve.DECELERATE)
            bar.width = _width(page) * 0.9
            _upd(page, bar)
    except Exception as exc:
        print(f"[LOADING] start : {exc}")


def done(page) -> None:
    try:
        with _lock:
            _bar_state["depth"] = max(0, _bar_state["depth"] - 1)
            if _bar_state["depth"] > 0:
                return
            bar = _bar_state["bar"]
            if bar is None or bar not in page.overlay or not bar.opacity:
                return
            _bar_state["gen"] += 1
            gen = _bar_state["gen"]
            bar.animate = _anim(180, ft.AnimationCurve.EASE_OUT)
            bar.width = _width(page)
            _upd(page, bar)
            _bar_state["dirty"] = True

        def _finish():
            try:
                time.sleep(0.2)
                if not _lock.acquire(timeout=30):
                    return
                try:
                    if _bar_state["gen"] != gen:
                        return
                    bar.animate_opacity = _anim(250, ft.AnimationCurve.EASE_OUT)
                    bar.opacity = 0
                    _upd(page, bar)
                finally:
                    _lock.release()
                time.sleep(0.3)
                if not _lock.acquire(timeout=30):
                    return
                try:
                    if _bar_state["gen"] == gen and _bar_state["dirty"]:
                        _reset(bar)
                finally:
                    _lock.release()
            except Exception as exc:
                print(f"[LOADING] fin : {exc}")

        threading.Thread(target=_finish, daemon=True).start()
    except Exception as exc:
        print(f"[LOADING] done : {exc}")


# ------------------------------------------------------------------ voile
def _overlay(label: str):
    return ft.Container(
        expand=True, bgcolor="#99000000", alignment=ft.alignment.center,
        content=ft.Container(
            bgcolor="#FFFFFF", border_radius=18, padding=ft.padding.symmetric(horizontal=26, vertical=20),
            content=ft.Column(tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=14, controls=[
                ft.ProgressRing(width=34, height=34, stroke_width=4, color=ORANGE),
                ft.Text(label, size=14, weight=ft.FontWeight.W_600)])))


def busy(page, label: str = "Chargement...") -> None:
    try:
        with _lock:
            _busy_state["depth"] += 1
            _busy_state["gen"] += 1
            if _busy_state["ov"] is None or _busy_state["ov"] not in page.overlay:
                _busy_state["ov"] = _overlay(label)
                page.overlay.append(_busy_state["ov"])
                _upd(page)
    except Exception as exc:
        print(f"[LOADING] busy : {exc}")


def idle(page) -> None:
    try:
        with _lock:
            _busy_state["depth"] = max(0, _busy_state["depth"] - 1)
            if _busy_state["depth"] > 0:
                return
            _busy_state["gen"] += 1
            gen = _busy_state["gen"]

        def _later():
            try:
                time.sleep(0.15)     # evite le clignotement entre deux appels reseau successifs
                if not _lock.acquire(timeout=30):   # attend la fin d'une navigation en cours
                    return
                try:
                    if _busy_state["gen"] != gen or _busy_state["depth"] > 0:
                        return
                    ov = _busy_state["ov"]
                    if ov is not None and ov in page.overlay:
                        page.overlay.remove(ov)
                        _upd(page)
                    _busy_state["ov"] = None
                finally:
                    _lock.release()
            except Exception as exc:
                print(f"[LOADING] idle : {exc}")

        threading.Thread(target=_later, daemon=True).start()
    except Exception as exc:
        print(f"[LOADING] idle : {exc}")


# ----------------------------------------------------- branchement sur la base
_WRAPPED = (("authenticate", "Connexion en cours..."), ("is_phone_taken", "Création du compte..."),
            ("get_user_by_username", "Création du compte..."), ("create_user", "Création du compte..."))


def _wrap(page, db, name: str, label: str) -> None:
    try:
        orig = getattr(db, name)
    except Exception:
        return
    if getattr(orig, "_loading_wrapped", False):
        return

    def wrapper(*a, **k):
        busy(page, label)
        try:
            return orig(*a, **k)
        finally:
            idle(page)

    wrapper._loading_wrapped = True
    try:
        setattr(db, name, wrapper)
    except Exception as exc:
        print(f"[LOADING] impossible de brancher {name} : {exc}")


def install(page) -> None:
    """Appele au demarrage. Le branchement sur la base se fait en arriere-plan (ne retarde pas le splash)."""
    def _bg():
        try:
            from services.db import db
            for name, label in _WRAPPED:
                _wrap(page, db, name, label)
        except Exception as exc:
            print(f"[LOADING] branchement base : {exc}")

    threading.Thread(target=_bg, daemon=True).start()
