#!/usr/bin/env bash
# =============================================================================
# preparer_huggingface.sh - IMMOBILE : prepare un dossier propre pour Hugging Face Spaces
# (sans .env, sans apk, sans build) avec le Dockerfile et le README exiges par Hugging Face.
#
# Usage (racine du projet) :  bash preparer_huggingface.sh [dossier_de_sortie]
# Par defaut le dossier est cree a cote du projet : ../immobile-hf
# =============================================================================
set -euo pipefail
if [ -t 1 ]; then C2=$'\033[1;32m'; C3=$'\033[1;33m'; C4=$'\033[1;31m'; C0=$'\033[0m'; else C2=; C3=; C4=; C0=; fi
die() { printf '%s ERREUR : %s%s\n' "$C4" "$*" "$C0" >&2; exit 1; }
for f in web_server.py main.py services/visitor.py deploy_web/requirements.txt; do
  [ -f "$f" ] || die "Fichier introuvable : $f (lancez depuis la racine du projet, apres appliquer_web_multi.sh)."
done
OUT="${1:-../immobile-hf}"
case "$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")" in "$(pwd)"/*) die "Le dossier de sortie doit etre HORS du projet.";; esac
rm -rf "$OUT"; mkdir -p "$OUT"

tar --exclude='./.git' --exclude='./venv' --exclude='./.venv' --exclude='./build' --exclude='./apk' \
    --exclude='./source' --exclude='./uploads' --exclude='./storage' --exclude='./demo_data' \
    --exclude='./deploy_demo' --exclude='./.github' --exclude='*.apk' --exclude='./.env' --exclude='./.env.*' \
    --exclude='./services/app_env.py' --exclude='./local_db.json' --exclude='__pycache__' \
    --exclude='*.log' --exclude='./.sauvegarde_*' --exclude='./assets/uploads' \
    -cf - . | tar -xf - -C "$OUT"

cat > "$OUT/Dockerfile" <<'EOF'
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=7860
RUN useradd -m -u 1000 user
WORKDIR /app
COPY deploy_web/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
COPY --chown=user . /app
USER user
EXPOSE 7860
CMD ["python", "web_server.py"]
EOF
cat > "$OUT/README.md" <<'EOF'
---
title: IMMOBILE
emoji: 🏠
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
---

IMMOBILE - annonces immobilieres (version web).
EOF

# controle : aucun secret ne doit partir
bad=$(cd "$OUT" && find . -name ".env*" -o -name "app_env.py" -o -name "local_db.json" -o -name "*.apk" | head)
[ -z "$bad" ] || die "Fichiers sensibles trouves dans $OUT : $bad"
printf '%s OK %s cree (%s fichiers, %s)%s\n' "$C2" "$OUT" "$(find "$OUT" -type f | wc -l)" "$(du -sh "$OUT" | cut -f1)" "$C0"
echo " Verifiez le contenu : ls $OUT"
