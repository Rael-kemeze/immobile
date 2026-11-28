#!/usr/bin/env bash
# =============================================================================
# appliquer_retour.sh - IMMOBILE
#
# Corrige le bouton RETOUR du telephone :
#   - avant : chaque ecran remplacait toute la pile -> "retour" fermait l'application
#             (puis ecran blanc au relancement)
#   - apres : l'accueil reste sous les onglets / ecrans secondaires -> "retour"
#             revient a l'accueil ; l'application ne se ferme que depuis l'accueil
#   - corrige aussi l'onglet "Annonces" (route /annonces inconnue -> renvoyait a l'accueil)
#
# Usage (depuis la RACINE du projet, venv ACTIVE) :
#   bash appliquer_retour.sh
#   bash appliquer_retour.sh --annuler     # restaure l'ancien main.py
# Ensuite :  ARCH="arm64-v8a" bash build_apk.sh
# =============================================================================
set -euo pipefail

if [ -t 1 ]; then C1=$'\033[1;36m'; C2=$'\033[1;32m'; C3=$'\033[1;33m'; C4=$'\033[1;31m'; C0=$'\033[0m'; else C1=; C2=; C3=; C4=; C0=; fi
say()  { printf '\n%s==> %s%s\n' "$C1" "$*" "$C0"; }
ok()   { printf '%s OK %s%s\n' "$C2" "$*" "$C0"; }
warn() { printf '%s !  %s%s\n' "$C3" "$*" "$C0"; }
die()  { printf '%s ERREUR : %s%s\n' "$C4" "$*" "$C0" >&2; exit 1; }

command -v python3 >/dev/null || die "python3 est requis."
[ -f main.py ] || die "main.py introuvable : lancez ce script depuis la racine du projet."

if [ "${1:-}" = "--annuler" ]; then
  LAST=$(ls -d .sauvegarde_retour_* 2>/dev/null | sort | tail -1 || true)
  [ -n "$LAST" ] || die "aucune sauvegarde trouvee."
  cp -p "$LAST/main.py" main.py && ok "main.py restaure depuis $LAST"
  exit 0
fi
[ -z "${1:-}" ] || die "option inconnue : $1"

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cat > "$T/patch.py" <<'__FIN_PATCH__'
import re, sys

HELPER = '''# --- Pile d'ecrans : le bouton retour du telephone revient a l'accueil -----------------
_ROOT_ROUTES = ("/", "/login", "/splash", "/register", "/cgu", "/verify-otp", "/forgot-password",
                "/verify-reset-otp", "/reset-password", "/maintenance", "/error", "/home")
_TAB_ROUTES = ("/favoris", "/annonces", "/mes-annonces", "/profile")


def _push_view(page, view, route, prev_views):
    """Garde l'accueil sous les ecrans secondaires (sinon "retour" ferme l'application)."""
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
    for v in stack:
        page.views.append(v)


'''

p = "main.py"
raw = open(p, encoding="utf-8", newline="").read()
crlf = "\r\n" in raw
t = raw.replace("\r\n", "\n")
if "_push_view" in t:
    print("  deja    main.py : pile d'ecrans")
    sys.exit(3)

errors = []
rx_setup = re.compile(r'^def setup_app\(', re.M)
rx_clear = re.compile(r'^([ \t]*)page\.views\.clear\(\)[ \t]*\n(?=\s*if APP_CONFIG\["MAINTENANCE_MODE"\])', re.M)
rx_app = re.compile(r'^([ \t]*)page\.views\.append\(view\)[ \t]*\n', re.M)
rx_ann = re.compile(r'elif route == "/mes-annonces":')

for name, rx in (("def setup_app(", rx_setup), ("page.views.clear() avant le mode maintenance", rx_clear),
                 ("page.views.append(view)", rx_app)):
    n = len(rx.findall(t))
    if n != 1:
        errors.append(f" - main.py : {n} occurrence(s) de {name} au lieu de 1")
if errors:
    print("ECHEC : RIEN n'a ete modifie :\n" + "\n".join(errors))
    sys.exit(1)

t = rx_clear.sub(lambda m: f"{m.group(1)}_prev_views = list(page.views)\n{m.group(1)}page.views.clear()\n", t, count=1)
t = rx_app.sub(lambda m: f"{m.group(1)}_push_view(page, view, route, _prev_views)\n", t, count=1)
t = rx_setup.sub(lambda m: HELPER + "def setup_app(", t, count=1)
if len(rx_ann.findall(t)) == 1:
    t = rx_ann.sub('elif route in ("/mes-annonces", "/annonces"):', t, count=1)
    print("  corrige main.py : onglet Annonces (/annonces)")
else:
    print("  attention main.py : route /mes-annonces non trouvee, onglet Annonces non modifie")
print("  corrige main.py : pile d'ecrans (bouton retour)")

with open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t.replace("\n", "\r\n") if crlf else t)
__FIN_PATCH__

say "Correctif du bouton retour (avec sauvegarde)"
if grep -q "_push_view" main.py; then ok "Deja applique (rien a faire)"; exit 0; fi
BK=".sauvegarde_retour_$(date +%Y%m%d_%H%M%S)"; N=1
while [ -e "$BK" ]; do N=$((N+1)); BK=".sauvegarde_retour_$(date +%Y%m%d_%H%M%S)_$N"; done
mkdir -p "$BK"; cp -p main.py "$BK/"
set +e; python3 "$T/patch.py"; rc=$?; set -e
case $rc in
  0) ;;
  3) rm -rf "$BK"; ok "Deja applique"; exit 0 ;;
  *) rm -rf "$BK"; die "Rien n'a ete modifie (voir ci-dessus). Envoyez-moi ce message." ;;
esac
python3 -m py_compile main.py || { cp -p "$BK/main.py" main.py; die "erreur de syntaxe : main.py restaure."; }
ok "main.py corrige - ancienne version dans $BK"
echo
echo "  Suite :  ARCH=\"arm64-v8a\" bash build_apk.sh"
echo "  Annuler :  bash appliquer_retour.sh --annuler"
