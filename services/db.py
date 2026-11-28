"""Acces aux donnees de l'application mobile  (services/db.py)   IMMOBILE_REMOTE_DB

Ce fichier ne contient AUCUNE cle Supabase ni Cloudinary. Il parle uniquement au
serveur IMMOBILE (API securisee, voir webapp/api.py). Les noms des methodes sont
les memes qu'avant : le reste de l'application ne change pas.

L'adresse du serveur vient (dans cet ordre) de :
  variable d'environnement IMMOBILE_API_URL ou API_URL,
  services/api_config.py   ->  API_URL = "https://..."
  services/app_env.py      ->  ENV["API_URL"]
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import ssl
import threading
import time
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

_ROOT = Path(__file__).resolve().parent.parent
_DATA_DIR = Path(os.getenv("FLET_APP_STORAGE_DATA") or _ROOT)
LOCAL_UPLOAD_DIR = _ROOT / "assets" / "uploads"
WEB_UPLOAD_DIR = _DATA_DIR / "uploads"
ASSETS_DIR = LOCAL_UPLOAD_DIR.parent
LOCAL_DB_PATH = _DATA_DIR / "local_db.json"
MAX_IMAGE_SIDE = 1280
_SESSION_FILE = _DATA_DIR / "api_session.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str) -> str:
    return hashlib.sha256(("immobile$" + password).encode("utf-8")).hexdigest()


def new_id() -> str:
    return str(uuid.uuid4())


def normalize_phone(phone: str) -> str:
    if not phone:
        return ""
    digits = re.sub(r"\D", "", str(phone).strip())
    return digits[-9:] if len(digits) >= 9 else digits


def _api_url() -> str:
    url = (os.getenv("IMMOBILE_API_URL") or os.getenv("API_URL") or "").strip()
    if not url:
        try:
            from . import api_config as _c
            url = str(getattr(_c, "API_URL", "") or "").strip()
        except Exception:
            pass
    if not url:
        try:
            from . import app_env as _e
            url = str(getattr(_e, "ENV", {}).get("API_URL", "") or "").strip()
        except Exception:
            pass
    return url.rstrip("/")


def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


# methodes qui ne modifient rien (leurs resultats peuvent etre gardes quelques secondes)
_READS = {"list_biens", "get_bien", "get_user", "list_users", "favori_ids", "is_favori", "list_favoris",
          "list_notifications", "list_alerts", "count_biens_of_user", "stats", "is_phone_taken",
          "get_user_by_username", "get_user_by_phone", "admin_uses_default_password", "get_database_stats"}
_CACHED = {"list_biens": "biens", "favori_ids": "fav", "list_favoris": "fav"}

_METHODS = _READS | {
    "authenticate", "create_user", "update_user", "delete_user", "create_bien", "update_bien", "delete_bien",
    "approve_bien", "toggle_favori", "add_favori", "remove_favori", "mark_notifications_read", "create_alert",
    "delete_alert", "cleanup_orphan_photos", "cleanup_old_data", "delete_old_inactive_biens", "optimize_storage",
}


class _Query:
    """Imite  db.client.table("x").select(...).eq(...).execute()  : la requete est envoyee au serveur."""

    def __init__(self, owner, table):
        self._owner, self._table, self._ops = owner, table, []

    def execute(self):
        return self._owner._run_query(self._table, self._ops)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*a, **k):
            self._ops.append([name, list(a), k])
            return self
        return call


class _Storage:
    """Le stockage de fichiers est gere par le serveur."""

    def from_(self, _bucket):
        return self

    def remove(self, *a, **k):
        return []                              # le serveur supprime les anciennes photos lui-meme

    def list(self, *a, **k):
        return []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def unsupported(*a, **k):
            raise RuntimeError("Envoi direct de fichier non disponible : utilisez db.upload_photo()")
        return unsupported


class _Client:
    def __init__(self, owner):
        self._owner = owner
        self.storage = _Storage()

    def table(self, name):
        return _Query(self._owner, name)


class RemoteDB:
    mode = "supabase"          # l'application croit parler a Supabase : les memes chemins de code sont utilises
    CACHE_TTL = 30
    LOCAL_UPLOAD_DIR = LOCAL_UPLOAD_DIR

    def __init__(self):
        self.client = _Client(self)
        self._cache: Dict[Any, Any] = {}
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._session_file = _SESSION_FILE
        try:
            self._token = json.loads(self._session_file.read_text(encoding="utf-8")).get("token") or None
        except Exception:
            self._token = None

    # ------------------------------------------------------------ reseau
    def _save_token(self, token: Optional[str]) -> None:
        self._token = token
        try:
            if token:
                self._session_file.parent.mkdir(parents=True, exist_ok=True)
                self._session_file.write_text(json.dumps({"token": token}), encoding="utf-8")
            elif self._session_file.exists():
                self._session_file.unlink()
        except OSError:
            pass

    def _request(self, path: str, body: bytes, content_type: str, timeout: int = 25) -> dict:
        base = _api_url()
        if not base:
            raise ConnectionError("API_URL non configuree")
        headers = {"Content-Type": content_type, "Accept": "application/json", "User-Agent": "IMMOBILE-app/1"}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        req = urllib.request.Request(base + path, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise ConnectionError(f"reseau indisponible: {e}")
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise RuntimeError("Reponse du serveur invalide")
        if not data.get("ok"):
            err, msg = data.get("error"), data.get("message") or ""
            if err == "AUTH":
                self._save_token(None)
                raise PermissionError("AUTH")
            if err == "FORBIDDEN":
                raise PermissionError(msg or "FORBIDDEN")
            if err in ("VALUE", "BAD_ARGS"):
                raise ValueError(msg or "Requete invalide")
            if err == "TOO_MANY":
                raise RuntimeError("Trop de tentatives. Reessayez dans quelques minutes.")
            raise RuntimeError(msg or "Service momentanement indisponible")
        return data

    def _rpc(self, method: str, args: tuple, kwargs: dict):
        kind = _CACHED.get(method)
        key = None
        if kind:
            key = (kind, method, json.dumps([list(args), kwargs], sort_keys=True, default=str))
            with self._lock:
                hit = self._cache.get(key)
            if hit and time.time() - hit[0] < self.CACHE_TTL:
                return copy.deepcopy(hit[1])
        body = json.dumps({"m": method, "a": list(args), "k": kwargs}, default=str).encode("utf-8")
        tries = 2 if method in _READS else 1
        for i in range(tries):
            try:
                data = self._request("/api/v1/rpc", body, "application/json")
                break
            except ConnectionError:
                if i + 1 >= tries:
                    raise
                time.sleep(1.2)
        if data.get("token"):
            self._save_token(data["token"])
        result = data.get("result")
        if method == "favori_ids":
            result = set(result or [])
        if method not in _READS:
            self.invalidate_cache()
        elif key:
            with self._lock:
                self._cache[key] = (time.time(), copy.deepcopy(result))
        return result

    def _run_query(self, table: str, ops: list):
        body = json.dumps({"table": table, "ops": ops}, default=str).encode("utf-8")
        data = self._request("/api/v1/query", body, "application/json")
        return SimpleNamespace(data=data.get("data") or [])

    def _safe_execute(self, query, retries: int = 3):
        return query.execute()

    # ------------------------------------------------------------ cache
    def invalidate_cache(self, kind: Optional[str] = None) -> None:
        with self._lock:
            for k in list(self._cache):
                if kind is None or k[0] == kind:
                    self._cache.pop(k, None)

    def has_cache(self, kind: str) -> bool:
        now = time.time()
        with self._lock:
            return any(k[0] == kind and now - v[0] < self.CACHE_TTL for k, v in self._cache.items())

    # ------------------------------------------------------------ methodes gerees par le serveur
    def __getattr__(self, name: str):
        if name in _METHODS:
            return lambda *a, **k: self._rpc(name, a, k)
        raise AttributeError(name)

    def upload_photo(self, file_path: str) -> str:
        src = Path(file_path)
        if not src.is_file():
            raise FileNotFoundError(f"fichier introuvable : {file_path}")
        data = src.read_bytes()
        try:                                   # reduit la photo avant l'envoi (reseau mobile)
            from PIL import Image
            import io
            im = Image.open(io.BytesIO(data))
            im.load()
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.thumbnail((1600, 1600))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            data = buf.getvalue()
        except Exception:
            pass
        if not data:
            raise ValueError("fichier vide")
        boundary = "----immobile" + uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"photo.jpg\"\r\n"
                "Content-Type: image/jpeg\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        res = self._request("/api/v1/upload", body, f"multipart/form-data; boundary={boundary}", timeout=120)
        return res["url"]

    def delete_photo_cloudinary(self, photo_url: str) -> bool:
        return True                            # le serveur supprime les anciennes photos lors des modifications

    def subscribe_biens(self, callback) -> None:
        return None

    def ensure_admin_exists(self):
        return None                            # fait par le serveur

    def save_otp_local(self, payload: dict) -> dict:
        return payload


Database = RemoteDB
db = RemoteDB()

# Noms que d'anciens ecrans importent encore depuis services.db : valeurs sans danger (aucun secret).
_COMPAT = {
    "SUPABASE_BUCKET": "biens", "SUPABASE_URL": "", "SUPABASE_KEY": "",
    "USE_CLOUDINARY": False, "CLOUDINARY_CLOUD_NAME": "", "CLOUDINARY_API_KEY": "",
    "CLOUDINARY_API_SECRET": "", "CLOUDINARY_FOLDER": "immobile",
}


def __getattr__(name):
    if name in _COMPAT:
        return _COMPAT[name]
    raise AttributeError(f"module 'services.db' has no attribute {name!r}")
