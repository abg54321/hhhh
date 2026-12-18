import random
from datetime import date

from database import fetch_proctors_with_stats, get_db


def auto_distribute(
    clear_existing: bool = False,
    exam_day_id: int | None = None,
    skip_managers: bool = False,
) -> dict:
    """
    Smart Automatic Invigilator & Hall Manager Distribution Algorithm.

    Hard constraints (never violated):
      1. No proctor is assigned more than once on the same exam day.
      2. No proctor exceeds their effective_quota (which accounts for academic rank
         and committee deductions).
      3. Inactive proctors and proctors unavailable on that specific date are excluded.
      4. Only active exam days and active/used halls are filled.

    Soft constraints (optimized via scoring):
      1. Hall Managers prioritize higher academic ranks (أستاذ -> أستاذ مساعد -> مدرس...).
      2. Fair load balancing across all eligible proctors (highest remaining quota ratio first).
      3. Avoid consecutive exam days for the same proctor whenever possible.
      4. Vary assigned halls so proctors aren't stuck in the exact same hall every day.
    """
    conn = get_db()
    cur = conn.cursor()

    if clear_existing:
        if skip_managers:
            if exam_day_id is not None:
                cur.execute(
                    "DELETE FROM assignments WHERE exam_day_id = ? AND role = 'proctor'",
                    (exam_day_id,),
                )
            else:
                cur.execute("DELETE FROM assignments WHERE role = 'proctor'")
        else:
            if exam_day_id is not None:
                cur.execute("DELETE FROM assignments WHERE exam_day_id = ?", (exam_day_id,))
            else:
                cur.execute("DELETE FROM assignments")
        conn.commit()

    days = conn.execute(
        "SELECT id, exam_date, exam_time, subject_note FROM exam_days WHERE is_active = 1 ORDER BY exam_date ASC"
    ).fetchall()

    target_days = [d for d in days if exam_day_id is None or d["id"] == exam_day_id]

    halls = conn.execute(
        "SELECT id, name, default_proctors FROM halls WHERE active = 1 ORDER BY sort_order ASC, id ASC"
    ).fetchall()

    if not target_days or not halls:
        conn.close()
        return {
            "success": False,
            "message": "يرجى التأكد من وجود أيام امتحانية وقاعات فعّالة قبل التوزيع التلقائي.",
            "filled_managers": 0,
            "filled_proctors": 0,
            "unfilled_managers": 0,
            "unfilled_proctors": 0,
        }

    # Cell-specific overrides
    cell_cfg_rows = conn.execute(
        "SELECT exam_day_id, hall_id, required_proctors, is_hall_used FROM cell_configs"
    ).fetchall()
    cell_cfg = {(r["exam_day_id"], r["hall_id"]): r for r in cell_cfg_rows}

    # Load proctors with current stats
    proctors_list = [p for p in fetch_proctors_with_stats(conn) if p["active"]]
    proctors = {p["id"]: p for p in proctors_list}

    # Existing assignments lookup
    existing_rows = conn.execute(
        """
        SELECT a.id, a.exam_day_id, a.hall_id, a.proctor_id, a.role, a.slot_index
        FROM assignments a
        JOIN exam_days d ON a.exam_day_id = d.id
        WHERE d.is_active = 1
        """
    ).fetchall()

    # Track live state during scheduling
    busy_on_day: dict[int, set[int]] = {d["id"]: set() for d in days}
    assigned_count: dict[int, int] = {pid: 0 for pid in proctors}
    manager_count: dict[int, int] = {pid: 0 for pid in proctors}
    assigned_dates: dict[int, list[date]] = {pid: [] for pid in proctors}
    assigned_halls: dict[int, set[int]] = {pid: set() for pid in proctors}

    day_date_map = {d["id"]: date.fromisoformat(d["exam_date"]) for d in days}
    day_iso_map = {d["id"]: d["exam_date"] for d in days}

    cell_has_manager: dict[tuple[int, int], bool] = {}
    cell_proctor_slots: dict[tuple[int, int], set[int]] = {}

    for r in existing_rows:
        did, hid, pid = r["exam_day_id"], r["hall_id"], r["proctor_id"]
        if did in busy_on_day:
            busy_on_day[did].add(pid)
        if pid in proctors:
            assigned_count[pid] += 1
            if r["role"] == "manager":
                manager_count[pid] += 1
            if did in day_date_map:
                assigned_dates[pid].append(day_date_map[did])
            assigned_halls[pid].add(hid)
        if r["role"] == "manager":
            cell_has_manager[(did, hid)] = True
        else:
            cell_proctor_slots.setdefault((did, hid), set()).add(r["slot_index"])

    def has_adjacent_day(pid: int, target_date: date) -> int:
        """Returns count of adjacent days (distance <= 1 day) already assigned to proctor."""
        adj = 0
        for ad in assigned_dates[pid]:
            if abs((target_date - ad).days) == 1:
                adj += 1
        return adj

    def is_eligible(pid: int, day_id: int) -> bool:
        p = proctors[pid]
        if pid in busy_on_day[day_id]:
            return False
        if assigned_count[pid] >= p["effective_quota"]:
            return False
        if day_iso_map[day_id] in p["unavailable_dates"]:
            return False
        return True

    def record_assignment(day_id: int, hall_id: int, pid: int, role: str, slot_index: int):
        cur.execute(
            """
            INSERT INTO assignments (exam_day_id, hall_id, proctor_id, role, slot_index)
            VALUES (?, ?, ?, ?, ?)
            """,
            (day_id, hall_id, pid, role, slot_index),
        )
        busy_on_day[day_id].add(pid)
        assigned_count[pid] += 1
        if role == "manager":
            manager_count[pid] += 1
        assigned_dates[pid].append(day_date_map[day_id])
        assigned_halls[pid].add(hall_id)

    filled_managers = 0
    unfilled_managers = 0
    filled_proctors = 0
    unfilled_proctors = 0

    # Seed slight deterministic-ish randomness so repeated runs with same scores stay natural
    rng = random.Random()

    # PHASE 1: Assign Hall Managers first (unless admin chose to pick hall managers manually)
    if not skip_managers:
        for d in target_days:
            did = d["id"]
            target_date = day_date_map[did]
            for h in halls:
                hid = h["id"]
                cfg = cell_cfg.get((did, hid))
                if cfg is not None and not cfg["is_hall_used"]:
                    continue
                if cell_has_manager.get((did, hid), False):
                    continue

                # Eligible candidates who can be hall manager
                candidates = [
                    pid for pid in proctors
                    if is_eligible(pid, did) and proctors[pid]["can_be_manager"]
                ]
                # Fallback: if no preferred manager rank is available, allow any eligible proctor
                if not candidates:
                    candidates = [pid for pid in proctors if is_eligible(pid, did)]

                if not candidates:
                    unfilled_managers += 1
                    continue

                def manager_score(pid: int):
                    p = proctors[pid]
                    eff = max(1, p["effective_quota"])
                    used_ratio = assigned_count[pid] / eff
                    adj_penalty = has_adjacent_day(pid, target_date)
                    same_hall = 1 if hid in assigned_halls[pid] else 0
                    # Lower tuple is better:
                    # 1. Higher academic rank (lower manager_priority: أستاذ=1, أستاذ مساعد=2...)
                    # 2. Avoid consecutive days
                    # 3. Fair manager load & overall used_ratio
                    # 4. Avoid repeating same hall
                    return (
                        p["manager_priority"],
                        adj_penalty,
                        round(used_ratio, 3),
                        manager_count[pid],
                        assigned_count[pid],
                        same_hall,
                        rng.random() * 0.01,
                    )

                best_pid = min(candidates, key=manager_score)
                record_assignment(did, hid, best_pid, "manager", 0)
                cell_has_manager[(did, hid)] = True
                filled_managers += 1

    # PHASE 2: Assign Regular Invigilators (Proctors) for each hall
    for d in target_days:
        did = d["id"]
        target_date = day_date_map[did]
        for h in halls:
            hid = h["id"]
            cfg = cell_cfg.get((did, hid))
            if cfg is not None and not cfg["is_hall_used"]:
                continue
            req = cfg["required_proctors"] if cfg is not None else h["default_proctors"]
            existing_slots = cell_proctor_slots.get((did, hid), set())

            for slot_idx in range(1, req + 1):
                if slot_idx in existing_slots:
                    continue

                candidates = [pid for pid in proctors if is_eligible(pid, did)]
                if not candidates:
                    unfilled_proctors += 1
                    continue

                def proctor_score(pid: int):
                    p = proctors[pid]
                    eff = max(1, p["effective_quota"])
                    used_ratio = assigned_count[pid] / eff
                    adj_penalty = has_adjacent_day(pid, target_date)
                    same_hall = 1 if hid in assigned_halls[pid] else 0
                    # Lower tuple is better:
                    # 1. Avoid consecutive days
                    # 2. Lowest percentage of quota used (fairness!)
                    # 3. Fewest total assignments so far
                    # 4. Prefer keeping higher ranks slightly free if lower ranks are equally free
                    # 5. Hall variety
                    return (
                        adj_penalty,
                        round(used_ratio, 3),
                        assigned_count[pid],
                        -p["manager_priority"] * 0.05,
                        same_hall,
                        rng.random() * 0.01,
                    )

                best_pid = min(candidates, key=proctor_score)
                record_assignment(did, hid, best_pid, "proctor", slot_idx)
                existing_slots.add(slot_idx)
                filled_proctors += 1

    conn.commit()
    conn.close()

    total_unfilled = unfilled_managers + unfilled_proctors
    if skip_managers:
        if unfilled_proctors == 0:
            msg = f"تم توزيع {filled_proctors} مراقب بنجاح (تم ترك اختيار مدراء القاعات يدوياً لك)."
        else:
            msg = (
                f"تم توزيع {filled_proctors} مراقب (مع ترك اختيار مدراء القاعات يدوياً لك)، "
                f"وتبقّى {unfilled_proctors} مراقب شاغر بسبب نفاد الرصيد أو الإجازات."
            )
    elif total_unfilled == 0:
        msg = f"تم التوزيع التلقائي بنجاح! تم تعيين {filled_managers} مدير قاعة و {filled_proctors} مراقب دون أي تعارض."
    else:
        msg = (
            f"تم التوزيع الجزئي: تم تعيين {filled_managers} مدير قاعة و {filled_proctors} مراقب، "
            f"وتبقّى {total_unfilled} شاغر ({unfilled_managers} مدير، {unfilled_proctors} مراقب) "
            f"بسبب نفاد رصيد المراقبين المتاحين أو تعارض أيام عدم التفرغ."
        )

    return {
        "success": True,
        "message": msg,
        "filled_managers": filled_managers,
        "filled_proctors": filled_proctors,
        "unfilled_managers": unfilled_managers,
        "unfilled_proctors": unfilled_proctors,
    }
