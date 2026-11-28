#!/usr/bin/env python3
"""IMMOBILE mobile : affiche la date de publication dans les details d'un bien.
Exemple : « Publié le 12 novembre 2025 · il y a 3 jours » (sous la localisation).
A lancer depuis la RACINE du projet mobile (celle qui contient main.py et views/) :
    python3 appliquer_date.py            applique
    python3 appliquer_date.py --annuler  restaure
"""
import os, shutil, sys, time
F = "views/detail_view.py"
if "--annuler" in sys.argv:
    b = sorted(d for d in os.listdir(".") if d.startswith(".sauvegarde_date_"))
    if not b: sys.exit("Aucune sauvegarde.")
    shutil.copy2(os.path.join(b[-1], "detail_view.py"), F)
    sys.exit("OK : restaure depuis " + b[-1])
if not os.path.isfile(F): sys.exit("ERREUR : %s introuvable. Lancez depuis la racine du projet mobile." % F)
with open(F, encoding="utf-8", newline="") as f: raw = f.read()
crlf = "\r\n" in raw; t = raw.replace("\r\n", "\n")
if "_date_row" in t: sys.exit("Deja applique : rien a faire.")

HELPER = '''_MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
            "septembre", "octobre", "novembre", "décembre"]


def _parse_created(raw):
    """created_at (ISO, avec ou sans fuseau) -> datetime avec fuseau, ou None."""
    import re
    from datetime import datetime, timezone
    if not raw:
        return None
    s = re.sub(r"(\\.\\d{6})\\d+", r"\\1", str(raw).strip().replace("Z", "+00:00").replace(" ", "T", 1))
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        try:
            d = datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _ago_fr(d) -> str:
    from datetime import datetime, timezone
    secs = int((datetime.now(timezone.utc) - d).total_seconds())
    if secs < 60:
        return "à l'instant"
    if secs < 3600:
        return f"il y a {secs // 60} min"
    if secs < 86400:
        return f"il y a {secs // 3600} h"
    days = secs // 86400
    if days == 1:
        return "hier"
    if days < 30:
        return f"il y a {days} jours"
    if days < 365:
        return f"il y a {days // 30} mois"
    years = days // 365
    return f"il y a {years} an" + ("s" if years > 1 else "")


def _date_row(bien):
    """Ligne « Publié le 12 novembre 2025 · il y a 3 jours » (vide si pas de date)."""
    d = _parse_created(bien.get("created_at"))
    if d is None:
        return ft.Container()
    try:
        local = d.astimezone()
    except Exception:
        local = d
    icon = getattr(FT_ICONS, "CALENDAR_TODAY_OUTLINED", None) or getattr(FT_ICONS, "SCHEDULE", None)
    label = f"Publié le {local.day} {_MOIS_FR[local.month - 1]} {local.year} · {_ago_fr(d)}"
    return ft.Row(spacing=6, controls=[
        ft.Icon(icon, size=16, color=COLORS["muted"]),
        ft.Text(label, size=12, color=COLORS["muted"]),
    ])


def detail_view(page: ft.Page, bien_id: str) -> ft.View:
'''
E = [("def detail_view(page: ft.Page, bien_id: str) -> ft.View:\n", HELPER),
     ("            location_row,\n        ]))", "            location_row,\n            _date_row(bien),\n        ]))")]
err = [" - %d x « %s »" % (t.count(o), o.strip()[:50]) for o, n in E if t.count(o) != 1]
if err: sys.exit("ECHEC, rien modifie (votre fichier differe de ma version) :\n" + "\n".join(err))
bk = ".sauvegarde_date_" + time.strftime("%Y%m%d_%H%M%S"); i = 1
while os.path.exists(bk): i += 1; bk += "_%d" % i
os.makedirs(bk); shutil.copy2(F, os.path.join(bk, "detail_view.py"))
for o, n in E: t = t.replace(o, n, 1)
with open(F, "w", encoding="utf-8", newline="") as f: f.write(t.replace("\n", "\r\n") if crlf else t)
print("OK : date de publication ajoutee (sauvegarde %s)." % bk)
