#!/usr/bin/env python3
"""Small, dependency-free HTTP backend for the Fábula prototype."""

import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse, urlencode
from urllib.request import Request as UrlRequest, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
UPLOAD_DIR = Path(os.environ.get("FABULA_UPLOADS", ROOT / "uploads"))
DB_PATH = Path(os.environ.get("FABULA_DB", DATA_DIR / "fabula.sqlite3"))
MAX_REQUEST_BYTES = 42 * 1024 * 1024
MAX_VIDEO_BYTES = 25 * 1024 * 1024
MAX_COVER_BYTES = 4 * 1024 * 1024
COOKIE_NAME = "fabula_session"
SESSION_DAYS = 14
CREATOR_SHARE_PERCENT = 40
DAILY_COINS = 10
AD_FREE_STORY_COST = 5
CREATOR_RULES_VERSION = "creator-rules-2026-12"
GENRES = {"Fantasía", "Ciencia ficción", "Misterio", "Romance"}
VIDEO_TYPES = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov"}
COVER_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
PASSWORD_ITERATIONS = 310_000
DUMMY_PASSWORD_SALT = b"\0" * 16
DB_LOCK = threading.RLock()
AUTH_LOCK = threading.Lock()
AUTH_FAILURES = {}


def load_dotenv():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_dotenv()
OWNER_EMAIL = os.environ.get("OWNER_EMAIL", "").strip().casefold()
PUBLIC_ORIGIN = os.environ.get("PUBLIC_ORIGIN", "").rstrip("/")
TRUST_PROXY = os.environ.get("TRUST_PROXY") == "1"
COOKIE_SECURE = os.environ.get("APP_ENV") == "production"
ADSENSE_CLIENT = os.environ.get("ADSENSE_CLIENT", "").strip()
ADSENSE_SLOT = os.environ.get("ADSENSE_SLOT", "").strip()
PAYPAL_CLIENT_ID = os.environ.get("PAYPAL_CLIENT_ID", "").strip()
PAYPAL_CLIENT_SECRET = os.environ.get("PAYPAL_CLIENT_SECRET", "").strip()
PAYPAL_ENVIRONMENT = os.environ.get("PAYPAL_ENVIRONMENT", "sandbox").strip().lower()


class ApiError(Exception):
    def __init__(self, status, message, details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.details = details or {}


@contextmanager
def connect_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_digest(password, salt=None):
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, PASSWORD_ITERATIONS
    )
    return salt_bytes.hex(), digest.hex()


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with DB_LOCK, connect_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                username TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member'
                    CHECK (role IN ('member', 'creator', 'owner')),
                coins INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                csrf_token TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stories (
                id TEXT PRIMARY KEY,
                creator_id TEXT NOT NULL REFERENCES users(id),
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                genre TEXT NOT NULL,
                keywords TEXT NOT NULL,
                cover_path TEXT NOT NULL,
                video_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'rejected')),
                review_reason TEXT NOT NULL DEFAULT '',
                views INTEGER NOT NULL DEFAULT 0,
                likes INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                reviewed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS story_views (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                story_id TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
                viewer_id TEXT REFERENCES users(id) ON DELETE SET NULL,
                viewed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS story_likes (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                story_id TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, story_id)
            );
            CREATE TABLE IF NOT EXISTS daily_rewards (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                reward_date TEXT NOT NULL,
                story_id TEXT REFERENCES stories(id) ON DELETE SET NULL,
                coins INTEGER NOT NULL,
                PRIMARY KEY (user_id, reward_date)
            );
            CREATE TABLE IF NOT EXISTS coin_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                amount INTEGER NOT NULL,
                reason TEXT NOT NULL,
                story_id TEXT REFERENCES stories(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ad_free_unlocks (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                story_id TEXT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
                coins_spent INTEGER NOT NULL,
                unlocked_at TEXT NOT NULL,
                PRIMARY KEY (user_id, story_id)
            );
            CREATE TABLE IF NOT EXISTS creator_agreements (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                version TEXT NOT NULL,
                accepted_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS creator_suspensions (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                suspended_until TEXT NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                story_id TEXT REFERENCES stories(id) ON DELETE SET NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ad_revenue (
                creator_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                period TEXT NOT NULL,
                gross_usd REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (creator_id, period)
            );
            CREATE TABLE IF NOT EXISTS payouts (
                creator_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                period TEXT NOT NULL,
                amount_usd REAL NOT NULL DEFAULT 0,
                payout_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                PRIMARY KEY (creator_id, period)
            );
            CREATE TABLE IF NOT EXISTS payout_batches (
                period TEXT PRIMARY KEY,
                finalized_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS creator_payout_accounts (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                provider TEXT NOT NULL DEFAULT 'paypal',
                recipient_email TEXT NOT NULL,
                verified INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(payouts)").fetchall()}
        if "provider" not in columns:
            db.execute("ALTER TABLE payouts ADD COLUMN provider TEXT NOT NULL DEFAULT ''")
        if "provider_batch_id" not in columns:
            db.execute("ALTER TABLE payouts ADD COLUMN provider_batch_id TEXT NOT NULL DEFAULT ''")
        clear_sample_stories(db)


def clear_sample_stories(db):
    sample_ids = (
        "jardin-estrellas", "ultimo-tren", "casa-numero-9", "mar-de-nubes",
        "gigante-dormido", "eco-lunar", "relojero", "carta-invierno",
    )
    db.executemany("DELETE FROM stories WHERE id = ?", ((story_id,) for story_id in sample_ids))
    db.execute("DELETE FROM users WHERE id LIKE 'sample-%'")


def owner_setup(email, password):
    email = email.strip().casefold()
    if not email or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("El correo del propietario no es válido.")
    if OWNER_EMAIL and email != OWNER_EMAIL:
        raise ValueError("El correo debe coincidir con OWNER_EMAIL configurado.")
    if len(password) < 14:
        raise ValueError("La contraseña del propietario debe tener al menos 14 caracteres.")
    salt, digest = password_digest(password)
    with DB_LOCK, connect_db() as db:
        db.execute("UPDATE users SET role = 'member' WHERE role = 'owner' AND email <> ?", (email,))
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        user_id = existing["id"] if existing else str(uuid.uuid4())
        db.execute(
            """INSERT INTO users
               (id, email, username, password_salt, password_hash, role, created_at)
               VALUES (?, ?, ?, ?, ?, 'owner', ?)
               ON CONFLICT(email) DO UPDATE SET
                 password_salt = excluded.password_salt,
                 password_hash = excluded.password_hash,
                 role = 'owner'""",
            (user_id, email, "Propietario", salt, digest, datetime.now(timezone.utc).isoformat()),
        )
    return email


def utc_now():
    return datetime.now(timezone.utc)


def date_key():
    return utc_now().date().isoformat()


def calendar_week():
    today = utc_now().date()
    monday = today - timedelta(days=today.weekday())
    return [(monday + timedelta(days=offset)).isoformat() for offset in range(7)]


def payout_date_for(year, month):
    import calendar

    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, last_day).isoformat()


def previous_month(year, month):
    if month == 1:
        return year - 1, 12
    return year, month - 1


def settle_due_periods():
    today = utc_now().date()
    current = (today.year, today.month)
    end_due = current if today.isoformat() == payout_date_for(*current) else previous_month(*current)
    with DB_LOCK, connect_db() as db:
        users = db.execute(
            "SELECT id FROM users WHERE role IN ('creator', 'owner')"
        ).fetchall()
        first = db.execute("SELECT MIN(substr(created_at, 1, 7)) AS period FROM users").fetchone()["period"]
        if not first:
            return
        year, month = map(int, first.split("-"))
        while (year, month) <= end_due:
            period = f"{year:04d}-{month:02d}"
            payout_date = payout_date_for(year, month)
            batch = db.execute("SELECT 1 FROM payout_batches WHERE period = ?", (period,)).fetchone()
            if not batch:
                for user in users:
                    revenue = db.execute(
                        "SELECT gross_usd FROM ad_revenue WHERE creator_id = ? AND period = ?",
                        (user["id"], period),
                    ).fetchone()
                    amount = round((revenue["gross_usd"] if revenue else 0) * CREATOR_SHARE_PERCENT / 100, 2)
                    db.execute(
                        """INSERT OR IGNORE INTO payouts
                           (creator_id, period, amount_usd, payout_date, status)
                           VALUES (?, ?, ?, ?, 'scheduled')""",
                        (user["id"], period, amount, payout_date),
                    )
                db.execute(
                    "INSERT INTO payout_batches (period, finalized_at) VALUES (?, ?)",
                    (period, utc_now().isoformat()),
                )
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def user_public(row):
    if row is None:
        return None
    return {"id": row["id"], "email": row["email"], "username": row["username"], "role": row["role"]}


def add_warning(db, user_id, reason, story_id=None):
    db.execute(
        "INSERT INTO warnings (user_id, story_id, reason, created_at) VALUES (?, ?, ?, ?)",
        (user_id, story_id, reason[:500], utc_now().isoformat()),
    )
    return db.execute("SELECT COUNT(*) AS count FROM warnings WHERE user_id = ?", (user_id,)).fetchone()["count"]


def decode_upload(data_url, allowed_types, max_bytes, name):
    if not isinstance(data_url, str):
        raise ApiError(400, f"Falta el archivo {name}.")
    match = re.fullmatch(r"data:([^;,]+);base64,([A-Za-z0-9+/=]+)", data_url)
    if not match or match.group(1).lower() not in allowed_types:
        raise ApiError(415, f"Formato de {name} no admitido.")
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except ValueError as error:
        raise ApiError(400, f"El archivo {name} está dañado.") from error
    if not data or len(data) > max_bytes:
        raise ApiError(413, f"{name.capitalize()} supera el tamaño permitido.")
    mime_type = match.group(1).lower()
    signatures = {
        "image/jpeg": lambda value: value.startswith(b"\xff\xd8\xff"),
        "image/png": lambda value: value.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": lambda value: value.startswith(b"RIFF") and value[8:12] == b"WEBP",
        "video/mp4": lambda value: len(value) >= 12 and value[4:8] == b"ftyp",
        "video/quicktime": lambda value: len(value) >= 12 and value[4:8] == b"ftyp",
        "video/webm": lambda value: value.startswith(b"\x1a\x45\xdf\xa3"),
    }
    if not signatures[mime_type](data):
        raise ApiError(415, f"El archivo {name} no coincide con su formato declarado.")
    return data, allowed_types[match.group(1).lower()]


class Handler(BaseHTTPRequestHandler):
    server_version = "Fabula/1.0"

    def log_message(self, format_string, *args):
        print("%s - %s" % (self.address_string(), format_string % args))

    def respond(self, status, data, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def fail(self, error):
        details = {"error": error.message}
        details.update(error.details)
        self.respond(error.status, details)

    def json_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ApiError(400, "Tamaño de solicitud no válido.") from error
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ApiError(413, "La solicitud excede el tamaño máximo.")
        if length == 0:
            return {}
        if "application/json" not in self.headers.get("Content-Type", ""):
            raise ApiError(415, "Se requiere contenido JSON.")
        try:
            value = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ApiError(400, "El cuerpo JSON no es válido.") from error
        if not isinstance(value, dict):
            raise ApiError(400, "El cuerpo JSON debe ser un objeto.")
        return value

    def origin_is_valid(self):
        origin = self.headers.get("Origin")
        if not origin:
            return False
        if PUBLIC_ORIGIN:
            return hmac.compare_digest(origin, PUBLIC_ORIGIN)
        if TRUST_PROXY:
            scheme = self.headers.get("X-Forwarded-Proto", "")
            host = self.headers.get("X-Forwarded-Host", "")
            if scheme in {"http", "https"} and host:
                if hmac.compare_digest(origin, f"{scheme}://{host}"):
                    return True
                try:
                    if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                        return False
                except ValueError:
                    return False
        expected_scheme = "https" if COOKIE_SECURE else "http"
        return hmac.compare_digest(origin, f"{expected_scheme}://{self.headers.get('Host', '')}")

    def cookies(self):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def current_user(self):
        token = self.cookies()
        if not token:
            return None, None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with DB_LOCK, connect_db() as db:
            row = db.execute(
                """SELECT users.*, sessions.csrf_token, sessions.expires_at
                   FROM sessions JOIN users ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ?""",
                (token_hash,),
            ).fetchone()
            if row and row["expires_at"] > utc_now().isoformat():
                return row, row["csrf_token"]
            if row:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return None, None

    def require_user(self):
        user, csrf = self.current_user()
        if not user:
            raise ApiError(401, "Inicia sesión para continuar.")
        if not self.origin_is_valid():
            raise ApiError(403, "Origen de solicitud no permitido.")
        supplied = self.headers.get("X-CSRF-Token", "")
        if not supplied or not hmac.compare_digest(supplied, csrf or ""):
            raise ApiError(403, "La sesión expiró. Recarga la página e inténtalo de nuevo.")
        return user

    def require_owner(self):
        user = self.require_user()
        if user["role"] != "owner":
            raise ApiError(403, "Solo el propietario puede revisar historias.")
        return user

    def create_session(self, user_id):
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires = (utc_now() + timedelta(days=SESSION_DAYS)).isoformat()
        with DB_LOCK, connect_db() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (utc_now().isoformat(),))
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, csrf, expires),
            )
        cookie = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_DAYS * 86400}"
        if COOKIE_SECURE:
            cookie += "; Secure"
        return csrf, {"Set-Cookie": cookie}

    def do_GET(self):
        try:
            settle_due_periods()
            path = urlparse(self.path).path
            if path == "/api/session":
                user, csrf = self.current_user()
                self.respond(200, {
                    "user": user_public(user),
                    "csrfToken": csrf,
                    "ownerConfigured": bool(
                        OWNER_EMAIL and self.db_owner_exists()
                    ),
                    "genres": sorted(GENRES),
                    "adsenseClient": ADSENSE_CLIENT,
                    "adsenseSlot": ADSENSE_SLOT,
                    "paypalConfigured": bool(PAYPAL_CLIENT_ID and PAYPAL_CLIENT_SECRET),
                    "paypalEnvironment": PAYPAL_ENVIRONMENT,
                })
                return
            if path == "/api/stories":
                user, _ = self.current_user()
                with DB_LOCK, connect_db() as db:
                    rows = db.execute(
                        """SELECT stories.*, users.username AS creator_name,
                                  EXISTS(
                                    SELECT 1 FROM story_likes
                                    WHERE story_likes.story_id = stories.id AND story_likes.user_id = ?
                                  ) AS liked,
                                  EXISTS(
                                    SELECT 1 FROM ad_free_unlocks
                                    WHERE ad_free_unlocks.story_id = stories.id AND ad_free_unlocks.user_id = ?
                                  ) AS ad_free
                           FROM stories JOIN users ON users.id = stories.creator_id
                           WHERE stories.status = 'approved'
                           ORDER BY stories.created_at DESC"""
                        , (user["id"] if user else "", user["id"] if user else "")
                    ).fetchall()
                self.respond(200, {"stories": [self.story_json(row) for row in rows]})
                return
            if path == "/api/dashboard/user":
                user, _ = self.current_user()
                if not user:
                    raise ApiError(401, "Inicia sesión para ver tu panel.")
                self.respond(200, self.user_dashboard(user))
                return
            if path == "/api/dashboard/creator":
                user, _ = self.current_user()
                if not user:
                    raise ApiError(401, "Inicia sesión para ver tu panel.")
                self.respond(200, self.creator_dashboard(user))
                return
            if path == "/api/admin/pending":
                user, _ = self.current_user()
                if not user or user["role"] != "owner":
                    raise ApiError(403, "Solo el propietario puede revisar historias.")
                with DB_LOCK, connect_db() as db:
                    rows = db.execute(
                        """SELECT stories.*, users.username AS creator_name, users.email AS creator_email
                           FROM stories JOIN users ON users.id = stories.creator_id
                           WHERE stories.status = 'pending'
                           ORDER BY stories.created_at ASC"""
                    ).fetchall()
                self.respond(200, {"stories": [self.story_json(row, include_email=True) for row in rows]})
                return
            if path == "/api/payouts":
                user, _ = self.current_user()
                if not user:
                    raise ApiError(401, "Inicia sesión para ver tus pagos.")
                self.respond(200, self.creator_dashboard(user)["payouts"])
                return
            if path.startswith("/uploads/"):
                self.serve_upload(path)
                return
            if path.startswith("/api/"):
                raise ApiError(404, "Ruta no encontrada.")
            self.serve_static(path)
        except ApiError as error:
            self.fail(error)
        except Exception:
            self.respond(500, {"error": "Error interno del servidor."})
            raise

    def db_owner_exists(self):
        if not OWNER_EMAIL:
            return False
        with DB_LOCK, connect_db() as db:
            return db.execute(
                "SELECT 1 FROM users WHERE email = ? AND role = 'owner'",
                (OWNER_EMAIL,),
            ).fetchone() is not None

    def story_json(self, row, include_email=False):
        result = {
            "id": row["id"],
            "title": row["title"],
            "creator": row["creator_name"],
            "category": row["genre"],
            "description": row["description"],
            "keywords": json.loads(row["keywords"]),
            "views": row["views"],
            "likes": row["likes"],
            "liked": bool(row["liked"]) if "liked" in row.keys() else False,
            "adFree": bool(row["ad_free"]) if "ad_free" in row.keys() else False,
            "status": row["status"],
            "reviewReason": row["review_reason"],
            "coverUrl": f"/uploads/{row['cover_path']}" if row["cover_path"] else "",
            "videoUrl": f"/uploads/{row['video_path']}" if row["video_path"] else "",
            "createdAt": row["created_at"],
        }
        if include_email and "creator_email" in row.keys():
            result["creatorEmail"] = row["creator_email"]
        return result

    def user_dashboard(self, user):
        week = calendar_week()
        with DB_LOCK, connect_db() as db:
            rewards = db.execute(
                "SELECT reward_date, coins FROM daily_rewards WHERE user_id = ? AND reward_date BETWEEN ? AND ?",
                (user["id"], week[0], week[-1]),
            ).fetchall()
            warning_count = db.execute(
                "SELECT COUNT(*) AS count FROM warnings WHERE user_id = ?",
                (user["id"],),
            ).fetchone()["count"]
            transactions = db.execute(
                """SELECT amount, reason, created_at
                   FROM coin_transactions WHERE user_id = ?
                   ORDER BY id DESC LIMIT 12""",
                (user["id"],),
            ).fetchall()
        reward_map = {row["reward_date"]: row["coins"] for row in rewards}
        return {
            "coins": user["coins"],
            "dailyReward": DAILY_COINS,
            "adFreeCost": AD_FREE_STORY_COST,
            "transactions": [dict(row) for row in transactions],
            "week": [
                {
                    "date": key,
                    "weekday": date.fromisoformat(key).strftime("%a"),
                    "day": int(key[-2:]),
                    "today": key == date_key(),
                    "earned": key in reward_map,
                    "coins": reward_map.get(key, 0),
                }
                for key in week
            ],
            "warnings": warning_count,
        }

    def creator_dashboard(self, user):
        now = utc_now().date()
        next_payment_date = payout_date_for(now.year, now.month)
        with DB_LOCK, connect_db() as db:
            rows = db.execute(
                """SELECT id, title, genre, status, views, likes, created_at, review_reason
                   FROM stories WHERE creator_id = ? ORDER BY created_at DESC""",
                (user["id"],),
            ).fetchall()
            warning_rows = db.execute(
                "SELECT reason, created_at FROM warnings WHERE user_id = ? ORDER BY id DESC LIMIT 10",
                (user["id"],),
            ).fetchall()
            warning_count = db.execute(
                "SELECT COUNT(*) AS count FROM warnings WHERE user_id = ?",
                (user["id"],),
            ).fetchone()["count"]
            suspension = db.execute(
                """SELECT suspended_until, reason FROM creator_suspensions
                   WHERE user_id = ? AND suspended_until > ?""",
                (user["id"], utc_now().isoformat()),
            ).fetchone()
            agreement = db.execute(
                "SELECT version FROM creator_agreements WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
            pending = db.execute(
                "SELECT COUNT(*) AS count FROM stories WHERE creator_id = ? AND status = 'pending'",
                (user["id"],),
            ).fetchone()["count"]
            payout_rows = db.execute(
                """SELECT period, amount_usd AS amount, payout_date AS date, status
                   FROM payouts WHERE creator_id = ? ORDER BY period DESC LIMIT 12""",
                (user["id"],),
            ).fetchall()
            payout = db.execute(
                """SELECT COALESCE(SUM(amount_usd), 0) AS amount
                   FROM payouts WHERE creator_id = ? AND period = ?""",
                (user["id"], f"{now.year:04d}-{now.month:02d}"),
            ).fetchone()["amount"]
            payout_account = db.execute(
                """SELECT recipient_email, provider, verified
                   FROM creator_payout_accounts WHERE user_id = ?""",
                (user["id"],),
            ).fetchone()
        return {
            "sharePercent": CREATOR_SHARE_PERCENT,
            "stories": [dict(row) for row in rows],
            "stats": {
                "storyCount": len(rows),
                "views": sum(row["views"] for row in rows),
                "likes": sum(row["likes"] for row in rows),
                "pending": pending,
                "warnings": warning_count,
                "estimatedEarnings": round(payout, 2),
            },
            "payoutDate": next_payment_date,
            "payouts": [dict(row) for row in payout_rows],
            "warnings": [dict(row) for row in warning_rows],
            "suspension": dict(suspension) if suspension else None,
            "creatorEligible": user["role"] == "creator" and agreement is not None
                and agreement["version"] == CREATOR_RULES_VERSION,
            "owner": user["role"] == "owner",
            "payoutAccount": dict(payout_account) if payout_account else None,
        }

    def do_POST(self):
        try:
            settle_due_periods()
            path = urlparse(self.path).path
            body = self.json_body()
            if path in ("/api/auth/register", "/api/auth/login"):
                if not self.origin_is_valid():
                    raise ApiError(403, "Origen de solicitud no permitido.")
                if path.endswith("register"):
                    self.register(body)
                else:
                    self.login(body)
                return
            if path == "/api/auth/logout":
                self.require_user()
                token = self.cookies()
                token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                with DB_LOCK, connect_db() as db:
                    db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                self.respond(200, {"ok": True}, {"Set-Cookie": f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
                return
            if path == "/api/stories":
                self.create_story(body)
                return
            if path == "/api/creator/apply":
                self.apply_as_creator(body)
                return
            if path == "/api/payout/account":
                self.update_payout_account(body)
                return
            if path == "/api/admin/payouts/run":
                self.run_scheduled_payouts(body)
                return
            match = re.fullmatch(r"/api/stories/([A-Za-z0-9-]+)/view", path)
            if match:
                self.record_view(match.group(1))
                return
            match = re.fullmatch(r"/api/stories/([A-Za-z0-9-]+)/like", path)
            if match:
                self.toggle_like(match.group(1))
                return
            match = re.fullmatch(r"/api/stories/([A-Za-z0-9-]+)/ad-free", path)
            if match:
                self.unlock_ad_free(match.group(1))
                return
            match = re.fullmatch(r"/api/admin/stories/([A-Za-z0-9-]+)/review", path)
            if match:
                self.review_story(match.group(1), body)
                return
            raise ApiError(404, "Ruta no encontrada.")
        except ApiError as error:
            self.fail(error)
        except Exception:
            self.respond(500, {"error": "Error interno del servidor."})
            raise

    def do_PATCH(self):
        self.do_POST()

    def register(self, body):
        email = str(body.get("email", "")).strip().casefold()
        username = str(body.get("username", "")).strip()
        password = str(body.get("password", ""))
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
            raise ApiError(400, "Escribe un correo válido.")
        if len(username) < 2 or len(username) > 40:
            raise ApiError(400, "El nombre debe tener entre 2 y 40 caracteres.")
        if len(password) < 12 or len(password) > 128:
            raise ApiError(400, "La contraseña debe tener entre 12 y 128 caracteres.")
        if OWNER_EMAIL and email == OWNER_EMAIL:
            raise ApiError(403, "Esta dirección está reservada para el propietario.")
        salt, digest = password_digest(password)
        user_id = str(uuid.uuid4())
        try:
            with DB_LOCK, connect_db() as db:
                db.execute(
                    """INSERT INTO users
                       (id, email, username, password_salt, password_hash, role, created_at)
                       VALUES (?, ?, ?, ?, ?, 'member', ?)""",
                    (user_id, email, username, salt, digest, utc_now().isoformat()),
                )
        except sqlite3.IntegrityError as error:
            raise ApiError(409, "Ya existe una cuenta con ese correo.") from error
        csrf, headers = self.create_session(user_id)
        with DB_LOCK, connect_db() as db:
            user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        headers["X-CSRF-Token"] = csrf
        self.respond(201, {"user": user_public(user), "csrfToken": csrf}, headers)

    def login(self, body):
        email = str(body.get("email", "")).strip().casefold()
        password = str(body.get("password", ""))
        if len(email) > 254 or len(password) > 128:
            raise ApiError(401, "Correo o contraseña incorrectos.")
        address = self.client_address[0]
        attempt_key = f"{address}:{email}"
        now = time.monotonic()
        with AUTH_LOCK:
            if len(AUTH_FAILURES) > 5000:
                for key, stamps in list(AUTH_FAILURES.items()):
                    if not any(now - stamp < 900 for stamp in stamps):
                        AUTH_FAILURES.pop(key, None)
            failures = [stamp for stamp in AUTH_FAILURES.get(attempt_key, []) if now - stamp < 900]
            AUTH_FAILURES[attempt_key] = failures
            if len(failures) >= 8:
                raise ApiError(429, "Demasiados intentos. Espera 15 minutos e inténtalo otra vez.")
        with DB_LOCK, connect_db() as db:
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not user["password_salt"] or user["password_hash"] == "disabled":
            password_digest(password, DUMMY_PASSWORD_SALT)
            with AUTH_LOCK:
                AUTH_FAILURES.setdefault(attempt_key, []).append(now)
            raise ApiError(401, "Correo o contraseña incorrectos.")
        salt, digest = password_digest(password, bytes.fromhex(user["password_salt"]))
        if not hmac.compare_digest(digest, user["password_hash"]):
            with AUTH_LOCK:
                AUTH_FAILURES.setdefault(attempt_key, []).append(now)
            raise ApiError(401, "Correo o contraseña incorrectos.")
        with AUTH_LOCK:
            AUTH_FAILURES.pop(attempt_key, None)
        csrf, headers = self.create_session(user["id"])
        headers["X-CSRF-Token"] = csrf
        self.respond(200, {"user": user_public(user), "csrfToken": csrf}, headers)

    def create_story(self, body):
        user = self.require_user()
        if user["role"] not in {"creator", "owner"}:
            raise ApiError(403, "Solicita acceso al programa de creadores antes de publicar.")
        if user["role"] == "creator":
            with DB_LOCK, connect_db() as db:
                agreement = db.execute(
                    "SELECT 1 FROM creator_agreements WHERE user_id = ? AND version = ?",
                    (user["id"], CREATOR_RULES_VERSION),
                ).fetchone()
                suspension = db.execute(
                    "SELECT suspended_until FROM creator_suspensions WHERE user_id = ?",
                    (user["id"],),
                ).fetchone()
            if not agreement:
                raise ApiError(403, "Lee y acepta los criterios vigentes del programa de creadores.")
            if suspension and suspension["suspended_until"] > utc_now().isoformat():
                raise ApiError(403, f"No puedes publicar hasta {suspension['suspended_until'][:10]} por una sanción activa.")
        title = str(body.get("title", "")).strip()
        description = str(body.get("description", "")).strip()
        genre = str(body.get("genre", "")).strip()
        keywords = body.get("keywords", [])
        accepted_rules = body.get("acceptedRules") is True
        if not accepted_rules:
            with DB_LOCK, connect_db() as db:
                count = add_warning(db, user["id"], "Intento de envío sin aceptar las reglas y confirmar los derechos del contenido.")
            raise ApiError(422, "Debes aceptar las reglas para enviar la historia.", {"warnings": count})
        if len(title) < 3 or len(title) > 70:
            raise ApiError(400, "El título debe tener entre 3 y 70 caracteres.")
        if len(description) < 10 or len(description) > 500:
            raise ApiError(400, "La descripción debe tener entre 10 y 500 caracteres.")
        if genre not in GENRES:
            raise ApiError(400, "Selecciona un género disponible.")
        if not isinstance(keywords, list) or not 1 <= len(keywords) <= 8:
            raise ApiError(400, "Añade entre 1 y 8 palabras clave.")
        keywords = [str(word).strip().lstrip("#")[:24] for word in keywords]
        if any(not word or not re.fullmatch(r"[\wáéíóúüñÁÉÍÓÚÜÑ -]+", word) for word in keywords):
            raise ApiError(400, "Las palabras clave solo pueden usar letras, números, espacios y guiones.")
        cover_bytes, cover_ext = decode_upload(body.get("coverData"), COVER_TYPES, MAX_COVER_BYTES, "portada")
        video_bytes, video_ext = decode_upload(body.get("videoData"), VIDEO_TYPES, MAX_VIDEO_BYTES, "video")
        story_id = str(uuid.uuid4())
        cover_name = f"{story_id}-cover{cover_ext}"
        video_name = f"{story_id}-video{video_ext}"
        try:
            (UPLOAD_DIR / cover_name).write_bytes(cover_bytes)
            (UPLOAD_DIR / video_name).write_bytes(video_bytes)
            with DB_LOCK, connect_db() as db:
                db.execute(
                    """INSERT INTO stories
                       (id, creator_id, title, description, genre, keywords, cover_path,
                        video_path, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                    (
                        story_id, user["id"], title, description, genre,
                        json.dumps(keywords, ensure_ascii=False), cover_name, video_name,
                        utc_now().isoformat(),
                    ),
                )
        except Exception:
            (UPLOAD_DIR / cover_name).unlink(missing_ok=True)
            (UPLOAD_DIR / video_name).unlink(missing_ok=True)
            raise
        self.respond(201, {
            "story": {
                "id": story_id,
                "title": title,
                "status": "pending",
                "message": "Enviada automáticamente a revisión. Aparecerá en Explorar cuando el propietario la apruebe.",
            }
        })

    def apply_as_creator(self, body):
        user = self.require_user()
        if body.get("acceptedRules") is not True:
            raise ApiError(422, "Debes aceptar los criterios y reglas del programa de creadores.")
        with DB_LOCK, connect_db() as db:
            current = db.execute("SELECT role FROM users WHERE id = ?", (user["id"],)).fetchone()
            agreement = db.execute(
                "SELECT version FROM creator_agreements WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
            if not current or current["role"] == "owner":
                raise ApiError(409, "La cuenta de propietario no necesita solicitar acceso.")
            if current["role"] == "creator" and agreement and agreement["version"] == CREATOR_RULES_VERSION:
                raise ApiError(409, "Ya formas parte del programa de creadores.")
            db.execute("UPDATE users SET role = 'creator' WHERE id = ?", (user["id"],))
            db.execute(
                """INSERT INTO creator_agreements (user_id, version, accepted_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET version = excluded.version, accepted_at = excluded.accepted_at""",
                (user["id"], CREATOR_RULES_VERSION, utc_now().isoformat()),
            )
        self.respond(200, {"role": "creator", "message": "¡Ya eres parte del programa! Prepara tu primera historia."})

    def update_payout_account(self, body):
        user = self.require_user()
        email = str(body.get("paypalEmail", "")).strip().casefold()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
            raise ApiError(400, "Introduce una dirección de PayPal válida.")
        with DB_LOCK, connect_db() as db:
            db.execute(
                """INSERT INTO creator_payout_accounts
                   (user_id, provider, recipient_email, verified, updated_at)
                   VALUES (?, 'paypal', ?, 0, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     provider = 'paypal',
                     recipient_email = excluded.recipient_email,
                     verified = 0,
                     updated_at = excluded.updated_at""",
                (user["id"], email, utc_now().isoformat()),
            )
        self.respond(200, {"configured": True, "provider": "paypal", "recipientEmail": email})

    def paypal_access_token(self):
        if not PAYPAL_CLIENT_ID or not PAYPAL_CLIENT_SECRET:
            raise ApiError(503, "Los pagos PayPal no están configurados en el servidor.")
        if PAYPAL_ENVIRONMENT not in {"sandbox", "live"}:
            raise ApiError(503, "El entorno de PayPal configurado no es válido.")
        api_host = "https://api-m.sandbox.paypal.com" if PAYPAL_ENVIRONMENT == "sandbox" else "https://api-m.paypal.com"
        credentials = base64.b64encode(
            f"{PAYPAL_CLIENT_ID}:{PAYPAL_CLIENT_SECRET}".encode("utf-8")
        ).decode("ascii")
        request = UrlRequest(
            f"{api_host}/v1/oauth2/token",
            data=urlencode({"grant_type": "client_credentials"}).encode("ascii"),
            headers={
                "Authorization": f"Basic {credentials}",
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return api_host, payload["access_token"]
        except HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise ApiError(502, "PayPal rechazó la autenticación.", {"providerDetail": detail}) from error
        except (OSError, json.JSONDecodeError, KeyError) as error:
            raise ApiError(502, "No se pudo contactar con PayPal.") from error

    def run_scheduled_payouts(self, body):
        owner = self.require_owner()
        if body.get("confirm") is not True:
            raise ApiError(422, "Confirma la ejecución de pagos reales.")
        if PAYPAL_ENVIRONMENT != "live":
            raise ApiError(409, "Los pagos reales están bloqueados mientras PayPal está en modo sandbox.")
        api_host, token = self.paypal_access_token()
        with DB_LOCK, connect_db() as db:
            rows = db.execute(
                """SELECT payouts.creator_id, payouts.period, payouts.amount_usd,
                          creator_payout_accounts.recipient_email
                   FROM payouts JOIN creator_payout_accounts
                     ON creator_payout_accounts.user_id = payouts.creator_id
                   WHERE payouts.status = 'scheduled'
                     AND payouts.amount_usd > 0
                   ORDER BY payouts.period ASC, payouts.creator_id ASC"""
            ).fetchall()
        if not rows:
            self.respond(200, {"executed": 0, "message": "No hay pagos pendientes para ejecutar."})
            return
        items = []
        payout_ids = []
        for index, row in enumerate(rows):
            sender_item_id = f"fabula-{row['period']}-{index + 1}"
            payout_ids.append((row["creator_id"], row["period"]))
            items.append({
                "recipient_type": "EMAIL",
                "amount": {
                    "value": f"{float(row['amount_usd']):.2f}",
                    "currency": "USD",
                },
                "receiver": row["recipient_email"],
                "note": f"Pago Fábula {row['period']} · 40% de participación",
                "sender_item_id": sender_item_id,
            })
        request = UrlRequest(
            f"{api_host}/v1/payments/payouts",
            data=json.dumps({
                "sender_batch_header": {
                    "sender_batch_id": f"fabula-{secrets.token_hex(8)}",
                    "email_subject": "Has recibido un pago de Fábula",
                    "email_message": "Gracias por participar en Fábula.",
                },
                "items": items,
            }).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            batch_id = payload["batch_header"]["payout_batch_id"]
        except HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise ApiError(502, "PayPal rechazó el lote de pagos.", {"providerDetail": detail}) from error
        except (OSError, json.JSONDecodeError, KeyError) as error:
            raise ApiError(502, "No se pudo crear el lote de pagos en PayPal.") from error
        with DB_LOCK, connect_db() as db:
            for creator_id, period in payout_ids:
                db.execute(
                    """UPDATE payouts
                       SET status = 'processing', provider = 'paypal',
                           provider_batch_id = ?
                       WHERE creator_id = ? AND period = ?""",
                    (batch_id, creator_id, period),
                )
        self.respond(200, {
            "executed": len(payout_ids),
            "providerBatchId": batch_id,
            "environment": PAYPAL_ENVIRONMENT,
        })

    def record_view(self, story_id):
        user, _ = self.current_user()
        if user and not self.origin_is_valid():
            raise ApiError(403, "Origen de solicitud no permitido.")
        csrf = None
        if user:
            _, csrf = self.current_user()
            if not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf or ""):
                raise ApiError(403, "La sesión expiró. Recarga la página e inténtalo de nuevo.")
        with DB_LOCK, connect_db() as db:
            story = db.execute(
                "SELECT id FROM stories WHERE id = ? AND status = 'approved'",
                (story_id,),
            ).fetchone()
            if not story:
                raise ApiError(404, "Historia no disponible.")
            db.execute("UPDATE stories SET views = views + 1 WHERE id = ?", (story_id,))
            if user:
                today = date_key()
                db.execute(
                    "INSERT INTO story_views (story_id, viewer_id, viewed_at) VALUES (?, ?, ?)",
                    (story_id, user["id"], utc_now().isoformat()),
                )
                existing = db.execute(
                    "SELECT coins FROM daily_rewards WHERE user_id = ? AND reward_date = ?",
                    (user["id"], today),
                ).fetchone()
                if existing:
                    reward = 0
                    balance = db.execute("SELECT coins FROM users WHERE id = ?", (user["id"],)).fetchone()["coins"]
                else:
                    reward = DAILY_COINS
                    db.execute(
                        "INSERT INTO daily_rewards (user_id, reward_date, story_id, coins) VALUES (?, ?, ?, ?)",
                        (user["id"], today, story_id, reward),
                    )
                    db.execute("UPDATE users SET coins = coins + ? WHERE id = ?", (reward, user["id"]))
                    db.execute(
                        """INSERT INTO coin_transactions (user_id, amount, reason, story_id, created_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (user["id"], reward, "Recompensa diaria por ver una historia", story_id, utc_now().isoformat()),
                    )
                    balance = db.execute("SELECT coins FROM users WHERE id = ?", (user["id"],)).fetchone()["coins"]
            else:
                reward = 0
                balance = 0
        self.respond(200, {"coinsEarned": reward, "coinBalance": balance})

    def unlock_ad_free(self, story_id):
        user = self.require_user()
        with DB_LOCK, connect_db() as db:
            story = db.execute(
                "SELECT id FROM stories WHERE id = ? AND status = 'approved'",
                (story_id,),
            ).fetchone()
            if not story:
                raise ApiError(404, "Historia no disponible.")
            unlocked = db.execute(
                "SELECT 1 FROM ad_free_unlocks WHERE user_id = ? AND story_id = ?",
                (user["id"], story_id),
            ).fetchone()
            balance = db.execute("SELECT coins FROM users WHERE id = ?", (user["id"],)).fetchone()["coins"]
            if unlocked:
                self.respond(200, {"unlocked": True, "charged": False, "coinBalance": balance})
                return
            if balance < AD_FREE_STORY_COST:
                raise ApiError(422, f"Necesitas {AD_FREE_STORY_COST} monedas para desbloquear esta historia sin anuncios.")
            now = utc_now().isoformat()
            db.execute("UPDATE users SET coins = coins - ? WHERE id = ?", (AD_FREE_STORY_COST, user["id"]))
            db.execute(
                """INSERT INTO ad_free_unlocks (user_id, story_id, coins_spent, unlocked_at)
                   VALUES (?, ?, ?, ?)""",
                (user["id"], story_id, AD_FREE_STORY_COST, now),
            )
            db.execute(
                """INSERT INTO coin_transactions (user_id, amount, reason, story_id, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (user["id"], -AD_FREE_STORY_COST, "Desbloqueo sin anuncios", story_id, now),
            )
            balance -= AD_FREE_STORY_COST
        self.respond(200, {"unlocked": True, "charged": True, "coinBalance": balance})

    def toggle_like(self, story_id):
        user = self.require_user()
        with DB_LOCK, connect_db() as db:
            story = db.execute(
                "SELECT id FROM stories WHERE id = ? AND status = 'approved'",
                (story_id,),
            ).fetchone()
            if not story:
                raise ApiError(404, "Historia no disponible.")
            existing = db.execute(
                "SELECT 1 FROM story_likes WHERE user_id = ? AND story_id = ?",
                (user["id"], story_id),
            ).fetchone()
            if existing:
                db.execute("DELETE FROM story_likes WHERE user_id = ? AND story_id = ?", (user["id"], story_id))
                liked = False
            else:
                db.execute(
                    "INSERT INTO story_likes (user_id, story_id, created_at) VALUES (?, ?, ?)",
                    (user["id"], story_id, utc_now().isoformat()),
                )
                liked = True
            db.execute(
                "UPDATE stories SET likes = (SELECT COUNT(*) FROM story_likes WHERE story_id = ?) WHERE id = ?",
                (story_id, story_id),
            )
            likes = db.execute("SELECT likes FROM stories WHERE id = ?", (story_id,)).fetchone()["likes"]
        self.respond(200, {"liked": liked, "likes": likes})

    def review_story(self, story_id, body):
        user = self.require_owner()
        action = body.get("action")
        reason = str(body.get("reason", "")).strip()
        if action not in {"approve", "reject"}:
            raise ApiError(400, "Selecciona aprobar o rechazar.")
        if action == "reject" and len(reason) < 8:
            raise ApiError(400, "Explica el motivo del rechazo (al menos 8 caracteres).")
        status = "approved" if action == "approve" else "rejected"
        with DB_LOCK, connect_db() as db:
            story = db.execute("SELECT creator_id FROM stories WHERE id = ? AND status = 'pending'", (story_id,)).fetchone()
            if not story:
                raise ApiError(404, "La historia ya no está pendiente.")
            db.execute(
                """UPDATE stories SET status = ?, review_reason = ?, reviewed_at = ?
                   WHERE id = ? AND status = 'pending'""",
                (status, reason, utc_now().isoformat(), story_id),
            )
            warning_count = None
            if action == "reject":
                warning_count = add_warning(db, story["creator_id"], reason, story_id)
                if warning_count >= 3:
                    suspended_until = (utc_now() + timedelta(days=7)).isoformat()
                    db.execute(
                        """INSERT INTO creator_suspensions (user_id, suspended_until, reason, created_at)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(user_id) DO UPDATE SET
                             suspended_until = MAX(creator_suspensions.suspended_until, excluded.suspended_until),
                             reason = excluded.reason,
                             created_at = excluded.created_at""",
                        (story["creator_id"], suspended_until, "Tres o más amonestaciones: pausa de publicaciones por 7 días.", utc_now().isoformat()),
                    )
        self.respond(200, {"status": status, "warnings": warning_count})

    def serve_static(self, path):
        decoded = unquote(path)
        relative = decoded.lstrip("/") or "index.html"
        if relative not in {"index.html", "app.js", "styles.css"}:
            self.respond(404, {"error": "Archivo no encontrado."})
            return
        file_path = ROOT / relative
        if not file_path.is_file():
            self.respond(404, {"error": "Archivo no encontrado."})
            return
        data = file_path.read_bytes()
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def serve_upload(self, path):
        relative = unquote(path.removeprefix("/uploads/"))
        if not re.fullmatch(r"[a-f0-9-]{36}-(?:cover|video)\.(?:jpg|png|webp|mp4|webm|mov)", relative):
            self.respond(404, {"error": "Archivo no encontrado."})
            return
        file_path = (UPLOAD_DIR / relative).resolve()
        if file_path.parent != UPLOAD_DIR.resolve() or not file_path.is_file():
            self.respond(404, {"error": "Archivo no encontrado."})
            return
        with DB_LOCK, connect_db() as db:
            story = db.execute(
                """SELECT id, creator_id, status FROM stories
                   WHERE cover_path = ? OR video_path = ?""",
                (relative, relative),
            ).fetchone()
        if not story:
            self.respond(404, {"error": "Archivo no encontrado."})
            return
        if story["status"] != "approved":
            user, _ = self.current_user()
            if not user or (user["role"] != "owner" and user["id"] != story["creator_id"]):
                self.respond(404, {"error": "Archivo no encontrado."})
                return
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(file_path.stat().st_size))
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        with file_path.open("rb") as upload:
            while chunk := upload.read(64 * 1024):
                self.wfile.write(chunk)



def serve(host="0.0.0.0", port=None):
    init_db()
    settle_due_periods()
    port = port or int(os.environ.get("PORT", "4173"))
    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=payout_scheduler, daemon=True).start()
    print(f"Fábula está disponible en http://127.0.0.1:{port}")
    if not OWNER_EMAIL:
        print("Aviso: OWNER_EMAIL no está configurado; el panel de revisión permanece deshabilitado.")
    elif not db_has_owner():
        print("Aviso: crea el propietario con `python3 setup_owner.py` antes de habilitar las revisiones.")
    server.serve_forever()


def payout_scheduler():
    import time

    while True:
        try:
            settle_due_periods()
        except Exception as error:
            print(f"No se pudo actualizar el calendario de pagos: {error}")
        time.sleep(60 * 60)


def db_has_owner():
    with DB_LOCK, connect_db() as db:
        return db.execute("SELECT 1 FROM users WHERE role = 'owner' LIMIT 1").fetchone() is not None


if __name__ == "__main__":
    init_db()
    settle_due_periods()
    serve()
