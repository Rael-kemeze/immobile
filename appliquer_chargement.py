#!/usr/bin/env python3
"""IMMOBILE mobile : trait de chargement orange (changement d'onglet) + voile "Connexion en cours...".
A lancer depuis la RACINE du projet mobile (celle qui contient main.py) avec services/loading.py a cote :
    python3 appliquer_chargement.py            applique
    python3 appliquer_chargement.py --annuler  restaure
"""
import os, shutil, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ["main.py"]
if "--annuler" in sys.argv:
    b = sorted(d for d in os.listdir(".") if d.startswith(".sauvegarde_chargement_"))
    if not b: sys.exit("Aucune sauvegarde.")
    shutil.copy2(os.path.join(b[-1], "main.py"), "main.py")
    if os.path.exists(os.path.join(b[-1], "NOLOADING")):
        try: os.remove("services/loading.py")
        except OSError: pass
    sys.exit("OK : restaure depuis " + b[-1])
if not os.path.isfile("main.py") or not os.path.isdir("services"):
    sys.exit("ERREUR : lancez ce script depuis la racine du projet mobile (main.py + services/).")
src = os.path.join(HERE, "services", "loading.py")
if not os.path.isfile(src):
    src = os.path.join(HERE, "loading.py")
if not os.path.isfile(src):
    sys.exit("ERREUR : loading.py introuvable a cote du script (services/loading.py).")
with open("main.py", encoding="utf-8", newline="") as f: raw = f.read()
crlf = "\r\n" in raw; t = raw.replace("\r\n", "\n")
if "_loading." in t:
    sys.exit("Deja applique : rien a faire.")
E = [
 ("from services.visitor import SessionFactory as _SessionClass\n",
  "from services.visitor import SessionFactory as _SessionClass\nfrom services import loading as _loading\n"),
 ("    init_lang(page)\n", "    init_lang(page)\n    _loading.install(page)\n"),
 ("        try:\n            route_change(e)\n        except Exception:\n            show_error(page)\n",
  "        _loading.start(page)\n        try:\n            route_change(e)\n        except Exception:\n            show_error(page)\n        finally:\n            _loading.done(page)\n"),
]
err = [" - %d x « %s »" % (t.count(o), o.strip()[:50]) for o, n in E if t.count(o) != 1]
if err: sys.exit("ECHEC, rien modifie (votre main.py differe de ma version) :\n" + "\n".join(err))
bk = ".sauvegarde_chargement_" + time.strftime("%Y%m%d_%H%M%S"); i = 1
while os.path.exists(bk): i += 1; bk += "_%d" % i
os.makedirs(bk); shutil.copy2("main.py", os.path.join(bk, "main.py"))
dst = os.path.join("services", "loading.py")
if os.path.exists(dst):
    shutil.copy2(dst, os.path.join(bk, "loading.py.old"))
else:
    open(os.path.join(bk, "NOLOADING"), "w").close()
shutil.copy2(src, dst)
for o, n in E: t = t.replace(o, n, 1)
with open("main.py", "w", encoding="utf-8", newline="") as f: f.write(t.replace("\n", "\r\n") if crlf else t)
print("OK : trait de chargement orange + voile de connexion installes (sauvegarde %s)." % bk)
print("Reconstruisez l'APK : ARCH=\"arm64-v8a\" bash build_apk.sh")
