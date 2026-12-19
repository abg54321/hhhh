import base64
import json
import os
import sqlite3
import sys

from database import BASE_DATA_DIR, IS_POSTGRES, get_db

try:
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    _WEBPUSH_AVAILABLE = True
except Exception:
    _WEBPUSH_AVAILABLE = False
    Vapid = None
    webpush = None
    WebPushException = Exception
    serialization = None


VAPID_KEYS_PATH = os.path.join(BASE_DATA_DIR, ".vapid_keys.json")
_CACHED_VAPID: dict | None = None


def is_webpush_available() -> bool:
    return _WEBPUSH_AVAILABLE


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _load_or_create_vapid_keys() -> dict | None:
    global _CACHED_VAPID
    if not _WEBPUSH_AVAILABLE:
        return None
    if _CACHED_VAPID is not None:
        return _CACHED_VAPID

    # 1. Environment variables (best for Vercel / cloud)
    env_priv = os.environ.get("VAPID_PRIVATE_PEM", "").strip()
    env_pub = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    if env_priv and env_pub:
        _CACHED_VAPID = {
            "private_pem": env_priv.replace("\\n", "\n"),
            "public_key": env_pub,
            "subject": os.environ.get("VAPID_SUBJECT", "mailto:exam-committee@uobabylon.edu.iq"),
        }
        return _CACHED_VAPID

    # 2. PostgreSQL settings storage (when running on serverless read-only filesystem)
    if IS_POSTGRES:
        try:
            conn = get_db()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = '_internal_vapid_keys'"
            ).fetchone()
            if row and row["value"]:
                data = json.loads(row["value"])
                if data.get("private_pem") and data.get("public_key"):
                    conn.close()
                    _CACHED_VAPID = data
                    return _CACHED_VAPID
            conn.close()
        except Exception:
            pass

    # 3. Local file storage (SQLite / desktop)
    if os.path.exists(VAPID_KEYS_PATH):
        try:
            with open(VAPID_KEYS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("private_pem") and data.get("public_key"):
                _CACHED_VAPID = data
                return _CACHED_VAPID
        except Exception:
            pass

    vapid = Vapid()
    vapid.generate_keys()
    private_pem = vapid.private_pem().decode("utf-8")
    raw_pub = vapid.public_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    public_key = _b64url_encode(raw_pub)
    data = {
        "private_pem": private_pem,
        "public_key": public_key,
        "subject": os.environ.get("VAPID_SUBJECT", "mailto:exam-committee@uobabylon.edu.iq"),
    }
    if IS_POSTGRES:
        try:
            conn = get_db()
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('_internal_vapid_keys', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(data),),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass
    else:
        try:
            with open(VAPID_KEYS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass
    _CACHED_VAPID = data
    return _CACHED_VAPID


def get_vapid_public_key() -> str:
    keys = _load_or_create_vapid_keys()
    return keys["public_key"] if keys else ""


def send_web_push_to_proctor(
    conn: sqlite3.Connection,
    proctor_id: int,
    title: str,
    body: str,
    url: str = "/",
    tag: str = "uob-exam-notif",
) -> tuple[int, int]:
    """
    Sends a Web Push notification to all subscribed devices of proctor_id.
    Automatically prunes expired (404/410) subscriptions.
    Returns (delivered_count, failed_count).
    """
    if not _WEBPUSH_AVAILABLE:
        return (0, 0)

    keys = _load_or_create_vapid_keys()
    if not keys:
        return (0, 0)

    subs = conn.execute(
        "SELECT id, endpoint, p256dh, auth FROM push_subscriptions WHERE proctor_id = ?",
        (proctor_id,),
    ).fetchall()
    if not subs:
        return (0, 0)

    payload = json.dumps(
        {"title": title, "body": body, "url": url, "tag": tag},
        ensure_ascii=False,
    )
    subject = keys.get("subject", "mailto:exam-committee@uobabylon.edu.iq")
    try:
        vapid_obj = Vapid.from_pem(keys["private_pem"].encode("utf-8"))
    except Exception:
        return (0, len(subs))

    delivered = 0
    failed = 0
    expired_ids = []

    for sub in subs:
        sub_info = {
            "endpoint": sub["endpoint"],
            "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
        }
        try:
            webpush(
                subscription_info=sub_info,
                data=payload,
                vapid_private_key=vapid_obj,
                vapid_claims={"sub": subject},
                ttl=86400,
                headers={"Urgency": "high"},
                timeout=10,
            )
            delivered += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                expired_ids.append(sub["id"])
            failed += 1
        except Exception:
            failed += 1

    if expired_ids:
        conn.executemany(
            "DELETE FROM push_subscriptions WHERE id = ?",
            [(sid,) for sid in expired_ids],
        )

    return (delivered, failed)
