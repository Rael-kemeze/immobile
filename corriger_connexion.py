#!/usr/bin/env python3
"""IMMOBILE mobile : corrige la FERMETURE de l'application juste apres "Connexion en cours...".
A lancer a la RACINE du projet mobile (main.py + services/), avec loading.py (v2) a cote du script :
    python3 corriger_connexion.py            applique
    python3 corriger_connexion.py --annuler  restaure
Corrige deux causes possibles :
  1. le voile / le trait envoyait une mise a jour de l'ecran PENDANT le changement d'ecran (pile d'ecrans vide) ;
  2. un retrait d'ecran automatique etait pris pour un appui sur Retour -> l'application s'arretait.
"""
import os, shutil, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
if "--annuler" in sys.argv:
    b = sorted(d for d in os.listdir(".") if d.startswith(".sauvegarde_connexion_"))
    if not b: sys.exit("Aucune sauvegarde.")
    shutil.copy2(os.path.join(b[-1], "main.py"), "main.py")
    shutil.copy2(os.path.join(b[-1], "loading.py"), os.path.join("services", "loading.py"))
    sys.exit("OK : restaure depuis " + b[-1])
if not os.path.isfile("main.py") or not os.path.isfile(os.path.join("services", "loading.py")):
    sys.exit("ERREUR : lancez depuis la racine du projet mobile ; appliquez d'abord appliquer_chargement.py.")
src = os.path.join(HERE, "loading.py")
if not os.path.isfile(src): sys.exit("ERREUR : loading.py (v2) introuvable a cote du script.")
with open("main.py", encoding="utf-8", newline="") as f: raw = f.read()
crlf = "\r\n" in raw; t = raw.replace("\r\n", "\n")
if "NAV_LOCK" in t: sys.exit("Deja applique : rien a faire.")
E = [
 ("        _loading.start(page)\n        try:\n            route_change(e)\n        except Exception:\n            show_error(page)\n        finally:\n            _loading.done(page)\n",
  "        _loading.start(page)\n        try:\n            with _loading.NAV_LOCK:\n                route_change(e)\n        except Exception:\n            show_error(page)\n        finally:\n            _loading.mark_nav()\n            _loading.done(page)\n"),
 ("    def view_pop(e):\n",
  "    def view_pop(e):\n        if _loading.recent_nav(1.5):\n            print(\"[NAV] view_pop ignore (changement d'ecran en cours)\")\n            return\n"),
]
err = [" - %d x « %s »" % (t.count(o), o.strip()[:50]) for o, n in E if t.count(o) != 1]
if err: sys.exit("ECHEC, rien modifie :\n" + "\n".join(err) + "\n(avez-vous applique appliquer_chargement.py ?)")
bk = ".sauvegarde_connexion_" + time.strftime("%Y%m%d_%H%M%S"); i = 1
while os.path.exists(bk): i += 1; bk += "_%d" % i
os.makedirs(bk)
shutil.copy2("main.py", os.path.join(bk, "main.py")); shutil.copy2(os.path.join("services", "loading.py"), os.path.join(bk, "loading.py"))
shutil.copy2(src, os.path.join("services", "loading.py"))
for o, n in E: t = t.replace(o, n, 1)
with open("main.py", "w", encoding="utf-8", newline="") as f: f.write(t.replace("\n", "\r\n") if crlf else t)
print("OK : correctif applique (sauvegarde %s)." % bk)
print("Reconstruisez l'APK : ARCH=\"arm64-v8a\" bash build_apk.sh")
