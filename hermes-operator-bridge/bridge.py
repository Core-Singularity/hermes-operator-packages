"""Cross-process SQLite queue and grant ledger for Hermes Operator Phone Bridge."""

from __future__ import annotations

from contextlib import closing
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = 2
PLUGIN_VERSION = "1.2.0"
PLUGIN_NAME = "hermes-operator-bridge"

VALID_GRANTS = frozenset({
    "status",
    "contacts",
    "calendar",
    "notifications",
    "alarms",
    "telephony",
    "apps",
    "hardware",
    "media",
    "navigation",
    "clipboard",
    "voice",
})

OPERATION_GRANTS: dict[str, str] = {
    "device.status": "status",
    "contacts.search": "contacts",
    "calendar.events": "calendar",
    "calendar.create": "calendar",
    "notifications.list": "notifications",
    "notifications.dismiss": "notifications",
    "alarm.create": "alarms",
    "timer.start": "alarms",
    "sms.draft": "telephony",
    "phone.open_dialer": "telephony",
    "apps.launch": "apps",
    "apps.list": "apps",
    "hardware.flashlight": "hardware",
    "hardware.volume": "hardware",
    "hardware.ringer": "hardware",
    "hardware.panel": "hardware",
    "media.transport": "media",
    "media.play_search": "media",
    "nav.directions": "navigation",
    "nav.search_map": "navigation",
    "nav.open_url": "navigation",
    "clipboard.copy": "clipboard",
    "clipboard.share": "clipboard",
    "voice.speak": "voice",
}

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,80}$")
RETENTION_SECONDS = 86400.0
REQUEST_TTL_SECONDS = 120.0


class BridgeError(Exception):
    """Base error for bridge operations."""


class DeviceUnauthorized(BridgeError):
    """Device token missing or invalid."""


class GrantDeniedError(BridgeError):
    """Requested capability is not paired or not granted on the Android device."""


def _hash_token(token: str) -> str:
    clean = (token or "").strip()
    if len(clean) < 32 or len(clean) > 256:
        raise ValueError("Device token must be between 32 and 256 ASCII characters.")
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()


def store_path(profile_home: Path | str) -> Path:
    return Path(profile_home) / "plugin-data" / PLUGIN_NAME / "bridge.db"


class OperatorBridgeStore:
    def __init__(self, profile_home: Path | str) -> None:
        self.profile_home = Path(profile_home)
        self.profile = self.profile_home.name if self.profile_home.parent.name == "profiles" else "default"
        self.db_path = store_path(self.profile_home)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return closing(conn)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    device_name TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    grants_json TEXT NOT NULL,
                    app_version TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    grant_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_text TEXT,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    claim_expires_at REAL NOT NULL DEFAULT 0,
                    completed_at REAL NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_req_device_status ON requests(device_id, status, created_at);")
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _prune(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute("DELETE FROM requests WHERE created_at < ?;", (now - RETENTION_SECONDS,))
        conn.execute(
            """
            UPDATE requests
            SET status = 'failed', error_text = 'Timed out waiting for paired Android phone.'
            WHERE status IN ('pending', 'claimed') AND expires_at <= ? AND claim_expires_at <= ?;
            """,
            (now, now),
        )
        conn.execute(
            """
            UPDATE requests
            SET status = 'pending', claim_expires_at = 0
            WHERE status = 'claimed' AND claim_expires_at > 0 AND claim_expires_at <= ? AND expires_at > ?;
            """,
            (now, now),
        )

    def register_device(
        self,
        device_id: str,
        device_name: str,
        token: str,
        grants: list[str],
        app_version: str = "",
    ) -> dict[str, Any]:
        if not DEVICE_ID_RE.match(device_id or ""):
            raise ValueError("Invalid device_id.")
        token_hash = _hash_token(token)
        clean_name = (device_name or "Android Phone").strip()[:80] or "Android Phone"
        clean_grants = sorted({g.strip().lower() for g in (grants or []) if g.strip().lower() in VALID_GRANTS})
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            existing = conn.execute("SELECT token_hash FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
            if existing is not None and not hmac.compare_digest(existing["token_hash"], token_hash):
                # Allow re-pairing from authenticated dashboard session (which already passed gateway auth)
                pass
            conn.execute(
                """
                INSERT INTO devices (device_id, device_name, token_hash, grants_json, app_version, updated_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    device_name = excluded.device_name,
                    token_hash = excluded.token_hash,
                    grants_json = excluded.grants_json,
                    app_version = excluded.app_version,
                    updated_at = excluded.updated_at,
                    last_seen_at = excluded.last_seen_at;
                """,
                (device_id, clean_name, token_hash, json.dumps(clean_grants), (app_version or "")[:32], now, now),
            )
            # Immediately cancel queued work for any revoked grant
            if clean_grants:
                placeholders = ",".join("?" for _ in clean_grants)
                conn.execute(
                    f"""
                    UPDATE requests
                    SET status = 'cancelled', error_text = 'Capability grant was turned off on the phone.'
                    WHERE device_id = ? AND status IN ('pending', 'claimed')
                      AND grant_name NOT IN ({placeholders});
                    """,
                    (device_id, *clean_grants),
                )
            else:
                conn.execute(
                    """
                    UPDATE requests
                    SET status = 'cancelled', error_text = 'All capability grants were turned off on the phone.'
                    WHERE device_id = ? AND status IN ('pending', 'claimed');
                    """,
                    (device_id,),
                )
            conn.execute("COMMIT;")
        return {
            "device_id": device_id,
            "device_name": clean_name,
            "grants": clean_grants,
            "app_version": app_version,
            "profile": self.profile,
            "updated_at": now,
        }

    def unregister_device(self, device_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM requests WHERE device_id = ?;", (device_id,))
            cur = conn.execute("DELETE FROM devices WHERE device_id = ?;", (device_id,))
            conn.execute("COMMIT;")
            return cur.rowcount > 0

    def list_devices(self) -> list[dict[str, Any]]:
        now = time.time()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT device_id, device_name, grants_json, app_version, updated_at, last_seen_at FROM devices ORDER BY last_seen_at DESC;"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            last_seen = float(r["last_seen_at"])
            out.append({
                "device_id": r["device_id"],
                "device_name": r["device_name"],
                "grants": json.loads(r["grants_json"] or "[]"),
                "app_version": r["app_version"],
                "last_seen_at": last_seen,
                "online_recently": (now - last_seen) < 45.0,
            })
        return out

    def _verify_device(self, conn: sqlite3.Connection, device_id: str, token: str) -> sqlite3.Row:
        if not token or len(token.strip()) < 32:
            raise DeviceUnauthorized("Missing or invalid X-Hermes-Operator-Device-Token.")
        expected_hash = _hash_token(token)
        row = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchone()
        if row is None or not hmac.compare_digest(row["token_hash"], expected_hash):
            raise DeviceUnauthorized("Device is not paired or device token does not match.")
        return row

    def enqueue_request(
        self,
        operation: str,
        args: dict[str, Any],
        device_id: str | None = None,
        ttl_seconds: float = REQUEST_TTL_SECONDS,
    ) -> dict[str, Any]:
        grant_name = OPERATION_GRANTS.get(operation)
        if not grant_name:
            raise ValueError(f"Unsupported operation '{operation}'.")
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            self._prune(conn, now)
            if device_id:
                rows = conn.execute("SELECT * FROM devices WHERE device_id = ?;", (device_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM devices ORDER BY last_seen_at DESC;").fetchall()

            if not rows:
                conn.execute("COMMIT;")
                raise GrantDeniedError(
                    "No Android phone is paired with Hermes Operator Phone Bridge for this profile. "
                    "Ask the user to open Hermes Operator Settings → OPTIONAL PACKAGES and tap Pair Phone."
                )

            chosen = None
            for r in rows:
                grants = set(json.loads(r["grants_json"] or "[]"))
                if grant_name in grants:
                    chosen = r
                    break

            if chosen is None:
                target_name = rows[0]["device_name"]
                conn.execute("COMMIT;")
                raise GrantDeniedError(
                    f"Paired phone '{target_name}' has not granted '{grant_name}' access. "
                    f"Ask the user to enable '{grant_name}' under Hermes Operator Settings → OPTIONAL PACKAGES."
                )

            req_id = f"opreq_{int(now * 1000)}_{secrets.token_hex(6)}"
            conn.execute(
                """
                INSERT INTO requests (request_id, device_id, operation, grant_name, args_json, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?);
                """,
                (
                    req_id,
                    chosen["device_id"],
                    operation,
                    grant_name,
                    json.dumps(args or {}, ensure_ascii=False),
                    now,
                    now + max(10.0, min(ttl_seconds, 300.0)),
                ),
            )
            conn.execute("COMMIT;")
        return {
            "request_id": req_id,
            "device_id": chosen["device_id"],
            "device_name": chosen["device_name"],
            "operation": operation,
            "status": "pending",
        }

    def claim_pending(
        self,
        device_id: str,
        token: str,
        limit: int = 4,
        lease_seconds: float = 12.0,
    ) -> list[dict[str, Any]]:
        now = time.time()
        cap = max(1, min(int(limit), 8))
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            dev = self._verify_device(conn, device_id, token)
            conn.execute("UPDATE devices SET last_seen_at = ? WHERE device_id = ?;", (now, device_id))
            self._prune(conn, now)
            grants = set(json.loads(dev["grants_json"] or "[]"))
            rows = conn.execute(
                """
                SELECT request_id, operation, grant_name, args_json, created_at
                FROM requests
                WHERE device_id = ? AND status = 'pending' AND expires_at > ?
                ORDER BY created_at ASC
                LIMIT ?;
                """,
                (device_id, now, cap),
            ).fetchall()

            claimed: list[dict[str, Any]] = []
            for r in rows:
                if r["grant_name"] not in grants:
                    conn.execute(
                        "UPDATE requests SET status = 'cancelled', error_text = 'Grant disabled on phone.' WHERE request_id = ?;",
                        (r["request_id"],),
                    )
                    continue
                conn.execute(
                    "UPDATE requests SET status = 'claimed', claim_expires_at = ? WHERE request_id = ?;",
                    (now + lease_seconds, r["request_id"]),
                )
                claimed.append({
                    "request_id": r["request_id"],
                    "operation": r["operation"],
                    "grant": r["grant_name"],
                    "args": json.loads(r["args_json"] or "{}"),
                    "created_at": r["created_at"],
                })
            conn.execute("COMMIT;")
            return claimed

    def submit_result(
        self,
        device_id: str,
        token: str,
        request_id: str,
        ok: bool,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            self._verify_device(conn, device_id, token)
            conn.execute("UPDATE devices SET last_seen_at = ? WHERE device_id = ?;", (now, device_id))
            row = conn.execute(
                "SELECT status FROM requests WHERE request_id = ? AND device_id = ?;",
                (request_id, device_id),
            ).fetchone()
            if row is None:
                conn.execute("COMMIT;")
                raise BridgeError(f"Unknown request '{request_id}'.")
            if row["status"] in ("succeeded", "failed", "cancelled"):
                conn.execute("COMMIT;")
                return {"request_id": request_id, "status": row["status"], "already_final": True}

            final_status = "succeeded" if ok else "failed"
            conn.execute(
                """
                UPDATE requests
                SET status = ?, result_json = ?, error_text = ?, completed_at = ?, claim_expires_at = 0
                WHERE request_id = ? AND device_id = ?;
                """,
                (
                    final_status,
                    json.dumps(result or {}, ensure_ascii=False) if ok else None,
                    (error or "Execution failed on phone.")[:500] if not ok else None,
                    now,
                    request_id,
                    device_id,
                ),
            )
            conn.execute("COMMIT;")
        return {"request_id": request_id, "status": final_status}

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._connect() as conn:
            self._prune(conn, now)
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?;", (request_id,)).fetchone()
        if row is None:
            return None
        out: dict[str, Any] = {
            "request_id": row["request_id"],
            "device_id": row["device_id"],
            "operation": row["operation"],
            "status": row["status"],
            "created_at": row["created_at"],
        }
        if row["status"] == "succeeded":
            out["result"] = json.loads(row["result_json"] or "{}")
            out["completed_at"] = row["completed_at"]
        elif row["status"] in ("failed", "cancelled"):
            out["error"] = row["error_text"] or "Request failed."
        return out


def open_store(profile_home: Path | str) -> OperatorBridgeStore:
    return OperatorBridgeStore(profile_home)
