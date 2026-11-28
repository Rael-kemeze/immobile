#!/usr/bin/env python3
"""IMMOBILE - prepare le dossier a deployer sur Vercel (serveur du site + API de l'application).

Depuis la racine du projet :   python3 preparer_vercel.py
Cree le dossier ../immobile_vercel (rien n'est modifie ni supprime dans le projet).
"""
import shutil, sys
from pathlib import Path

ROOT = Path.cwd()
OUT = Path(sys.argv[sys.argv.index("--sortie") + 1]).resolve() if "--sortie" in sys.argv else ROOT.parent / "immobile_vercel"

APP_PY = '''"""Point d'entree Vercel : expose l'objet Flask `app`."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("FLET_APP_STORAGE_DATA", "/tmp")      # seul dossier inscriptible sur Vercel

from webapp.app import app  # noqa: E402,F401
'''
REQ = """flask>=3.0
python-dotenv==1.0.1
supabase==2.9.1
cloudinary
Pillow
"""
VERCEL_JSON = """{
  "$schema": "https://openapi.vercel.sh/vercel.json",
  "functions": {
    "app.py": { "maxDuration": 60 }
  }
}
"""
README = """IMMOBILE sur Vercel
===================
1. Variables d'environnement (Vercel > Project > Settings > Environment Variables, environnement Production) :
     SUPABASE_URL, SUPABASE_KEY (cle service_role), CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY,
     CLOUDINARY_API_SECRET, CLOUDINARY_FOLDER=immobile, WEB_SECRET_KEY (longue chaine aleatoire),
     COOKIE_SECURE=1, APK_URL=/downloads/IMMOBILE.apk
2. Deploiement avec la ligne de commande :
     npm install -g vercel
     vercel login
     cd ~/Telechargements/immo/immobile_vercel
     vercel --prod
3. Vercel affiche l'adresse https://xxxx.vercel.app : c'est le site ET l'API.
4. Region : si votre projet Supabase est en Europe, ajoutez  "regions": ["cdg1"]  dans vercel.json.
"""


def main():
    wa, sv = ROOT / "webapp", ROOT / "services"
    for need in (wa / "app.py", wa / "api.py", sv / "db_direct.py", sv / "config.py"):
        if not need.exists():
            print(f"ERREUR : {need.relative_to(ROOT)} introuvable. Lancez ce script depuis la racine du projet,\n"
                  "apres avoir applique la securisation (appliquer_securisation.py).")
            sys.exit(1)
    if "services.db_direct" not in (wa / "app.py").read_text(encoding="utf-8"):
        print("ERREUR : webapp/app.py n'utilise pas services.db_direct : appliquez d'abord appliquer_securisation.py."); sys.exit(1)
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", "downloads", "run.py", ".sauvegarde_*")
    (OUT / "services").mkdir()
    for n in ("__init__.py", "config.py", "db_direct.py"):
        shutil.copy2(sv / n, OUT / "services" / n)
    shutil.copytree(wa, OUT / "webapp", ignore=ign)
    # fichiers statiques : Vercel les sert depuis public/
    if (wa / "static").is_dir():
        shutil.copytree(wa / "static", OUT / "public" / "static")
    apks = sorted((wa / "downloads").glob("*.apk"), key=lambda p: p.stat().st_mtime, reverse=True) if (wa / "downloads").is_dir() else []
    if apks:
        (OUT / "public" / "downloads").mkdir(parents=True, exist_ok=True)
        shutil.copy2(apks[0], OUT / "public" / "downloads" / "IMMOBILE.apk")
    (OUT / "app.py").write_text(APP_PY, encoding="utf-8")
    (OUT / "requirements.txt").write_text(REQ, encoding="utf-8")
    (OUT / "vercel.json").write_text(VERCEL_JSON, encoding="utf-8")
    (OUT / "LISEZMOI_VERCEL.txt").write_text(README, encoding="utf-8")
    (OUT / ".gitignore").write_text(".env\n__pycache__/\n.vercel\n", encoding="utf-8")
    print(f"Dossier pret : {OUT}")
    print("APK inclus   :", apks[0].name if apks else "aucun (mettez-le dans webapp/downloads/ puis relancez, ou definissez APK_URL)")
    print("Suite        : voir LISEZMOI_VERCEL.txt dans ce dossier")


if __name__ == "__main__":
    main()
