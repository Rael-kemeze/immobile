"""API securisee IMMOBILE  (webapp/api.py)

L'application mobile ne parle plus a Supabase : elle appelle ce serveur.
Seul ce serveur connait la cle secrete Supabase (service_role) et les cles Cloudinary.

  POST /api/v1/rpc      {"m": "<methode>", "a": [...], "k": {...}}   (JSON)
  POST /api/v1/query    lecture/ecriture de la table app_config (config distante)
  POST /api/v1/upload   envoi d'une photo (multipart, champ "file")
  GET  /api/v1/ping

Chaque methode est verifiee ici : qui a le droit de l'appeler, sur quelles donnees.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import secrets
import tempfile
import threading
import time
from datetime import date, datetime
from pathlib import Path

from flask import Blueprint, Response, current_app, request
from itsdangerous import URLSafeTimedSerializer

from services import config as C
from services import db_direct as D

db = D.db
normalize_phone = D.normalize_phone

bp = Blueprint("api", __name__, url_prefix="/api/v1")

ADMIN_ROLES = ("SUPER_ADMIN", "ADMIN", "ADMIN_CITY", "ADMIN_ZONE")
TOKEN_MAX_AGE = 60 * 24 * 3600
MAX_UPLOAD = 12 * 1024 * 1024
HEX64 = re.compile(r"^[0-9a-f]{64}$")

SELF_KEYS = {"username", "email", "city", "locality", "country_code", "profile_photo_url", "phone", "password_hash"}
ADMIN_USER_KEYS = {"is_blocked", "plan", "plan_expires_at", "credits", "is_featured"}
BIEN_PROTECTED = {"id", "user_id", "created_at", "status", "is_active", "is_featured", "featured_until", "boost_until"}
LIST_KEYS = ("search", "type_bien", "transaction", "categorie", "city", "country_code",
             "prix_min", "prix_max", "prix_discutable", "only_active", "user_id", "status")


# ------------------------------------------------------------------ erreurs / reponses
class ApiError(Exception):
    def __init__(self, status, code, message=""):
        super().__init__(message or code)
        self.status, self.code, self.message = status, code, message or code


def _default(o):
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    return str(o)


def _reply(payload, status=200):
    return Response(json.dumps(payload, ensure_ascii=False, default=_default), status=status, mimetype="application/json",
                    headers={"Cache-Control": "no-store"})


def _fail(status, code, message=""):
    return _reply({"ok": False, "error": code, "message": message}, status)


# ------------------------------------------------------------------ limites d'essais
_hits, _hits_lock = {}, threading.Lock()


def limited(key, limit, window):
    now = time.time()
    with _hits_lock:
        arr = [t for t in _hits.get(key, []) if now - t < window]
        arr.append(now)
        _hits[key] = arr
        if len(_hits) > 30000:
            _hits.clear()
        return len(arr) > limit


def _ip():
    return request.remote_addr or "?"


def _enforce(key, limit, window):
    if limited(key, limit, window):
        raise ApiError(429, "TOO_MANY", "Trop de tentatives. Reessayez plus tard.")


# ------------------------------------------------------------------ jetons
_ser = None


def init_api(app):
    """A appeler une fois depuis webapp/app.py."""
    global _ser
    _ser = URLSafeTimedSerializer(app.secret_key, salt="immobile-api-v1")
    app.register_blueprint(bp)


def _fp(user):
    return hashlib.sha256(str(user.get("password_hash", "")).encode()).hexdigest()[:12]


def _make_token(user):
    return _ser.dumps({"u": str(user["id"]), "f": _fp(user)})


_ucache, _ucache_lock = {}, threading.Lock()


def _load_user(uid, fresh=False):
    now = time.time()
    if not fresh:
        with _ucache_lock:
            hit = _ucache.get(uid)
            if hit and now - hit[0] < 15:
                return hit[1]
    user = db.get_user(uid)
    with _ucache_lock:
        if len(_ucache) > 5000:
            _ucache.clear()
        _ucache[uid] = (now, user)
    return user


def _forget(uid):
    with _ucache_lock:
        _ucache.pop(str(uid), None)


def _current_user():
    head = request.headers.get("Authorization", "")
    if not head.startswith("Bearer "):
        return None
    try:
        data = _ser.loads(head[7:].strip(), max_age=TOKEN_MAX_AGE)
        uid = str(data["u"])
        fp = data.get("f")
    except Exception:
        return None
    user = _load_user(uid)
    if not user or user.get("is_blocked") or _fp(user) != fp:
        return None
    return user


def is_admin(user):
    return bool(user and user.get("role") in ADMIN_ROLES)


def is_super(user):
    return bool(user and user.get("role") == C.ROLE_SUPER_ADMIN)


def _same(user, uid):
    return bool(user and str(user["id"]) == str(uid))


def _need_user(user):
    if not user:
        raise ApiError(401, "AUTH", "Connexion requise")
    return user


def _need_admin(user):
    if not is_admin(_need_user(user)):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    return user


def _need_super(user):
    if not is_super(_need_user(user)):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    return user


def _self_or_admin(user, uid):
    _need_user(user)
    if not (_same(user, uid) or is_admin(user)):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")


def _public_user(t):
    keys = ("id", "username", "city", "locality", "country_code", "profile_photo_url", "phone", "created_at", "role")
    out = {k: t.get(k) for k in keys if k in t}
    if out.get("role") not in ADMIN_ROLES:
        out["role"] = "USER"
    return out


def _no_hash(t):
    return {k: v for k, v in t.items() if k != "password_hash"}


class Tok:
    """Resultat accompagne d'un jeton de session."""
    def __init__(self, result, token):
        self.result, self.token = result, token


# ------------------------------------------------------------------ table des methodes
HANDLERS = {}


def rpc(name):
    def deco(fn):
        HANDLERS[name] = fn
        return fn
    return deco


def _signature(name):
    fn = getattr(D.Database, name)
    return inspect.signature(fn)


def _bind(name, a, k):
    try:
        ba = _signature(name).bind(None, *a, **k)
    except TypeError:
        raise ApiError(400, "BAD_ARGS", "Parametres invalides")
    ba.apply_defaults()
    p = dict(ba.arguments)
    p.pop("self", None)
    return p


def _s(v, n=200):
    return str(v or "").strip()[:n]


# ---- comptes (public) -------------------------------------------------
@rpc("authenticate")
def _authenticate(u, p):
    phone = normalize_phone(p["phone"])
    _enforce(f"login-ip:{_ip()}", 25, 600)
    _enforce(f"login-ph:{phone}", 8, 600)
    user = db.authenticate(p["phone"], p["password"])
    if not user:
        return None
    return Tok(user, _make_token(user))


@rpc("create_user")
def _create_user(u, p):
    _enforce(f"reg-ip:{_ip()}", 8, 3600)
    if len(_s(p["username"])) < 3 or len(normalize_phone(p["phone"])) < 9 or len(str(p["password"] or "")) < 4:
        raise ApiError(400, "BAD_ARGS", "Informations invalides")
    if not _s(p["city"]) or not _s(p["locality"]):
        raise ApiError(400, "BAD_ARGS", "Ville et quartier requis")
    try:
        user = db.create_user(username=_s(p["username"], 60), phone=_s(p["phone"], 30), password=str(p["password"])[:100],
                              city=_s(p["city"], 80), locality=_s(p["locality"], 80),
                              profile_photo_url=None, email=_s(p["email"], 120) or None,
                              country_code=_s(p["country_code"], 5) or None)
    except ValueError as exc:
        raise ApiError(400, "VALUE", str(exc))
    return Tok(user, _make_token(user))


@rpc("is_phone_taken")
def _is_phone_taken(u, p):
    _enforce(f"phone-ip:{_ip()}", 60, 600)
    exclude = p["exclude_user_id"] if _same(u, p["exclude_user_id"]) else None
    return db.is_phone_taken(p["phone"], exclude)


@rpc("get_user_by_username")
def _get_user_by_username(u, p):
    _enforce(f"uname-ip:{_ip()}", 60, 600)
    t = db.get_user_by_username(_s(p["username"], 60))
    return {"id": t["id"]} if t else None


@rpc("get_user_by_phone")
def _get_user_by_phone(u, p):
    _enforce(f"phone2-ip:{_ip()}", 60, 600)
    t = db.get_user_by_phone(p["phone"])
    return {"id": t["id"]} if t else None


# ---- utilisateurs -----------------------------------------------------
@rpc("get_user")
def _get_user(u, p):
    _need_user(u)
    t = db.get_user(p["user_id"])
    if not t:
        return None
    if _same(u, t["id"]):
        return t
    return _no_hash(t) if is_admin(u) else _public_user(t)


@rpc("list_users")
def _list_users(u, p):
    _need_admin(u)
    return [_no_hash(x) for x in db.list_users(_s(p["search"], 60))]


@rpc("update_user")
def _update_user(u, p):
    uid = p["user_id"]
    _self_or_admin(u, uid)
    patch = dict(p["patch"] or {})
    target = db.get_user(uid)
    if not target:
        raise ApiError(404, "NOT_FOUND")
    allowed = set(SELF_KEYS)
    if is_admin(u) and not _same(u, uid):
        if is_admin(target) and not is_super(u):
            raise ApiError(403, "FORBIDDEN", "Acces refuse")
        allowed = set(ADMIN_USER_KEYS) | {"username", "city", "locality", "country_code"}
        if is_super(u):
            allowed |= {"role"}
    elif is_admin(u):
        allowed |= ADMIN_USER_KEYS
    if "password_hash" in patch and not HEX64.match(str(patch["password_hash"])):
        raise ApiError(400, "BAD_ARGS", "Mot de passe invalide")
    if "role" in patch and not is_super(u):
        patch.pop("role")
    patch = {k: v for k, v in patch.items() if k in allowed}
    if not patch:
        return None
    if "is_blocked" in patch and is_admin(target):
        patch.pop("is_blocked")
    try:
        db.update_user(uid, patch)
    except ValueError as exc:
        raise ApiError(400, "VALUE", str(exc))
    _forget(uid)
    if "password_hash" in patch and _same(u, uid):         # garde la session de l'appareil apres changement de mot de passe
        return Tok(None, _make_token({"id": uid, "password_hash": patch["password_hash"]}))
    return None


@rpc("delete_user")
def _delete_user(u, p):
    _need_user(u)
    uid = p["user_id"]
    if not (_same(u, uid) or is_super(u)):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    db.delete_user(uid)
    _forget(uid)
    return None


# ---- annonces ---------------------------------------------------------
def _bien_or_404(bien_id):
    b = db.get_bien(bien_id)
    if not b:
        raise ApiError(404, "NOT_FOUND")
    return b


def _can_manage(u, b):
    return bool(u and (str(b.get("user_id")) == str(u["id"]) or is_admin(u)))


@rpc("list_biens")
def _list_biens(u, p):
    kw = {k: p[k] for k in LIST_KEYS}
    kw["search"] = _s(kw["search"], 80)
    if not is_admin(u):
        mine = bool(u and kw.get("user_id") and _same(u, kw["user_id"]))
        if not mine:
            kw["only_active"] = True
            kw["status"] = None
    return db.list_biens(**kw)


@rpc("get_bien")
def _get_bien(u, p):
    b = db.get_bien(p["bien_id"])
    if not b:
        return None
    if b.get("is_active") or _can_manage(u, b):
        return b
    return None


@rpc("create_bien")
def _create_bien(u, p):
    _need_user(u)
    _enforce(f"bien-new:{u['id']}", 40, 86400)
    payload = dict(p["payload"] or {})
    admin = is_admin(u)
    for k in BIEN_PROTECTED:
        if not (admin and k in ("is_featured", "featured_until", "boost_until")):
            payload.pop(k, None)
    payload["user_id"] = str(u["id"])
    photos = payload.get("photos") or []
    if not isinstance(photos, list) or len(photos) > 20 or any(not isinstance(x, str) or len(x) > 600 for x in photos):
        raise ApiError(400, "BAD_ARGS", "Photos invalides")
    return db.create_bien(payload, force_approve=bool(p["force_approve"]) and admin)


@rpc("update_bien")
def _update_bien(u, p):
    _need_user(u)
    b = _bien_or_404(p["bien_id"])
    if not _can_manage(u, b):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    patch = dict(p["patch"] or {})
    patch.pop("id", None)
    patch.pop("user_id", None)
    patch.pop("created_at", None)
    if not is_admin(u):
        for k in ("status", "is_featured", "featured_until", "boost_until"):
            patch.pop(k, None)
        if "is_active" in patch and b.get("status") != C.STATUS_APPROUVE:
            patch.pop("is_active")
    if "photos" in patch:
        new = patch["photos"] or []
        if not isinstance(new, list) or len(new) > 20 or any(not isinstance(x, str) or len(x) > 600 for x in new):
            raise ApiError(400, "BAD_ARGS", "Photos invalides")
    result = db.update_bien(p["bien_id"], patch)
    if "photos" in patch:
        for url in set(b.get("photos") or []) - set(patch["photos"] or []):
            try:
                db.delete_photo_cloudinary(url)
            except Exception as exc:
                print(f"[API] suppression photo : {exc!r}")
    return result


@rpc("delete_bien")
def _delete_bien(u, p):
    _need_user(u)
    b = _bien_or_404(p["bien_id"])
    if not _can_manage(u, b):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    db.delete_bien(p["bien_id"])
    return None


@rpc("approve_bien")
def _approve_bien(u, p):
    _need_admin(u)
    db.approve_bien(p["bien_id"])
    return None


@rpc("count_biens_of_user")
def _count(u, p):
    _self_or_admin(u, p["user_id"])
    return db.count_biens_of_user(p["user_id"])


# ---- favoris ----------------------------------------------------------
def _mine(u, uid):
    _need_user(u)
    if not _same(u, uid):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")


@rpc("favori_ids")
def _favori_ids(u, p):
    _mine(u, p["user_id"])
    return sorted(db.favori_ids(p["user_id"]))


@rpc("toggle_favori")
def _toggle_favori(u, p):
    _mine(u, p["user_id"])
    _enforce(f"fav:{u['id']}", 300, 3600)
    return db.toggle_favori(p["user_id"], p["bien_id"])


@rpc("add_favori")
def _add_favori(u, p):
    _mine(u, p["user_id"])
    _enforce(f"fav:{u['id']}", 300, 3600)
    return db.add_favori(p["user_id"], p["bien_id"])


@rpc("remove_favori")
def _remove_favori(u, p):
    _mine(u, p["user_id"])
    return db.remove_favori(p["user_id"], p["bien_id"])


@rpc("is_favori")
def _is_favori(u, p):
    _mine(u, p["user_id"])
    return db.is_favori(p["user_id"], p["bien_id"])


@rpc("list_favoris")
def _list_favoris(u, p):
    _mine(u, p["user_id"])
    return [b for b in db.list_favoris(p["user_id"]) if b.get("is_active") or _can_manage(u, b)]


# ---- notifications / alertes -----------------------------------------
@rpc("list_notifications")
def _list_notifications(u, p):
    _mine(u, p["user_id"])
    return db.list_notifications(p["user_id"])


@rpc("mark_notifications_read")
def _mark_read(u, p):
    _mine(u, p["user_id"])
    db.mark_notifications_read(p["user_id"])
    return None


@rpc("list_alerts")
def _list_alerts(u, p):
    _mine(u, p["user_id"])
    return db.list_alerts(p["user_id"])


@rpc("create_alert")
def _create_alert(u, p):
    _mine(u, p["user_id"])
    if len(db.list_alerts(p["user_id"])) >= 10:
        raise ApiError(400, "VALUE", "10 alertes maximum")
    return db.create_alert(p["user_id"], _s(p["country"], 5), _s(p["city"], 80), _s(p["zone"], 80))


@rpc("delete_alert")
def _delete_alert(u, p):
    _need_user(u)
    if not is_admin(u) and not any(str(a.get("id")) == str(p["alert_id"]) for a in db.list_alerts(u["id"])):
        raise ApiError(403, "FORBIDDEN", "Acces refuse")
    db.delete_alert(p["alert_id"])
    return None


# ---- administration ---------------------------------------------------
@rpc("stats")
def _stats(u, p):
    _need_admin(u)
    return db.stats()


@rpc("admin_uses_default_password")
def _admin_default_pw(u, p):
    _need_admin(u)
    return db.admin_uses_default_password()


@rpc("get_database_stats")
def _db_stats(u, p):
    _need_super(u)
    return db.get_database_stats()


@rpc("cleanup_orphan_photos")
def _cleanup_photos(u, p):
    _need_super(u)
    return db.cleanup_orphan_photos()


@rpc("cleanup_old_data")
def _cleanup_old(u, p):
    _need_super(u)
    return db.cleanup_old_data(int(p["days_notifications"]), int(p["days_otps"]), int(p["days_inactive_biens"]))


@rpc("delete_old_inactive_biens")
def _delete_old(u, p):
    _need_super(u)
    return db.delete_old_inactive_biens(int(p["days"]), bool(p["dry_run"]))


@rpc("optimize_storage")
def _optimize(u, p):
    _need_super(u)
    return db.optimize_storage()


# ------------------------------------------------------------------ routes
def _bad_json():
    raise ApiError(400, "BAD_ARGS", "Requete invalide")


@bp.get("/ping")
def ping():
    return _reply({"ok": True, "time": time.time()})


@bp.post("/rpc")
def rpc_call():
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            _bad_json()
        name = body.get("m")
        a, k = body.get("a") or [], body.get("k") or {}
        if name not in HANDLERS or not isinstance(a, list) or not isinstance(k, dict):
            raise ApiError(404, "UNKNOWN", "Methode inconnue")
        _enforce(f"rpc:{_ip()}", 1200, 600)
        user = _current_user()
        p = _bind(name, a, k)
        out = HANDLERS[name](user, p)
        if isinstance(out, Tok):
            return _reply({"ok": True, "result": out.result, "token": out.token})
        return _reply({"ok": True, "result": out})
    except ApiError as e:
        return _fail(e.status, e.code, e.message)
    except Exception as exc:                       # jamais de detail technique vers l'appareil
        print(f"[API] erreur {request.path}: {exc!r}")
        return _fail(500, "SERVER", "Service momentanement indisponible")


APP_CONFIG_TABLE, OTP_TABLE = "app_config", "otp_codes"
QUERY_OPS = {"select", "insert", "update", "eq", "limit"}


@bp.post("/query")
def query_call():
    """Remplace les appels directs  db.client.table(...)  de l'application."""
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            _bad_json()
        table, ops = body.get("table"), body.get("ops")
        if table not in (APP_CONFIG_TABLE, OTP_TABLE) or not isinstance(ops, list) or not ops or len(ops) > 6:
            raise ApiError(403, "FORBIDDEN", "Acces refuse")
        for op in ops:
            if not (isinstance(op, list) and len(op) == 3 and op[0] in QUERY_OPS and isinstance(op[1], list) and isinstance(op[2], dict)):
                raise ApiError(400, "BAD_ARGS", "Requete invalide")
        first = ops[0][0]
        user = _current_user()
        _enforce(f"query:{_ip()}", 600, 600)
        if table == OTP_TABLE:
            # la verification par code est desactivee : on n'enregistre rien
            if first != "insert":
                raise ApiError(403, "FORBIDDEN", "Acces refuse")
            return _reply({"ok": True, "data": [ops[0][1][0] if ops[0][1] else {}]})
        if first in ("insert", "update"):
            _need_super(user)
        elif first != "select":
            raise ApiError(400, "BAD_ARGS", "Requete invalide")
        if db.mode != "supabase":
            return _reply({"ok": True, "data": []})
        q = db.client.table(table)
        for name, a, k in ops:
            q = getattr(q, name)(*a, **k)
        res = db._safe_execute(q)
        return _reply({"ok": True, "data": res.data or []})
    except ApiError as e:
        return _fail(e.status, e.code, e.message)
    except Exception as exc:
        print(f"[API] erreur query: {exc!r}")
        return _fail(500, "SERVER", "Service momentanement indisponible")


def _image_kind(d):
    """Reconnait le type d'image d'apres les premiers octets (la reduction de taille est faite ensuite)."""
    if d[:3] == b"\xff\xd8\xff":
        return "jpg"
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if d[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        return "webp"
    if d[4:8] == b"ftyp" and d[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"heif", b"avif"):
        return "heic"
    if d[:2] == b"BM":
        return "bmp"
    return None


@bp.post("/upload")
def upload_call():
    try:
        user = _need_user(_current_user())
        _enforce(f"upload:{user['id']}", 80, 3600)
        f = request.files.get("file")
        if not f:
            raise ApiError(400, "BAD_ARGS", "Fichier manquant")
        data = f.read(MAX_UPLOAD + 1)
        if not data or len(data) > MAX_UPLOAD:
            raise ApiError(413, "TOO_BIG", "Photo trop lourde")
        kind = _image_kind(data)
        if not kind:
            print(f"[API] image refusee : taille={len(data)} debut={data[:12]!r} type={f.mimetype!r} nom={f.filename!r}")
            raise ApiError(400, "BAD_IMAGE", "Image invalide")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("photo." + kind)
            path.write_bytes(data)
            url = db.upload_photo(str(path))
        return _reply({"ok": True, "url": url})
    except ApiError as e:
        return _fail(e.status, e.code, e.message)
    except Exception as exc:
        print(f"[API] erreur upload: {exc!r}")
        return _fail(500, "SERVER", "Envoi impossible pour le moment")
