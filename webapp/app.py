"""IMMOBILE - application WEB complete (visiteurs, iPhone, ordinateur).

Meme base que l'application Android : memes comptes, memes annonces (Supabase), memes
photos (Cloudinary). Ce programme REUTILISE services/db.py : aucune donnee n'est dupliquee.

Lancement local :   python webapp/run.py          puis  http://localhost:5000
Production :        gunicorn webapp.app:app        (voir deploy_webapp/LISEZMOI.txt)
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,  # noqa: E402
                   send_from_directory, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix  # noqa: E402

from services import config as C  # noqa: E402
from services.db_direct import LOCAL_UPLOAD_DIR, db, hash_password, normalize_phone  # noqa: E402

try:                                    # photos iPhone (HEIC) si la bibliotheque est installee
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
except Exception:
    pass

# ------------------------------------------------------------------ configuration
APP_NAME = C.APP_CONFIG.get("APP_NAME", "IMMOBILE")
MAX_PHOTOS = int(C.APP_CONFIG.get("MAX_PHOTOS", 5))
MIN_PASSWORD = int(C.APP_CONFIG.get("MIN_PASSWORD_LENGTH", 6))
PER_PAGE = 12
ADMIN_ROLES = ("SUPER_ADMIN", "ADMIN", "ADMIN_CITY", "ADMIN_ZONE")
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif"}
MAX_PHOTO_BYTES = 12 * 1024 * 1024
APK_URL = os.getenv("APK_URL", "").strip()                 # lien externe de l'APK (facultatif)
DOWNLOAD_DIR = Path(__file__).resolve().parent / "downloads"   # deposez-y votre fichier .apk
def _find_apk():
    try:
        files = sorted(DOWNLOAD_DIR.glob("*.apk"), key=lambda f: f.stat().st_mtime, reverse=True)
        return files[0] if files else None
    except Exception:
        return None
SITE_URL = os.getenv("SITE_URL", "").strip()               # site vitrine (optionnel)
CONTACT_WHATSAPP = re.sub(r"\D", "", os.getenv("CONTACT_WHATSAPP", ""))
MONETIZATION = os.getenv("ENABLE_MONETIZATION", "false").lower() == "true"
FREE_MAX_LISTINGS = 3

_COUNTRIES_RAW = [
    ("CM", "Cameroun", "+237"), ("CI", "Côte d'Ivoire", "+225"), ("SN", "Sénégal", "+221"), ("ML", "Mali", "+223"),
    ("BF", "Burkina Faso", "+226"), ("TG", "Togo", "+228"), ("BJ", "Bénin", "+229"), ("NE", "Niger", "+227"),
    ("GN", "Guinée", "+224"), ("GA", "Gabon", "+241"), ("CG", "Congo", "+242"), ("CD", "RD Congo", "+243"),
    ("TD", "Tchad", "+235"), ("MG", "Madagascar", "+261"), ("RW", "Rwanda", "+250"), ("NG", "Nigeria", "+234"),
    ("GH", "Ghana", "+233"), ("KE", "Kenya", "+254"), ("UG", "Ouganda", "+256"), ("TZ", "Tanzanie", "+255"),
    ("ZA", "Afrique du Sud", "+27"), ("MA", "Maroc", "+212"), ("DZ", "Algérie", "+213"), ("TN", "Tunisie", "+216"),
    ("FR", "France", "+33"),
]
COUNTRIES = [{"code": c, "name": n, "dial": d} for c, n, d in _COUNTRIES_RAW]
COUNTRY_BY_CODE = {c["code"]: c for c in COUNTRIES}
CATEGORY_LABELS = {"MAISON": "Maison", "STUDIO": "Studio", "CHAMBRE": "Chambre", "TERRAIN": "Terrain"}
TRANSACTION_LABELS = {"VENTE": "À vendre", "LOCATION": "À louer"}
PLANS = [
    {"id": "FREE", "name": "Gratuit", "price": 0, "features": ["3 annonces", "3 photos par annonce"]},
    {"id": "BOOST", "name": "Boost", "price": 1000, "features": ["En tête des résultats 7 jours", "Badge Sponsorisé", "10 photos"]},
    {"id": "PRO", "name": "Pro Agence", "price": 5000, "features": ["Annonces illimitées", "5 boosts inclus", "Badge PRO"]},
    {"id": "PREMIUM", "name": "Premium", "price": 15000, "features": ["20 photos par annonce", "Annonces Or", "Page agence"]},
]

app = Flask(__name__, static_folder="static", template_folder="templates")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)      # derriere Render / Caddy / Nginx
_secret = os.getenv("WEB_SECRET_KEY") or os.getenv("FLET_SECRET_KEY")
if not _secret:
    _secret = secrets.token_hex(32)
    print("[WEB] ATTENTION : WEB_SECRET_KEY absente -> les visiteurs seront deconnectes a chaque redemarrage. "
          "Ajoutez WEB_SECRET_KEY dans vos variables d'environnement.")
app.config.update(
    SECRET_KEY=_secret,
    MAX_CONTENT_LENGTH=70 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "").lower() in ("1", "true", "yes"),
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
    JSON_AS_ASCII=False,
)
if db.mode != "supabase":
    print("[WEB] ATTENTION : mode LOCAL (SUPABASE_URL/KEY absents) - les donnees ne sont PAS celles de l'application.")

from webapp.api import init_api  # noqa: E402  (API securisee pour l'application mobile)
init_api(app)



# ------------------------------------------------------------------ petits outils
_cache_lock = threading.Lock()
_user_cache: dict = {}
_notif_cache: dict = {}
_hits: dict = {}


def cached_user(uid: str):
    now = time.time()
    with _cache_lock:
        hit = _user_cache.get(uid)
        if hit and now - hit[0] < 20:
            return dict(hit[1]) if hit[1] else None
    try:
        user = db.get_user(uid)
    except Exception as exc:  # reseau : on garde l'ancien profil si on l'a
        print(f"[WEB] get_user : {exc!r}")
        user = hit[1] if hit else None
    with _cache_lock:
        _user_cache[uid] = (now, user)
        if len(_user_cache) > 5000:
            _user_cache.clear()
    return dict(user) if user else None


def forget_user(uid: str) -> None:
    with _cache_lock:
        _user_cache.pop(uid, None)
        _notif_cache.pop(uid, None)


def unread_count(uid: str) -> int:
    now = time.time()
    with _cache_lock:
        hit = _notif_cache.get(uid)
        if hit and now - hit[0] < 45:
            return hit[1]
    try:
        n = sum(1 for x in db.list_notifications(uid) if not x.get("is_read"))
    except Exception:
        n = 0
    with _cache_lock:
        _notif_cache[uid] = (now, n)
    return n


def too_many(key: str, limit: int = 8, window: int = 600) -> bool:
    """Limite simple (en memoire) pour ralentir les essais de mot de passe."""
    now = time.time()
    with _cache_lock:
        arr = [t for t in _hits.get(key, []) if now - t < window]
        arr.append(now)
        _hits[key] = arr
        if len(_hits) > 20000:
            _hits.clear()
        return len(arr) > limit


def is_admin(user) -> bool:
    return bool(user and user.get("role") in ADMIN_ROLES)


def is_super(user) -> bool:
    return bool(user and user.get("role") == "SUPER_ADMIN")


def safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("index")


def to_int(value, lo=0, hi=10 ** 9):
    value = re.sub(r"[\s .,]", "", str(value or ""))
    if not value:
        return None
    if not value.isdigit():
        raise ValueError("nombre invalide")
    n = int(value)
    if n < lo or n > hi:
        raise ValueError("valeur hors limites")
    return n


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **k):
        if not g.user:
            flash("Connectez-vous pour continuer.", "info")
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return fn(*a, **k)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **k):
        if not g.user:
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        if not is_admin(g.user):
            abort(403)
        return fn(*a, **k)
    return wrapper


# ------------------------------------------------------------------ session / CSRF
@app.before_request
def _before():
    g.user = None
    if request.path.startswith("/api/"):
        return          # API mobile : jeton, pas de cookie
    uid = session.get("uid")
    if uid:
        user = cached_user(uid)
        if not user or user.get("is_blocked"):
            session.pop("uid", None)
        else:
            g.user = user
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    if request.method == "POST":
        sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token", "")
        if not sent or not hmac.compare_digest(str(sent), str(session.get("csrf", ""))):
            abort(400)


@app.after_request
def _headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.endpoint not in ("static", "uploads"):
        resp.headers.setdefault("Cache-Control", "no-store" if g.get("user") else "private, max-age=0")
    return resp


# ------------------------------------------------------------------ formats / modeles
def thumb(url: str | None, width: int = 640) -> str:
    """Miniature : Cloudinary redimensionne a la volee (pages plus rapides sur mobile)."""
    if not url:
        return url_for("static", filename="logo.png")
    if url.startswith("http"):
        if "res.cloudinary.com" in url and "/upload/" in url and "/upload/w_" not in url:
            return url.replace("/upload/", f"/upload/w_{width},c_limit,q_auto,f_auto/", 1)
        return url
    return url_for("uploads", name=Path(url).name)


def price_text(b: dict) -> str:
    if b.get("prix_sur_place"):
        return "Prix sur place"
    prix = b.get("prix")
    if prix in (None, ""):
        return "Prix à discuter"
    cur = b.get("devise") or C.get_currency(b.get("country_code"))
    txt = f"{int(prix):,}".replace(",", " ") + f" {cur}"
    if b.get("transaction") == "LOCATION":
        txt += " / mois"
    return txt


def wa_link(b: dict) -> str | None:
    raw = str(b.get("whatsapp") or "")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if raw.strip().startswith("+"):
        full = digits
    elif digits.startswith("00"):
        full = digits[2:]
    else:
        dial = re.sub(r"\D", "", COUNTRY_BY_CODE.get(b.get("country_code") or "CM", COUNTRIES[0])["dial"])
        full = digits if digits.startswith(dial) and len(digits) > 10 else dial + digits.lstrip("0")
    return f"https://wa.me/{full}"


def tel_link(b: dict) -> str | None:
    l = wa_link(b)
    return ("tel:+" + l.rsplit("/", 1)[1]) if l else None


def time_ago(iso: str | None) -> str:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        s = (datetime.now(timezone.utc) - d).total_seconds()
    except Exception:
        return ""
    if s < 3600:
        return "à l'instant" if s < 120 else f"il y a {int(s // 60)} min"
    if s < 86400:
        return f"il y a {int(s // 3600)} h"
    if s < 86400 * 30:
        return f"il y a {int(s // 86400)} j"
    return d.strftime("%d/%m/%Y")


def is_featured(b: dict) -> bool:
    if not b.get("is_featured"):
        return False
    try:
        until = datetime.fromisoformat(str(b.get("featured_until")).replace("Z", ""))
        return datetime.now() < until
    except Exception:
        return False


def get_bien_safe(bien_id: str):
    try:
        return db.get_bien(bien_id)
    except Exception as exc:
        print(f"[WEB] get_bien : {exc!r}")
        return None


def can_manage(b: dict) -> bool:
    return bool(g.user and (str(b.get("user_id")) == str(g.user["id"]) or is_admin(g.user)))


@app.context_processor
def _ctx():
    return {
        "user": g.get("user"), "app_name": APP_NAME, "csrf_token": session.get("csrf", ""),
        "price_text": price_text, "thumb": thumb, "time_ago": time_ago, "is_featured": is_featured,
        "cat_labels": CATEGORY_LABELS, "tr_labels": TRANSACTION_LABELS, "is_admin": is_admin, "is_super": is_super,
        "apk_url": (url_for("download_apk") if _find_apk() else APK_URL), "apk_size": (round(_find_apk().stat().st_size / 1048576, 1) if _find_apk() else None), "monetization": MONETIZATION, "site_url": SITE_URL, "wa_link": wa_link, "tel_link": tel_link,
        "unread": unread_count(g.user["id"]) if g.get("user") else 0,
        "max_photos": MAX_PHOTOS, "countries": COUNTRIES,
        "now_year": datetime.now().year,
    }


# ------------------------------------------------------------------ accueil / annonces
@app.get("/")
def index():
    q = request.args.get("q", "").strip()[:80]
    tr = request.args.get("tr", "")
    cat = request.args.get("cat", "")
    city = request.args.get("city", "")
    country = request.args.get("country", "")
    neg = request.args.get("neg") == "1"
    try:
        pmin = to_int(request.args.get("pmin"))
        pmax = to_int(request.args.get("pmax"))
    except ValueError:
        pmin = pmax = None
    page_n = max(1, int(request.args.get("page", 1) or 1)) if str(request.args.get("page", "1")).isdigit() else 1
    try:
        everything = db.list_biens(only_active=True)
    except Exception as exc:
        print(f"[WEB] list_biens : {exc!r}")
        everything = []
    cities = sorted({b.get("city") for b in everything if b.get("city")})
    rows = db.list_biens(search=q, transaction=tr if tr in C.TRANSACTIONS else None,
                         categorie=cat if cat in C.CATEGORIES else None, city=city or None,
                         country_code=country or None, prix_min=pmin, prix_max=pmax, prix_discutable=neg,
                         only_active=True) if everything else []
    rows = [b for b in rows if is_featured(b)] + [b for b in rows if not is_featured(b)]
    total = len(rows)
    pages = max(1, -(-total // PER_PAGE))
    page_n = min(page_n, pages)
    chunk = rows[(page_n - 1) * PER_PAGE: page_n * PER_PAGE]
    favs = set()
    if g.user:
        try:
            favs = set(db.favori_ids(g.user["id"]))
        except Exception:
            favs = set()
    args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template("index.html", biens=chunk, total=total, page=page_n, pages=pages, cities=cities,
                           favs=favs, q=q, tr=tr, cat=cat, city=city, country=country, neg=neg,
                           pmin=request.args.get("pmin", ""), pmax=request.args.get("pmax", ""), args=args,
                           filtered=bool(args))


@app.get("/annonce/<bien_id>")
def detail(bien_id):
    b = get_bien_safe(bien_id)
    if not b or (not b.get("is_active") and not can_manage(b)):
        abort(404)
    owner = None
    try:
        owner = db.get_user(b.get("user_id")) if b.get("user_id") else None
    except Exception:
        owner = None
    similar = [x for x in db.list_biens(only_active=True, city=b.get("city"))
               if x["id"] != b["id"] and x.get("transaction") == b.get("transaction")][:4]
    is_fav = False
    if g.user:
        try:
            is_fav = b["id"] in db.favori_ids(g.user["id"])
        except Exception:
            pass
    return render_template("detail.html", b=b, owner=owner, similar=similar, is_fav=is_fav,
                           country=COUNTRY_BY_CODE.get(b.get("country_code") or "CM"))


@app.post("/favori/<bien_id>")
@login_required
def favori(bien_id):
    b = get_bien_safe(bien_id)
    if not b or not b.get("is_active"):
        abort(404)
    try:
        state = db.toggle_favori(g.user["id"], bien_id)
    except Exception as exc:
        print(f"[WEB] favori : {exc!r}")
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=False), 500
        flash("Action impossible pour le moment. Réessayez.", "error")
        return redirect(safe_next(request.form.get("next")))
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, favori=bool(state))
    return redirect(safe_next(request.form.get("next")))


@app.get("/favoris")
@login_required
def favorites():
    try:
        rows = [b for b in db.list_favoris(g.user["id"]) if b.get("is_active")]
    except Exception:
        rows = []
    return render_template("favorites.html", biens=rows, favs={b["id"] for b in rows})


# ------------------------------------------------------------------ comptes
@app.route("/connexion", methods=["GET", "POST"])
def login():
    nxt = request.values.get("next", "")
    if g.user:
        return redirect(safe_next(nxt))
    if request.method == "POST":
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")
        if too_many(f"login:{request.remote_addr}:{normalize_phone(phone)}"):
            flash("Trop d'essais. Patientez quelques minutes avant de réessayer.", "error")
        elif not phone or not password:
            flash("Remplissez tous les champs.", "error")
        elif not normalize_phone(phone):
            flash("Numéro invalide.", "error")
        else:
            try:
                user = db.authenticate(phone, password)
            except Exception as exc:
                print(f"[WEB] authenticate : {exc!r}")
                user = None
                flash("Service momentanément indisponible. Réessayez.", "error")
            else:
                if not user:
                    flash("Numéro ou mot de passe incorrect.", "error")
                elif user.get("is_blocked"):
                    flash("Compte bloqué. Contactez l'administrateur.", "error")
                else:
                    session.clear()
                    session["uid"] = user["id"]
                    session["csrf"] = secrets.token_urlsafe(24)
                    session.permanent = True
                    return redirect(safe_next(nxt))
    return render_template("login.html", next=nxt, phone=request.form.get("phone", ""))


@app.route("/inscription", methods=["GET", "POST"])
def register():
    nxt = request.values.get("next", "")
    if g.user:
        return redirect(safe_next(nxt))
    if not C.APP_CONFIG.get("INSCRIPTION_OUVERTE", True):
        flash("Les inscriptions sont fermées pour le moment.", "info")
        return redirect(url_for("login"))
    form = request.form
    if request.method == "POST":
        username = form.get("username", "").strip()
        phone = re.sub(r"[\s.\-()]", "", form.get("phone", ""))
        password = form.get("password", "")
        country = form.get("country_code") if form.get("country_code") in COUNTRY_BY_CODE else "CM"
        city = (form.get("city_other") if form.get("city") == C.OTHER_CITY else form.get("city", "")).strip()
        locality = form.get("locality", "").strip()
        email = form.get("email", "").strip() or None
        error = None
        if too_many(f"register:{request.remote_addr}", 10, 3600):
            error = "Trop de tentatives. Réessayez plus tard."
        elif len(username) < 3 or len(username) > 40:
            error = "Nom trop court (3 caractères minimum)."
        elif len(normalize_phone(phone)) < 9:
            error = "Numéro invalide."
        elif len(password) < MIN_PASSWORD:
            error = f"Mot de passe trop court ({MIN_PASSWORD} caractères minimum)."
        elif password != form.get("confirm", ""):
            error = "Les mots de passe ne correspondent pas."
        elif not city or not locality:
            error = "Ville et quartier requis."
        elif email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            error = "Adresse e-mail invalide."
        elif form.get("cgu") != "1":
            error = "Vous devez accepter les conditions d'utilisation."
        if not error:
            try:
                if db.is_phone_taken(phone):
                    error = "Ce numéro est déjà utilisé."
                elif db.get_user_by_username(username):
                    error = "Ce nom d'utilisateur est déjà pris."
                else:
                    user = db.create_user(username=username, phone=phone, password=password, city=city,
                                          locality=locality, email=email, country_code=country)
                    session.clear()
                    session["uid"] = user["id"]
                    session["csrf"] = secrets.token_urlsafe(24)
                    session.permanent = True
                    flash("Bienvenue sur IMMOBILE ! Votre compte est créé.", "ok")
                    return redirect(safe_next(nxt))
            except ValueError:
                error = "Ce numéro est déjà utilisé."
            except Exception as exc:
                print(f"[WEB] register : {exc!r}")
                error = "Une erreur est survenue. Veuillez réessayer."
        flash(error, "error")
    return render_template("register.html", next=nxt, f=form, cities_json=json.dumps(C.COUNTRY_CITIES, ensure_ascii=False),
                           other_city=C.OTHER_CITY)


@app.post("/deconnexion")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/profil", methods=["GET", "POST"])
@login_required
def profile():
    u = g.user
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "profile":
                username = request.form.get("username", "").strip()
                other = db.get_user_by_username(username) if username else None
                city = (request.form.get("city_other") if request.form.get("city") == C.OTHER_CITY
                        else request.form.get("city", "")).strip()
                locality = request.form.get("locality", "").strip()
                email = request.form.get("email", "").strip() or None
                if len(username) < 3:
                    flash("Nom trop court (3 caractères minimum).", "error")
                elif other and str(other.get("id")) != str(u["id"]):
                    flash("Ce nom d'utilisateur est déjà pris.", "error")
                elif not city or not locality:
                    flash("Ville et quartier requis.", "error")
                elif email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                    flash("Adresse e-mail invalide.", "error")
                else:
                    db.update_user(u["id"], {"username": username, "city": city, "locality": locality, "email": email})
                    forget_user(u["id"])
                    flash("Profil mis à jour.", "ok")
            elif action == "password":
                cur, new, conf = (request.form.get(k, "") for k in ("current", "new", "confirm"))
                if not cur or not new or not conf:
                    flash("Remplissez tous les champs.", "error")
                elif new != conf:
                    flash("Les nouveaux mots de passe ne correspondent pas.", "error")
                elif len(new) < MIN_PASSWORD or (is_admin(u) and len(new) < int(C.APP_CONFIG.get("ADMIN_MIN_PASSWORD_LENGTH", 8))):
                    flash("Nouveau mot de passe trop court.", "error")
                elif too_many(f"pwd:{u['id']}", 6, 600):
                    flash("Trop d'essais. Patientez quelques minutes.", "error")
                elif u.get("password_hash") != hash_password(cur):
                    flash("Mot de passe actuel incorrect.", "error")
                else:
                    db.update_user(u["id"], {"password_hash": hash_password(new)})
                    forget_user(u["id"])
                    flash("Mot de passe modifié.", "ok")
            elif action == "delete":
                if is_admin(u):
                    flash("Le compte administrateur ne peut pas être supprimé ici.", "error")
                elif too_many(f"del:{u['id']}", 5, 600):
                    flash("Trop d'essais. Patientez quelques minutes.", "error")
                elif u.get("password_hash") != hash_password(request.form.get("password", "")):
                    flash("Mot de passe incorrect.", "error")
                else:
                    db.delete_user(u["id"])
                    forget_user(u["id"])
                    session.clear()
                    flash("Votre compte a été supprimé.", "ok")
                    return redirect(url_for("index"))
        except Exception as exc:
            print(f"[WEB] profil : {exc!r}")
            flash("Une erreur est survenue. Veuillez réessayer.", "error")
        return redirect(url_for("profile"))
    return render_template("profile.html", cities_json=json.dumps(C.COUNTRY_CITIES, ensure_ascii=False),
                           other_city=C.OTHER_CITY, u=u, country=COUNTRY_BY_CODE.get(u.get("country_code") or "CM"))


# ------------------------------------------------------------------ publication
def _clean_form(form, creating: bool):
    """Valide le formulaire d'annonce ; retourne (donnees, erreur)."""
    tr = form.get("transaction")
    cat = form.get("categorie")
    country = form.get("country_code") if form.get("country_code") in COUNTRY_BY_CODE else "CM"
    city = (form.get("city_other") if form.get("city") == C.OTHER_CITY else form.get("city", "")).strip()
    locality = form.get("locality", "").strip()
    titre = form.get("titre", "").strip()
    desc = form.get("description", "").strip()
    whatsapp = re.sub(r"[^\d+]", "", form.get("whatsapp", ""))
    sur_place = form.get("prix_sur_place") == "1"
    if tr not in C.TRANSACTIONS:
        return None, "Choisissez : à vendre ou à louer."
    if cat not in C.CATEGORIES:
        return None, "Choisissez le type de bien."
    if len(titre) < 5:
        return None, "Le titre est trop court (5 caractères minimum)."
    if len(titre) > 120:
        return None, "Le titre est trop long (120 caractères maximum)."
    if not city or not locality:
        return None, "Ville et quartier requis."
    if len(re.sub(r"\D", "", whatsapp)) < 8:
        return None, "Numéro WhatsApp invalide."
    if len(desc) > 3000:
        return None, "La description est trop longue (3000 caractères maximum)."
    try:
        prix = None if sur_place else to_int(form.get("prix"), 0, 10 ** 12)
        sup = to_int(form.get("superficie"), 0, 10 ** 7)
        ch = None if cat == "TERRAIN" else to_int(form.get("chambres"), 0, 99)
        sdb = None if cat == "TERRAIN" else to_int(form.get("salles_de_bain"), 0, 99)
    except ValueError:
        return None, "Prix, superficie ou nombre de pièces invalide."
    if not sur_place and not prix:
        return None, "Indiquez le prix (ou cochez « Prix sur place »)."
    return {
        "titre": titre, "type_bien": C.build_type_bien(tr, cat), "transaction": tr, "categorie": cat,
        "country_code": country, "city": city, "locality": locality, "prix": prix,
        "prix_discutable": form.get("prix_discutable") == "1", "prix_sur_place": sur_place,
        "whatsapp": whatsapp, "description": desc or None, "superficie": sup, "chambres": ch, "salles_de_bain": sdb,
    }, None


def _upload_files(files) -> list[str]:
    """Envoie les photos (Cloudinary / Supabase via db.upload_photo). Leve ValueError si fichier invalide."""
    urls: list[str] = []
    try:
        from PIL import Image
    except Exception:
        Image = None
    for f in files:
        if not f or not f.filename:
            continue
        ext = Path(f.filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError("Format de photo non pris en charge (JPG, PNG, WEBP, HEIC).")
        data = f.read(MAX_PHOTO_BYTES + 1)
        if len(data) > MAX_PHOTO_BYTES:
            raise ValueError("Une photo dépasse 12 Mo.")
        if not data:
            continue
        if Image is not None:
            import io
            try:
                with Image.open(io.BytesIO(data)) as im:
                    im.verify()
            except Exception:
                raise ValueError("Un des fichiers n'est pas une image valide.")
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext if ext not in (".heic", ".heif") else ".jpg")
        try:
            tmp.write(data)
            tmp.close()
            urls.append(db.upload_photo(tmp.name))
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    return urls


def _can_publish() -> tuple[bool, str]:
    if not MONETIZATION or is_admin(g.user):
        return True, ""
    if (g.user.get("plan") or "FREE") in ("PRO", "PREMIUM"):
        return True, ""
    try:
        n = db.count_biens_of_user(g.user["id"])
    except Exception:
        n = 0
    if n >= FREE_MAX_LISTINGS:
        return False, f"Limite gratuite atteinte ({FREE_MAX_LISTINGS} annonces). Passez à l'offre Pro ou Boost."
    return True, ""


def _wants_json() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


@app.route("/publier", methods=["GET", "POST"])
@login_required
def publish():
    ok, msg = _can_publish()
    if not ok:
        flash(msg, "error")
        return redirect(url_for("premium") if MONETIZATION else url_for("my_listings"))
    form = request.form
    if request.method == "POST":
        data, error = _clean_form(form, True)
        files = [f for f in request.files.getlist("photos") if f and f.filename]
        if not error and not files:
            error = "Ajoutez au moins une photo."
        elif not error and len(files) > MAX_PHOTOS:
            error = f"{MAX_PHOTOS} photos maximum."
        if error:
            flash(error, "error")
        else:
            try:
                data["photos"] = _upload_files(files)
                if not data["photos"]:
                    raise ValueError("Ajoutez au moins une photo.")
                data["user_id"] = g.user["id"]
                bien = db.create_bien(data)
                if bien.get("is_active"):
                    flash("Votre annonce est publiée.", "ok")
                else:
                    flash("Annonce envoyée : elle sera visible après validation.", "ok")
                return redirect(url_for("detail", bien_id=bien["id"], publie=1))
            except ValueError as ve:
                flash(str(ve), "error")
            except Exception as exc:
                print(f"[WEB] publication : {exc!r}")
                flash("Publication impossible pour le moment. Veuillez réessayer.", "error")
        if _wants_json():
            return render_template("publish.html", **_publish_ctx(form, None)), 400
    return render_template("publish.html", **_publish_ctx(form, None))


def _publish_ctx(form, bien):
    src = form if (request.method == "POST") else _bien_as_form(bien, g.user)
    return {"f": src, "bien": bien, "cities_json": json.dumps(C.COUNTRY_CITIES, ensure_ascii=False),
            "other_city": C.OTHER_CITY, "existing": (bien or {}).get("photos") or []}


def _bien_as_form(bien, user):
    if bien:
        d = {k: ("" if v is None else str(v)) for k, v in bien.items() if k not in ("photos",)}
        d["prix_discutable"] = "1" if bien.get("prix_discutable") else ""
        d["prix_sur_place"] = "1" if bien.get("prix_sur_place") else ""
        return d
    return {"country_code": user.get("country_code") or "CM", "city": user.get("city") or "",
            "locality": user.get("locality") or "", "whatsapp": user.get("phone") or "",
            "transaction": "VENTE", "categorie": "MAISON"}


@app.route("/annonce/<bien_id>/modifier", methods=["GET", "POST"])
@login_required
def edit(bien_id):
    b = get_bien_safe(bien_id)
    if not b:
        abort(404)
    if not can_manage(b):
        abort(403)
    if request.method == "POST":
        data, error = _clean_form(request.form, False)
        keep = [u for u in (b.get("photos") or []) if u in request.form.getlist("keep")]
        files = [f for f in request.files.getlist("photos") if f and f.filename]
        if not error and len(keep) + len(files) < 1:
            error = "Gardez ou ajoutez au moins une photo."
        elif not error and len(keep) + len(files) > MAX_PHOTOS:
            error = f"{MAX_PHOTOS} photos maximum."
        if error:
            flash(error, "error")
        else:
            try:
                new_urls = _upload_files(files)
                removed = [u for u in (b.get("photos") or []) if u not in keep]
                data["photos"] = keep + new_urls
                db.update_bien(b["id"], data)
                for url in removed:
                    try:
                        db.delete_photo_cloudinary(url)
                    except Exception:
                        pass
                flash("Annonce modifiée.", "ok")
                return redirect(url_for("detail", bien_id=b["id"]))
            except ValueError as ve:
                flash(str(ve), "error")
            except Exception as exc:
                print(f"[WEB] modification : {exc!r}")
                flash("Modification impossible pour le moment. Veuillez réessayer.", "error")
        if _wants_json():
            return render_template("publish.html", **_publish_ctx(request.form, b)), 400
    return render_template("publish.html", **_publish_ctx(request.form, b))


@app.post("/annonce/<bien_id>/supprimer")
@login_required
def delete(bien_id):
    b = get_bien_safe(bien_id)
    if not b:
        abort(404)
    if not can_manage(b):
        abort(403)
    try:
        db.delete_bien(b["id"])
        flash("Annonce supprimée.", "ok")
    except Exception as exc:
        print(f"[WEB] suppression : {exc!r}")
        flash("Suppression impossible pour le moment.", "error")
    return redirect(safe_next(request.form.get("next")) if request.form.get("next") else url_for("my_listings"))


@app.get("/mes-annonces")
@login_required
def my_listings():
    try:
        rows = db.list_biens(only_active=False, user_id=g.user["id"])
    except Exception:
        rows = []
    return render_template("my_listings.html", biens=rows)


# ------------------------------------------------------------------ alertes / notifications
@app.route("/alertes", methods=["GET", "POST"])
@login_required
def alerts():
    uid = g.user["id"]
    if request.method == "POST":
        try:
            if request.form.get("action") == "delete":
                aid = request.form.get("id", "")
                if any(str(a.get("id")) == aid for a in db.list_alerts(uid)):
                    db.delete_alert(aid)
                    flash("Alerte supprimée.", "ok")
            else:
                country = request.form.get("country") if request.form.get("country") in COUNTRY_BY_CODE else "CM"
                city = (request.form.get("city_other") if request.form.get("city") == C.OTHER_CITY
                        else request.form.get("city", "")).strip()
                zone = request.form.get("zone", "").strip()
                if not city or not zone:
                    flash("Indiquez la ville et le quartier à surveiller.", "error")
                elif len(db.list_alerts(uid)) >= 10:
                    flash("10 alertes maximum.", "error")
                else:
                    db.create_alert(uid, country, city, zone)
                    flash("Alerte créée : vous serez prévenu des nouvelles annonces de ce quartier.", "ok")
        except Exception as exc:
            print(f"[WEB] alertes : {exc!r}")
            flash("Une erreur est survenue. Veuillez réessayer.", "error")
        return redirect(url_for("alerts"))
    try:
        rows = db.list_alerts(uid)
    except Exception:
        rows = []
    return render_template("alerts.html", alerts=rows, cities_json=json.dumps(C.COUNTRY_CITIES, ensure_ascii=False),
                           other_city=C.OTHER_CITY, f=request.form)


@app.route("/notifications", methods=["GET", "POST"])
@login_required
def notifications():
    uid = g.user["id"]
    if request.method == "POST":
        try:
            db.mark_notifications_read(uid)
        except Exception:
            pass
        forget_user(uid)
        return redirect(url_for("notifications"))
    try:
        rows = db.list_notifications(uid)[:50]
    except Exception:
        rows = []
    return render_template("notifications.html", items=rows)


# ------------------------------------------------------------------ administration
@app.get("/admin")
@admin_required
def admin_home():
    try:
        stats = db.stats()
        pending = db.list_biens(only_active=False, status=C.STATUS_EN_ATTENTE)
    except Exception as exc:
        print(f"[WEB] admin : {exc!r}")
        stats, pending = {}, []
    return render_template("admin.html", stats=stats, pending=pending)


@app.get("/admin/annonces")
@admin_required
def admin_listings():
    q = request.args.get("q", "").strip()[:60]
    try:
        rows = db.list_biens(search=q, only_active=False)
    except Exception:
        rows = []
    return render_template("admin_listings.html", biens=rows[:200], q=q, total=len(rows))


@app.get("/admin/utilisateurs")
@admin_required
def admin_users():
    q = request.args.get("q", "").strip()[:60]
    try:
        rows = db.list_users(search=q)
    except Exception:
        rows = []
    return render_template("admin_users.html", users=rows[:200], q=q, total=len(rows))


@app.post("/admin/annonce/<bien_id>/<action>")
@admin_required
def admin_listing_action(bien_id, action):
    b = get_bien_safe(bien_id)
    if not b:
        abort(404)
    try:
        if action == "approve":
            db.approve_bien(bien_id)
            flash("Annonce approuvée.", "ok")
        elif action == "reject":
            db.update_bien(bien_id, {"status": C.STATUS_REJETE, "is_active": False})
            flash("Annonce rejetée.", "ok")
        elif action == "delete":
            db.delete_bien(bien_id)
            flash("Annonce supprimée.", "ok")
        else:
            abort(404)
    except Exception as exc:
        print(f"[WEB] admin annonce : {exc!r}")
        flash("Action impossible pour le moment.", "error")
    return redirect(safe_next(request.form.get("next")) if request.form.get("next") else url_for("admin_home"))


@app.post("/admin/utilisateur/<uid>/<action>")
@admin_required
def admin_user_action(uid, action):
    if not is_super(g.user):
        abort(403)
    target = db.get_user(uid)
    if not target:
        abort(404)
    if str(target["id"]) == str(g.user["id"]) or target.get("role") in ADMIN_ROLES:
        flash("Action impossible sur un compte administrateur.", "error")
        return redirect(url_for("admin_users"))
    try:
        if action in ("block", "unblock"):
            db.update_user(uid, {"is_blocked": action == "block"})
            forget_user(uid)
            flash("Compte bloqué." if action == "block" else "Compte débloqué.", "ok")
        else:
            abort(404)
    except Exception as exc:
        print(f"[WEB] admin utilisateur : {exc!r}")
        flash("Action impossible pour le moment.", "error")
    return redirect(url_for("admin_users", q=request.form.get("q", "")))


# ------------------------------------------------------------------ pages diverses
@app.get("/premium")
def premium():
    return render_template("premium.html", plans=PLANS, whatsapp=CONTACT_WHATSAPP)


@app.get("/conditions")
def cgu():
    return render_template("cgu.html")


@app.get("/telecharger")
def download():
    return render_template("download.html")


@app.get("/telecharger/apk")
def download_apk():
    f = _find_apk()
    if not f:
        if APK_URL:
            return redirect(APK_URL)
        abort(404)
    return send_from_directory(str(DOWNLOAD_DIR), f.name, as_attachment=True, download_name="IMMOBILE.apk",
                               mimetype="application/vnd.android.package-archive", max_age=300)


@app.get("/uploads/<path:name>")
def uploads(name):
    return send_from_directory(str(LOCAL_UPLOAD_DIR), Path(name).name, max_age=86400)


@app.get("/manifest.webmanifest")
def manifest():
    return jsonify({
        "name": APP_NAME, "short_name": APP_NAME, "start_url": "/", "display": "standalone",
        "background_color": "#F6F7F5", "theme_color": "#0F6B3F", "lang": "fr",
        "icons": [{"src": url_for("static", filename="logo.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"}],
    })


@app.get("/robots.txt")
def robots():
    return app.response_class("User-agent: *\nDisallow: /admin\nDisallow: /profil\nDisallow: /publier\n", mimetype="text/plain")


@app.get("/healthz")
def healthz():
    return jsonify(ok=True, mode=db.mode)


@app.errorhandler(400)
def e400(_e):
    flash("Session expirée. Rechargez la page et réessayez.", "error")
    return render_template("error.html", code=400, title="Session expirée", text="Rechargez la page puis réessayez."), 400


@app.errorhandler(403)
def e403(_e):
    return render_template("error.html", code=403, title="Accès refusé", text="Vous n'avez pas le droit d'ouvrir cette page."), 403


@app.errorhandler(404)
def e404(_e):
    return render_template("error.html", code=404, title="Page introuvable", text="Cette page ou cette annonce n'existe plus."), 404


@app.errorhandler(413)
def e413(_e):
    return render_template("error.html", code=413, title="Fichiers trop lourds", text="Réduisez la taille ou le nombre de photos."), 413


@app.errorhandler(500)
def e500(exc):
    print(f"[WEB] ERREUR 500 : {exc!r}")
    return render_template("error.html", code=500, title="Une erreur est survenue", text="Veuillez réessayer dans un instant."), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
