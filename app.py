import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from functools import wraps

from flask import Flask, has_request_context, jsonify, render_template, request, send_file, session
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    BASE_DATA_DIR,
    DB_PATH,
    DEFAULT_FEATURE_FLAGS,
    INTEGRITY_ERRORS,
    IS_POSTGRES,
    capture_current_assignments,
    create_notification,
    export_json_backup,
    fetch_doctor_notifications,
    fetch_proctors_with_stats,
    format_short_date,
    generate_unique_access_code,
    get_arabic_day_name,
    get_db,
    get_next_proctor_code,
    get_settings,
    init_db,
    is_feature_enabled,
    load_snapshot,
    log_audit as _db_log_audit,
    restore_json_backup,
    restore_snapshot_data,
    save_snapshot,
)
from push_service import get_vapid_public_key, is_webpush_available, send_web_push_to_proctor
from scheduler import auto_distribute

def _load_or_create_secret_key() -> str:
    env_key = os.environ.get("FLASK_SECRET_KEY")
    if env_key:
        return env_key
    if IS_POSTGRES:
        try:
            conn = get_db()
            row = conn.execute(
                "SELECT value FROM settings WHERE key = '_internal_secret_key'"
            ).fetchone()
            if row and len(row["value"]) >= 32:
                conn.close()
                return row["value"]
            new_key = secrets.token_hex(32)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('_internal_secret_key', ?) ON CONFLICT(key) DO NOTHING",
                (new_key,),
            )
            conn.commit()
            row2 = conn.execute(
                "SELECT value FROM settings WHERE key = '_internal_secret_key'"
            ).fetchone()
            conn.close()
            return row2["value"] if row2 else new_key
        except Exception:
            return secrets.token_hex(32)
    key_path = os.path.join(BASE_DATA_DIR, ".secret_key")
    if os.path.exists(key_path):
        with open(key_path, "r", encoding="utf-8") as f:
            existing = f.read().strip()
            if len(existing) >= 32:
                return existing
    new_key = secrets.token_hex(32)
    try:
        with open(key_path, "w", encoding="utf-8") as f:
            f.write(new_key)
    except OSError:
        pass
    return new_key


if getattr(sys, "frozen", False):
    _bundle_dir = sys._MEIPASS
    app = Flask(
        __name__,
        template_folder=os.path.join(_bundle_dir, "templates"),
        static_folder=os.path.join(_bundle_dir, "static"),
    )
else:
    _app_root = os.path.dirname(os.path.abspath(__file__))
    app = Flask(
        __name__,
        template_folder=os.path.join(_app_root, "templates"),
        static_folder=os.path.join(_app_root, "static"),
    )
app.config["JSON_AS_ASCII"] = False
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("VERCEL"):
    app.config["SESSION_COOKIE_SECURE"] = True
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=90)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB max upload

init_db()
app.secret_key = _load_or_create_secret_key()

# Login rate limiter: IP -> list of failed attempt timestamps
_FAILED_LOGINS: dict[str, list[float]] = {}
RATE_LIMIT_MAX_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 300  # 5 minutes


def _get_client_ip() -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        first = fwd.split(",")[0].strip()
        if first:
            return first
    return request.remote_addr or "127.0.0.1"


def _is_rate_limited(ip: str) -> tuple[bool, int]:
    now = time.time()
    attempts = [t for t in _FAILED_LOGINS.get(ip, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    _FAILED_LOGINS[ip] = attempts
    if len(attempts) >= RATE_LIMIT_MAX_ATTEMPTS:
        wait_sec = int(RATE_LIMIT_WINDOW_SECONDS - (now - attempts[0]))
        return True, max(1, wait_sec)
    return False, 0


def _record_failed_login(ip: str):
    now = time.time()
    attempts = [t for t in _FAILED_LOGINS.get(ip, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
    attempts.append(now)
    _FAILED_LOGINS[ip] = attempts


def _clear_failed_logins(ip: str):
    _FAILED_LOGINS.pop(ip, None)


def get_or_create_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_hex(24)
        session["csrf_token"] = token
    return token


def _password_fingerprint(password_hash: str) -> str:
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:24]


def _validate_current_session() -> bool:
    """
    Validates that the logged-in admin or doctor session is still valid in the DB.
    Immediately invalidates sessions across ALL devices when:
      - Admin password is changed, admin is deactivated, or admin is deleted.
      - Doctor access_code is revoked/regenerated or doctor is deactivated.
    Returns True if valid (or guest), False if session was forcefully invalidated.
    """
    role = session.get("role", "guest")
    if role == "admin":
        username = session.get("user")
        pw_fp = session.get("pw_fp")
        if not username or not pw_fp:
            session.clear()
            session["role"] = "guest"
            return False
        conn = get_db()
        row = conn.execute(
            "SELECT password_hash, active, full_name, role_label, can_manage_admins FROM admin_users WHERE username = ?",
            (username,),
        ).fetchone()
        conn.close()
        if not row or not row["active"] or not secrets.compare_digest(pw_fp, _password_fingerprint(row["password_hash"])):
            session.clear()
            session["role"] = "guest"
            return False
        # Keep session metadata in sync
        session["full_name"] = row["full_name"] or username
        session["role_label"] = row["role_label"] or "اللجنة الامتحانية"
        session["can_manage_admins"] = bool(row["can_manage_admins"])
        return True

    if role == "doctor":
        proctor_id = session.get("proctor_id")
        code_fp = session.get("code_fp")
        if not proctor_id:
            session.clear()
            session["role"] = "guest"
            return False
        conn = get_db()
        row = conn.execute(
            "SELECT access_code, active FROM proctors WHERE id = ?", (int(proctor_id),)
        ).fetchone()
        conn.close()
        if not row or not row["active"] or not row["access_code"]:
            session.clear()
            session["role"] = "guest"
            return False
        if code_fp and not secrets.compare_digest(code_fp, _password_fingerprint(row["access_code"])):
            session.clear()
            session["role"] = "guest"
            return False
        return True

    return True


@app.before_request
def security_guard():
    # Block any direct probing of sensitive file extensions
    path_lower = request.path.lower()
    if any(ext in path_lower for ext in (".py", ".db", ".secret_key", ".vapid", ".env", "..")):
        return jsonify({"error": "الوصول إلى هذا المسار محظور أمنياً."}), 403

    # Enforce live session validity (logs out all other devices immediately on password/code change)
    if request.path.startswith("/api/") and request.path not in (
        "/api/auth/admin-login",
        "/api/auth/doctor-login",
        "/api/auth/logout",
    ):
        prev_role = session.get("role", "guest")
        valid = _validate_current_session()
        if not valid and prev_role in ("admin", "doctor") and request.path != "/api/state":
            return (
                jsonify(
                    {
                        "error": "تم تسجيل خروجك تلقائياً بسبب تغيير كلمة المرور أو تحديث صلاحية الحساب. يرجى تسجيل الدخول مجدداً.",
                        "force_logout": True,
                    }
                ),
                401,
            )

    # Enforce CSRF token on state-changing API requests (except initial login endpoints)
    if request.method in ("POST", "PUT", "DELETE") and request.path.startswith("/api/"):
        exempt = {"/api/auth/admin-login", "/api/auth/doctor-login", "/api/auth/logout"}
        if request.path not in exempt:
            expected = session.get("csrf_token")
            provided = request.headers.get("X-CSRF-Token", "")
            if not expected or not provided or not secrets.compare_digest(expected, provided):
                return jsonify({"error": "فشل التحقق الأمني (CSRF). يرجى تحديث الصفحة والمحاولة مجدداً."}), 403


@app.after_request
def add_security_and_nocache_headers(response):
    path = request.path or ""
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    elif path in ("/sw.js", "/manifest.webmanifest"):
        # Must NOT be no-store so mobile browsers can install & update PWA reliably
        response.headers["Cache-Control"] = "no-cache"
    elif path.startswith("/static/images/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    else:
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


def get_current_role() -> str:
    # Secure by default: unauthenticated sessions are 'guest' and must log in!
    return session.get("role", "guest")


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if get_current_role() != "admin":
            return (
                jsonify(
                    {
                        "error": "صلاحية مرفوضة: هذه العملية متاحة للأدمن (اللجنة الامتحانية) فقط."
                    }
                ),
                403,
            )
        return fn(*args, **kwargs)

    return wrapper


def require_super_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if get_current_role() != "admin" or not session.get("can_manage_admins", False):
            return (
                jsonify(
                    {
                        "error": "صلاحية مرفوضة: إدارة حسابات الأدمن مخصصة للأدمن الرئيسي فقط."
                    }
                ),
                403,
            )
        return fn(*args, **kwargs)

    return wrapper


def sanitize_phone(raw_phone: str) -> str:
    cleaned = re.sub(r"[^\d+]", "", (raw_phone or "").strip())
    return cleaned[:16]


def sanitize_notify_channel(channel: str) -> str:
    val = (channel or "both").strip().lower()
    return val if val in ("whatsapp", "viber", "both") else "both"


def log_audit(conn: sqlite3.Connection, action_type: str, description: str, actor: str | None = None):
    if actor is None:
        actor = session.get("user", "admin") if has_request_context() else "admin"
    _db_log_audit(conn, action_type, description, actor=actor)


def is_valid_iso_date(val: str) -> bool:
    try:
        date.fromisoformat(val)
        return True
    except (TypeError, ValueError):
        return False


def push_undo_and_enter_draft(conn: sqlite3.Connection):
    """Ensure committed snapshot exists, push current state to undo stack, and activate draft mode."""
    settings = get_settings(conn)
    if settings.get("draft_active") != "1":
        # Save baseline committed state before first draft edit
        save_snapshot(conn, "committed")
    stack = load_snapshot(conn, "undo_stack") or []
    stack.append(capture_current_assignments(conn))
    if len(stack) > 30:
        stack = stack[-30:]
    save_snapshot(conn, "undo_stack", stack)
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('draft_active', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
    )


def build_full_state():
    conn = get_db()
    settings = get_settings(conn)

    ranks = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM academic_ranks ORDER BY manager_priority ASC, id ASC"
        ).fetchall()
    ]
    for r in ranks:
        r["can_be_manager"] = bool(r["can_be_manager"])

    halls = [
        dict(h)
        for h in conn.execute(
            "SELECT * FROM halls ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    for h in halls:
        h["active"] = bool(h["active"])

    proctors = fetch_proctors_with_stats(conn)

    exam_days_rows = conn.execute(
        "SELECT * FROM exam_days ORDER BY exam_date ASC"
    ).fetchall()
    exam_days = []
    for d in exam_days_rows:
        item = dict(d)
        item["is_active"] = bool(item["is_active"])
        item["day_name"] = get_arabic_day_name(item["exam_date"])
        item["short_date"] = format_short_date(item["exam_date"])
        if not item["exam_time"]:
            item["exam_time"] = settings.get("exam_time", "09:00 صباحاً")
        exam_days.append(item)

    cell_configs_rows = conn.execute("SELECT * FROM cell_configs").fetchall()
    cell_configs = {}
    for c in cell_configs_rows:
        key = f"{c['exam_day_id']}_{c['hall_id']}"
        cell_configs[key] = {
            "exam_day_id": c["exam_day_id"],
            "hall_id": c["hall_id"],
            "required_proctors": c["required_proctors"],
            "is_hall_used": bool(c["is_hall_used"]),
        }

    assignments_rows = conn.execute(
        """
        SELECT a.*, p.code AS proctor_code, p.name AS proctor_name, p.department AS proctor_dept,
               r.name AS rank_name, r.short_name AS rank_short,
               p.is_exam_committee, p.is_scientific_committee
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN academic_ranks r ON p.rank_id = r.id
        ORDER BY CASE WHEN a.role = 'manager' THEN 0 ELSE 1 END, a.slot_index ASC, a.id ASC
        """
    ).fetchall()

    assignments = []
    for a in assignments_rows:
        item = dict(a)
        item["proctor_code"] = item["proctor_code"] or f"{item['proctor_id']:03d}"
        item["is_exam_committee"] = bool(item["is_exam_committee"])
        item["is_scientific_committee"] = bool(item["is_scientific_committee"])
        assignments.append(item)

    # Summary statistics for active days & active halls
    active_days = [d for d in exam_days if d["is_active"]]
    active_halls = [h for h in halls if h["active"]]

    total_required_managers = 0
    total_required_proctors = 0
    for d in active_days:
        for h in active_halls:
            cfg = cell_configs.get(f"{d['id']}_{h['id']}")
            if cfg and not cfg["is_hall_used"]:
                continue
            req = cfg["required_proctors"] if cfg else h["default_proctors"]
            total_required_managers += 1
            total_required_proctors += req

    active_day_ids = {d["id"] for d in active_days}
    active_hall_ids = {h["id"] for h in active_halls}
    active_assignments = [
        a
        for a in assignments
        if a["exam_day_id"] in active_day_ids and a["hall_id"] in active_hall_ids
    ]
    assigned_managers = sum(1 for a in active_assignments if a["role"] == "manager")
    assigned_proctors = sum(1 for a in active_assignments if a["role"] == "proctor")

    total_required_slots = total_required_managers + total_required_proctors
    total_assigned_slots = assigned_managers + assigned_proctors
    vacant_slots = max(0, total_required_slots - total_assigned_slots)
    completion_pct = (
        round((total_assigned_slots / total_required_slots) * 100)
        if total_required_slots > 0
        else 0
    )

    total_effective_quota = sum(p["effective_quota"] for p in proctors if p["active"])
    total_remaining_quota = sum(p["remaining_quota"] for p in proctors if p["active"])

    # Rank summary (total assignments per academic rank short_name)
    rank_counts = {}
    for r in ranks:
        short = r["short_name"] or r["name"]
        rank_counts[short] = 0
    for a in active_assignments:
        short = a["rank_short"] or a["rank_name"]
        rank_counts[short] = rank_counts.get(short, 0) + 1

    rank_summary = [
        {"short_name": r["short_name"] or r["name"], "name": r["name"], "count": rank_counts.get(r["short_name"] or r["name"], 0)}
        for r in ranks
    ]

    # Distinct departments
    departments = sorted(
        {h["department"] for h in halls if h["department"]}
        | {p["department"] for p in proctors if p["department"]}
    )

    # Audit logs
    audit_logs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 100"
        ).fetchall()
    ]

    # Admin accounts (excluding password hashes)
    admins = []
    for r in conn.execute(
        "SELECT id, username, full_name, role_label, can_manage_admins, active, created_at FROM admin_users ORDER BY id ASC"
    ).fetchall():
        item = dict(r)
        item["can_manage_admins"] = bool(item["can_manage_admins"])
        item["active"] = bool(item["active"])
        admins.append(item)

    undo_stack = load_snapshot(conn, "undo_stack") or []
    has_original = load_snapshot(conn, "original_auto") is not None

    push_proctors_cnt = conn.execute(
        "SELECT COUNT(DISTINCT proctor_id) FROM push_subscriptions"
    ).fetchone()[0]
    push_devices_cnt = conn.execute(
        "SELECT COUNT(*) FROM push_subscriptions"
    ).fetchone()[0]
    total_notifs_cnt = conn.execute(
        "SELECT COUNT(*) FROM notifications"
    ).fetchone()[0]

    conn.close()

    auth_info = None
    if has_request_context() and get_current_role() == "admin":
        auth_info = {
            "role": "admin",
            "user": session.get("user", "admin"),
            "full_name": session.get("full_name", "رئيس اللجنة الامتحانية"),
            "role_label": session.get("role_label", "اللجنة الامتحانية"),
            "can_manage_admins": bool(session.get("can_manage_admins", False)),
            "proctor_id": None,
        }

    return {
        "auth": auth_info,
        "settings": settings,
        "features": {k: is_feature_enabled(settings, k) for k in DEFAULT_FEATURE_FLAGS},
        "ranks": ranks,
        "halls": halls,
        "proctors": proctors,
        "exam_days": exam_days,
        "cell_configs": cell_configs,
        "assignments": assignments,
        "departments": departments,
        "rank_summary": rank_summary,
        "audit_logs": audit_logs,
        "admins": admins,
        "notifications_summary": {
            "subscribed_proctors": push_proctors_cnt,
            "push_devices": push_devices_cnt,
            "total_sent": total_notifs_cnt,
            "webpush_available": is_webpush_available(),
        },
        "draft": {
            "active": settings.get("draft_active") == "1",
            "can_undo": len(undo_stack) > 0,
            "undo_count": len(undo_stack),
            "has_original": has_original,
        },
        "summary": {
            "active_days_count": len(active_days),
            "active_halls_count": len(active_halls),
            "active_proctors_count": sum(1 for p in proctors if p["active"]),
            "total_required_slots": total_required_slots,
            "total_assigned_slots": total_assigned_slots,
            "vacant_slots": vacant_slots,
            "completion_pct": min(100, completion_pct),
            "total_required_managers": total_required_managers,
            "assigned_managers": assigned_managers,
            "total_required_proctors": total_required_proctors,
            "assigned_proctors": assigned_proctors,
            "total_effective_quota": total_effective_quota,
            "total_remaining_quota": total_remaining_quota,
        },
    }


@app.route("/")
def index():
    csrf_token = get_or_create_csrf_token()
    return render_template("index.html", csrf_token=csrf_token)


@app.route("/manifest.webmanifest")
def pwa_manifest():
    manifest_path = os.path.join(app.static_folder, "manifest.webmanifest")
    return send_file(manifest_path, mimetype="application/manifest+json")


@app.route("/sw.js")
def pwa_service_worker():
    sw_path = os.path.join(app.static_folder, "sw.js")
    resp = send_file(sw_path, mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/api/state", methods=["GET"])
def api_state():
    csrf_token = get_or_create_csrf_token()
    conn = get_db()
    settings = get_settings(conn)
    conn.close()
    features = {k: is_feature_enabled(settings, k) for k in DEFAULT_FEATURE_FLAGS}

    role = get_current_role()
    if role == "doctor":
        return jsonify({
            "auth": {"role": "doctor", "proctor_id": session.get("proctor_id")},
            "features": features,
            "csrf_token": csrf_token,
        })
    if role == "guest":
        return jsonify({
            "auth": {"role": "guest", "proctor_id": None},
            "features": features,
            "csrf_token": csrf_token,
        })
    state = build_full_state()
    state["features"] = features
    state["csrf_token"] = csrf_token
    state["auth"] = {
        "role": "admin",
        "user": session.get("user", "admin"),
        "full_name": session.get("full_name", "رئيس اللجنة الامتحانية"),
        "role_label": session.get("role_label", "اللجنة الامتحانية"),
        "can_manage_admins": bool(session.get("can_manage_admins", False)),
        "proctor_id": None,
    }
    return jsonify(state)


# ---------------- AUTH & DOCTOR PORTAL ----------------


@app.route("/api/auth/admin-login", methods=["POST"])
def api_admin_login():
    ip = _get_client_ip()
    limited, wait_sec = _is_rate_limited(ip)
    if limited:
        return jsonify({"error": f"تم تجاوز عدد المحاولات المسموحة. يرجى الانتظار {wait_sec} ثانية."}), 429

    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    remember = bool(data.get("remember", True))

    conn = get_db()
    admin_row = conn.execute(
        "SELECT * FROM admin_users WHERE username = ? AND active = 1",
        (username,),
    ).fetchone()
    conn.close()

    if admin_row and check_password_hash(admin_row["password_hash"], password):
        _clear_failed_logins(ip)
        session.clear()
        session.permanent = remember
        session["role"] = "admin"
        session["user"] = admin_row["username"]
        session["pw_fp"] = _password_fingerprint(admin_row["password_hash"])
        session["full_name"] = admin_row["full_name"] or admin_row["username"]
        session["role_label"] = admin_row["role_label"] or "اللجنة الامتحانية"
        session["can_manage_admins"] = bool(admin_row["can_manage_admins"])
        csrf_token = get_or_create_csrf_token()
        state = build_full_state()
        state["csrf_token"] = csrf_token
        state["auth"] = {
            "role": "admin",
            "user": admin_row["username"],
            "full_name": session["full_name"],
            "role_label": session["role_label"],
            "can_manage_admins": session["can_manage_admins"],
            "proctor_id": None,
        }
        return jsonify({"success": True, "state": state, "csrf_token": csrf_token})

    _record_failed_login(ip)
    return jsonify({"error": "اسم المستخدم أو كلمة المرور غير صحيحة"}), 401


@app.route("/api/auth/doctor-login", methods=["POST"])
def api_doctor_login():
    ip = _get_client_ip()
    limited, wait_sec = _is_rate_limited(ip)
    if limited:
        return jsonify({"error": f"تم تجاوز عدد المحاولات المسموحة. يرجى الانتظار {wait_sec} ثانية."}), 429

    conn = get_db()
    settings = get_settings(conn)
    if not is_feature_enabled(settings, "feat_doctor_portal"):
        conn.close()
        return jsonify({"error": "بوابة دخول التدريسيين متوقفة حالياً من قِبل الأدمن."}), 403

    data = request.get_json(force=True)
    access_code = (data.get("access_code") or "").strip().upper()
    remember = bool(data.get("remember", True))
    if not access_code:
        conn.close()
        return jsonify({"error": "يرجى إدخال كود الدخول الخاص بك"}), 400

    row = conn.execute(
        "SELECT id, name, access_code FROM proctors WHERE UPPER(TRIM(access_code)) = ? AND active = 1",
        (access_code,),
    ).fetchone()
    conn.close()

    if not row:
        _record_failed_login(ip)
        return (
            jsonify(
                {
                    "error": "كود الدخول غير صحيح أو لم يتم تفعيله بعد. يرجى مراجعة اللجنة الامتحانية (الأدمن) للحصول على الكود."
                }
            ),
            401,
        )

    _clear_failed_logins(ip)
    session.clear()
    session.permanent = remember
    session["role"] = "doctor"
    session["proctor_id"] = row["id"]
    session["code_fp"] = _password_fingerprint(row["access_code"])
    csrf_token = get_or_create_csrf_token()
    return jsonify({"success": True, "doctor": build_doctor_portal_data(row["id"]), "csrf_token": csrf_token})


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.clear()
    session["role"] = "guest"
    csrf_token = get_or_create_csrf_token()
    return jsonify({"success": True, "csrf_token": csrf_token})


def build_doctor_portal_data(proctor_id: int) -> dict | None:
    conn = get_db()
    settings = get_settings(conn)
    proctors = fetch_proctors_with_stats(conn)
    doc = next((p for p in proctors if p["id"] == proctor_id), None)
    if not doc:
        conn.close()
        return None

    # Fetch detailed assignments including hall location & colleagues in same hall/day
    my_rows = conn.execute(
        """
        SELECT a.id, a.exam_day_id, a.hall_id, a.role,
               d.exam_date, d.exam_time, d.subject_note,
               h.name AS hall_name, h.department AS hall_dept, h.location AS hall_location
        FROM assignments a
        JOIN exam_days d ON a.exam_day_id = d.id
        JOIN halls h ON a.hall_id = h.id
        WHERE a.proctor_id = ? AND d.is_active = 1
        ORDER BY d.exam_date ASC
        """,
        (proctor_id,),
    ).fetchall()

    schedule = []
    for r in my_rows:
        colleagues_rows = conn.execute(
            """
            SELECT p.code, p.name, a.role
            FROM assignments a
            JOIN proctors p ON a.proctor_id = p.id
            WHERE a.exam_day_id = ? AND a.hall_id = ? AND a.proctor_id != ?
            ORDER BY CASE WHEN a.role = 'manager' THEN 0 ELSE 1 END, a.slot_index ASC
            """,
            (r["exam_day_id"], r["hall_id"], proctor_id),
        ).fetchall()

        schedule.append(
            {
                "exam_date": r["exam_date"],
                "day_name": get_arabic_day_name(r["exam_date"]),
                "short_date": format_short_date(r["exam_date"]),
                "exam_time": r["exam_time"] or settings.get("exam_time", "09:00 صباحاً"),
                "subject_note": r["subject_note"],
                "hall_name": r["hall_name"],
                "hall_dept": r["hall_dept"],
                "hall_location": r["hall_location"],
                "role": r["role"],
                "role_ar": "مدير القاعة" if r["role"] == "manager" else "مراقب",
                "colleagues": [
                    {
                        "code": c["code"],
                        "name": c["name"],
                        "role": c["role"],
                        "role_ar": "مدير القاعة" if c["role"] == "manager" else "مراقب",
                    }
                    for c in colleagues_rows
                ],
            }
        )

    notifs = fetch_doctor_notifications(conn, proctor_id, limit=50)
    unread_count = sum(1 for n in notifs if not n["is_read"])
    push_count = conn.execute(
        "SELECT COUNT(*) FROM push_subscriptions WHERE proctor_id = ?", (proctor_id,)
    ).fetchone()[0]

    conn.close()
    return {
        "profile": doc,
        "schedule": schedule,
        "notifications": notifs,
        "unread_notifications": unread_count,
        "push_subscribed": push_count > 0,
        "push_devices_count": push_count,
        "vapid_public_key": get_vapid_public_key(),
        "webpush_available": is_webpush_available(),
        "settings": {
            "university_name": settings.get("university_name", "جامعة بابل"),
            "university_name_en": settings.get("university_name_en", "University of Babylon"),
            "college_name": settings.get("college_name", ""),
            "exam_title": settings.get("exam_title", ""),
            "semester": settings.get("semester", ""),
        },
    }


@app.route("/api/doctor/me", methods=["GET"])
def api_doctor_me():
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401
    data = build_doctor_portal_data(int(session["proctor_id"]))
    if not data:
        return jsonify({"error": "حساب التدريسي غير موجود"}), 404
    return jsonify(data)


@app.route("/api/doctor/me/contact", methods=["PUT"])
def api_doctor_update_contact():
    """Allows a logged-in doctor to update their preferred messaging channel (WhatsApp / Viber / Both) without touching admin-managed phone."""
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401

    data = request.get_json(force=True)
    channel = sanitize_notify_channel(data.get("notify_channel", "both"))
    has_phone = "phone" in data
    phone = sanitize_phone(data.get("phone", "")) if has_phone else None

    if has_phone and phone and len(re.sub(r"\D", "", phone)) < 7:
        return jsonify({"error": "يرجى إدخال رقم هاتف صحيح (على الأقل 7 أرقام)."}), 400

    proctor_id = int(session["proctor_id"])
    conn = get_db()
    row = conn.execute("SELECT code, name, phone FROM proctors WHERE id = ?", (proctor_id,)).fetchone()
    if not row:
        conn.close()
        return jsonify({"error": "حساب التدريسي غير موجود"}), 404

    if has_phone:
        conn.execute(
            "UPDATE proctors SET phone = ?, notify_channel = ? WHERE id = ?",
            (phone, channel, proctor_id),
        )
    else:
        conn.execute(
            "UPDATE proctors SET notify_channel = ? WHERE id = ?",
            (channel, proctor_id),
        )

    ch_ar = {"whatsapp": "واتساب", "viber": "فايبر", "both": "واتساب وفايبر"}[channel]
    log_audit(
        conn,
        "تفضيل رسائل تدريسي",
        f"اختار [{row['code']}] {row['name']} استلام رسائل المراقبة عبر ({ch_ar})",
        actor=f"doc:{row['code']}",
    )
    conn.commit()
    conn.close()

    return jsonify(
        {
            "success": True,
            "message": f"تم التحديث بنجاح! ستصلك رسائل اللجنة الامتحانية عبر ({ch_ar}).",
            "doctor": build_doctor_portal_data(proctor_id),
        }
    )


# ---------------- DOCTOR NOTIFICATIONS & WEB PUSH SUBSCRIPTIONS ----------------


@app.route("/api/doctor/notifications", methods=["GET"])
def api_doctor_notifications():
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401
    proctor_id = int(session["proctor_id"])
    conn = get_db()
    notifs = fetch_doctor_notifications(conn, proctor_id, limit=50)
    unread = sum(1 for n in notifs if not n["is_read"])
    conn.close()
    return jsonify({"notifications": notifs, "unread_count": unread})


@app.route("/api/doctor/notifications/read", methods=["POST"])
def api_doctor_mark_notifications_read():
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401
    proctor_id = int(session["proctor_id"])
    data = request.get_json(silent=True) or {}
    notif_id = data.get("notification_id")
    mark_all = bool(data.get("mark_all", False))

    conn = get_db()
    if mark_all or not notif_id:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE proctor_id = ? AND is_read = 0",
            (proctor_id,),
        )
    else:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ? AND proctor_id = ?",
            (int(notif_id), proctor_id),
        )
    conn.commit()
    notifs = fetch_doctor_notifications(conn, proctor_id, limit=50)
    unread = sum(1 for n in notifs if not n["is_read"])
    conn.close()
    return jsonify({"success": True, "notifications": notifs, "unread_count": unread})


@app.route("/api/doctor/push/subscribe", methods=["POST"])
def api_doctor_push_subscribe():
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401
    proctor_id = int(session["proctor_id"])
    data = request.get_json(force=True)
    sub = data.get("subscription") or data
    endpoint = (sub.get("endpoint") or "").strip()
    keys = sub.get("keys") or {}
    p256dh = (keys.get("p256dh") or "").strip()
    auth = (keys.get("auth") or "").strip()

    if not endpoint or not p256dh or not auth:
        return jsonify({"error": "بيانات اشتراك الإشعارات غير مكتملة."}), 400

    ua = (request.headers.get("User-Agent") or "")[:200]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    conn.execute(
        """
        INSERT INTO push_subscriptions (proctor_id, endpoint, p256dh, auth, user_agent, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(endpoint) DO UPDATE SET
            proctor_id = excluded.proctor_id,
            p256dh = excluded.p256dh,
            auth = excluded.auth,
            user_agent = excluded.user_agent,
            created_at = excluded.created_at
        """,
        (proctor_id, endpoint, p256dh, auth, ua, now_str),
    )
    conn.commit()
    # Immediately send a welcome test push to confirm mobile delivery works end-to-end
    test_delivered, _ = send_web_push_to_proctor(
        conn,
        proctor_id,
        "تم تفعيل إشعارات المراقبة!",
        "ستصلك إشعارات اللجنة الامتحانية وتذكيرات القاعات مباشرة على موبايلك.",
        url="/",
        tag="uob-welcome-push",
    )
    conn.commit()
    conn.close()
    msg = (
        "تم تفعيل إشعارات الموبايل الفورية بنجاح! تم إرسال إشعار تجريبي إلى جهازك الآن."
        if test_delivered > 0
        else "تم حفظ اشتراك إشعارات الموبايل بنجاح! ستصلك إشعارات اللجنة الامتحانية هنا."
    )
    return jsonify(
        {
            "success": True,
            "test_push_delivered": test_delivered > 0,
            "message": msg,
            "doctor": build_doctor_portal_data(proctor_id),
        }
    )


@app.route("/api/doctor/push/unsubscribe", methods=["POST"])
def api_doctor_push_unsubscribe():
    if get_current_role() != "doctor" or not session.get("proctor_id"):
        return jsonify({"error": "يرجى تسجيل الدخول بكود التدريسي أولاً"}), 401
    proctor_id = int(session["proctor_id"])
    data = request.get_json(silent=True) or {}
    endpoint = (data.get("endpoint") or "").strip()

    conn = get_db()
    if endpoint:
        conn.execute(
            "DELETE FROM push_subscriptions WHERE proctor_id = ? AND endpoint = ?",
            (proctor_id, endpoint),
        )
    else:
        conn.execute("DELETE FROM push_subscriptions WHERE proctor_id = ?", (proctor_id,))
    conn.commit()
    conn.close()
    return jsonify(
        {
            "success": True,
            "message": "تم إيقاف الإشعارات الفورية على هذا الجهاز.",
            "doctor": build_doctor_portal_data(proctor_id),
        }
    )


def _format_proctor_schedule_notification(proctor: dict, settings: dict) -> tuple[str, str]:
    count = len(proctor["assigned_details"])
    sem = settings.get("semester", "")
    title = f"جدول مراقباتك ({count} مراقبات) — {sem}" if sem else f"جدول مراقباتك ({count} مراقبات)"
    lines = []
    for idx, d in enumerate(proctor["assigned_details"], start=1):
        role_ar = "مدير قاعة" if d["role"] == "manager" else "مراقب"
        subj = f" - {d['subject_note']}" if d.get("subject_note") else ""
        lines.append(
            f"{idx}. {d['day_name']} ({d['exam_date']}) {d['exam_time']} — {d['hall_name']} ({role_ar}){subj}"
        )
    body = "\n".join(lines) if lines else "لا توجد مراقبات مسندة لك حالياً."
    return title, body


@app.route("/api/notifications/send", methods=["POST"])
@require_admin
def api_send_notifications():
    """
    Admin endpoint to send instant notifications (In-App Inbox + Web Push to mobile)
    to all proctors, to proctors of a specific exam day, or to a single proctor.
    """
    data = request.get_json(force=True)
    mode = (data.get("mode") or "schedule_all").strip()
    custom_title = (data.get("title") or "").strip()
    custom_body = (data.get("body") or "").strip()
    exam_day_id = data.get("exam_day_id")
    proctor_id = data.get("proctor_id")
    only_assigned = bool(data.get("only_assigned", False))

    conn = get_db()
    settings = get_settings(conn)
    all_proctors = [p for p in fetch_proctors_with_stats(conn) if p["active"]]
    actor = session.get("user", "admin")

    targets: list[tuple[int, str, str, str]] = []  # (proctor_id, title, body, notif_type)

    if mode == "schedule_all":
        for p in all_proctors:
            if not p["assigned_details"]:
                continue
            t, b = _format_proctor_schedule_notification(p, settings)
            targets.append((p["id"], t, b, "schedule"))
        audit_desc = f"إرسال إشعار بجدول المراقبات لجميع المراقبين الموزعين ({len(targets)} تدريسي)"

    elif mode == "day_reminder":
        day_row = None
        if exam_day_id:
            day_row = conn.execute(
                "SELECT * FROM exam_days WHERE id = ? AND is_active = 1", (int(exam_day_id),)
            ).fetchone()
        else:
            today_iso = date.today().isoformat()
            day_row = conn.execute(
                "SELECT * FROM exam_days WHERE is_active = 1 AND exam_date >= ? ORDER BY exam_date ASC LIMIT 1",
                (today_iso,),
            ).fetchone()
            if not day_row:
                day_row = conn.execute(
                    "SELECT * FROM exam_days WHERE is_active = 1 ORDER BY exam_date ASC LIMIT 1"
                ).fetchone()
        if not day_row:
            conn.close()
            return jsonify({"error": "لا يوجد يوم امتحاني فعّال لإرسال التذكير له."}), 400

        day_assigns = conn.execute(
            """
            SELECT a.proctor_id, a.role, h.name AS hall_name, h.location AS hall_location
            FROM assignments a
            JOIN halls h ON a.hall_id = h.id
            JOIN proctors p ON a.proctor_id = p.id
            WHERE a.exam_day_id = ? AND p.active = 1
            """,
            (day_row["id"],),
        ).fetchall()
        day_name = get_arabic_day_name(day_row["exam_date"])
        exam_time = day_row["exam_time"] or settings.get("exam_time", "09:00 صباحاً")
        subj = f" — المادة: {day_row['subject_note']}" if day_row["subject_note"] else ""

        for row in day_assigns:
            role_ar = "مدير القاعة" if row["role"] == "manager" else "مراقب"
            loc = f" ({row['hall_location']})" if row["hall_location"] else ""
            t = f"تذكير مراقبة {day_name} ({day_row['exam_date']})"
            b = f"تذكير بمراقبتك في {row['hall_name']}{loc} بصفتك ({role_ar}) الساعة {exam_time}{subj}."
            targets.append((row["proctor_id"], t, b, "reminder"))
        audit_desc = f"إرسال تذكير يوم {day_name} ({day_row['exam_date']}) لـ {len(targets)} مراقب"

    elif mode == "custom_all":
        if not custom_title or not custom_body:
            conn.close()
            return jsonify({"error": "يرجى إدخال عنوان ونص الإشعار."}), 400
        for p in all_proctors:
            if only_assigned and not p["assigned_details"]:
                continue
            targets.append((p["id"], custom_title, custom_body, "broadcast"))
        audit_desc = f"إرسال إشعار عام ({custom_title}) لـ {len(targets)} تدريسي"

    elif mode == "single":
        if not proctor_id:
            conn.close()
            return jsonify({"error": "يرجى تحديد التدريسي المستهدف."}), 400
        p = next((x for x in all_proctors if x["id"] == int(proctor_id)), None)
        if not p:
            conn.close()
            return jsonify({"error": "التدريسي غير موجود أو غير فعّال."}), 404
        if custom_title and custom_body:
            t, b, ntype = custom_title, custom_body, "broadcast"
        else:
            t, b = _format_proctor_schedule_notification(p, settings)
            ntype = "schedule"
        targets.append((p["id"], t, b, ntype))
        audit_desc = f"إرسال إشعار مباشر للتدريسي [{p['code']}] {p['name']}"

    else:
        conn.close()
        return jsonify({"error": "وضع إرسال غير معروف."}), 400

    if not targets:
        conn.close()
        return jsonify({"error": "لا يوجد مراقبون مطابقون لإرسال الإشعار إليهم حالياً."}), 400

    push_delivered = 0
    push_failed = 0
    for pid, t, b, ntype in targets:
        create_notification(conn, pid, t, b, notif_type=ntype, created_by=actor)
        d_cnt, f_cnt = send_web_push_to_proctor(conn, pid, t, b, url="/", tag=f"uob-{ntype}")
        push_delivered += d_cnt
        push_failed += f_cnt

    log_audit(conn, "إرسال إشعارات", audit_desc, actor=actor)
    conn.commit()
    conn.close()

    msg = f"تم إرسال الإشعار إلى {len(targets)} مراقب بنجاح!"
    if push_delivered > 0:
        msg += f" (وصل فوري لـ {push_delivered} جهاز موبايل)"
    return jsonify(
        {
            "success": True,
            "sent_count": len(targets),
            "push_delivered": push_delivered,
            "push_failed": push_failed,
            "message": msg,
            "state": build_full_state(),
        }
    )


# ---------------- ADMIN-ONLY ACCESS CODE GENERATION ----------------


@app.route("/api/proctors/<int:proctor_id>/generate-code", methods=["POST"])
@require_admin
def api_generate_proctor_code(proctor_id: int):
    conn = get_db()
    existing = conn.execute(
        "SELECT id, code, name FROM proctors WHERE id = ?", (proctor_id,)
    ).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "التدريسي غير موجود"}), 404

    new_access_code = generate_unique_access_code(conn, prefix="UOB")
    conn.execute(
        "UPDATE proctors SET access_code = ? WHERE id = ?",
        (new_access_code, proctor_id),
    )
    log_audit(
        conn,
        "توليد كود دخول",
        f"قام الأدمن بإنشاء كود دخول ({new_access_code}) للتدريسي [{existing['code']}] {existing['name']}",
    )
    conn.commit()
    conn.close()
    return jsonify(
        {
            "success": True,
            "access_code": new_access_code,
            "message": f"تم إنشاء كود الدخول ({new_access_code}) للتدريسي {existing['name']}.",
            "state": build_full_state(),
        }
    )


@app.route("/api/proctors/<int:proctor_id>/access-code", methods=["DELETE"])
@require_admin
def api_revoke_proctor_code(proctor_id: int):
    conn = get_db()
    existing = conn.execute(
        "SELECT id, code, name FROM proctors WHERE id = ?", (proctor_id,)
    ).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "التدريسي غير موجود"}), 404
    conn.execute("UPDATE proctors SET access_code = NULL WHERE id = ?", (proctor_id,))
    log_audit(
        conn,
        "إلغاء كود دخول",
        f"تم إلغاء كود الدخول للتدريسي [{existing['code']}] {existing['name']}",
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/proctors/generate-all-codes", methods=["POST"])
@require_admin
def api_generate_all_codes():
    data = request.get_json(silent=True) or {}
    regenerate = bool(data.get("regenerate", False))
    conn = get_db()
    if regenerate:
        rows = conn.execute("SELECT id FROM proctors WHERE active = 1").fetchall()
    else:
        rows = conn.execute(
            "SELECT id FROM proctors WHERE active = 1 AND (access_code IS NULL OR access_code = '')"
        ).fetchall()

    count = 0
    for r in rows:
        code = generate_unique_access_code(conn, prefix="UOB")
        conn.execute("UPDATE proctors SET access_code = ? WHERE id = ?", (code, r["id"]))
        count += 1

    if count > 0:
        log_audit(
            conn,
            "توليد أكواد جماعي",
            f"قام الأدمن بتوليد أكواد دخول لـ {count} تدريسي",
        )
    conn.commit()
    conn.close()
    return jsonify(
        {
            "success": True,
            "generated_count": count,
            "message": f"تم توليد أكواد دخول لـ {count} تدريسي بنجاح."
            if count > 0
            else "جميع التدريسيين الفعّالين يملكون أكواد دخول بالفعل.",
            "state": build_full_state(),
        }
    )


@app.route("/api/settings", methods=["POST"])
@require_admin
def api_update_settings():
    data = request.get_json(force=True)
    allowed_keys = {
        "university_name",
        "university_name_en",
        "exam_title",
        "college_name",
        "semester",
        "start_date",
        "end_date",
        "exam_time",
        "exam_committee_deduction",
        "scientific_committee_deduction",
        *DEFAULT_FEATURE_FLAGS.keys(),
    }
    conn = get_db()
    changed_feats = []
    for k, v in data.items():
        if k in allowed_keys:
            if k in DEFAULT_FEATURE_FLAGS:
                val_str = "1" if str(v).lower() in ("1", "true", "yes", "on") else "0"
                changed_feats.append(f"{k}={'تشغيل' if val_str == '1' else 'إطفاء'}")
            else:
                val_str = str(v)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, val_str),
            )
    if changed_feats:
        log_audit(conn, "تحكم بالميزات", f"قام الأدمن بتعديل خيارات النظام ({len(changed_feats)} خيار)")
    else:
        log_audit(conn, "تحديث الإعدادات", "تم تحديث إعدادات النظام أو خصم اللجان")
    conn.commit()
    conn.close()
    state = build_full_state()
    state["features"] = {k: is_feature_enabled(state["settings"], k) for k in DEFAULT_FEATURE_FLAGS}
    return jsonify({"success": True, "state": state})


@app.route("/api/schedule/setup", methods=["POST"])
@require_admin
def api_schedule_setup():
    data = request.get_json(force=True)
    conn = get_db()
    cur = conn.cursor()

    for key in ("exam_title", "college_name", "semester", "start_date", "end_date", "exam_time"):
        if key in data:
            cur.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(data[key])),
            )

    selected_days = data.get("days", [])
    for item in selected_days:
        if item.get("is_active", True) and not is_valid_iso_date(item.get("exam_date", "")):
            conn.close()
            return jsonify({"error": f"صيغة تاريخ غير صالحة: {item.get('exam_date', '')}"}), 400
    selected_dates = {d["exam_date"] for d in selected_days if d.get("is_active", True)}

    existing_days = cur.execute("SELECT id, exam_date FROM exam_days").fetchall()
    for row in existing_days:
        if row["exam_date"] not in selected_dates:
            cur.execute("DELETE FROM exam_days WHERE id = ?", (row["id"],))

    default_time = data.get("exam_time", "09:00 صباحاً")
    for item in selected_days:
        if not item.get("is_active", True):
            continue
        edate = item["exam_date"]
        etime = item.get("exam_time") or default_time
        note = item.get("subject_note", "")
        cur.execute(
            """
            INSERT INTO exam_days (exam_date, exam_time, subject_note, is_active)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(exam_date) DO UPDATE SET
                exam_time = excluded.exam_time,
                subject_note = excluded.subject_note,
                is_active = 1
            """,
            (edate, etime, note),
        )

    log_audit(conn, "إعداد الجدول", f"تم تحديث جدول الامتحانات ({len(selected_dates)} يوم امتحاني)")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- SINGLE EXAM DAY CRUD ----------------


@app.route("/api/exam-days", methods=["POST"])
@require_admin
def api_create_exam_day():
    data = request.get_json(force=True)
    edate = (data.get("exam_date") or "").strip()
    if not edate or not is_valid_iso_date(edate):
        return jsonify({"error": "يرجى تحديد تاريخ امتحاني صحيح (YYYY-MM-DD)"}), 400
    etime = (data.get("exam_time") or "09:00 صباحاً").strip()
    note = (data.get("subject_note") or "").strip()

    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO exam_days (exam_date, exam_time, subject_note, is_active) VALUES (?, ?, ?, 1)",
            (edate, etime, note),
        )
        log_audit(conn, "إضافة يوم امتحاني", f"تمت إضافة اليوم {edate} ({note or etime})")
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "هذا التاريخ مضاف مسبقاً في جدول الامتحانات"}), 409
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/exam-days/<int:day_id>", methods=["PUT"])
@require_admin
def api_update_exam_day(day_id: int):
    data = request.get_json(force=True)
    conn = get_db()
    existing = conn.execute("SELECT * FROM exam_days WHERE id = ?", (day_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "اليوم غير موجود"}), 404

    edate = (data.get("exam_date", existing["exam_date"]) or "").strip()
    if not is_valid_iso_date(edate):
        conn.close()
        return jsonify({"error": "صيغة التاريخ غير صحيحة (YYYY-MM-DD)"}), 400
    etime = (data.get("exam_time", existing["exam_time"]) or "").strip()
    note = (data.get("subject_note", existing["subject_note"]) or "").strip()

    try:
        conn.execute(
            "UPDATE exam_days SET exam_date = ?, exam_time = ?, subject_note = ? WHERE id = ?",
            (edate, etime, note, day_id),
        )
        log_audit(conn, "تعديل يوم امتحاني", f"تم تعديل بيانات يوم {edate} ({note})")
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "التاريخ مكرر مع يوم آخر"}), 409
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/exam-days/<int:day_id>", methods=["DELETE"])
@require_admin
def api_delete_exam_day(day_id: int):
    conn = get_db()
    existing = conn.execute("SELECT exam_date FROM exam_days WHERE id = ?", (day_id,)).fetchone()
    if existing:
        conn.execute("DELETE FROM exam_days WHERE id = ?", (day_id,))
        log_audit(conn, "حذف يوم امتحاني", f"تم حذف اليوم الامتحاني {existing['exam_date']}")
        conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/exam-days/<int:day_id>/clear", methods=["POST"])
@require_admin
def api_clear_exam_day(day_id: int):
    conn = get_db()
    existing = conn.execute("SELECT exam_date FROM exam_days WHERE id = ?", (day_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "اليوم غير موجود"}), 404
    push_undo_and_enter_draft(conn)
    conn.execute("DELETE FROM assignments WHERE exam_day_id = ?", (day_id,))
    log_audit(conn, "تفريغ يوم", f"تم تفريغ توزيع يوم {existing['exam_date']}")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- DRAFT MODE CONTROLS ----------------


@app.route("/api/draft/save", methods=["POST"])
@require_admin
def api_draft_save():
    conn = get_db()
    save_snapshot(conn, "committed")
    save_snapshot(conn, "undo_stack", [])
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('draft_active', '0') ON CONFLICT(key) DO UPDATE SET value = '0'"
    )
    log_audit(conn, "اعتماد التوزيع", "تم حفظ واعتماد جدول توزيع المراقبات النهائي")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "تم حفظ واعتماد التوزيع بنجاح.", "state": build_full_state()})


@app.route("/api/draft/undo", methods=["POST"])
@require_admin
def api_draft_undo():
    conn = get_db()
    stack = load_snapshot(conn, "undo_stack") or []
    if not stack:
        conn.close()
        return jsonify({"error": "لا توجد خطوات سابقة للتراجع عنها"}), 400
    last_snap = stack.pop()
    restore_snapshot_data(conn, last_snap)
    save_snapshot(conn, "undo_stack", stack)
    log_audit(conn, "تراجع خطوة", "تم التراجع عن آخر تعديل في المسودة")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "تم التراجع عن آخر خطوة.", "state": build_full_state()})


@app.route("/api/draft/discard", methods=["POST"])
@require_admin
def api_draft_discard():
    conn = get_db()
    committed = load_snapshot(conn, "committed")
    if committed is not None:
        restore_snapshot_data(conn, committed)
    save_snapshot(conn, "undo_stack", [])
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('draft_active', '0') ON CONFLICT(key) DO UPDATE SET value = '0'"
    )
    log_audit(conn, "إلغاء المسودة", "تم إلغاء تعديلات المسودة والعودة لآخر نسخة معتمدة")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "تم إلغاء المسودة واستعادة آخر نسخة معتمدة.", "state": build_full_state()})


@app.route("/api/draft/revert-original", methods=["POST"])
@require_admin
def api_draft_revert_original():
    conn = get_db()
    orig = load_snapshot(conn, "original_auto")
    if orig is None:
        conn.close()
        return jsonify({"error": "لا يوجد توزيع تلقائي أصلي محفوظ بعد."}), 404
    push_undo_and_enter_draft(conn)
    restore_snapshot_data(conn, orig)
    log_audit(conn, "الرجوع للأصلي", "تم الرجوع إلى نسخة التوزيع التلقائي الأصلية")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "تم الرجوع إلى التوزيع التلقائي الأصلي.", "state": build_full_state()})


# ---------------- AVAILABLE PROCTORS & ASSIGNMENTS ----------------


@app.route("/api/available-proctors", methods=["GET"])
@require_admin
def api_available_proctors():
    exam_day_id = request.args.get("exam_day_id", type=int)
    role = request.args.get("role", "proctor")
    replace_assignment_id = request.args.get("replace_assignment_id", type=int)

    if not exam_day_id:
        return jsonify({"error": "exam_day_id مطلوب"}), 400

    conn = get_db()
    day_row = conn.execute(
        "SELECT id, exam_date FROM exam_days WHERE id = ?", (exam_day_id,)
    ).fetchone()
    if not day_row:
        conn.close()
        return jsonify({"error": "اليوم الامتحاني غير موجود"}), 404

    exam_date = day_row["exam_date"]

    busy_rows = conn.execute(
        """
        SELECT a.id AS assignment_id, a.proctor_id, a.hall_id, a.role,
               h.name AS hall_name, h.department AS hall_dept
        FROM assignments a
        JOIN halls h ON a.hall_id = h.id
        WHERE a.exam_day_id = ?
        """,
        (exam_day_id,),
    ).fetchall()

    busy_map = {}
    current_proctor_id = None
    for b in busy_rows:
        if replace_assignment_id and b["assignment_id"] == replace_assignment_id:
            current_proctor_id = b["proctor_id"]
        busy_map[b["proctor_id"]] = {
            "assignment_id": b["assignment_id"],
            "hall_id": b["hall_id"],
            "hall_name": b["hall_name"],
            "hall_dept": b["hall_dept"],
            "role": b["role"],
        }

    all_proctors = fetch_proctors_with_stats(conn)
    conn.close()

    available = []
    assigned_today = []
    hidden_same_day = []
    hidden_quota_full = []
    hidden_unavailable = []

    for p in all_proctors:
        if not p["active"] or p["id"] == current_proctor_id:
            continue
        if p["id"] in busy_map:
            binfo = busy_map[p["id"]]
            role_ar = "مدير القاعة" if binfo["role"] == "manager" else "مراقب"
            entry = {
                "id": p["id"],
                "code": p["code"],
                "name": p["name"],
                "department": p["department"],
                "rank_name": p["rank_name"],
                "rank_short": p["rank_short"],
                "effective_quota": p["effective_quota"],
                "assigned_count": p["assigned_count"],
                "remaining_quota": p["remaining_quota"],
                "assignment_id": binfo["assignment_id"],
                "hall_id": binfo["hall_id"],
                "hall_name": binfo["hall_name"],
                "hall_dept": binfo["hall_dept"],
                "assigned_role": binfo["role"],
                "assigned_role_ar": role_ar,
                "reason": f"مضاف حالياً في {binfo['hall_name']} ({role_ar})",
            }
            assigned_today.append(entry)
            hidden_same_day.append(entry)
            continue
        if exam_date in p["unavailable_dates"]:
            hidden_unavailable.append(
                {
                    "id": p["id"],
                    "code": p["code"],
                    "name": p["name"],
                    "rank_name": p["rank_name"],
                    "reason": "غير متفرغ / إجازة في هذا اليوم",
                }
            )
            continue
        if p["remaining_quota"] <= 0:
            hidden_quota_full.append(
                {
                    "id": p["id"],
                    "code": p["code"],
                    "name": p["name"],
                    "rank_name": p["rank_name"],
                    "reason": "استنفد رصيد المراقبات بالكامل",
                }
            )
            continue
        available.append(p)

    if role == "manager":
        available.sort(
            key=lambda p: (
                0 if p["can_be_manager"] else 1,
                p["manager_priority"],
                p["assigned_count"] / max(1, p["effective_quota"]),
                p["assigned_count"],
                p["name"],
            )
        )
    else:
        available.sort(
            key=lambda p: (
                p["assigned_count"] / max(1, p["effective_quota"]),
                p["assigned_count"],
                p["name"],
            )
        )

    assigned_today.sort(key=lambda x: (x["hall_name"], 0 if x["assigned_role"] == "manager" else 1, x["name"]))

    return jsonify(
        {
            "available": available,
            "assigned_today": assigned_today,
            "hidden_same_day": hidden_same_day,
            "hidden_quota_full": hidden_quota_full,
            "hidden_unavailable": hidden_unavailable,
        }
    )


@app.route("/api/assignments/swap", methods=["POST"])
@require_admin
def api_swap_assignments():
    """
    Atomically swaps two proctors assigned on the same exam day (e.g. moving Dr. A from
    Hall 1 Networks to Hall 2 Networks and Dr. B from Hall 2 Networks to Hall 1 Networks).
    """
    conn = get_db()
    if not is_feature_enabled(get_settings(conn), "feat_hall_swap"):
        conn.close()
        return jsonify({"error": "ميزة التبادل بين القاعات متوقفة حالياً من إعدادات الأدمن."}), 403
    conn.close()

    data = request.get_json(force=True)
    aid = data.get("assignment_a_id")
    bid = data.get("assignment_b_id")

    if not aid or not bid or int(aid) == int(bid):
        return jsonify({"error": "يرجى اختيار تكليفين مختلفين لإجراء التبادل"}), 400

    conn = get_db()
    cur = conn.cursor()

    row_a = cur.execute(
        """
        SELECT a.*, p.code AS pcode, p.name AS pname, h.name AS hall_name, d.exam_date
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN halls h ON a.hall_id = h.id
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE a.id = ?
        """,
        (aid,),
    ).fetchone()

    row_b = cur.execute(
        """
        SELECT a.*, p.code AS pcode, p.name AS pname, h.name AS hall_name, d.exam_date
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN halls h ON a.hall_id = h.id
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE a.id = ?
        """,
        (bid,),
    ).fetchone()

    if not row_a or not row_b:
        conn.close()
        return jsonify({"error": "أحد التكليفين غير موجود"}), 404

    if row_a["exam_day_id"] != row_b["exam_day_id"]:
        conn.close()
        return jsonify({"error": "يجب أن يكون التبادل بين قاعتين في نفس اليوم الامتحاني"}), 400

    push_undo_and_enter_draft(conn)

    # Atomic swap respecting UNIQUE(exam_day_id, proctor_id):
    # Delete both rows and re-insert with swapped proctor_ids in one transaction.
    cur.execute("DELETE FROM assignments WHERE id IN (?, ?)", (row_a["id"], row_b["id"]))
    cur.execute(
        """
        INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index)
        VALUES (?, ?, ?, ?, ?)
        """,
        (row_a["exam_day_id"], row_a["hall_id"], row_b["proctor_id"], row_a["role"], row_a["slot_index"]),
    )
    cur.execute(
        """
        INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index)
        VALUES (?, ?, ?, ?, ?)
        """,
        (row_b["exam_day_id"], row_b["hall_id"], row_a["proctor_id"], row_b["role"], row_b["slot_index"]),
    )

    msg = (
        f"تم تبادل القاعتين بنجاح: انتقل [{row_a['pcode']}] {row_a['pname']} إلى {row_b['hall_name']} "
        f"وانتقل [{row_b['pcode']}] {row_b['pname']} إلى {row_a['hall_name']}."
    )
    log_audit(conn, "تبادل بين قاعتين", f"{msg} (بتاريخ {row_a['exam_date']})")
    conn.commit()
    conn.close()

    return jsonify({"success": True, "message": msg, "state": build_full_state()})


@app.route("/api/assignments", methods=["POST"])
@require_admin
def api_create_assignment():
    data = request.get_json(force=True)
    exam_day_id = data.get("exam_day_id")
    hall_id = data.get("hall_id")
    proctor_id = data.get("proctor_id")
    role = data.get("role", "proctor")
    slot_index = data.get("slot_index")
    force = bool(data.get("force", False))

    if not all([exam_day_id, hall_id, proctor_id]):
        return jsonify({"error": "بيانات التعيين غير مكتملة"}), 400

    conn = get_db()
    cur = conn.cursor()

    conflict = cur.execute(
        """
        SELECT h.name AS hall_name
        FROM assignments a
        JOIN halls h ON a.hall_id = h.id
        WHERE a.exam_day_id = ? AND a.proctor_id = ?
        """,
        (exam_day_id, proctor_id),
    ).fetchone()
    if conflict:
        conn.close()
        return (
            jsonify(
                {
                    "error": f"هذا التدريسي مكلّف بالفعل في نفس اليوم داخل ({conflict['hall_name']})."
                }
            ),
            409,
        )

    proctors_map = {p["id"]: p for p in fetch_proctors_with_stats(conn)}
    p = proctors_map.get(int(proctor_id))
    if not p:
        conn.close()
        return jsonify({"error": "المراقب غير موجود"}), 404

    hall_row = cur.execute("SELECT name FROM halls WHERE id = ?", (hall_id,)).fetchone()
    day_row = cur.execute("SELECT exam_date FROM exam_days WHERE id = ?", (exam_day_id,)).fetchone()
    if not hall_row or not day_row:
        conn.close()
        return jsonify({"error": "اليوم الامتحاني أو القاعة غير موجودة"}), 404

    cell_cfg_row = cur.execute(
        "SELECT is_hall_used FROM cell_configs WHERE exam_day_id = ? AND hall_id = ?",
        (exam_day_id, hall_id),
    ).fetchone()
    if cell_cfg_row is not None and not cell_cfg_row["is_hall_used"]:
        conn.close()
        return jsonify({"error": "لا يمكن الإضافة لأن هذه القاعة معطّلة (غير مستخدمة) في هذا اليوم."}), 409

    if not force and day_row["exam_date"] in p["unavailable_dates"]:
        conn.close()
        return (
            jsonify(
                {"error": f"التدريسي {p['name']} مسجّل كـ (غير متفرغ / إجازة) بتاريخ {day_row['exam_date']}."}
            ),
            409,
        )

    if not force and p["remaining_quota"] <= 0:
        conn.close()
        return (
            jsonify(
                {"error": f"استنفد {p['name']} رصيده الكامل ({p['effective_quota']} مراقبات)."}
            ),
            409,
        )

    push_undo_and_enter_draft(conn)

    if role == "manager":
        slot_index = 0
        cur.execute(
            "DELETE FROM assignments WHERE exam_day_id = ? AND hall_id = ? AND role = 'manager'",
            (exam_day_id, hall_id),
        )
    else:
        if slot_index is None:
            existing = cur.execute(
                "SELECT slot_index FROM assignments WHERE exam_day_id = ? AND hall_id = ? AND role = 'proctor'",
                (exam_day_id, hall_id),
            ).fetchall()
            used = {r["slot_index"] for r in existing}
            idx = 1
            while idx in used:
                idx += 1
            slot_index = idx

    try:
        cur.execute(
            """
            INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index)
            VALUES (?, ?, ?, ?, ?)
            """,
            (exam_day_id, hall_id, proctor_id, role, slot_index),
        )
        role_ar = "مدير قاعة" if role == "manager" else "مراقب"
        log_audit(
            conn,
            "إضافة تكليف",
            f"تم تعيين [{p['code']}] {p['name']} ({role_ar}) في {hall_row['name']} بتاريخ {day_row['exam_date']}",
        )
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "تعارض: التدريسي مكلّف بالفعل في هذا اليوم."}), 409

    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/assignments/<int:assignment_id>", methods=["PUT"])
@require_admin
def api_replace_assignment(assignment_id: int):
    data = request.get_json(force=True)
    new_proctor_id = data.get("proctor_id")
    force = bool(data.get("force", False))

    if not new_proctor_id:
        return jsonify({"error": "يرجى اختيار المراقب البديل"}), 400

    conn = get_db()
    cur = conn.cursor()

    existing = cur.execute(
        """
        SELECT a.*, p.name AS old_name, p.code AS old_code, h.name AS hall_name, d.exam_date
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN halls h ON a.hall_id = h.id
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE a.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "التكليف غير موجود"}), 404

    if int(existing["proctor_id"]) == int(new_proctor_id):
        conn.close()
        return jsonify({"success": True, "state": build_full_state()})

    conflict = cur.execute(
        """
        SELECT h.name AS hall_name
        FROM assignments a
        JOIN halls h ON a.hall_id = h.id
        WHERE a.exam_day_id = ? AND a.proctor_id = ? AND a.id != ?
        """,
        (existing["exam_day_id"], new_proctor_id, assignment_id),
    ).fetchone()
    if conflict:
        conn.close()
        return (
            jsonify(
                {
                    "error": f"المراقب البديل مكلّف بالفعل في نفس اليوم داخل ({conflict['hall_name']})."
                }
            ),
            409,
        )

    proctors_map = {p["id"]: p for p in fetch_proctors_with_stats(conn)}
    p = proctors_map.get(int(new_proctor_id))
    if not p:
        conn.close()
        return jsonify({"error": "المراقب البديل غير موجود"}), 404

    if not force and existing["exam_date"] in p["unavailable_dates"]:
        conn.close()
        return (
            jsonify(
                {"error": f"المراقب البديل {p['name']} غير متفرغ (إجازة) بتاريخ {existing['exam_date']}."}
            ),
            409,
        )

    if not force and p["remaining_quota"] <= 0:
        conn.close()
        return (
            jsonify({"error": f"استنفد {p['name']} رصيده الكامل ({p['effective_quota']} مراقبات)."}),
            409,
        )

    push_undo_and_enter_draft(conn)
    cur.execute(
        "UPDATE assignments SET proctor_id = ? WHERE id = ?",
        (new_proctor_id, assignment_id),
    )
    log_audit(
        conn,
        "تبديل مراقب",
        f"تم استبدال [{existing['old_code']}] {existing['old_name']} بالتدريسي [{p['code']}] {p['name']} في {existing['hall_name']} بتاريخ {existing['exam_date']}",
    )
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/assignments/<int:assignment_id>", methods=["DELETE"])
@require_admin
def api_delete_assignment(assignment_id: int):
    conn = get_db()
    existing = conn.execute(
        """
        SELECT a.*, p.name, p.code, h.name AS hall_name, d.exam_date
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN halls h ON a.hall_id = h.id
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE a.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if existing:
        push_undo_and_enter_draft(conn)
        conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
        log_audit(
            conn,
            "إزالة تكليف",
            f"تمت إزالة [{existing['code']}] {existing['name']} من {existing['hall_name']} بتاريخ {existing['exam_date']}",
        )
        conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/assignments/<int:assignment_id>/set-manager", methods=["POST"])
@require_admin
def api_promote_to_manager(assignment_id: int):
    """Promotes an assigned proctor in a hall/day to Hall Manager (swapping with current manager if one exists)."""
    conn = get_db()
    cur = conn.cursor()

    target = cur.execute(
        """
        SELECT a.*, p.code AS pcode, p.name AS pname, h.name AS hall_name, d.exam_date
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        JOIN halls h ON a.hall_id = h.id
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE a.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if not target:
        conn.close()
        return jsonify({"error": "التكليف غير موجود"}), 404

    if target["role"] == "manager":
        conn.close()
        return jsonify({"success": True, "message": "هذا التدريسي هو مدير القاعة بالفعل.", "state": build_full_state()})

    old_mgr = cur.execute(
        """
        SELECT a.*, p.code AS pcode, p.name AS pname
        FROM assignments a
        JOIN proctors p ON a.proctor_id = p.id
        WHERE a.exam_day_id = ? AND a.hall_id = ? AND a.role = 'manager'
        """,
        (target["exam_day_id"], target["hall_id"]),
    ).fetchone()

    push_undo_and_enter_draft(conn)

    if old_mgr:
        cur.execute(
            "UPDATE assignments SET role = 'proctor', slot_index = ? WHERE id = ?",
            (target["slot_index"] or 1, old_mgr["id"]),
        )
    cur.execute(
        "UPDATE assignments SET role = 'manager', slot_index = 0 WHERE id = ?",
        (target["id"],),
    )

    if old_mgr:
        msg = (
            f"تم تعيين [{target['pcode']}] {target['pname']} كـ مدير قاعة ({target['hall_name']}) "
            f"وتحويل [{old_mgr['pcode']}] {old_mgr['pname']} إلى مراقب."
        )
    else:
        msg = f"تم تعيين [{target['pcode']}] {target['pname']} كـ مدير قاعة ({target['hall_name']})."

    log_audit(conn, "تعيين مدير قاعة", f"{msg} (بتاريخ {target['exam_date']})")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": msg, "state": build_full_state()})


@app.route("/api/assignments/clear", methods=["POST"])
@require_admin
def api_clear_assignments():
    conn = get_db()
    push_undo_and_enter_draft(conn)
    conn.execute("DELETE FROM assignments")
    log_audit(conn, "تفريغ الجدول", "تم تفريغ جميع المراقبات من المصفوفة")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/auto-distribute", methods=["POST"])
@require_admin
def api_auto_distribute():
    conn = get_db()
    if not is_feature_enabled(get_settings(conn), "feat_auto_distribute"):
        conn.close()
        return jsonify({"error": "ميزة التوزيع التلقائي متوقفة حالياً من إعدادات الأدمن."}), 403
    conn.close()

    data = request.get_json(silent=True) or {}
    clear_existing = bool(data.get("clear_existing", False))
    skip_managers = bool(data.get("skip_managers", False))
    raw_day_id = data.get("exam_day_id")
    exam_day_id = int(raw_day_id) if raw_day_id is not None and str(raw_day_id).strip() != "" else None

    conn = get_db()
    push_undo_and_enter_draft(conn)
    conn.commit()
    conn.close()

    result = auto_distribute(
        clear_existing=clear_existing,
        exam_day_id=exam_day_id,
        skip_managers=skip_managers,
    )

    # Save original auto snapshot (only for full distribution) + audit entry
    conn = get_db()
    if exam_day_id is None:
        save_snapshot(conn, "original_auto")
    log_audit(conn, "توزيع تلقائي", result["message"])
    conn.commit()
    conn.close()

    result["state"] = build_full_state()
    return jsonify(result)


@app.route("/api/cell-config", methods=["POST"])
@require_admin
def api_cell_config():
    data = request.get_json(force=True)
    exam_day_id = data.get("exam_day_id")
    hall_id = data.get("hall_id")
    required_proctors = max(0, min(10, int(data.get("required_proctors", 2))))
    is_hall_used = 1 if data.get("is_hall_used", True) else 0

    conn = get_db()
    cur = conn.cursor()
    push_undo_and_enter_draft(conn)

    cur.execute(
        """
        INSERT INTO cell_configs (exam_day_id, hall_id, required_proctors, is_hall_used)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(exam_day_id, hall_id) DO UPDATE SET
            required_proctors = excluded.required_proctors,
            is_hall_used = excluded.is_hall_used
        """,
        (exam_day_id, hall_id, required_proctors, is_hall_used),
    )

    if not is_hall_used:
        cur.execute(
            "DELETE FROM assignments WHERE exam_day_id = ? AND hall_id = ?",
            (exam_day_id, hall_id),
        )
    else:
        proctor_assigns = cur.execute(
            """
            SELECT id FROM assignments
            WHERE exam_day_id = ? AND hall_id = ? AND role = 'proctor'
            ORDER BY slot_index ASC, id ASC
            """,
            (exam_day_id, hall_id),
        ).fetchall()
        if len(proctor_assigns) > required_proctors:
            to_delete = [r["id"] for r in proctor_assigns[required_proctors:]]
            cur.executemany("DELETE FROM assignments WHERE id = ?", [(i,) for i in to_delete])

    hall_row = cur.execute("SELECT name FROM halls WHERE id = ?", (hall_id,)).fetchone()
    day_row = cur.execute("SELECT exam_date FROM exam_days WHERE id = ?", (exam_day_id,)).fetchone()
    status_desc = (
        f"تعطيل {hall_row['name']} بتاريخ {day_row['exam_date']} (قاعة غير مستخدمة)"
        if not is_hall_used
        else f"تحديث سعة {hall_row['name']} بتاريخ {day_row['exam_date']} إلى مدير + {required_proctors} مراقب"
    )
    log_audit(conn, "تعديل قاعة", status_desc)

    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- PROCTORS CRUD ----------------


@app.route("/api/proctors", methods=["POST"])
@require_admin
def api_create_proctor():
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "اسم التدريسي مطلوب"}), 400

    conn = get_db()
    code = (data.get("code") or "").strip() or get_next_proctor_code(conn)
    rank_id = data.get("rank_id")
    if not rank_id or not conn.execute("SELECT 1 FROM academic_ranks WHERE id = ?", (rank_id,)).fetchone():
        conn.close()
        return jsonify({"error": "يرجى اختيار لقب علمي صالح"}), 400
    department = (data.get("department") or "").strip()
    phone = sanitize_phone(data.get("phone") or "")
    notify_channel = sanitize_notify_channel(data.get("notify_channel") or "both")
    is_exam = 1 if data.get("is_exam_committee") else 0
    is_sci = 1 if data.get("is_scientific_committee") else 0
    custom_quota = data.get("custom_quota")
    custom_quota = None if (custom_quota == "" or custom_quota is None) else max(0, int(custom_quota))
    unavail = json.dumps(data.get("unavailable_dates") or [], ensure_ascii=False)
    notes = (data.get("notes") or "").strip()
    active = 1 if data.get("active", True) else 0

    conn.execute(
        """
        INSERT INTO proctors
        (code, name, department, phone, notify_channel, rank_id, is_exam_committee, is_scientific_committee, custom_quota, unavailable_dates, notes, active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (code, name, department, phone, notify_channel, rank_id, is_exam, is_sci, custom_quota, unavail, notes, active),
    )
    log_audit(conn, "إضافة تدريسي", f"تمت إضافة التدريسي [{code}] {name}")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/proctors/<int:proctor_id>", methods=["PUT"])
@require_admin
def api_update_proctor(proctor_id: int):
    data = request.get_json(force=True)
    conn = get_db()
    existing = conn.execute("SELECT * FROM proctors WHERE id = ?", (proctor_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "التدريسي غير موجود"}), 404

    code = (data.get("code", existing["code"]) or "").strip() or existing["code"]
    name = (data.get("name", existing["name"]) or "").strip()
    department = (data.get("department", existing["department"]) or "").strip()
    phone = sanitize_phone(data.get("phone", existing["phone"]) or "")
    notify_channel = sanitize_notify_channel(data.get("notify_channel", existing["notify_channel"] or "both"))
    rank_id = data.get("rank_id", existing["rank_id"])
    is_exam = 1 if data.get("is_exam_committee", bool(existing["is_exam_committee"])) else 0
    is_sci = 1 if data.get("is_scientific_committee", bool(existing["is_scientific_committee"])) else 0

    if "custom_quota" in data:
        cq = data["custom_quota"]
        custom_quota = None if (cq == "" or cq is None) else max(0, int(cq))
    else:
        custom_quota = existing["custom_quota"]

    if "unavailable_dates" in data:
        unavail = json.dumps(data["unavailable_dates"] or [], ensure_ascii=False)
    else:
        unavail = existing["unavailable_dates"]

    notes = (data.get("notes", existing["notes"]) or "").strip()
    active = 1 if data.get("active", bool(existing["active"])) else 0

    conn.execute(
        """
        UPDATE proctors
        SET code = ?, name = ?, department = ?, phone = ?, notify_channel = ?, rank_id = ?, is_exam_committee = ?,
            is_scientific_committee = ?, custom_quota = ?, unavailable_dates = ?,
            notes = ?, active = ?
        WHERE id = ?
        """,
        (
            code,
            name,
            department,
            phone,
            notify_channel,
            rank_id,
            is_exam,
            is_sci,
            custom_quota,
            unavail,
            notes,
            active,
            proctor_id,
        ),
    )
    log_audit(conn, "تعديل تدريسي", f"تم تحديث بيانات/لجنة التدريسي [{code}] {name}")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/proctors/<int:proctor_id>", methods=["DELETE"])
@require_admin
def api_delete_proctor(proctor_id: int):
    conn = get_db()
    existing = conn.execute("SELECT code, name FROM proctors WHERE id = ?", (proctor_id,)).fetchone()
    if existing:
        conn.execute("DELETE FROM proctors WHERE id = ?", (proctor_id,))
        log_audit(conn, "حذف تدريسي", f"تم حذف التدريسي [{existing['code']}] {existing['name']}")
        conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- ACADEMIC RANKS CRUD ----------------


@app.route("/api/ranks", methods=["POST"])
@require_admin
def api_create_rank():
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    short_name = (data.get("short_name") or name).strip()
    if not name:
        return jsonify({"error": "اسم اللقب العلمي مطلوب"}), 400
    default_quota = max(0, int(data.get("default_quota", 5)))
    manager_priority = int(data.get("manager_priority", 3))
    can_be_manager = 1 if data.get("can_be_manager", True) else 0

    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO academic_ranks (name, short_name, default_quota, manager_priority, can_be_manager) VALUES (?, ?, ?, ?, ?)",
            (name, short_name, default_quota, manager_priority, can_be_manager),
        )
        log_audit(conn, "إضافة لقب علمي", f"تمت إضافة اللقب العلمي {name} (رصيد {default_quota})")
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "هذا اللقب العلمي موجود مسبقاً"}), 409
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/ranks/<int:rank_id>", methods=["PUT"])
@require_admin
def api_update_rank(rank_id: int):
    data = request.get_json(force=True)
    conn = get_db()
    existing = conn.execute("SELECT * FROM academic_ranks WHERE id = ?", (rank_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "اللقب غير موجود"}), 404

    name = (data.get("name", existing["name"]) or "").strip()
    short_name = (data.get("short_name", existing["short_name"]) or name).strip()
    default_quota = max(0, int(data.get("default_quota", existing["default_quota"])))
    manager_priority = int(data.get("manager_priority", existing["manager_priority"]))
    can_be_manager = 1 if data.get("can_be_manager", bool(existing["can_be_manager"])) else 0

    try:
        conn.execute(
            """
            UPDATE academic_ranks
            SET name = ?, short_name = ?, default_quota = ?, manager_priority = ?, can_be_manager = ?
            WHERE id = ?
            """,
            (name, short_name, default_quota, manager_priority, can_be_manager, rank_id),
        )
        log_audit(conn, "تعديل لقب علمي", f"تم تعديل اللقب العلمي {name} (رصيد {default_quota})")
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "اسم اللقب مكرر"}), 409
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/ranks/<int:rank_id>", methods=["DELETE"])
@require_admin
def api_delete_rank(rank_id: int):
    conn = get_db()
    used = conn.execute("SELECT COUNT(*) FROM proctors WHERE rank_id = ?", (rank_id,)).fetchone()[0]
    if used > 0:
        conn.close()
        return (
            jsonify(
                {
                    "error": f"لا يمكن حذف هذا اللقب لأنه مرتبط بـ {used} تدريسي. قم بتغيير ألقابهم أولاً."
                }
            ),
            409,
        )
    conn.execute("DELETE FROM academic_ranks WHERE id = ?", (rank_id,))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- HALLS CRUD ----------------


@app.route("/api/halls", methods=["POST"])
@require_admin
def api_create_hall():
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "اسم القاعة مطلوب"}), 400
    department = (data.get("department") or "").strip()
    location = (data.get("location") or "").strip()
    default_proctors = max(0, min(10, int(data.get("default_proctors", 2))))
    active = 1 if data.get("active", True) else 0

    conn = get_db()
    max_order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM halls").fetchone()[0]
    conn.execute(
        "INSERT INTO halls (name, department, location, default_proctors, sort_order, active) VALUES (?, ?, ?, ?, ?, ?)",
        (name, department, location, default_proctors, max_order + 1, active),
    )
    log_audit(conn, "إضافة قاعة", f"تمت إضافة القاعة {name} (مدير + {default_proctors} مراقب)")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/halls/<int:hall_id>", methods=["PUT"])
@require_admin
def api_update_hall(hall_id: int):
    data = request.get_json(force=True)
    conn = get_db()
    existing = conn.execute("SELECT * FROM halls WHERE id = ?", (hall_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "القاعة غير موجودة"}), 404

    name = (data.get("name", existing["name"]) or "").strip()
    department = (data.get("department", existing["department"]) or "").strip()
    location = (data.get("location", existing["location"]) or "").strip()
    default_proctors = max(0, min(10, int(data.get("default_proctors", existing["default_proctors"]))))
    active = 1 if data.get("active", bool(existing["active"])) else 0

    conn.execute(
        "UPDATE halls SET name = ?, department = ?, location = ?, default_proctors = ?, active = ? WHERE id = ?",
        (name, department, location, default_proctors, active, hall_id),
    )
    log_audit(conn, "تعديل قاعة", f"تم تعديل القاعة {name}")
    conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


@app.route("/api/halls/<int:hall_id>", methods=["DELETE"])
@require_admin
def api_delete_hall(hall_id: int):
    conn = get_db()
    existing = conn.execute("SELECT name FROM halls WHERE id = ?", (hall_id,)).fetchone()
    if existing:
        conn.execute("DELETE FROM halls WHERE id = ?", (hall_id,))
        log_audit(conn, "حذف قاعة", f"تم حذف القاعة {existing['name']}")
        conn.commit()
    conn.close()
    return jsonify({"success": True, "state": build_full_state()})


# ---------------- EXCEL EXPORT ----------------


@app.route("/api/export/excel", methods=["GET"])
@require_admin
def api_export_excel():
    state = build_full_state()
    if not is_feature_enabled(state["settings"], "feat_excel_export"):
        return jsonify({"error": "ميزة تصدير Excel متوقفة حالياً من إعدادات الأدمن."}), 403
    settings = state["settings"]
    active_days = [d for d in state["exam_days"] if d["is_active"]]
    active_halls = [h for h in state["halls"] if h["active"]]
    cell_configs = state["cell_configs"]

    cell_assigns = {}
    for a in state["assignments"]:
        cell_assigns.setdefault((a["exam_day_id"], a["hall_id"]), []).append(a)

    wb = Workbook()

    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    title_font = Font(name="Cairo", size=14, bold=True, color="0F172A")
    sub_font = Font(name="Cairo", size=11, color="475569")
    header_fill = PatternFill("solid", fgColor="1E3A8A")
    header_font = Font(name="Cairo", size=11, bold=True, color="FFFFFF")
    day_fill = PatternFill("solid", fgColor="EFF6FF")
    day_font = Font(name="Cairo", size=10, bold=True, color="1E3A8A")
    closed_fill = PatternFill("solid", fgColor="FEF3C7")
    closed_font = Font(name="Cairo", size=10, bold=True, color="92400E")
    cell_font = Font(name="Cairo", size=10, color="0F172A")
    alt_fill = PatternFill("solid", fgColor="F8FAFC")

    ws = wb.active
    ws.title = "المصفوفة الشاملة"
    ws.views.sheetView[0].rightToLeft = True

    total_cols = 2 + len(active_halls)
    last_col_letter = get_column_letter(max(total_cols, 3))

    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = f"{settings.get('exam_title', '')} — {settings.get('college_name', '')}"
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells(f"A2:{last_col_letter}2")
    ws["A2"] = f"{settings.get('semester', '')}  |  الفترة: من {settings.get('start_date', '')} إلى {settings.get('end_date', '')}"
    ws["A2"].font = sub_font
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 22

    headers = ["اليوم والتاريخ", "الجلسة والمادة"] + [h["name"] for h in active_halls]
    ws.row_dimensions[4].height = 26
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=col_idx, value=text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    for r_idx, d in enumerate(active_days, start=5):
        c1 = ws.cell(row=r_idx, column=1, value=f"{d['day_name']} {d['short_date']}\n{d['exam_date']}")
        c1.fill = day_fill
        c1.font = day_font
        c1.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c1.border = border

        note_text = d["exam_time"]
        if d["subject_note"]:
            note_text += f"\n{d['subject_note']}"
        c2 = ws.cell(row=r_idx, column=2, value=note_text)
        c2.fill = day_fill
        c2.font = cell_font
        c2.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c2.border = border

        max_lines = 2
        for c_offset, h in enumerate(active_halls, start=3):
            cfg = cell_configs.get(f"{d['id']}_{h['id']}")
            cell = ws.cell(row=r_idx, column=c_offset)
            cell.border = border
            if cfg and not cfg["is_hall_used"]:
                cell.value = "قاعة غير مستخدمة"
                cell.fill = closed_fill
                cell.font = closed_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                assigns = cell_assigns.get((d["id"], h["id"]), [])
                mgr = next((a for a in assigns if a["role"] == "manager"), None)
                procs = [a for a in assigns if a["role"] == "proctor"]
                lines = []
                lines.append(
                    f"[{mgr['proctor_code']}] {mgr['proctor_name']} (مدير)"
                    if mgr
                    else "مدير القاعة: [شاغر]"
                )
                for pr in procs:
                    lines.append(f"[{pr['proctor_code']}] {pr['proctor_name']}")
                if not procs:
                    lines.append("المراقبون: [شاغر]")
                cell.value = "\n".join(lines)
                cell.font = cell_font
                cell.alignment = Alignment(horizontal="right", vertical="top", wrap_text=True)
                if r_idx % 2 == 0:
                    cell.fill = alt_fill
                max_lines = max(max_lines, len(lines))

        ws.row_dimensions[r_idx].height = max(48, max_lines * 18 + 10)

    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 22
    for c_offset in range(3, total_cols + 1):
        ws.column_dimensions[get_column_letter(c_offset)].width = 32

    # Sheet 2: Faculty Quotas & Codes
    ws2 = wb.create_sheet("كشف التدريسيين والحصص")
    ws2.views.sheetView[0].rightToLeft = True

    p_headers = [
        "الكود",
        "اسم التدريسي",
        "القسم",
        "اللقب العلمي",
        "اللجان",
        "الرصيد الأساسي",
        "خصم اللجان",
        "الرصيد الفعلي",
        "مدير قاعة",
        "مراقب",
        "إجمالي التكليفات",
        "المتبقي",
        "أيام المراقبة",
    ]
    ws2.row_dimensions[1].height = 26
    for idx, h_text in enumerate(p_headers, start=1):
        cell = ws2.cell(row=1, column=idx, value=h_text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    for idx, p in enumerate(state["proctors"], start=1):
        row_num = idx + 1
        comms = []
        if p["is_exam_committee"]:
            comms.append("لجنة امتحانية")
        if p["is_scientific_committee"]:
            comms.append("لجنة علمية")
        comm_str = " + ".join(comms) if comms else "—"
        dates_str = "، ".join(p["assigned_dates"]) if p["assigned_dates"] else "—"

        values = [
            f"[{p['code']}]",
            p["name"],
            p["department"],
            p["rank_short"],
            comm_str,
            p["base_quota"],
            p["committee_deduction"],
            p["effective_quota"],
            p["manager_count"],
            p["proctor_count"],
            p["assigned_count"],
            p["remaining_quota"],
            dates_str,
        ]
        ws2.row_dimensions[row_num].height = 22
        for c_i, v in enumerate(values, start=1):
            cell = ws2.cell(row=row_num, column=c_i, value=v)
            cell.font = cell_font
            cell.alignment = Alignment(
                horizontal="right" if c_i in (2, 3, 13) else "center",
                vertical="center",
                wrap_text=True,
            )
            cell.border = border
            if row_num % 2 == 0:
                cell.fill = alt_fill

    col_widths = [10, 28, 18, 12, 20, 14, 12, 14, 12, 10, 14, 12, 38]
    for i, w in enumerate(col_widths, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)

    filename = f"uob_exam_proctors_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        bio,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ---------------- EXCEL IMPORT (OPTION 2) ----------------


@app.route("/api/import/template", methods=["GET"])
@require_admin
def api_import_template():
    wb = Workbook()
    ws = wb.active
    ws.title = "قالب التدريسيين"
    ws.views.sheetView[0].rightToLeft = True

    header_fill = PatternFill("solid", fgColor="1E3A8A")
    header_font = Font(name="Cairo", size=11, bold=True, color="FFFFFF")
    cell_font = Font(name="Cairo", size=10, color="0F172A")
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    headers = [
        "الاسم الكامل",
        "اللقب العلمي",
        "القسم",
        "رقم الهاتف",
        "لجنة امتحانية (نعم/لا)",
        "لجنة علمية (نعم/لا)",
    ]
    ws.row_dimensions[1].height = 26
    for idx, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=idx, value=h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    samples = [
        ["أ.د. عبد الله كريم التميمي", "أستاذ", "البرمجيات", "07801234567", "لا", "نعم"],
        ["م.م. نور الهدى صادق", "م.م.", "الشبكات", "07807654321", "نعم", "لا"],
    ]
    for r_idx, row_vals in enumerate(samples, start=2):
        ws.row_dimensions[r_idx].height = 22
        for c_idx, val in enumerate(row_vals, start=1):
            c = ws.cell(row=r_idx, column=c_idx, value=val)
            c.font = cell_font
            c.alignment = Alignment(horizontal="right" if c_idx <= 3 else "center", vertical="center")
            c.border = border

    widths = [30, 18, 18, 18, 22, 20]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return send_file(
        bio,
        as_attachment=True,
        download_name="proctors_import_template.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/api/import/proctors", methods=["POST"])
@require_admin
def api_import_proctors():
    conn = get_db()
    if not is_feature_enabled(get_settings(conn), "feat_excel_import"):
        conn.close()
        return jsonify({"error": "ميزة الاستيراد من Excel متوقفة حالياً من إعدادات الأدمن."}), 403

    file = request.files.get("file")
    if not file or not file.filename or not file.filename.lower().endswith(".xlsx"):
        conn.close()
        return jsonify({"error": "يرجى اختيار ملف Excel صالح بامتداد (.xlsx)."}), 400

    try:
        wb = load_workbook(file, data_only=True)
        ws = wb.active
    except Exception:
        conn.close()
        return jsonify({"error": "تعذر قراءة الملف. تأكد من أنه ملف Excel صالح بصيغة (.xlsx)."}), 400

    ranks = conn.execute("SELECT id, name, short_name FROM academic_ranks ORDER BY manager_priority ASC").fetchall()
    rank_lookup = {}
    for r in ranks:
        rank_lookup[r["name"].strip().lower()] = r["id"]
        if r["short_name"]:
            rank_lookup[r["short_name"].strip().lower()] = r["id"]
    default_rank_id = ranks[-1]["id"] if ranks else 1

    existing_names = {
        row["name"].strip().lower()
        for row in conn.execute("SELECT name FROM proctors").fetchall()
    }

    def is_yes(val) -> int:
        s = str(val or "").strip().lower()
        return 1 if s in ("نعم", "yes", "1", "true", "✓", "صح") else 0

    added = 0
    skipped = 0
    for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not row or not row[0]:
            continue
        name = str(row[0]).strip()
        if not name:
            continue
        if name.lower() in existing_names:
            skipped += 1
            continue

        rank_raw = str(row[1] if len(row) > 1 and row[1] is not None else "").strip().lower()
        rank_id = rank_lookup.get(rank_raw)
        if not rank_id:
            # Fuzzy substring match on rank name or prefix inside doctor's name
            for key_str, rid in rank_lookup.items():
                if key_str and (key_str in rank_raw or name.lower().startswith(key_str)):
                    rank_id = rid
                    break
        if not rank_id:
            rank_id = default_rank_id

        dept = str(row[2] if len(row) > 2 and row[2] is not None else "").strip()
        phone = str(row[3] if len(row) > 3 and row[3] is not None else "").strip()
        is_exam = is_yes(row[4] if len(row) > 4 else "")
        is_sci = is_yes(row[5] if len(row) > 5 else "")
        code = get_next_proctor_code(conn)

        conn.execute(
            """
            INSERT INTO proctors
            (code, name, department, phone, rank_id, is_exam_committee, is_scientific_committee, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (code, name, dept, phone, rank_id, is_exam, is_sci),
        )
        existing_names.add(name.lower())
        added += 1

    log_audit(
        conn,
        "استيراد Excel",
        f"تم استيراد {added} تدريسي من ملف Excel ({file.filename})" + (f" وتخطي {skipped} مكرر" if skipped else ""),
        actor=session.get("user", "admin"),
    )
    conn.commit()
    conn.close()

    msg = f"تم استيراد {added} تدريسي بنجاح!" + (f" (تم تخطي {skipped} اسم موجود مسبقاً)" if skipped else "")
    return jsonify({"success": True, "added": added, "skipped": skipped, "message": msg, "state": build_full_state()})


# ---------------- MULTI-ADMIN MANAGEMENT (OPTION 6A) ----------------


@app.route("/api/admins", methods=["POST"])
@require_super_admin
def api_create_admin():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = (data.get("password") or "").strip()
    full_name = (data.get("full_name") or "").strip() or username
    role_label = (data.get("role_label") or "مساعد أدمن").strip()
    can_manage = 1 if data.get("can_manage_admins") else 0

    if not username or len(password) < 4:
        return jsonify({"error": "يرجى إدخال اسم مستخدم وكلمة مرور (4 أحرف على الأقل)."}), 400

    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO admin_users (username, password_hash, full_name, role_label, can_manage_admins, active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                username,
                generate_password_hash(password),
                full_name,
                role_label,
                can_manage,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        log_audit(
            conn,
            "إضافة أدمن",
            f"تمت إضافة حساب أدمن جديد ({username} - {role_label})",
            actor=session.get("user", "admin"),
        )
        conn.commit()
    except INTEGRITY_ERRORS:
        conn.close()
        return jsonify({"error": "اسم المستخدم موجود مسبقاً."}), 409
    conn.close()
    return jsonify({"success": True, "message": f"تم إنشاء حساب الأدمن ({username}) بنجاح.", "state": build_full_state()})


@app.route("/api/admins/<int:admin_id>", methods=["PUT"])
@require_super_admin
def api_update_admin(admin_id: int):
    data = request.get_json(force=True)
    conn = get_db()
    existing = conn.execute("SELECT * FROM admin_users WHERE id = ?", (admin_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "حساب الأدمن غير موجود"}), 404

    full_name = (data.get("full_name", existing["full_name"]) or "").strip()
    role_label = (data.get("role_label", existing["role_label"]) or "").strip()
    active = 1 if data.get("active", bool(existing["active"])) else 0
    new_password = (data.get("password") or "").strip()

    if not active:
        active_count = conn.execute("SELECT COUNT(*) FROM admin_users WHERE active = 1 AND id != ?", (admin_id,)).fetchone()[0]
        if active_count == 0:
            conn.close()
            return jsonify({"error": "لا يمكن تعطيل آخر حساب أدمن فعّال في النظام."}), 400

    if new_password:
        if len(new_password) < 4:
            conn.close()
            return jsonify({"error": "كلمة المرور الجديدة يجب أن تكون 4 أحرف على الأقل."}), 400
        new_hash = generate_password_hash(new_password)
        conn.execute(
            "UPDATE admin_users SET full_name = ?, role_label = ?, active = ?, password_hash = ? WHERE id = ?",
            (full_name, role_label, active, new_hash, admin_id),
        )
        # Keep the current device logged in if admin changed their own password, while all other devices are logged out immediately
        if existing["username"] == session.get("user"):
            session["pw_fp"] = _password_fingerprint(new_hash)
        log_audit(conn, "تغيير كلمة المرور", f"تم تحديث كلمة مرور الحساب ({existing['username']}) وتسجيل الخروج من جميع الأجهزة الأخرى", actor=session.get("user", "admin"))
    else:
        conn.execute(
            "UPDATE admin_users SET full_name = ?, role_label = ?, active = ? WHERE id = ?",
            (full_name, role_label, active, admin_id),
        )
        log_audit(conn, "تعديل حساب أدمن", f"تم تحديث بيانات الحساب ({existing['username']})", actor=session.get("user", "admin"))

    conn.commit()
    conn.close()
    msg = (
        "تم تحديث كلمة المرور بنجاح وتم تسجيل الخروج تلقائياً من جميع الأجهزة الأخرى."
        if new_password
        else "تم تحديث حساب الأدمن بنجاح."
    )
    return jsonify({"success": True, "message": msg, "state": build_full_state()})


@app.route("/api/admins/<int:admin_id>", methods=["DELETE"])
@require_super_admin
def api_delete_admin(admin_id: int):
    conn = get_db()
    existing = conn.execute("SELECT * FROM admin_users WHERE id = ?", (admin_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({"error": "حساب الأدمن غير موجود"}), 404

    if existing["username"] == session.get("user", "admin"):
        conn.close()
        return jsonify({"error": "لا يمكنك حذف الحساب الذي تستخدمه حالياً."}), 400

    active_others = conn.execute("SELECT COUNT(*) FROM admin_users WHERE active = 1 AND id != ?", (admin_id,)).fetchone()[0]
    if active_others == 0:
        conn.close()
        return jsonify({"error": "لا يمكن حذف آخر حساب أدمن في النظام."}), 400

    conn.execute("DELETE FROM admin_users WHERE id = ?", (admin_id,))
    log_audit(conn, "حذف أدمن", f"تم حذف حساب الأدمن ({existing['username']})", actor=session.get("user", "admin"))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "تم حذف الحساب بنجاح.", "state": build_full_state()})


# ---------------- BACKUP & RESTORE (OPTION 6B) ----------------


@app.route("/api/backup/download", methods=["GET"])
@require_admin
def api_backup_download():
    conn = get_db()
    if not is_feature_enabled(get_settings(conn), "feat_backup_restore"):
        conn.close()
        return jsonify({"error": "ميزة النسخ الاحتياطي متوقفة حالياً من إعدادات الأدمن."}), 403

    if IS_POSTGRES:
        payload = export_json_backup(conn)
        log_audit(conn, "نسخة احتياطية", "قام الأدمن بتحميل نسخة احتياطية كاملة (JSON)", actor=session.get("user", "admin"))
        conn.commit()
        conn.close()
        bio = io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        bio.seek(0)
        filename = f"uob_exam_backup_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
        return send_file(
            bio,
            as_attachment=True,
            download_name=filename,
            mimetype="application/json",
        )

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(tmp_fd)
    try:
        dst = sqlite3.connect(tmp_path)
        conn.backup(dst)
        dst.close()
        with open(tmp_path, "rb") as f:
            raw_bytes = f.read()
        log_audit(conn, "نسخة احتياطية", "قام الأدمن بتحميل نسخة احتياطية لقاعدة البيانات", actor=session.get("user", "admin"))
        conn.commit()
    finally:
        conn.close()
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    bio = io.BytesIO(raw_bytes)
    bio.seek(0)
    filename = f"uob_exam_backup_{datetime.now().strftime('%Y%m%d_%H%M')}.db"
    return send_file(
        bio,
        as_attachment=True,
        download_name=filename,
        mimetype="application/octet-stream",
    )


@app.route("/api/backup/restore", methods=["POST"])
@require_admin
def api_backup_restore():
    conn = get_db()
    if not is_feature_enabled(get_settings(conn), "feat_backup_restore"):
        conn.close()
        return jsonify({"error": "ميزة الاستعادة متوقفة حالياً من إعدادات الأدمن."}), 403
    conn.close()

    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "يرجى اختيار ملف نسخة احتياطية صالح (.db أو .json)."}), 400

    fname_lower = file.filename.lower()

    # Portable JSON restore (works on BOTH PostgreSQL/Vercel and local SQLite!)
    if fname_lower.endswith(".json"):
        try:
            payload = json.loads(file.read().decode("utf-8"))
            c2 = get_db()
            restore_json_backup(c2, payload)
            log_audit(c2, "استعادة نسخة", f"تمت استعادة قاعدة البيانات من ملف JSON ({file.filename})", actor=session.get("user", "admin"))
            c2.commit()
            c2.close()
            return jsonify({"success": True, "message": "تمت استعادة النسخة الاحتياطية (JSON) بنجاح!", "state": build_full_state()})
        except Exception as exc:
            return jsonify({"error": f"فشل قراءة ملف النسخة الاحتياطية: {exc}"}), 400

    if not fname_lower.endswith(".db"):
        return jsonify({"error": "يرجى اختيار ملف نسخة احتياطية صالح بامتداد (.db أو .json)."}), 400

    if IS_POSTGRES:
        return jsonify({"error": "على السيرفر السحابي (PostgreSQL) يرجى استخدام ملف نسخة احتياطية بصيغة (.json)."}), 400

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(tmp_fd)
    try:
        file.save(tmp_path)
        with open(tmp_path, "rb") as chk:
            header = chk.read(16)
        if header != b"SQLite format 3\x00":
            return jsonify({"error": "الملف المرفوع ليس ملف قاعدة بيانات SQLite صالح."}), 400
        # Validate genuine SQLite database with required schema tables
        test_conn = sqlite3.connect(tmp_path)
        tables = {
            r[0]
            for r in test_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        test_conn.close()
        required = {"proctors", "halls", "exam_days", "assignments", "academic_ranks"}
        if not required.issubset(tables):
            return jsonify({"error": "الملف المرفوع ليس نسخة احتياطية صالحة لهذا النظام."}), 400

        shutil.copyfile(tmp_path, DB_PATH)
        init_db()
        c2 = get_db()
        log_audit(c2, "استعادة نسخة", f"تمت استعادة قاعدة البيانات من الملف ({file.filename})", actor=session.get("user", "admin"))
        c2.commit()
        c2.close()
    except sqlite3.DatabaseError:
        return jsonify({"error": "الملف تالف أو ليس قاعدة بيانات SQLite صالحة."}), 400
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return jsonify({"success": True, "message": "تمت استعادة النسخة الاحتياطية بنجاح!", "state": build_full_state()})


@app.route("/api/system/reset-cycle", methods=["POST"])
@require_super_admin
def api_system_reset_cycle():
    """
    Cleanly resets operational/demo data for an official new exam cycle WITHOUT resetting the DB:
    - Keeps: proctors (names, departments, ranks, committees, phones), academic_ranks, admin_users, settings, and (by default) halls.
    - Clears: assignments, cell_configs, notifications, push_subscriptions, snapshots, audit_logs, proctor access_codes & unavailable_dates, and (by default) exam_days.
    - Sets demo_seeded='1' so demo rows are never re-inserted on serverless cold starts.
    """
    data = request.get_json(force=True)
    confirm_text = (data.get("confirm_text") or "").strip()
    if confirm_text != "تصفير":
        return jsonify({"error": "يرجى كتابة كلمة (تصفير) بشكل صحيح للتأكيد."}), 400

    keep_halls = bool(data.get("keep_halls", True))
    keep_exam_days = bool(data.get("keep_exam_days", False))

    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM assignments")
    cur.execute("DELETE FROM cell_configs")
    cur.execute("DELETE FROM notifications")
    cur.execute("DELETE FROM push_subscriptions")
    cur.execute("DELETE FROM snapshots")
    cur.execute("DELETE FROM audit_logs")
    cur.execute(
        "UPDATE proctors SET access_code = NULL, unavailable_dates = '[]', is_exam_committee = 0, is_scientific_committee = 0, custom_quota = NULL"
    )

    if not keep_exam_days:
        cur.execute("DELETE FROM exam_days")
    if not keep_halls:
        cur.execute("DELETE FROM halls")

    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('draft_active', '0') ON CONFLICT(key) DO UPDATE SET value = '0'"
    )
    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('demo_seeded', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
    )

    actor = session.get("user", "admin")
    log_audit(
        conn,
        "تصفير لبداية رسمية",
        "تم تصفير النظام (المراقبات، أعضاء اللجان الامتحانية والعلمية، الأكواد، الإشعارات، المسودات، السجل"
        + ("" if keep_exam_days else "، والأيام التجريبية")
        + ("" if keep_halls else "، والقاعات")
        + ") مع الإبقاء على أسماء التدريسيين والألقاب وحسابات الأدمن.",
        actor=actor,
    )
    conn.commit()
    conn.close()

    return jsonify(
        {
            "success": True,
            "message": "تم تصفير النظام بنجاح مع الإبقاء على أسماء التدريسيين! النظام جاهز الآن للبداية الرسمية.",
            "state": build_full_state(),
        }
    )


if __name__ == "__main__":
    is_frozen = getattr(sys, "frozen", False)
    debug_mode = (not is_frozen) and (os.environ.get("FLASK_DEBUG", "1").lower() in ("1", "true", "yes"))
    port = int(os.environ.get("PORT", "5000"))
    app.run(debug=debug_mode, host="127.0.0.1", port=port)
