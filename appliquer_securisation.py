#!/usr/bin/env python3
"""IMMOBILE - securisation : l'application mobile passe par le serveur (plus de cle Supabase dans l'APK).

Usage (depuis la RACINE du projet, la ou se trouvent main.py et services/) :

    python3 appliquer_securisation.py --url https://votre-serveur.exemple.com
    python3 appliquer_securisation.py --annuler          # revient en arriere

Ce que fait le script (avec sauvegarde automatique) :
  1. services/db.py  ->  copie sauvegardee en services/db_direct.py (utilisee SEULEMENT par le serveur)
  2. services/db.py  ->  remplace par la version "client du serveur" (sans aucune cle)
  3. webapp/api.py   ->  ajoute l'API securisee et la branche dans webapp/app.py
  4. services/api_config.py -> adresse du serveur utilisee par l'application
  5. pyproject.toml  ->  exclut webapp/ et db_direct.py de l'APK, ajoute certifi
  6. .github/workflows/*.yml -> l'APK n'embarque plus les cles Supabase / Cloudinary
  7. .gitignore
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAYLOAD = HERE / "payload"
ROOT = Path.cwd()
MARK = "IMMOBILE_REMOTE_DB"
BACKUP_PREFIX = ".sauvegarde_avant_securisation_"


def say(msg=""):
    print(msg)


def die(msg):
    print(f"\nERREUR : {msg}\nRien n'a ete modifie." if not STATE["touched"] else f"\nERREUR : {msg}")
    sys.exit(1)


STATE = {"touched": False, "backup": None, "manifest": {"restore": [], "created": []}}


def backup_file(path: Path):
    if not path.exists():
        return
    rel = path.relative_to(ROOT)
    dest = STATE["backup"] / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        shutil.copy2(path, dest)
        STATE["manifest"]["restore"].append(str(rel))


def write(path: Path, text: str):
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return                                     # deja a jour
    STATE["touched"] = True
    if path.exists():
        backup_file(path)
    else:
        STATE["manifest"]["created"].append(str(path.relative_to(ROOT)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def rollback():
    backups = sorted(p for p in ROOT.glob(BACKUP_PREFIX + "*") if p.is_dir())
    if not backups:
        die("aucune sauvegarde trouvee.")
    b = backups[-1]
    man = json.loads((b / "manifest.json").read_text(encoding="utf-8"))
    for rel in man["restore"]:
        shutil.copy2(b / rel, ROOT / rel)
        say(f"  restaure : {rel}")
    for rel in man["created"]:
        p = ROOT / rel
        if p.exists():
            p.unlink()
            say(f"  supprime : {rel}")
    say(f"\nRetour en arriere termine (sauvegarde utilisee : {b.name}).")


# ------------------------------------------------------------------ modifications de texte
def patch_app_py(text: str):
    """webapp/app.py : utilise db_direct, branche l'API, saute la verification CSRF pour /api/."""
    out = text
    if "services.db_direct" not in out:
        new = out.replace("from services.db import ", "from services.db_direct import ", 1)
        if new == out:
            return None, "ligne 'from services.db import ...' introuvable dans webapp/app.py"
        out = new
    if 'request.path.startswith("/api/")' not in out:
        new = out.replace("def _before():\n    g.user = None\n",
                          'def _before():\n    g.user = None\n    if request.path.startswith("/api/"):\n        return          # API mobile : jeton, pas de cookie\n', 1)
        if new == out:
            return None, "fonction _before() introuvable dans webapp/app.py"
        out = new
    if "init_api(app)" not in out:
        anchor = 'if db.mode != "supabase":\n    print("[WEB] ATTENTION : mode LOCAL'
        i = out.find(anchor)
        if i < 0:
            return None, "bloc 'mode LOCAL' introuvable dans webapp/app.py"
        j = out.find("\n", out.find("\n", i) + 1)          # fin de la ligne print
        block = ('\n\nfrom webapp.api import init_api  # noqa: E402  (API securisee pour l\'application mobile)\n'
                 'init_api(app)\n')
        out = out[:j] + block + out[j:]
    return out, None


def patch_pyproject(text: str):
    out = text

    def add_items(src, key, items):
        m = re.search(rf"({key}\s*=\s*\[)(.*?)(\])", src, re.S)
        if not m:
            return src, False
        body = m.group(2)
        add = [it for it in items if f'"{it}"' not in body]
        if not add:
            return src, True
        stripped = body.rstrip()
        sep = "" if stripped.endswith(",") or not stripped.strip() else ","
        new_body = stripped + sep + "".join(f' "{it}",' for it in add) + "\n"
        return src[:m.start(2)] + new_body + src[m.end(2):], True

    out, ok1 = add_items(out, "exclude", ["webapp", "services/db_direct.py"])
    out, ok2 = add_items(out, "dependencies", ["certifi"])
    return out, (ok1, ok2)


STEP_NEW = """- name: Configurer l'adresse du serveur
  env:
    API_URL: ${{ secrets.API_URL }}
  run: |
    python3 - <<'PY'
    import os
    url = os.environ.get("API_URL", "").strip()
    if url:
        if not url.startswith("https://"):
            raise SystemExit("ERREUR : le secret GitHub API_URL doit commencer par https://")
        with open("services/api_config.py", "w", encoding="utf-8") as f:
            f.write("API_URL = " + repr(url) + "\\n")
        print("OK : services/api_config.py genere")
    elif os.path.exists("services/api_config.py"):
        print("OK : services/api_config.py du depot utilise")
    else:
        raise SystemExit("ERREUR : ajoutez le secret GitHub API_URL (adresse https du serveur)")
    PY
"""


def patch_workflow(text: str):
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if re.match(r"\s*-\s*name:\s*Create secrets", l)), None)
    out = text
    if start is not None:
        indent = len(lines[start]) - len(lines[start].lstrip())
        end = next((i for i in range(start + 1, len(lines))
                    if len(lines[i]) - len(lines[i].lstrip()) == indent and lines[i].lstrip().startswith("- name:")), None)
        if end is None:
            return None, "fin de l'etape 'Create secrets' introuvable"
        pad = " " * indent
        new_step = [pad + l if l else l for l in STEP_NEW.rstrip("\n").split("\n")]
        lines[start:end] = new_step
        out = "\n".join(lines)
    elif "Configurer l'adresse du serveur" not in out:
        return None, "etape 'Create secrets' introuvable"
    if "services/db_direct.py" not in out:
        new = re.sub(r"rm -rf (source )", r"rm -rf webapp services/db_direct.py \1", out, count=1)
        if new == out:
            return None, "commande 'rm -rf source ...' introuvable (etape Nettoyer le projet)"
        out = new
    return out, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", help="adresse https du serveur (ex. https://immobile.exemple.com)")
    ap.add_argument("--annuler", action="store_true", help="revient a l'etat precedent")
    args = ap.parse_args()

    if not (ROOT / "services").is_dir() or not (ROOT / "main.py").exists():
        die("lancez ce script depuis la racine du projet (dossier contenant main.py et services/).")
    if args.annuler:
        rollback()
        return
    if not PAYLOAD.is_dir():
        die("dossier 'payload' introuvable a cote du script.")

    db_py = ROOT / "services" / "db.py"
    direct = ROOT / "services" / "db_direct.py"
    if not db_py.exists():
        die("services/db.py introuvable.")
    already = MARK in db_py.read_text(encoding="utf-8", errors="ignore")
    if not already and direct.exists():
        die("services/db_direct.py existe deja alors que services/db.py est l'ancien : verifiez a la main.")

    webapp = ROOT / "webapp"
    app_py = webapp / "app.py"
    if not app_py.exists():
        die("webapp/app.py introuvable : copiez d'abord le dossier webapp/ dans le projet.")

    # ---- verifier TOUT avant de modifier quoi que ce soit
    new_app, err = patch_app_py(app_py.read_text(encoding="utf-8"))
    if err:
        die(err)
    pyproj = ROOT / "pyproject.toml"
    new_pyproj = None
    if pyproj.exists():
        new_pyproj, flags = patch_pyproject(pyproj.read_text(encoding="utf-8"))
    wf_changes = []
    wf_dir = ROOT / ".github" / "workflows"
    wf_warn = []
    for wf in sorted(wf_dir.glob("*.y*ml")) if wf_dir.is_dir() else []:
        t = wf.read_text(encoding="utf-8")
        if "Create secrets" in t or "Configurer l'adresse du serveur" in t:
            new_wf, werr = patch_workflow(t)
            if werr:
                wf_warn.append(f"{wf.name} : {werr}")
            elif new_wf != t:
                wf_changes.append((wf, new_wf))

    # ---- appliquer
    stamp = time.strftime("%Y%m%d_%H%M%S")
    n = 0
    while (ROOT / f"{BACKUP_PREFIX}{stamp}{'_' + str(n) if n else ''}").exists():
        n += 1
    STATE["backup"] = ROOT / f"{BACKUP_PREFIX}{stamp}{'_' + str(n) if n else ''}"
    STATE["backup"].mkdir()
    say("Application de la securisation...")

    if not already:
        write(direct, db_py.read_text(encoding="utf-8"))
        say("  services/db_direct.py  : ancien db.py conserve (serveur uniquement)")
    write(db_py, (PAYLOAD / "db_remote.py").read_text(encoding="utf-8"))
    say("  services/db.py         : nouvelle version sans cle")
    write(webapp / "api.py", (PAYLOAD / "api.py").read_text(encoding="utf-8"))
    write(app_py, new_app)
    say("  webapp/api.py + app.py : API securisee branchee")

    cfg = ROOT / "services" / "api_config.py"
    if args.url:
        url = args.url.strip().rstrip("/")
        if not re.match(r"^https?://", url):
            die("l'adresse doit commencer par https://")
        write(cfg, f"API_URL = {url!r}\n")
        say(f"  services/api_config.py : {url}")
    elif not cfg.exists():
        write(cfg, 'API_URL = ""      # mettez ici l\'adresse https de votre serveur\n')
        say("  services/api_config.py : cree (adresse a renseigner)")

    if new_pyproj is not None and new_pyproj != pyproj.read_text(encoding="utf-8"):
        write(pyproj, new_pyproj)
        say("  pyproject.toml         : webapp et db_direct exclus de l'APK, certifi ajoute")
    for wf, txt in wf_changes:
        write(wf, txt)
        say(f"  .github/workflows/{wf.name} : l'APK n'embarque plus les cles Supabase/Cloudinary")

    gi = ROOT / ".gitignore"
    cur = gi.read_text(encoding="utf-8") if gi.exists() else ""
    add = [l for l in ("webapp/downloads/*.apk", BACKUP_PREFIX + "*/") if l not in cur]
    if add:
        write(gi, cur.rstrip("\n") + "\n" + "\n".join(add) + "\n")

    (STATE["backup"] / "manifest.json").write_text(json.dumps(STATE["manifest"]), encoding="utf-8")
    if not STATE["touched"]:
        shutil.rmtree(STATE["backup"], ignore_errors=True)
        say("\nRien a modifier : la securisation est deja appliquee et a jour.")
        return

    say("\nTERMINE. Sauvegarde : " + STATE["backup"].name)
    for w in wf_warn:
        say("ATTENTION workflow non modifie -> " + w)
    say("""
SUITE (voir LISEZMOI_SECURISATION.txt) :
  1. Sur le SERVEUR : variables SUPABASE_URL, SUPABASE_KEY (cle service_role), CLOUDINARY_*, WEB_SECRET_KEY
  2. Tester en local :  python webapp/run.py   puis   http://localhost:5000/api/v1/ping
  3. Heberger le serveur en HTTPS, puis relancer ce script avec --url https://...
  4. Supabase > SQL Editor : executer schema_rls.sql (active RLS sur toutes les tables)
  5. Reconstruire l'APK
""")


if __name__ == "__main__":
    main()
