"""Fenetre 'Annonce publiee' : lien de l'annonce, copier, partager sur WhatsApp. (components/share_dialog.py)"""
from __future__ import annotations

import urllib.parse

import flet as ft

try:
    _I = ft.Icons
except Exception:  # anciennes versions de Flet
    _I = ft.icons


def _base_url() -> str:
    try:
        from services.db import _api_url
        return _api_url()
    except Exception:
        return ""


def listing_url(bien_id) -> str:
    base = _base_url()
    return f"{base}/annonce/{bien_id}" if base and bien_id else ""


def share_text(bien: dict, url: str) -> str:
    titre = (bien or {}).get("titre") or "Annonce"
    return f"Regarde cette annonce sur IMMOBILE : {titre}\n{url}"


def _open(page, dlg) -> None:
    try:
        page.open(dlg)
        dlg._via_open = True
        return
    except Exception:
        pass
    page.overlay.append(dlg)
    dlg.open = True
    page.update()


def _close(page, dlg) -> None:
    if getattr(dlg, "_via_open", False):
        try:
            page.close(dlg)
            return
        except Exception:
            pass
    dlg.open = False
    page.update()


def show_published_dialog(page, bien, on_close=None) -> bool:
    """Affiche la fenetre. Renvoie False si l'adresse du serveur n'est pas configuree (rien n'est affiche)."""
    bien = bien or {}
    url = listing_url(bien.get("id"))
    if not url:
        return False
    pending = not bien.get("is_active", True)

    def copy(_=None):
        try:
            page.set_clipboard(url)
            page.snack_bar = ft.SnackBar(content=ft.Text("Lien copié"))
            page.snack_bar.open = True
            page.update()
        except Exception:
            pass

    def whatsapp(_=None):
        page.launch_url("https://wa.me/?text=" + urllib.parse.quote(share_text(bien, url)))

    def close(_=None):
        _close(page, dlg)
        if on_close:
            on_close()

    lines = [
        ft.Text("Voici le lien de votre annonce :", size=13),
        ft.TextField(value=url, read_only=True, dense=True, text_size=12),
    ]
    if pending:
        lines.append(ft.Text("Il fonctionnera pour tout le monde dès que l'annonce sera approuvée.", size=12, italic=True))
    lines.append(ft.Row([
        ft.OutlinedButton("Copier le lien", icon=_I.CONTENT_COPY, on_click=copy),
        ft.ElevatedButton("WhatsApp", icon=_I.CHAT, on_click=whatsapp, bgcolor="#25D366", color="#FFFFFF"),
    ], wrap=True, spacing=8))
    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Text("Annonce envoyée" if pending else "Annonce publiée"),
        content=ft.Column(lines, tight=True, spacing=10, width=320),
        actions=[ft.TextButton("Fermer", on_click=close)],
    )
    _open(page, dlg)
    return True
