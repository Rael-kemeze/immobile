#!/usr/bin/env bash
# =============================================================================
# appliquer_sortie.sh - IMMOBILE
#
# Corrige l'ECRAN BLANC apres avoir quitte l'application avec le bouton retour.
#
# Cause : Android ferme l'ecran mais laisse le processus de l'appli en vie, avec
#         Python a moitie arrete -> a la reouverture, plus aucune requete, ecran blanc
#         (vider le cache "tuait" le processus : c'est pour cela que cela reparait).
# Correctif (Android uniquement ; web, iPhone et PC ne changent pas) : quand on quitte
#         depuis l'ecran racine, l'appli s'arrete VRAIMENT -> la reouverture repart de zero.
#
# A lancer APRES appliquer_retour.sh.
#   bash appliquer_sortie.sh
#   bash appliquer_sortie.sh --annuler
# Ensuite :  ARCH="arm64-v8a" bash build_apk.sh
# =============================================================================
set -euo pipefail

if [ -t 1 ]; then C1=$'\033[1;36m'; C2=$'\033[1;32m'; C4=$'\033[1;31m'; C0=$'\033[0m'; else C1=; C2=; C4=; C0=; fi
say()  { printf '\n%s==> %s%s\n' "$C1" "$*" "$C0"; }
ok()   { printf '%s OK %s%s\n' "$C2" "$*" "$C0"; }
die()  { printf '%s ERREUR : %s%s\n' "$C4" "$*" "$C0" >&2; exit 1; }

command -v python3 >/dev/null || die "python3 est requis."
[ -f main.py ] || die "main.py introuvable : lancez ce script depuis la racine du projet."

if [ "${1:-}" = "--annuler" ]; then
  LAST=$(ls -d .sauvegarde_sortie_* 2>/dev/null | sort | tail -1 || true)
  [ -n "$LAST" ] || die "aucune sauvegarde trouvee."
  cp -p "$LAST/main.py" main.py && ok "main.py restaure depuis $LAST"
  exit 0
fi
[ -z "${1:-}" ] || die "option inconnue : $1"

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cat > "$T/patch.py" <<'__FIN_PATCH__'
import re, sys

NEW_PUSH = '''def _is_android(page):
    try:
        return (not getattr(page, "web", False)) and str(getattr(page, "platform", "")).lower().endswith("android")
    except Exception:
        return False


def _quit_app(page):
    """Arrete VRAIMENT l'application (processus compris) : sinon Android la laisse a moitie
    vivante et la reouverture donne un ecran blanc."""
    print("[NAV] sortie de l'application")
    try:
        import os
        os._exit(0)
    except Exception:
        pass


def _push_view(page, view, route, prev_views):
    """Garde l'accueil sous les ecrans secondaires (sinon "retour" ferme l'application).
    Sous Android, un ecran "garde" invisible reste en bas de pile : quand on le decouvre,
    c'est que l'utilisateur quitte l'application -> on l'arrete proprement."""
    stack = []
    home = prev_views[0] if prev_views else None
    if getattr(view, "route", None) not in _ROOT_ROUTES and getattr(home, "route", None) == "/home":
        if route in _TAB_ROUTES:
            stack = [home]                       # onglet : accueil + onglet
        else:
            stack = list(prev_views)[-4:]        # ecran secondaire : on empile sur l'ecran courant
            if stack[0] is not home:
                stack.insert(0, home)
    stack.append(view)
    if _is_android(page):
        guard = getattr(page, "_immo_guard", None)
        if guard is None:
            guard = ft.View(route="/exit", bgcolor=COLORS["bg"], controls=[])
            try:
                page._immo_guard = guard
            except Exception:
                pass
        page.views.append(guard)
    for v in stack:
        page.views.append(v)
'''

NEW_POP = '''    def view_pop(e):
        # Android : [garde, ecran racine] -> retour = l'utilisateur quitte l'application
        if _is_android(page) and len(page.views) <= 2:
            _quit_app(page)
            return
        if len(page.views) > 1:
            page.views.pop()
            page.go(page.views[-1].route)
'''

p = "main.py"
raw = open(p, encoding="utf-8", newline="").read()
crlf = "\r\n" in raw
t = raw.replace("\r\n", "\n")
if "_quit_app" in t:
    sys.exit(3)
if "_push_view" not in t:
    print("ECHEC : lancez d'abord appliquer_retour.sh (la pile d'ecrans n'est pas encore en place).")
    sys.exit(1)

rx_push = re.compile(r'def _push_view\(page, view, route, prev_views\):\n.*?    for v in stack:\n        page\.views\.append\(v\)\n', re.S)
rx_pop = re.compile(r'    def view_pop\(e\):\n        if len\(page\.views\) > 1:\n            page\.views\.pop\(\)\n            page\.go\(page\.views\[-1\]\.route\)\n')
old_prev = '_prev_views = list(page.views)'
old_root = '"/maintenance", "/error", "/home")'
errors = []
for name, n in (("_push_view", len(rx_push.findall(t))), ("view_pop", len(rx_pop.findall(t))),
                ("_prev_views", t.count(old_prev)), ("_ROOT_ROUTES", t.count(old_root))):
    if n != 1:
        errors.append(f" - main.py : {n} occurrence(s) de {name} au lieu de 1")
if errors:
    print("ECHEC : RIEN n'a ete modifie :\n" + "\n".join(errors))
    sys.exit(1)

t = rx_push.sub(lambda m: NEW_PUSH, t, count=1)
t = rx_pop.sub(lambda m: NEW_POP, t, count=1)
t = t.replace(old_prev, '_prev_views = [v for v in page.views if getattr(v, "route", None) != "/exit"]', 1)
t = t.replace(old_root, '"/maintenance", "/error", "/home", "/exit")', 1)
print("  corrige main.py : l'application s'arrete vraiment quand on la quitte (Android)")
with open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t.replace("\n", "\r\n") if crlf else t)
__FIN_PATCH__

say "Correctif de la sortie de l'application (avec sauvegarde)"
if grep -q "_quit_app" main.py; then ok "Deja applique (rien a faire)"; exit 0; fi
BK=".sauvegarde_sortie_$(date +%Y%m%d_%H%M%S)"; N=1
while [ -e "$BK" ]; do N=$((N+1)); BK=".sauvegarde_sortie_$(date +%Y%m%d_%H%M%S)_$N"; done
mkdir -p "$BK"; cp -p main.py "$BK/"
set +e; python3 "$T/patch.py"; rc=$?; set -e
if [ $rc -ne 0 ]; then rm -rf "$BK"; die "Rien n'a ete modifie (voir ci-dessus). Envoyez-moi ce message."; fi
python3 -m py_compile main.py || { cp -p "$BK/main.py" main.py; die "erreur de syntaxe : main.py restaure."; }
ok "main.py corrige - ancienne version dans $BK"
echo
echo "  Suite :  ARCH=\"arm64-v8a\" bash build_apk.sh"
echo "  Annuler :  bash appliquer_sortie.sh --annuler"
