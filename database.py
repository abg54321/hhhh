import json
import os
import secrets
import sqlite3
import sys
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

# Optional PostgreSQL driver (psycopg3 preferred, psycopg2 fallback)
_PG_DRIVER = None
_PG_INTEGRITY_ERRORS: list[type[BaseException]] = []

try:
    import psycopg  # type: ignore

    _PG_DRIVER = "psycopg3"
    _PG_INTEGRITY_ERRORS.append(psycopg.errors.IntegrityError)
except Exception:
    try:
        import psycopg2  # type: ignore

        _PG_DRIVER = "psycopg2"
        _PG_INTEGRITY_ERRORS.append(psycopg2.IntegrityError)
    except Exception:
        pass

INTEGRITY_ERRORS = tuple([sqlite3.IntegrityError, *_PG_INTEGRITY_ERRORS])


def _resolve_database_url() -> str:
    raw = (
        os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_URL")
        or os.environ.get("POSTGRES_PRISMA_URL")
        or ""
    ).strip()
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://") :]
    return raw


DATABASE_URL = _resolve_database_url()
IS_POSTGRES = DATABASE_URL.startswith("postgresql://")

BASE_DATA_DIR = (
    os.environ.get("DATA_DIR")
    or (
        "/tmp/uob_exam_data"
        if os.environ.get("VERCEL")
        else (
            os.path.dirname(sys.executable)
            if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__))
        )
    )
)
try:
    os.makedirs(BASE_DATA_DIR, exist_ok=True)
except OSError:
    # Serverless platforms like Vercel have a read-only code directory
    pass
DB_PATH = os.path.join(BASE_DATA_DIR, "exam_scheduler.db")


class DictIndexRow(dict):
    """Row object compatible with sqlite3.Row: supports row['col'], row[0], dict(row), and row.keys()."""

    def __init__(self, columns: list[str], values: tuple):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _translate_sql_for_pg(sql: str) -> str:
    """Safely convert SQLite '?' placeholders to PostgreSQL '%s', ignoring string literals."""
    out = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class PgCompatCursor:
    def __init__(self, raw_cur):
        self._cur = raw_cur

    def _columns(self) -> list[str]:
        desc = self._cur.description
        if not desc:
            return []
        return [d[0] for d in desc]

    def execute(self, sql: str, params=()):
        pg_sql = _translate_sql_for_pg(sql)
        self._cur.execute(pg_sql, params or ())
        return self

    def executemany(self, sql: str, seq_of_params):
        pg_sql = _translate_sql_for_pg(sql)
        self._cur.executemany(pg_sql, seq_of_params)
        return self

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return DictIndexRow(self._columns(), row)

    def fetchall(self):
        rows = self._cur.fetchall()
        cols = self._columns()
        return [DictIndexRow(cols, r) for r in rows]

    @property
    def lastrowid(self):
        return getattr(self._cur, "lastrowid", None)

    def close(self):
        self._cur.close()


class PgCompatConnection:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self) -> PgCompatCursor:
        return PgCompatCursor(self._conn.cursor())

    def execute(self, sql: str, params=()) -> PgCompatCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executemany(self, sql: str, seq_of_params) -> PgCompatCursor:
        cur = self.cursor()
        cur.executemany(sql, seq_of_params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

ARABIC_DAYS = {
    0: "الاثنين",
    1: "الثلاثاء",
    2: "الأربعاء",
    3: "الخميس",
    4: "الجمعة",
    5: "السبت",
    6: "الأحد",
}


def get_arabic_day_name(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return ARABIC_DAYS[d.weekday()]


def format_short_date(iso_date: str) -> str:
    d = date.fromisoformat(iso_date)
    return f"{d.day}/{d.month}"


def get_db():
    if IS_POSTGRES:
        if _PG_DRIVER == "psycopg3":
            raw = psycopg.connect(DATABASE_URL, connect_timeout=15)
            return PgCompatConnection(raw)
        if _PG_DRIVER == "psycopg2":
            raw = psycopg2.connect(DATABASE_URL, connect_timeout=15)
            return PgCompatConnection(raw)
        raise RuntimeError(
            "تم ضبط DATABASE_URL لكن مكتبة psycopg غير مثبّتة. يرجى تثبيت psycopg[binary]."
        )

    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
    except sqlite3.DatabaseError:
        pass
    return conn


def log_audit(conn, action_type: str, description: str, actor: str = "admin"):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO audit_logs (created_at, actor, action_type, description) VALUES (?, ?, ?, ?)",
        (now_str, actor, action_type, description),
    )


def init_db():
    conn = get_db()
    cur = conn.cursor()
    pk = "SERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"

    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS academic_ranks (
            id {pk},
            name TEXT NOT NULL UNIQUE,
            short_name TEXT NOT NULL DEFAULT '',
            default_quota INTEGER NOT NULL DEFAULT 5,
            manager_priority INTEGER NOT NULL DEFAULT 3,
            can_be_manager INTEGER NOT NULL DEFAULT 1
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS proctors (
            id {pk},
            code TEXT NOT NULL DEFAULT '',
            access_code TEXT DEFAULT NULL UNIQUE,
            name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            notify_channel TEXT NOT NULL DEFAULT 'both',
            rank_id INTEGER NOT NULL,
            is_exam_committee INTEGER NOT NULL DEFAULT 0,
            is_scientific_committee INTEGER NOT NULL DEFAULT 0,
            custom_quota INTEGER DEFAULT NULL,
            unavailable_dates TEXT NOT NULL DEFAULT '[]',
            notes TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (rank_id) REFERENCES academic_ranks(id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS halls (
            id {pk},
            name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            default_proctors INTEGER NOT NULL DEFAULT 2,
            sort_order INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS exam_days (
            id {pk},
            exam_date TEXT NOT NULL UNIQUE,
            exam_time TEXT NOT NULL DEFAULT '',
            subject_note TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS cell_configs (
            id {pk},
            exam_day_id INTEGER NOT NULL,
            hall_id INTEGER NOT NULL,
            required_proctors INTEGER NOT NULL DEFAULT 2,
            is_hall_used INTEGER NOT NULL DEFAULT 1,
            UNIQUE(exam_day_id, hall_id),
            FOREIGN KEY (exam_day_id) REFERENCES exam_days(id) ON DELETE CASCADE,
            FOREIGN KEY (hall_id) REFERENCES halls(id) ON DELETE CASCADE
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS assignments (
            id {pk},
            exam_day_id INTEGER NOT NULL,
            hall_id INTEGER NOT NULL,
            proctor_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('manager', 'proctor')),
            slot_index INTEGER NOT NULL DEFAULT 0,
            UNIQUE(exam_day_id, proctor_id),
            FOREIGN KEY (exam_day_id) REFERENCES exam_days(id) ON DELETE CASCADE,
            FOREIGN KEY (hall_id) REFERENCES halls(id) ON DELETE CASCADE,
            FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id {pk},
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'admin',
            action_type TEXT NOT NULL,
            description TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS snapshots (
            name TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS admin_users (
            id {pk},
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            full_name TEXT NOT NULL DEFAULT '',
            role_label TEXT NOT NULL DEFAULT 'اللجنة الامتحانية',
            can_manage_admins INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS notifications (
            id {pk},
            proctor_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            notif_type TEXT NOT NULL DEFAULT 'general',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT 'admin',
            FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_notifications_proctor
            ON notifications(proctor_id, is_read, id DESC)
        """,
        f"""
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id {pk},
            proctor_id INTEGER NOT NULL,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            user_agent TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (proctor_id) REFERENCES proctors(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_push_subs_proctor
            ON push_subscriptions(proctor_id)
        """,
    ]

    for stmt in ddl_statements:
        cur.execute(stmt)
    conn.commit()

    # Migrations for existing DBs
    if IS_POSTGRES:
        cols = {
            r["column_name"]
            for r in cur.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'proctors'"
            ).fetchall()
        }
    else:
        cols = {r["name"] for r in cur.execute("PRAGMA table_info(proctors)").fetchall()}

    if "access_code" not in cols:
        cur.execute("ALTER TABLE proctors ADD COLUMN access_code TEXT DEFAULT NULL")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_proctors_access_code ON proctors(access_code)")
        conn.commit()
    if "notify_channel" not in cols:
        cur.execute("ALTER TABLE proctors ADD COLUMN notify_channel TEXT NOT NULL DEFAULT 'both'")
        conn.commit()

    # Ensure at least default super-admin exists
    admin_count = cur.execute("SELECT COUNT(*) FROM admin_users").fetchone()[0]
    if admin_count == 0:
        cur.execute(
            """
            INSERT INTO admin_users (username, password_hash, full_name, role_label, can_manage_admins, active, created_at)
            VALUES (?, ?, ?, ?, 1, 1, ?)
            """,
            (
                "admin",
                generate_password_hash("admin123"),
                "رئيس اللجنة الامتحانية",
                "الأدمن الرئيسي",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        conn.commit()

    seed_defaults_if_empty(conn)
    conn.close()


def generate_unique_access_code(conn: sqlite3.Connection, prefix: str = "UOB") -> str:
    """Generates a strong, readable, brute-force resistant code like UOB-7K4M-9P2X."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # excludes confusing 0/O/1/I
    existing = {
        r["access_code"]
        for r in conn.execute("SELECT access_code FROM proctors WHERE access_code IS NOT NULL").fetchall()
    }
    for _ in range(100):
        part1 = "".join(secrets.choice(alphabet) for _ in range(4))
        part2 = "".join(secrets.choice(alphabet) for _ in range(4))
        candidate = f"{prefix}-{part1}-{part2}"
        if candidate not in existing:
            return candidate
    return f"{prefix}-{secrets.token_hex(4).upper()}"


DEFAULT_FEATURE_FLAGS = {
    "feat_splash_intro": "0",
    "feat_auto_distribute": "1",
    "feat_draft_mode": "1",
    "feat_hall_swap": "1",
    "feat_committee_deduction": "1",
    "feat_doctor_portal": "1",
    "feat_viber_reminder": "1",
    "feat_excel_export": "1",
    "feat_excel_import": "1",
    "feat_print_pdf": "1",
    "feat_unused_hall_toggle": "1",
    "feat_kpi_cards": "1",
    "feat_rank_summary": "1",
    "feat_audit_log": "1",
    "feat_semester_selector": "1",
    "feat_backup_restore": "1",
    "feat_guided_tour": "1",
}


def seed_defaults_if_empty(conn: sqlite3.Connection):
    cur = conn.cursor()

    # 1. Default University of Babylon settings
    default_settings = {
        "university_name": "جامعة بابل",
        "university_name_en": "University of Babylon",
        "college_name": "قسم البرمجيات – كلية تكنولوجيا المعلومات – جامعة بابل",
        "exam_title": "نظام توزيع المراقبات الامتحانية",
        "semester": "الفصل الدراسي الأول 2026-2027",
        "start_date": "2026-06-07",
        "end_date": "2026-06-18",
        "exam_time": "09:00 صباحاً",
        "exam_committee_deduction": "1",
        "scientific_committee_deduction": "1",
        "draft_active": "0",
        **DEFAULT_FEATURE_FLAGS,
    }
    for k, v in default_settings.items():
        cur.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
            (k, v),
        )

    # Check if demo seed already ran (or system was officially reset) so empty tables never re-seed
    seeded_row = cur.execute(
        "SELECT value FROM settings WHERE key = 'demo_seeded'"
    ).fetchone()
    already_seeded = bool(seeded_row and seeded_row["value"] == "1")

    # 2. Academic ranks with short labels matching mockup (always ensured if missing)
    rank_count = cur.execute("SELECT COUNT(*) FROM academic_ranks").fetchone()[0]
    if rank_count == 0:
        ranks = [
            ("أستاذ", "أ.د.", 7, 1, 1),
            ("أستاذ مساعد دكتور", "أ.م.د.", 6, 2, 1),
            ("أستاذ مساعد", "أ.م.", 6, 2, 1),
            ("مدرس دكتور", "د.", 5, 3, 1),
            ("مدرس مساعد", "م.م.", 5, 4, 1),
            ("أستاذ / معيد", "أ.", 4, 5, 0),
        ]
        cur.executemany(
            "INSERT INTO academic_ranks (name, short_name, default_quota, manager_priority, can_be_manager) VALUES (?, ?, ?, ?, ?)",
            ranks,
        )

    if already_seeded:
        conn.commit()
        return

    # 3. Sample halls matching mockup departments
    hall_count = cur.execute("SELECT COUNT(*) FROM halls").fetchone()[0]
    if hall_count == 0:
        halls = [
            ("قاعة 1 برمجيات", "البرمجيات", "بناية القسم - ط1", 2, 1),
            ("قاعة 2 برمجيات", "البرمجيات", "بناية القسم - ط1", 2, 2),
            ("قاعة 1 شبكات", "الشبكات", "بناية الشبكات - ط2", 2, 3),
            ("قاعة 2 شبكات", "الشبكات", "بناية الشبكات - ط2", 2, 4),
            ("قاعة 1 أمن سيبراني", "الأمن السيبراني", "بناية الأمن السيبراني - ط2", 2, 5),
        ]
        cur.executemany(
            "INSERT INTO halls (name, department, location, default_proctors, sort_order) VALUES (?, ?, ?, ?, ?)",
            halls,
        )

    # 4. Sample faculty members with codes ([001], [002], ... [055])
    proctor_count = cur.execute("SELECT COUNT(*) FROM proctors").fetchone()[0]
    if proctor_count == 0:
        rank_map = {
            row["short_name"]: row["id"]
            for row in cur.execute("SELECT id, short_name FROM academic_ranks").fetchall()
        }
        sample_proctors = [
            ("001", "أ.د. شهلاء عبد الكاظم", "البرمجيات", "07801110001", rank_map["أ.د."], 0, 1, None, "[]"),
            ("002", "أ.د. علي كاظم خضير", "البرمجيات", "07801110002", rank_map["أ.د."], 1, 0, None, "[]"),
            ("003", "أ.د. أحمد خلفة", "الشبكات", "07801110003", rank_map["أ.د."], 0, 0, None, "[]"),
            ("006", "أ.د. مهدي صالح", "البرمجيات", "07801110006", rank_map["أ.د."], 0, 1, None, "[]"),
            ("007", "أ.د. هدى ناجي", "البرمجيات", "07801110007", rank_map["أ.د."], 0, 0, None, "[]"),
            ("008", "أ.د. هضاب خالد", "الشبكات", "07801110008", rank_map["أ.د."], 1, 0, None, "[]"),
            ("009", "أ.د. خولة كاظم", "الأمن السيبراني", "07801110009", rank_map["أ.د."], 0, 0, None, "[]"),
            ("010", "أ.م. فريال جاسم", "البرمجيات", "07801110010", rank_map["أ.م."], 0, 0, None, "[]"),
            ("012", "أ.م.د. صبا محمد", "الشبكات", "07801110012", rank_map["أ.م.د."], 0, 1, None, "[]"),
            ("013", "أ.م.د. صفا سعد", "البرمجيات", "07801110013", rank_map["أ.م.د."], 1, 0, None, "[]"),
            ("014", "أ.م.د. طارق علوان", "الأمن السيبراني", "07801110014", rank_map["أ.م.د."], 0, 0, None, "[]"),
            ("017", "أ.م.د. نوفل تركي", "الشبكات", "07801110017", rank_map["أ.م.د."], 0, 0, None, "[]"),
            ("018", "أ.م.د. هبة محمد", "الشبكات", "07801110018", rank_map["أ.م.د."], 0, 0, None, "[]"),
            ("019", "د. أنوار جعفر", "الأمن السيبراني", "07801110019", rank_map["د."], 0, 0, None, "[]"),
            ("020", "د. مصطفى عادل الزبيدي", "البرمجيات", "07801110020", rank_map["د."], 1, 0, None, "[]"),
            ("021", "د. بشار صلاح العاني", "البرمجيات", "07801110021", rank_map["د."], 0, 0, None, "[]"),
            ("022", "د. حسام نوري الخزرجي", "الشبكات", "07801110022", rank_map["د."], 0, 0, None, "[]"),
            ("023", "د. شيماء فؤاد السلمان", "الأمن السيبراني", "07801110023", rank_map["د."], 0, 0, None, "[]"),
            ("024", "د. ياسر قاسم المالكي", "الشبكات", "07801110024", rank_map["د."], 0, 0, None, "[]"),
            ("040", "م.م. أبرار سعد", "البرمجيات", "07801110040", rank_map["م.م."], 0, 0, None, "[]"),
            ("041", "م.م. آمنة يحيى", "البرمجيات", "07801110041", rank_map["م.م."], 0, 0, None, "[]"),
            ("042", "م.م. إيمان داخل", "الشبكات", "07801110042", rank_map["م.م."], 0, 0, None, "[]"),
            ("045", "م.م. حسن عبد الأمير", "البرمجيات", "07801110045", rank_map["م.م."], 0, 0, None, "[]"),
            ("046", "م.م. حسن علي حمزة", "البرمجيات", "07801110046", rank_map["م.م."], 0, 0, None, "[]"),
            ("047", "م.م. حسن هادي", "الشبكات", "07801110047", rank_map["م.م."], 0, 0, None, "[]"),
            ("048", "م.م. حميدة حسن", "الأمن السيبراني", "07801110048", rank_map["م.م."], 0, 0, None, "[]"),
            ("049", "م.م. ذود عبد العباس", "البرمجيات", "07801110049", rank_map["م.م."], 0, 0, None, "[]"),
            ("050", "م.م. ديار فاضل", "البرمجيات", "07801110050", rank_map["م.م."], 0, 0, None, "[]"),
            ("051", "م.م. زهراء سعد", "الشبكات", "07801110051", rank_map["م.م."], 0, 0, None, "[]"),
            ("052", "م.م. زهراء سلمان", "الشبكات", "07801110052", rank_map["م.م."], 0, 0, None, "[]"),
            ("053", "م.م. زينب سلام", "الأمن السيبراني", "07801110053", rank_map["م.م."], 0, 0, None, "[]"),
            ("054", "م.م. شهد جواد", "الشبكات", "07801110054", rank_map["م.م."], 0, 0, None, "[]"),
            ("055", "م.م. شهد سليم", "الأمن السيبراني", "07801110055", rank_map["م.م."], 0, 0, None, "[]"),
            ("056", "أ. طه إبراهيم السامرائي", "البرمجيات", "07801110056", rank_map["أ."], 0, 0, None, "[]"),
            ("057", "أ. سارة مهند العزاوي", "الشبكات", "07801110057", rank_map["أ."], 0, 0, None, "[]"),
            ("058", "أ. محمد قحطان النعيمي", "الأمن السيبراني", "07801110058", rank_map["أ."], 0, 0, None, "[]"),
        ]
        cur.executemany(
            """
            INSERT INTO proctors (code, name, department, phone, rank_id, is_exam_committee, is_scientific_committee, custom_quota, unavailable_dates)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_proctors,
        )

    # 5. Sample exam days matching mockup (6/7, 6/9, 6/11, 6/14, 6/16, 6/18 -> 6 realistic exam days)
    day_count = cur.execute("SELECT COUNT(*) FROM exam_days").fetchone()[0]
    if day_count == 0:
        sample_days = [
            ("2026-06-07", "09:00 صباحاً", "برمجة الانترنت"),
            ("2026-06-09", "12:00 ظهراً", "قواعد البيانات"),
            ("2026-06-11", "09:00 صباحاً", "هندسة البرمجيات"),
            ("2026-06-14", "09:00 صباحاً", "نظم التشغيل"),
            ("2026-06-16", "12:00 ظهراً", "أمن الشبكات"),
            ("2026-06-18", "09:00 صباحاً", "الذكاء الاصطناعي"),
        ]
        for edate, etime, subj in sample_days:
            cur.execute(
                "INSERT INTO exam_days (exam_date, exam_time, subject_note, is_active) VALUES (?, ?, ?, 1)",
                (edate, etime, subj),
            )

        # Mark one hall unused on day 2 just like the yellow "قاعة غير مستخدمة" cell in mockup!
        day2 = cur.execute("SELECT id FROM exam_days WHERE exam_date = '2026-06-09'").fetchone()
        hall4 = cur.execute("SELECT id FROM halls WHERE name = 'قاعة 2 شبكات'").fetchone()
        if day2 and hall4:
            cur.execute(
                """
                INSERT INTO cell_configs (exam_day_id, hall_id, required_proctors, is_hall_used)
                VALUES (?, ?, 2, 0)
                ON CONFLICT(exam_day_id, hall_id) DO UPDATE SET
                    required_proctors = excluded.required_proctors,
                    is_hall_used = excluded.is_hall_used
                """,
                (day2["id"], hall4["id"]),
            )

        log_audit(cur, "تهيئة النظام", "تم إنشاء البيانات الأولية لكلية تكنولوجيا المعلومات - جامعة بابل")

    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('demo_seeded', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
    )
    conn.commit()


def get_settings(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    result = dict(DEFAULT_FEATURE_FLAGS)
    for r in rows:
        result[r["key"]] = r["value"]
    return result


def is_feature_enabled(settings: dict, key: str) -> bool:
    return str(settings.get(key, "1")) == "1"


def get_next_proctor_code(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT code FROM proctors").fetchall()
    max_num = 0
    for r in rows:
        try:
            n = int(str(r["code"]).strip())
            if n > max_num:
                max_num = n
        except ValueError:
            pass
    return f"{max_num + 1:03d}"


def compute_quota_details(proctor_row, settings: dict) -> dict:
    base_quota = int(proctor_row["default_quota"])
    comm_enabled = is_feature_enabled(settings, "feat_committee_deduction")
    exam_ded = int(settings.get("exam_committee_deduction", "1") or 0) if comm_enabled else 0
    sci_ded = int(settings.get("scientific_committee_deduction", "1") or 0) if comm_enabled else 0

    deduction = 0
    if proctor_row["is_exam_committee"]:
        deduction += exam_ded
    if proctor_row["is_scientific_committee"]:
        deduction += sci_ded

    if proctor_row["custom_quota"] is not None:
        effective = max(0, int(proctor_row["custom_quota"]))
        is_custom = True
    else:
        effective = max(0, base_quota - deduction)
        is_custom = False

    return {
        "base_quota": base_quota,
        "committee_deduction": deduction,
        "effective_quota": effective,
        "is_custom_quota": is_custom,
    }


def fetch_proctors_with_stats(conn: sqlite3.Connection) -> list[dict]:
    settings = get_settings(conn)
    rows = conn.execute(
        """
        SELECT p.*, r.name AS rank_name, r.short_name AS rank_short,
               r.default_quota, r.manager_priority, r.can_be_manager
        FROM proctors p
        JOIN academic_ranks r ON p.rank_id = r.id
        ORDER BY p.code ASC, r.manager_priority ASC, p.name ASC
        """
    ).fetchall()

    assign_rows = conn.execute(
        """
        SELECT a.proctor_id, a.role, a.exam_day_id, d.exam_date, d.exam_time,
               d.subject_note, h.name AS hall_name
        FROM assignments a
        JOIN exam_days d ON a.exam_day_id = d.id
        JOIN halls h ON a.hall_id = h.id
        WHERE d.is_active = 1
        ORDER BY d.exam_date ASC
        """
    ).fetchall()

    by_proctor = {}
    for a in assign_rows:
        pid = a["proctor_id"]
        if pid not in by_proctor:
            by_proctor[pid] = {
                "total": 0,
                "manager_count": 0,
                "proctor_count": 0,
                "day_ids": [],
                "dates": [],
                "details": [],
            }
        by_proctor[pid]["total"] += 1
        if a["role"] == "manager":
            by_proctor[pid]["manager_count"] += 1
        else:
            by_proctor[pid]["proctor_count"] += 1
        by_proctor[pid]["day_ids"].append(a["exam_day_id"])
        by_proctor[pid]["dates"].append(a["exam_date"])
        by_proctor[pid]["details"].append(
            {
                "exam_date": a["exam_date"],
                "day_name": get_arabic_day_name(a["exam_date"]),
                "exam_time": a["exam_time"] or settings.get("exam_time", "09:00 صباحاً"),
                "subject_note": a["subject_note"],
                "hall_name": a["hall_name"],
                "role": a["role"],
            }
        )

    push_counts = {
        r["proctor_id"]: r["cnt"]
        for r in conn.execute(
            "SELECT proctor_id, COUNT(*) AS cnt FROM push_subscriptions GROUP BY proctor_id"
        ).fetchall()
    }
    unread_counts = {
        r["proctor_id"]: r["cnt"]
        for r in conn.execute(
            "SELECT proctor_id, COUNT(*) AS cnt FROM notifications WHERE is_read = 0 GROUP BY proctor_id"
        ).fetchall()
    }

    result = []
    for row in rows:
        q = compute_quota_details(row, settings)
        stats = by_proctor.get(
            row["id"],
            {
                "total": 0,
                "manager_count": 0,
                "proctor_count": 0,
                "day_ids": [],
                "dates": [],
                "details": [],
            },
        )
        try:
            unavail = json.loads(row["unavailable_dates"] or "[]")
        except Exception:
            unavail = []

        remaining = max(0, q["effective_quota"] - stats["total"])
        over_quota = stats["total"] > q["effective_quota"]

        result.append(
            {
                "id": row["id"],
                "code": row["code"] or f"{row['id']:03d}",
                "access_code": row["access_code"],
                "name": row["name"],
                "department": row["department"],
                "phone": row["phone"],
                "notify_channel": row["notify_channel"] if "notify_channel" in row.keys() and row["notify_channel"] else "both",
                "rank_id": row["rank_id"],
                "rank_name": row["rank_name"],
                "rank_short": row["rank_short"] or row["rank_name"],
                "manager_priority": row["manager_priority"],
                "can_be_manager": bool(row["can_be_manager"]),
                "is_exam_committee": bool(row["is_exam_committee"]),
                "is_scientific_committee": bool(row["is_scientific_committee"]),
                "custom_quota": row["custom_quota"],
                "base_quota": q["base_quota"],
                "committee_deduction": q["committee_deduction"],
                "effective_quota": q["effective_quota"],
                "is_custom_quota": q["is_custom_quota"],
                "assigned_count": stats["total"],
                "manager_count": stats["manager_count"],
                "proctor_count": stats["proctor_count"],
                "remaining_quota": remaining,
                "over_quota": over_quota,
                "assigned_day_ids": stats["day_ids"],
                "assigned_dates": sorted(stats["dates"]),
                "assigned_details": stats["details"],
                "unavailable_dates": unavail,
                "notes": row["notes"],
                "active": bool(row["active"]),
                "push_devices_count": push_counts.get(row["id"], 0),
                "push_subscribed": push_counts.get(row["id"], 0) > 0,
                "unread_notifications": unread_counts.get(row["id"], 0),
            }
        )
    return result


def create_notification(
    conn,
    proctor_id: int,
    title: str,
    body: str,
    notif_type: str = "general",
    created_by: str = "admin",
) -> int:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if IS_POSTGRES:
        row = conn.execute(
            """
            INSERT INTO notifications (proctor_id, title, body, notif_type, is_read, created_at, created_by)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            RETURNING id
            """,
            (proctor_id, title, body, notif_type, now_str, created_by),
        ).fetchone()
        return int(row["id"]) if row else 0
    cur = conn.execute(
        """
        INSERT INTO notifications (proctor_id, title, body, notif_type, is_read, created_at, created_by)
        VALUES (?, ?, ?, ?, 0, ?, ?)
        """,
        (proctor_id, title, body, notif_type, now_str, created_by),
    )
    return cur.lastrowid


def fetch_doctor_notifications(conn: sqlite3.Connection, proctor_id: int, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, proctor_id, title, body, notif_type, is_read, created_at, created_by
        FROM notifications
        WHERE proctor_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (proctor_id, limit),
    ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["is_read"] = bool(item["is_read"])
        out.append(item)
    return out


def capture_current_assignments(conn: sqlite3.Connection) -> dict:
    assigns = [
        dict(r)
        for r in conn.execute(
            "SELECT exam_day_id, hall_id, proctor_id, role, slot_index FROM assignments ORDER BY id ASC"
        ).fetchall()
    ]
    cell_cfgs = [
        dict(r)
        for r in conn.execute(
            "SELECT exam_day_id, hall_id, required_proctors, is_hall_used FROM cell_configs ORDER BY id ASC"
        ).fetchall()
    ]
    return {"assignments": assigns, "cell_configs": cell_cfgs}


def save_snapshot(conn: sqlite3.Connection, name: str, data: dict | None = None):
    if data is None:
        data = capture_current_assignments(conn)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        """
        INSERT INTO snapshots (name, payload, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(name) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at
        """,
        (name, json.dumps(data, ensure_ascii=False), now_str),
    )


def load_snapshot(conn: sqlite3.Connection, name: str) -> dict | None:
    row = conn.execute("SELECT payload FROM snapshots WHERE name = ?", (name,)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row["payload"])
    except Exception:
        return None


def restore_snapshot_data(conn: sqlite3.Connection, snap: dict):
    cur = conn.cursor()
    cur.execute("DELETE FROM assignments")
    cur.execute("DELETE FROM cell_configs")

    valid_days = {r["id"] for r in cur.execute("SELECT id FROM exam_days").fetchall()}
    valid_halls = {r["id"] for r in cur.execute("SELECT id FROM halls").fetchall()}
    valid_proctors = {r["id"] for r in cur.execute("SELECT id FROM proctors").fetchall()}

    for c in snap.get("cell_configs", []):
        if c["exam_day_id"] in valid_days and c["hall_id"] in valid_halls:
            cur.execute(
                """
                INSERT INTO cell_configs (exam_day_id, hall_id, required_proctors, is_hall_used)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(exam_day_id, hall_id) DO UPDATE SET
                    required_proctors = excluded.required_proctors,
                    is_hall_used = excluded.is_hall_used
                """,
                (c["exam_day_id"], c["hall_id"], c["required_proctors"], c["is_hall_used"]),
            )

    for a in snap.get("assignments", []):
        if (
            a["exam_day_id"] in valid_days
            and a["hall_id"] in valid_halls
            and a["proctor_id"] in valid_proctors
        ):
            cur.execute(
                """
                INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(exam_day_id, proctor_id) DO NOTHING
                """,
                (a["exam_day_id"], a["hall_id"], a["proctor_id"], a["role"], a["slot_index"]),
            )


def export_json_backup(conn) -> dict:
    """Exports all core tables as a portable JSON backup (works on both SQLite and PostgreSQL)."""
    tables = [
        "settings",
        "academic_ranks",
        "proctors",
        "halls",
        "exam_days",
        "cell_configs",
        "assignments",
        "snapshots",
        "audit_logs",
        "notifications",
    ]
    data = {"format": "uob_exam_backup_v1", "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "tables": {}}
    for t in tables:
        rows = conn.execute(f"SELECT * FROM {t}").fetchall()
        data["tables"][t] = [dict(r) for r in rows]
    return data


def _reset_pg_sequence(cur, table: str):
    if not IS_POSTGRES:
        return
    cur.execute(
        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1), true)"
    )


def restore_json_backup(conn, payload: dict):
    """Restores a portable JSON backup into either SQLite or PostgreSQL."""
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("صيغة ملف النسخة الاحتياطية غير صالحة.")
    required = {"proctors", "halls", "exam_days", "assignments", "academic_ranks"}
    if not required.issubset(tables.keys()):
        raise ValueError("ملف النسخة الاحتياطية ينقصه جداول أساسية.")

    cur = conn.cursor()
    # Clear dependent tables in safe FK order
    for t in ("notifications", "assignments", "cell_configs", "proctors", "halls", "exam_days", "academic_ranks", "snapshots", "audit_logs"):
        cur.execute(f"DELETE FROM {t}")

    for s in tables.get("settings", []):
        if s.get("key") and not str(s["key"]).startswith("_internal_"):
            cur.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (s["key"], str(s.get("value", ""))),
            )

    for r in tables.get("academic_ranks", []):
        cur.execute(
            "INSERT INTO academic_ranks (id, name, short_name, default_quota, manager_priority, can_be_manager) VALUES (?, ?, ?, ?, ?, ?)",
            (r["id"], r["name"], r.get("short_name", ""), r.get("default_quota", 5), r.get("manager_priority", 3), r.get("can_be_manager", 1)),
        )
    _reset_pg_sequence(cur, "academic_ranks")

    for p in tables.get("proctors", []):
        cur.execute(
            """
            INSERT INTO proctors (id, code, access_code, name, department, phone, notify_channel, rank_id, is_exam_committee, is_scientific_committee, custom_quota, unavailable_dates, notes, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                p["id"], p.get("code", ""), p.get("access_code"), p["name"], p.get("department", ""),
                p.get("phone", ""), p.get("notify_channel", "both"), p["rank_id"],
                p.get("is_exam_committee", 0), p.get("is_scientific_committee", 0),
                p.get("custom_quota"), p.get("unavailable_dates", "[]"), p.get("notes", ""), p.get("active", 1),
            ),
        )
    _reset_pg_sequence(cur, "proctors")

    for h in tables.get("halls", []):
        cur.execute(
            "INSERT INTO halls (id, name, department, location, default_proctors, sort_order, active) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (h["id"], h["name"], h.get("department", ""), h.get("location", ""), h.get("default_proctors", 2), h.get("sort_order", 0), h.get("active", 1)),
        )
    _reset_pg_sequence(cur, "halls")

    for d in tables.get("exam_days", []):
        cur.execute(
            "INSERT INTO exam_days (id, exam_date, exam_time, subject_note, is_active) VALUES (?, ?, ?, ?, ?)",
            (d["id"], d["exam_date"], d.get("exam_time", ""), d.get("subject_note", ""), d.get("is_active", 1)),
        )
    _reset_pg_sequence(cur, "exam_days")

    for c in tables.get("cell_configs", []):
        cur.execute(
            "INSERT INTO cell_configs (exam_day_id, hall_id, required_proctors, is_hall_used) VALUES (?, ?, ?, ?) ON CONFLICT(exam_day_id, hall_id) DO NOTHING",
            (c["exam_day_id"], c["hall_id"], c.get("required_proctors", 2), c.get("is_hall_used", 1)),
        )
    _reset_pg_sequence(cur, "cell_configs")

    for a in tables.get("assignments", []):
        cur.execute(
            "INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index) VALUES (?, ?, ?, ?, ?) ON CONFLICT(exam_day_id, proctor_id) DO NOTHING",
            (a["exam_day_id"], a["hall_id"], a["proctor_id"], a["role"], a.get("slot_index", 0)),
        )
    _reset_pg_sequence(cur, "assignments")

    for sn in tables.get("snapshots", []):
        cur.execute(
            "INSERT INTO snapshots (name, payload, updated_at) VALUES (?, ?, ?) ON CONFLICT(name) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
            (sn["name"], sn["payload"], sn.get("updated_at", "")),
        )

    for al in tables.get("audit_logs", [])[-150:]:
        cur.execute(
            "INSERT INTO audit_logs (created_at, actor, action_type, description) VALUES (?, ?, ?, ?)",
            (al.get("created_at", ""), al.get("actor", "admin"), al.get("action_type", ""), al.get("description", "")),
        )
    _reset_pg_sequence(cur, "audit_logs")

    for n in tables.get("notifications", [])[-200:]:
        cur.execute(
            "INSERT INTO notifications (proctor_id, title, body, notif_type, is_read, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (n["proctor_id"], n["title"], n["body"], n.get("notif_type", "general"), n.get("is_read", 0), n.get("created_at", ""), n.get("created_by", "admin")),
        )
    _reset_pg_sequence(cur, "notifications")
