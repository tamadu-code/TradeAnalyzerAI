from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SQLITE_PATH = PROJECT_ROOT / "data" / "app.db"


class CryptoBox:
    """Fernet AES + HMAC encryption for stored broker tokens & password hashing."""

    def __init__(self, encryption_key: str | None = None, session_secret: str | None = None) -> None:
        is_prod = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PROJECT_ID"))
        raw_key = encryption_key or os.environ.get("ENCRYPTION_KEY", "")
        if not raw_key:
            if is_prod:
                raise RuntimeError("ENCRYPTION_KEY must be set in production.")
            # Deterministic dev fallback derived from local machine path if unset in tests
            seed = hashlib.sha256(b"tradeanalyzer-local-dev-key").digest()
            raw_key = base64.urlsafe_b64encode(seed).decode("ascii")
        self._fernet = Fernet(raw_key.encode("ascii"))
        raw_secret = session_secret or os.environ.get("SESSION_SECRET", "")
        if not raw_secret:
            if is_prod:
                raise RuntimeError("SESSION_SECRET must be set in production.")
            raw_secret = "tradeanalyzer-dev-session-secret-change-in-prod"
        self._session_secret = raw_secret.encode("utf-8")

    def encrypt(self, plaintext: str | None) -> str | None:
        if not plaintext:
            return None
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str | None) -> str | None:
        if not ciphertext:
            return None
        return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")

    @staticmethod
    def hash_password(password: str) -> str:
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
        return f"pbkdf2_sha256$310000${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(dk).decode()}"

    @staticmethod
    def verify_password(password: str, stored: str) -> bool:
        try:
            algo, iters_s, salt_b64, dk_b64 = stored.split("$", 3)
            if algo != "pbkdf2_sha256":
                return False
            salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
            expected = base64.urlsafe_b64decode(dk_b64.encode("ascii"))
            got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters_s))
            return hmac.compare_digest(got, expected)
        except Exception:
            return False

    def create_session_token(self, user_id: str, role: str, ttl_seconds: int = 30 * 86400) -> str:
        payload = {"uid": user_id, "role": role, "exp": int(time.time()) + ttl_seconds}
        raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
        sig = hmac.new(self._session_secret, raw.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{raw}.{sig}"

    def verify_session_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        try:
            raw, sig = token.rsplit(".", 1)
            expected = hmac.new(self._session_secret, raw.encode("ascii"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected):
                return None
            payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            return payload
        except Exception:
            return None


PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'friend')),
    password_hash TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    risk_pct DOUBLE PRECISION NOT NULL DEFAULT 0.5 CHECK (risk_pct >= 0.25 AND risk_pct <= 2.0),
    risk_mode TEXT NOT NULL DEFAULT 'pct',
    risk_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    target_rr DOUBLE PRECISION NOT NULL DEFAULT 2.0,
    execution_mode TEXT NOT NULL DEFAULT 'Demo Autonomous',
    account_mode TEXT NOT NULL DEFAULT 'demo',
    deriv_account_id TEXT,
    deriv_currency TEXT DEFAULT 'USD',
    deriv_balance DOUBLE PRECISION DEFAULT 0.0,
    deriv_pat_enc TEXT,
    deriv_app_id_enc TEXT,
    telegram_chat_id TEXT,
    risk_disclosure_accepted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_active ON users(active);

CREATE TABLE IF NOT EXISTS invites (
    code TEXT PRIMARY KEY,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    used_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    used_by_name TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    used_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_invites_used_at ON invites(used_at);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS practice_wallets (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    balance DOUBLE PRECISION NOT NULL DEFAULT 10000.0,
    state_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS sent_alerts (
    alert_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    chat_id TEXT,
    sent_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sent_alerts_kind ON sent_alerts(kind);
"""

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'friend')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    risk_pct REAL NOT NULL DEFAULT 0.5 CHECK (risk_pct >= 0.25 AND risk_pct <= 2.0),
    risk_mode TEXT NOT NULL DEFAULT 'pct',
    risk_usd REAL NOT NULL DEFAULT 0.0,
    target_rr REAL NOT NULL DEFAULT 2.0,
    execution_mode TEXT NOT NULL DEFAULT 'Demo Autonomous',
    account_mode TEXT NOT NULL DEFAULT 'demo',
    deriv_account_id TEXT,
    deriv_currency TEXT DEFAULT 'USD',
    deriv_balance REAL DEFAULT 0.0,
    deriv_pat_enc TEXT,
    deriv_app_id_enc TEXT,
    telegram_chat_id TEXT,
    risk_disclosure_accepted_at TEXT,
    plan TEXT NOT NULL DEFAULT 'free',
    pro_expires_at INTEGER,
    price_tier TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
CREATE INDEX IF NOT EXISTS idx_users_active ON users(active);

CREATE TABLE IF NOT EXISTS invites (
    code TEXT PRIMARY KEY,
    created_by TEXT,
    used_by_user_id TEXT,
    used_by_name TEXT,
    created_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_invites_used_at ON invites(used_at);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS practice_wallets (
    user_id TEXT PRIMARY KEY,
    balance REAL NOT NULL DEFAULT 10000.0,
    state_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS sent_alerts (
    alert_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    chat_id TEXT,
    sent_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sent_alerts_kind ON sent_alerts(kind);
"""


class AuthStore:
    """PostgreSQL-first (Railway Postgres / Supabase-compatible) user & encrypted broker vault.

    Automatically uses PostgreSQL when `DATABASE_URL` is configured, and falls back to a local
    SQLite database for zero-config local dev & unit tests.
    """

    def __init__(
        self,
        database_url: str | None = None,
        sqlite_path: Path | None = None,
        crypto: CryptoBox | None = None,
    ) -> None:
        self.database_url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
        self.is_postgres = self.database_url.startswith("postgres://") or self.database_url.startswith("postgresql://")
        self.sqlite_path = sqlite_path or DEFAULT_SQLITE_PATH
        self.crypto = crypto or CryptoBox()
        self._init_schema()

    def _connect(self):
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(self.database_url, row_factory=dict_row, autocommit=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.sqlite_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _ph(self) -> str:
        return "%s" if self.is_postgres else "?"

    def _init_schema(self) -> None:
        with self._connect() as conn:
            if self.is_postgres:
                with conn.cursor() as cur:
                    for stmt in PG_SCHEMA.strip().split(";"):
                        s = stmt.strip()
                        if s:
                            cur.execute(s)
                    # Non-destructive constraint upgrade for existing Railway Postgres DBs (up to 2.0% risk)
                    try:
                        cur.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_risk_pct_check")
                        cur.execute("ALTER TABLE users ADD CONSTRAINT users_risk_pct_check CHECK (risk_pct >= 0.25 AND risk_pct <= 2.0)")
                    except Exception:
                        pass
                    # Non-destructive column upgrades for personalized Fixed-$ Risk Shield, Custom R:R & Freemium Pro plans
                    try:
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS risk_mode TEXT NOT NULL DEFAULT 'pct'")
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS risk_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0")
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS target_rr DOUBLE PRECISION NOT NULL DEFAULT 2.0")
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS plan TEXT NOT NULL DEFAULT 'free'")
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS pro_expires_at BIGINT")
                        cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS price_tier TEXT NOT NULL DEFAULT ''")
                    except Exception:
                        pass
            else:
                conn.executescript(SQLITE_SCHEMA)
                cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
                if "risk_mode" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN risk_mode TEXT NOT NULL DEFAULT 'pct'")
                if "risk_usd" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN risk_usd REAL NOT NULL DEFAULT 0.0")
                if "target_rr" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN target_rr REAL NOT NULL DEFAULT 2.0")
                if "plan" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'")
                if "pro_expires_at" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN pro_expires_at INTEGER")
                if "price_tier" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN price_tier TEXT NOT NULL DEFAULT ''")
                conn.commit()

    def _row_to_public_user(self, row: Any) -> dict[str, Any]:
        d = dict(row)
        created = d.get("created_at")
        if hasattr(created, "isoformat"):
            created = created.isoformat()
        disc = d.get("risk_disclosure_accepted_at")
        if hasattr(disc, "isoformat"):
            disc = disc.isoformat()
        now_ep = int(time.time())
        raw_plan = str(d.get("plan") or "free").strip().lower()
        exp_raw = d.get("pro_expires_at")
        pro_exp = int(exp_raw) if exp_raw is not None else None
        if d["role"] == "owner":
            is_pro = True
            eff_plan = "pro"
            days_left = None
            pro_label = "Owner"
        elif raw_plan == "pro" and (pro_exp is None or pro_exp > now_ep):
            is_pro = True
            eff_plan = "pro"
            if pro_exp is None:
                days_left = None
                pro_label = "Pro · Lifetime"
            else:
                days_left = max(1, int((pro_exp - now_ep + 86399) // 86400))
                pro_label = f"Pro · {days_left}d left"
        else:
            is_pro = False
            eff_plan = "free"
            days_left = 0 if (raw_plan == "pro" and pro_exp is not None) else None
            pro_label = "Free"
        return {
            "id": d["id"],
            "email": d["email"],
            "name": d["name"],
            "role": d["role"],
            "active": bool(d["active"]),
            "price_tier": str(d.get("price_tier") or ""),
            "plan": eff_plan,
            "is_pro": is_pro,
            "pro_expires_at": pro_exp,
            "pro_days_left": days_left,
            "pro_label": pro_label,
            "risk_pct": float(d["risk_pct"]),
            "risk_mode": str(d.get("risk_mode") or "pct"),
            "risk_usd": round(float(d.get("risk_usd") or 0.0), 2),
            "target_rr": round(max(1.5, min(4.0, float(d.get("target_rr") or 2.0))), 2),
            "execution_mode": d["execution_mode"],
            "account_mode": d["account_mode"] or "demo",
            "deriv_account_id": d.get("deriv_account_id"),
            "deriv_currency": d.get("deriv_currency") or "USD",
            "deriv_balance": float(d.get("deriv_balance") or 0.0),
            "broker_connected": bool(d.get("deriv_pat_enc") and d.get("deriv_app_id_enc")),
            "telegram_connected": bool(d.get("telegram_chat_id")),
            "telegram_chat_id": d.get("telegram_chat_id"),
            "risk_disclosure_accepted_at": disc,
            "created_at": created,
        }

    def has_owner(self) -> bool:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT COUNT(*) AS cnt FROM users WHERE role = {p}", ("owner",))
            row = cur.fetchone()
            return int(row["cnt"] if isinstance(row, dict) else row[0]) > 0

    def create_user(
        self,
        email: str,
        name: str,
        password: str,
        role: str = "friend",
        risk_pct: float = 0.5,
        account_mode: str = "demo",
        deriv_pat: str | None = None,
        deriv_app_id: str | None = None,
        deriv_account_id: str | None = None,
        deriv_currency: str = "USD",
        deriv_balance: float = 0.0,
        telegram_chat_id: str | None = None,
        accepted_disclosure: bool = True,
    ) -> dict[str, Any]:
        uid = str(uuid.uuid4())
        email_norm = email.strip().lower()
        pw_hash = self.crypto.hash_password(password)
        pat_enc = self.crypto.encrypt(deriv_pat) if deriv_pat else None
        app_enc = self.crypto.encrypt(deriv_app_id) if deriv_app_id else None
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        disc_at = now_iso if accepted_disclosure else None
        max_risk = 2.0 if role == "owner" else 1.0
        risk_clamped = round(max(0.25, min(max_risk, float(risk_pct))), 2)
        p = self._ph()

        sql = (
            f"INSERT INTO users (id, email, name, role, password_hash, active, risk_pct, execution_mode, "
            f"account_mode, deriv_account_id, deriv_currency, deriv_balance, deriv_pat_enc, deriv_app_id_enc, "
            f"telegram_chat_id, risk_disclosure_accepted_at, created_at) "
            f"VALUES ({', '.join([p] * 17)})"
        )
        params = (
            uid,
            email_norm,
            name.strip(),
            role,
            pw_hash,
            True if self.is_postgres else 1,
            risk_clamped,
            "Demo Autonomous",
            account_mode.lower(),
            deriv_account_id,
            deriv_currency,
            float(deriv_balance),
            pat_enc,
            app_enc,
            telegram_chat_id.strip() if telegram_chat_id else None,
            disc_at,
            now_iso,
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            if not self.is_postgres:
                conn.commit()
        user = self.get_user_by_id(uid)
        assert user is not None
        return user

    def authenticate(self, email: str, password: str) -> dict[str, Any] | None:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM users WHERE email = {p}", (email.strip().lower(),))
            row = cur.fetchone()
            if not row:
                return None
            if not self.crypto.verify_password(password, row["password_hash"]):
                return None
            return self._row_to_public_user(row)

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM users WHERE id = {p}", (user_id,))
            row = cur.fetchone()
            return self._row_to_public_user(row) if row else None

    def get_user_by_telegram_chat_id(self, chat_id: str) -> dict[str, Any] | None:
        cid = str(chat_id or "").strip()
        if not cid:
            return None
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM users WHERE telegram_chat_id = {p} LIMIT 1", (cid,))
            row = cur.fetchone()
            return self._row_to_public_user(row) if row else None

    def get_user_broker_credentials(self, user_id: str) -> dict[str, str] | None:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT deriv_pat_enc, deriv_app_id_enc, deriv_account_id, account_mode FROM users WHERE id = {p}",
                (user_id,),
            )
            row = cur.fetchone()
            if not row or not row["deriv_pat_enc"] or not row["deriv_app_id_enc"]:
                return None
            pat = self.crypto.decrypt(row["deriv_pat_enc"])
            app_id = self.crypto.decrypt(row["deriv_app_id_enc"])
            if not pat or not app_id:
                return None
            return {
                "deriv_pat": pat,
                "deriv_app_id": app_id,
                "account_id": row["deriv_account_id"] or "",
                "account_mode": row["account_mode"] or "demo",
            }

    def list_users(self, role: str | None = None) -> list[dict[str, Any]]:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            if role:
                cur.execute(f"SELECT * FROM users WHERE role = {p} ORDER BY created_at DESC", (role,))
            else:
                cur.execute("SELECT * FROM users ORDER BY created_at DESC")
            return [self._row_to_public_user(r) for r in cur.fetchall()]

    def list_active_friends_with_creds(self) -> list[dict[str, Any]]:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            active_val = True if self.is_postgres else 1
            cur.execute(
                f"SELECT * FROM users WHERE role = {p} AND active = {p} AND deriv_pat_enc IS NOT NULL",
                ("friend", active_val),
            )
            out: list[dict[str, Any]] = []
            for row in cur.fetchall():
                pub = self._row_to_public_user(row)
                pub["_deriv_pat"] = self.crypto.decrypt(row["deriv_pat_enc"])
                pub["_deriv_app_id"] = self.crypto.decrypt(row["deriv_app_id_enc"])
                out.append(pub)
            return out

    def update_user_settings(
        self,
        user_id: str,
        active: bool | None = None,
        risk_pct: float | None = None,
        risk_mode: str | None = None,
        risk_usd: float | None = None,
        target_rr: float | None = None,
        execution_mode: str | None = None,
        telegram_chat_id: str | None = None,
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        values: list[Any] = []
        p = self._ph()
        if active is not None:
            fields.append(f"active = {p}")
            values.append(bool(active) if self.is_postgres else (1 if active else 0))
        if risk_pct is not None:
            existing = self.get_user_by_id(user_id)
            max_risk = 2.0 if (existing and existing.get("role") == "owner") else 1.0
            fields.append(f"risk_pct = {p}")
            values.append(round(max(0.25, min(max_risk, float(risk_pct))), 2))
        if risk_mode is not None:
            clean_rm = "fixed_usd" if str(risk_mode).strip().lower() == "fixed_usd" else "pct"
            fields.append(f"risk_mode = {p}")
            values.append(clean_rm)
        if risk_usd is not None:
            fields.append(f"risk_usd = {p}")
            values.append(round(max(0.0, min(500.0, float(risk_usd))), 2))
        if target_rr is not None:
            fields.append(f"target_rr = {p}")
            values.append(round(max(1.5, min(4.0, float(target_rr))), 2))
        if execution_mode is not None:
            fields.append(f"execution_mode = {p}")
            values.append(execution_mode)
        if telegram_chat_id is not None:
            fields.append(f"telegram_chat_id = {p}")
            values.append(telegram_chat_id.strip() or None)
        if not fields:
            return self.get_user_by_id(user_id)
        values.append(user_id)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = {p}", tuple(values))
            if not self.is_postgres:
                conn.commit()
        return self.get_user_by_id(user_id)

    def update_user_broker(
        self,
        user_id: str,
        deriv_pat: str,
        deriv_app_id: str,
        deriv_account_id: str,
        account_mode: str,
        deriv_currency: str,
        deriv_balance: float,
    ) -> dict[str, Any] | None:
        p = self._ph()
        pat_enc = self.crypto.encrypt(deriv_pat)
        app_enc = self.crypto.encrypt(deriv_app_id)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE users SET deriv_pat_enc = {p}, deriv_app_id_enc = {p}, deriv_account_id = {p}, "
                f"account_mode = {p}, deriv_currency = {p}, deriv_balance = {p} WHERE id = {p}",
                (pat_enc, app_enc, deriv_account_id, account_mode.lower(), deriv_currency, float(deriv_balance), user_id),
            )
            if not self.is_postgres:
                conn.commit()
        return self.get_user_by_id(user_id)

    def create_invite(self, created_by: str | None = None) -> dict[str, Any]:
        code = f"LSF-INV-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO invites (code, created_by, created_at) VALUES ({p}, {p}, {p})",
                (code, created_by, now_iso),
            )
            if not self.is_postgres:
                conn.commit()
        return {"code": code, "used": False, "used_by": None, "created_utc": now_iso[:16].replace("T", " ") + " UTC"}

    def list_invites(self, limit: int = 20) -> list[dict[str, Any]]:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM invites ORDER BY created_at DESC LIMIT {p}", (limit,))
            out: list[dict[str, Any]] = []
            for r in cur.fetchall():
                d = dict(r)
                created = d.get("created_at")
                if hasattr(created, "strftime"):
                    created_s = created.strftime("%Y-%m-%d %H:%M UTC")
                else:
                    created_s = str(created or "")[:16].replace("T", " ") + " UTC"
                out.append(
                    {
                        "code": d["code"],
                        "used": d.get("used_at") is not None,
                        "used_by": d.get("used_by_name"),
                        "created_utc": created_s,
                    }
                )
            return out

    def get_valid_invite(self, code: str) -> dict[str, Any] | None:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT * FROM invites WHERE code = {p} AND used_at IS NULL", (code.strip().upper(),))
            row = cur.fetchone()
            return dict(row) if row else None

    def mark_invite_used(self, code: str, user_id: str, user_name: str) -> None:
        p = self._ph()
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE invites SET used_by_user_id = {p}, used_by_name = {p}, used_at = {p} WHERE code = {p}",
                (user_id, user_name, now_iso, code.strip().upper()),
            )
            if not self.is_postgres:
                conn.commit()

    # ── App-Wide Commercial Settings (Invite-Only vs Open Signup & Deriv Affiliate URL) ──
    def get_setting(self, key: str, default: str = "") -> str:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT value FROM app_settings WHERE key = {p}", (key,))
            row = cur.fetchone()
            if not row:
                return default
            return str(row["value"] if isinstance(row, dict) else row[0])

    def set_setting(self, key: str, value: str) -> None:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            if self.is_postgres:
                cur.execute(
                    f"INSERT INTO app_settings (key, value) VALUES ({p}, {p}) "
                    f"ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (key, str(value)),
                )
            else:
                cur.execute(
                    f"INSERT OR REPLACE INTO app_settings (key, value) VALUES ({p}, {p})",
                    (key, str(value)),
                )
                conn.commit()

    def is_open_signup(self) -> bool:
        return self.get_setting("open_signup", "false").strip().lower() == "true"

    def set_open_signup(self, enabled: bool) -> bool:
        self.set_setting("open_signup", "true" if enabled else "false")
        return bool(enabled)

    def get_deriv_signup_url(self) -> str:
        env_default = os.environ.get("DERIV_SIGNUP_URL", "").strip() or "https://deriv.com/signup/"
        stored = self.get_setting("deriv_signup_url", "").strip()
        return stored or env_default

    def set_deriv_signup_url(self, url: str) -> str:
        clean = (url or "").strip() or "https://deriv.com/signup/"
        self.set_setting("deriv_signup_url", clean)
        return clean

    # ── Freemium Pro Plan Management, Early-Bird Cap & Grandfathering ──
    def get_early_bird_limit(self) -> int:
        raw = self.get_setting("pro_early_bird_limit", "50").strip()
        try:
            return max(0, int(raw))
        except ValueError:
            return 50

    def count_early_bird_users(self) -> int:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT COUNT(*) AS cnt FROM users WHERE role = {p} AND price_tier = {p}",
                ("friend", "early_bird_15"),
            )
            row = cur.fetchone()
        if not row:
            return 0
        return int(row["cnt"] if isinstance(row, dict) else row[0])

    def set_user_plan(self, user_id: str, plan: str, days: int | None = None) -> dict[str, Any] | None:
        existing = self.get_user_by_id(user_id)
        if not existing:
            return None
        if existing.get("role") == "owner":
            return existing
        clean_plan = "pro" if str(plan).strip().lower() == "pro" else "free"
        now_ep = int(time.time())
        tier = str(existing.get("price_tier") or "").strip()
        if clean_plan == "free":
            new_exp: int | None = None
        else:
            if not tier:
                eb_limit = self.get_early_bird_limit()
                tier = "early_bird_15" if self.count_early_bird_users() < eb_limit else "standard_25"
            if days is None or int(days) <= 0:
                new_exp = None  # Lifetime Pro
            else:
                cur_exp = existing.get("pro_expires_at")
                base_ep = int(cur_exp) if (existing.get("is_pro") and cur_exp and int(cur_exp) > now_ep) else now_ep
                new_exp = base_ep + int(days) * 86400
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE users SET plan = {p}, pro_expires_at = {p}, price_tier = {p} WHERE id = {p}",
                (clean_plan, new_exp, tier, user_id),
            )
            if not self.is_postgres:
                conn.commit()
        return self.get_user_by_id(user_id)

    def get_pro_offer(self, user: dict[str, Any] | None = None) -> dict[str, Any]:
        eb_price = self.get_setting("pro_price_label", "").strip() or "$15 / month"
        std_price = self.get_setting("pro_standard_price_label", "").strip() or "$25 / month"
        eb_limit = self.get_early_bird_limit()
        eb_used = self.count_early_bird_users()
        eb_remaining = max(0, eb_limit - eb_used)
        eb_active = eb_remaining > 0

        eb_url = self.get_setting("pro_payment_url", "").strip()
        std_url = self.get_setting("pro_standard_payment_url", "").strip()
        custom_info = self.get_setting("pro_payment_info", "").strip()

        user_tier = str((user or {}).get("price_tier") or "").strip()
        grandfathered = user_tier == "early_bird_15"

        if grandfathered:
            eff_price = eb_price
            eff_url = eb_url
            spot_badge = "Early-Bird Rate Locked Forever"
            default_info = (
                f"Your Early-Bird rate ({eb_price}) is locked forever — even after standard pricing ({std_price}) begins. "
                f"Renew at {eb_price} and send your account email for instant activation."
            )
        elif eb_active:
            eff_price = eb_price
            eff_url = eb_url
            spot_badge = f"Early-Bird: {eb_remaining} of {eb_limit} spots left (Reg. {std_price})"
            default_info = (
                f"Early-Bird Launch ({eb_price} locked forever — regular {std_price}, {eb_remaining} of {eb_limit} spots left). "
                f"Option 1: Pay {eb_price} (or Naira equivalent) & send your account email for instant Pro activation. "
                f"Option 2: Open & fund a Deriv account via 'Create Free Deriv' and send your Deriv ID + email to get your first 30 days of Pro FREE!"
            )
        else:
            eff_price = std_price
            eff_url = std_url or eb_url
            spot_badge = "Standard Pro Plan (Early-Bird sold out)"
            default_info = (
                f"Standard Pro Plan ({std_price}). "
                f"Option 1: Pay {std_price} (or Naira equivalent) & send your account email for instant Pro activation. "
                f"Option 2: Open & fund a Deriv account via 'Create Free Deriv' and send your Deriv ID + email to get your first 30 days of Pro FREE!"
            )

        return {
            "price_label": eff_price,
            "early_bird_price_label": eb_price,
            "standard_price_label": std_price,
            "early_bird_limit": eb_limit,
            "early_bird_used": eb_used,
            "early_bird_remaining": eb_remaining,
            "early_bird_active": eb_active,
            "grandfathered": grandfathered,
            "spot_badge": spot_badge,
            "payment_info": custom_info or default_info,
            "payment_url": eff_url,
            "standard_payment_url": std_url,
            "community_url": self.get_setting("pro_community_url", "").strip(),
        }

    def set_pro_offer(
        self,
        price_label: str | None = None,
        payment_info: str | None = None,
        payment_url: str | None = None,
        community_url: str | None = None,
        standard_price_label: str | None = None,
        standard_payment_url: str | None = None,
        early_bird_limit: int | None = None,
    ) -> dict[str, Any]:
        if price_label is not None:
            self.set_setting("pro_price_label", price_label.strip() or "$15 / month")
        if standard_price_label is not None:
            self.set_setting("pro_standard_price_label", standard_price_label.strip() or "$25 / month")
        if early_bird_limit is not None:
            self.set_setting("pro_early_bird_limit", str(max(0, int(early_bird_limit))))
        if payment_info is not None:
            self.set_setting("pro_payment_info", payment_info.strip())
        if payment_url is not None:
            self.set_setting("pro_payment_url", payment_url.strip())
        if standard_payment_url is not None:
            self.set_setting("pro_standard_payment_url", standard_payment_url.strip())
        if community_url is not None:
            self.set_setting("pro_community_url", community_url.strip())
        return self.get_pro_offer()

    # ── Built-In $10,000 Virtual Practice Wallet (for new users without a Deriv account yet) ──
    def list_active_practice_friends(self) -> list[dict[str, Any]]:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            active_val = True if self.is_postgres else 1
            cur.execute(
                f"SELECT * FROM users WHERE role = {p} AND active = {p} AND deriv_pat_enc IS NULL",
                ("friend", active_val),
            )
            return [self._row_to_public_user(r) for r in cur.fetchall()]

    def get_practice_wallet(self, user_id: str) -> dict[str, Any]:
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT balance, state_json FROM practice_wallets WHERE user_id = {p}", (user_id,))
            row = cur.fetchone()
            if not row:
                default_state = {"open_trades": [], "closed_trades": [], "next_cid": 900001}
                self.save_practice_wallet(user_id, 10000.0, default_state)
                return {"balance": 10000.0, **default_state}
            bal = float(row["balance"] if isinstance(row, dict) else row[0])
            raw_json = row["state_json"] if isinstance(row, dict) else row[1]
            try:
                parsed = json.loads(raw_json or "{}")
            except Exception:
                parsed = {}
            return {
                "balance": round(bal, 2),
                "open_trades": list(parsed.get("open_trades") or []),
                "closed_trades": list(parsed.get("closed_trades") or []),
                "next_cid": int(parsed.get("next_cid") or 900001),
            }

    def save_practice_wallet(self, user_id: str, balance: float, state: dict[str, Any]) -> None:
        p = self._ph()
        payload = json.dumps(
            {
                "open_trades": list(state.get("open_trades") or [])[:20],
                "closed_trades": list(state.get("closed_trades") or [])[:80],
                "next_cid": int(state.get("next_cid") or 900001),
            }
        )
        bal = round(max(0.0, float(balance)), 2)
        with self._connect() as conn:
            cur = conn.cursor()
            if self.is_postgres:
                cur.execute(
                    f"INSERT INTO practice_wallets (user_id, balance, state_json) VALUES ({p}, {p}, {p}) "
                    f"ON CONFLICT (user_id) DO UPDATE SET balance = EXCLUDED.balance, state_json = EXCLUDED.state_json",
                    (user_id, bal, payload),
                )
            else:
                cur.execute(
                    f"INSERT OR REPLACE INTO practice_wallets (user_id, balance, state_json) VALUES ({p}, {p}, {p})",
                    (user_id, bal, payload),
                )
                conn.commit()

    # ---------- Persistent Telegram Alert Deduplication Ledger ----------
    def has_alert_been_sent(self, alert_key: str) -> bool:
        key = str(alert_key or "").strip()
        if not key:
            return False
        p = self._ph()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT 1 FROM sent_alerts WHERE alert_key = {p} LIMIT 1", (key,))
            return cur.fetchone() is not None

    def mark_alert_sent(self, alert_key: str, kind: str = "generic", chat_id: str | None = None) -> bool:
        """Atomically record an alert as SENT in persistent storage.

        Returns True if this call newly marked the alert (safe to send),
        or False if this exact alert_key was ALREADY sent previously.
        """
        key = str(alert_key or "").strip()
        if not key:
            return False
        p = self._ph()
        now_iso = datetime.now(tz=timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.cursor()
            if self.is_postgres:
                cur.execute(
                    f"INSERT INTO sent_alerts (alert_key, kind, chat_id, sent_at) VALUES ({p}, {p}, {p}, {p}) "
                    f"ON CONFLICT (alert_key) DO NOTHING",
                    (key, str(kind or "generic"), str(chat_id or "") or None, now_iso),
                )
                return bool(cur.rowcount and cur.rowcount > 0)
            cur.execute(
                f"INSERT OR IGNORE INTO sent_alerts (alert_key, kind, chat_id, sent_at) VALUES ({p}, {p}, {p}, {p})",
                (key, str(kind or "generic"), str(chat_id or "") or None, now_iso),
            )
            conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)

    def list_sent_alert_keys(self, kind: str | None = None, limit: int = 5000) -> set[str]:
        p = self._ph()
        lim = max(1, min(20000, int(limit)))
        with self._connect() as conn:
            cur = conn.cursor()
            if kind:
                cur.execute(
                    f"SELECT alert_key FROM sent_alerts WHERE kind = {p} ORDER BY sent_at DESC LIMIT {lim}",
                    (str(kind),),
                )
            else:
                cur.execute(f"SELECT alert_key FROM sent_alerts ORDER BY sent_at DESC LIMIT {lim}")
            rows = cur.fetchall()
            return {str(r["alert_key"] if isinstance(r, dict) else r[0]) for r in rows}
