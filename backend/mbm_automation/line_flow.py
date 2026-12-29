"""Line flow analysis — where a sewing line is stuck now, where it will be
stuck in the next hour, and why.

Built for supervisors and line chiefs (``/api/automation/line_flow/``). It
overlays the live machine data on the saved line layout:

* **Pace** — pieces each station finished in the last 60 working minutes
  (bundle-barcode scans in ``sewing_log.flag9``), against what the station
  needs: the line's hourly target shared by the station's operators when the
  layout names the machine, else the station's own best pace today.
* **Stoppages** — an open NPT call (flag4–7), no operator logged in, or an
  operator logged in who has not finished a bundle for far longer than usual.
* **Waiting work** — a bundle is scanned at every station it passes, so the
  day's scans give the route between machines; bundles last seen at a feeder
  are the queue in front of the next station. Scans get missed, so queues are
  estimates (``move_on`` discounts bundles that never show up again).
* **WIP** — the plain ledger the floor uses: when the station before passes a
  bundle it is added to this station, and when this station passes it, it
  comes off. So a bundle last scanned at a feeder today is WIP at that
  feeder's next station (shared out when the feeder has more than one). No
  discount for missed scans: a station whose following station does not scan
  every bundle shows more WIP than is really on the table.
* **Next hour** — each station's pace trend, what its feeders will send and
  what it can clear give the projected queue, starvation and shortfall.

Every finding carries its reasons in plain words; nothing here writes data.
All times are the factory wall clock, as ``sewing_log.logged_at`` stores them.
"""

from __future__ import annotations

import statistics
import time as _time
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from django.db import connections
from django.utils import timezone

WINDOW_MIN = 60            # "now" = the last 60 working minutes
QUEUE_MAX_AGE_MIN = 240    # an older bundle is not counted as waiting
STALL_MIN = 25             # logged in, no bundle for this long (or 2.5 cycles)
SILENT_MIN = 150           # silent this long: probably not used for this style
DEFAULT_BREAK = (time(13, 0), time(14, 0))
NPT_FLAGS = (
    (3, "machine", "Machine / utility"),
    (4, "material", "Material"),
    (5, "production", "Production"),
    (6, "technical", "Technical"),
)

_CACHE: dict[tuple, tuple[float, dict]] = {}
_CACHE_TTL = 8.0
_SLOW: dict[tuple, tuple[float, object]] = {}
_SLOW_TTL = 300.0


def _slowly(key: tuple, load):
    """Things that change a few times a day (target, bulletin, saved layouts)
    are looked up once in five minutes, not on every refresh of every screen."""
    hit = _SLOW.get(key)
    if hit and _time.time() - hit[0] < _SLOW_TTL:
        return hit[1]
    value = load()
    if len(_SLOW) > 500:
        _SLOW.clear()
    _SLOW[key] = (_time.time(), value)
    return value


# ------------------------------------------------------------------ time

def _work_minutes(a: datetime, b: datetime, breaks) -> float:
    """Minutes from a to b that are not break time."""
    if b <= a:
        return 0.0
    total = (b - a).total_seconds() / 60.0
    for bs, be in breaks:
        s, e = max(a, bs), min(b, be)
        if e > s:
            total -= (e - s).total_seconds() / 60.0
    return max(0.0, total)


def _back(t: datetime, minutes: float, breaks) -> datetime:
    """The moment ``minutes`` working minutes before ``t``."""
    start = t - timedelta(minutes=minutes)
    for bs, be in sorted(breaks, reverse=True):
        if be <= start or bs >= t:
            continue
        overlap = (min(t, be) - max(start, bs)).total_seconds() / 60.0
        if overlap > 0:
            start -= timedelta(minutes=overlap)
    return start


def _hm(t: datetime | None) -> str:
    return t.strftime("%H:%M") if t else ""


def _r(v, digits=0):
    if v is None:
        return None
    return int(round(v)) if digits == 0 else round(v, digits)


# ------------------------------------------------------------------ loading

def _load_events(machine_nos: list[int], first_day: date, last_day: date) -> list[dict]:
    from mbm_automation.bundle_barcode import flag9_is_trackable_barcode, normalize_flag9
    from mbm_automation.models import SewingLog
    from mbm_automation.sewing_analysis import _sewing_wall_datetime

    rows = (
        SewingLog.objects.filter(
            machin_id__in=machine_nos,
            logged_at__date__gte=first_day,
            logged_at__date__lte=last_day,
        )
        .order_by("logged_at", "id")
        .values_list(
            "machin_id", "machin_user", "logged_at", "flag1", "flag2", "flag3",
            "flag4", "flag5", "flag6", "flag7", "flag8", "flag9",
        )
    )
    events = []
    for mid, user, at, *flags in rows:
        wall = _sewing_wall_datetime(at)
        if wall is None or mid is None:
            continue
        f9 = normalize_flag9(flags[8])
        events.append(
            {
                "t": wall,
                "m": int(mid),
                "u": (user or "").strip(),
                "f": [int(v or 0) for v in flags[:8]],
                "bc": f9 if flag9_is_trackable_barcode(f9) else "",
                "pulse": f9 == "1",
            }
        )
    return events


def _qc_rows(floor: int, line_no: int, on_date: date) -> tuple[list[tuple[datetime, int]], dict[int, int]]:
    """(time, pass qty) of each QC save of the line, and defects per machine."""
    passes: list[tuple[datetime, int]] = []
    defects: dict[int, int] = {}
    try:
        with connections["default"].cursor() as cur:
            cur.execute(
                "SELECT created_at, MAX(pass_qty) FROM day_qc_diffect "
                "WHERE date = %s AND line = %s "
                "GROUP BY COALESCE(bcss_id, bundle_id), created_at",
                [on_date, line_no],
            )
            for at, qty in cur.fetchall():
                if at is not None:
                    passes.append((at.replace(tzinfo=None), int(qty or 0)))
            cur.execute(
                "SELECT machin_id, COALESCE(SUM(defect_qty), 0) FROM day_qc_diffect "
                "WHERE date = %s AND line = %s AND machin_id IS NOT NULL GROUP BY machin_id",
                [on_date, line_no],
            )
            defects = {int(r[0]): int(r[1] or 0) for r in cur.fetchall()}
    except Exception:
        pass
    return passes, defects


def _line_target(floor: int, line_no: int, first_machine: int | None, on_date: date) -> dict:
    """Day target, hourly target, style(s), shift start and break of the line."""
    out = {"day": 0, "per_hour": 0, "hours": 0, "style": "", "styles": [],
           "start": None, "break": None, "source": ""}
    if first_machine is not None:
        try:
            from mbm_automation.day_sew_target_views import _resolve_day_sew_target

            t = _resolve_day_sew_target(int(first_machine), on_date)
            out.update(
                day=int(t.get("target_qty") or 0), per_hour=int(t.get("hour_target") or 0),
                style=t.get("style") or "", styles=list(t.get("styles") or []),
            )
            if out["day"]:
                out["source"] = "ERP line target"
        except Exception:
            pass
    try:
        from floors.models import DayLineTarget
        from mbm_automation.day_sew_target_views import _calc_hour_target

        row = (
            DayLineTarget.objects.filter(floor=floor, line=line_no, date=on_date).order_by("-id").first()
            or DayLineTarget.objects.filter(line=line_no, date=on_date).order_by("-id").first()
        )
        if row is not None:
            out["start"] = row.start_time
            if row.break_st and row.break_end and row.break_st != row.break_end:
                out["break"] = (row.break_st, row.break_end)
            if not out["day"] and row.target_qty:
                out["day"] = int(row.target_qty)
                out["per_hour"] = _calc_hour_target(row.target_qty, row.target_hour, row.break_st, row.break_end)
                out["hours"] = int(row.target_hour or 0)
                out["style"] = out["style"] or (row.style or "")
                out["source"] = "day line target"
    except Exception:
        pass
    if out["day"] and out["per_hour"] and not out["hours"]:
        out["hours"] = max(1, round(out["day"] / out["per_hour"]))
    return out


def _norm_style(text) -> str:
    return "".join(ch for ch in str(text or "").upper() if ch.isalnum())


def _same_style(saved, running_styles) -> bool:
    """Is a saved / bulletin style one of the styles the line is running —
    also under another spelling of the ERP or as another colour of it?"""
    from mbm_automation.style_names import style_match

    key = _norm_style(saved)
    if not key:
        return False
    for style in running_styles:
        r = _norm_style(style)
        if r and (key in r or r in key or style_match(style, saved)):
            return True
    return False


def _layout_candidates(floor: int, line_no: int) -> list[dict]:
    from line_planner import layout_store

    try:
        layout_store.ensure_tables()
        rows = layout_store._rows(
            f"SELECT obm_id, style_no, buyer_name, manpower, total_smv, target_per_hour, "
            f"updated_at FROM {layout_store.MASTER_TABLE} "
            "WHERE line_no = %s AND floor = %s ORDER BY updated_at DESC",
            [line_no, floor],
        )
    except Exception:
        return []
    return [
        {
            "obm_id": int(r["obm_id"]),
            "style_no": r.get("style_no") or "",
            "buyer_name": r.get("buyer_name") or "",
            "saved_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
        }
        for r in rows
    ]


def _pick_layout(floor, line_no, on_date, obm_id, running_styles, candidates) -> tuple[dict | None, str]:
    """The saved layout to read operations from, and how it was chosen.

    Without an explicit choice only a layout of the style the line is running
    is used — an older style's layout would put the wrong operations on the
    machines."""
    from line_planner import layout_store

    chosen, how = None, ""
    if obm_id:
        chosen, how = int(obm_id), "selected"
    else:
        for c in candidates:
            if _same_style(c["style_no"], running_styles):
                chosen, how = c["obm_id"], "running style"
                break
    if not chosen:
        return None, ""
    try:
        found = layout_store.get_layout(chosen, line_no, floor, on_date.isoformat())
    except Exception:
        found = None
    if not found or not isinstance(found.get("result"), dict):
        return None, ""
    return {**found, "obm_id": chosen}, how


# ------------------------------------------------------------------ stations

def _machine_day(rows: list[dict], qty: dict[str, int], now: datetime, breaks) -> dict:
    """One machine's day up to ``now``: scans, operator, NPT calls."""
    scans: list[tuple[datetime, int]] = []
    user, login_at, logged_in = "", None, False
    users: list[str] = []
    npt_open: dict[int, list] = {}      # flag index -> [start, responder]
    npt_minutes = 0.0
    for e in rows:
        f = e["f"]
        if e["bc"] or e["pulse"]:
            scans.append((e["t"], qty.get(e["bc"], 0) if e["bc"] else 1))
        npt_row = any(f[i] for i, _, _ in NPT_FLAGS)
        if not any(f) and not e["bc"] and not e["pulse"]:
            logged_in = False                         # all-zero row = logout
        elif f[2] and not npt_row:
            logged_in = True
            if e["u"]:
                if e["u"] != user:
                    login_at = e["t"]
                user = e["u"]
                if user not in users:
                    users.append(user)
        for i, _, _ in NPT_FLAGS:
            v = f[i]
            if v == 1:
                if i in npt_open:
                    npt_minutes += _work_minutes(npt_open[i][0], e["t"], breaks)
                npt_open[i] = [e["t"], None]
            elif v == 3 or (v == 0 and f[1] == 1):
                if i in npt_open:
                    npt_minutes += _work_minutes(npt_open.pop(i)[0], e["t"], breaks)
            elif v == 2 and i in npt_open and npt_open[i][1] is None:
                npt_open[i][1] = e["t"]

    open_call = None
    for i, code, label in NPT_FLAGS:
        if i in npt_open:
            start, responder = npt_open[i]
            minutes = _work_minutes(start, now, breaks)
            npt_minutes += minutes
            if open_call is None or start < open_call["_start"]:
                open_call = {
                    "_start": start, "code": code, "category": label, "since": _hm(start),
                    "minutes": _r(minutes), "responder_at": _hm(responder),
                }
    if open_call:
        open_call.pop("_start")

    # operators often scan several bundles together, so the usual interval is
    # the working span shared by the scans, not the median gap between them
    span = _work_minutes(scans[0][0], scans[-1][0], breaks) if len(scans) >= 3 else 0.0
    return {
        "scans": scans,
        "user": user,
        "login_at": login_at,
        "logged_in": logged_in,
        "users": users,
        "npt_open": open_call,
        "npt_minutes": npt_minutes,
        "cycle_min": span / (len(scans) - 1) if span > 0 else None,
        "last_event": rows[-1]["t"] if rows else None,
    }


def _routes(paths_today: dict, paths_before: dict, now: datetime, breaks) -> dict:
    """Station-to-station routes learned from the bundle scans.

    Today's handoffs count double the previous day's. Returns per machine the
    next stations (with their share), the share of its bundles that are seen
    again downstream (``move_on``) and the usual handoff time."""
    weight: dict[int, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    raw: dict[tuple[int, int], int] = defaultdict(int)
    gaps: dict[tuple[int, int], list[float]] = defaultdict(list)
    seen: dict[int, int] = defaultdict(int)
    moved: dict[int, int] = defaultdict(int)

    def walk(paths, w, settle_before):
        for visits in paths.values():
            for k, (t, m) in enumerate(visits):
                last = k == len(visits) - 1
                if not last:
                    t2, m2 = visits[k + 1]
                    weight[m][m2] += w
                    raw[(m, m2)] += 1
                    if t2.date() == t.date():
                        gaps[(m, m2)].append(_work_minutes(t, t2, breaks))
                # only bundles that have had time to move on say whether they do
                if settle_before is None or t <= settle_before:
                    seen[m] += 1
                    if not last:
                        moved[m] += 1

    walk(paths_before, 1.0, None)
    walk(paths_today, 2.0, _back(now, 90, breaks))

    nexts: dict[int, list[dict]] = {}
    for m, outs in weight.items():
        total = sum(outs.values())
        keep = [
            {"machine_no": b, "share": w / total}
            for b, w in outs.items()
            if w / total >= 0.2 and raw[(m, b)] >= 2
        ]
        keep.sort(key=lambda x: -x["share"])
        if keep:
            nexts[m] = keep
    move_on = {
        m: (moved[m] / seen[m] if seen[m] >= 5 else (0.5 if m in nexts else 0.0))
        for m in set(seen) | set(nexts)
    }
    gap_med = {k: statistics.median(v) for k, v in gaps.items() if v}
    return {"nexts": nexts, "move_on": move_on, "gap": gap_med}


def _paths(events: list[dict]) -> dict[str, list[tuple[datetime, int]]]:
    """Each bundle's visits in time order (a repeat scan on one machine is one visit)."""
    out: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
    for e in events:
        if not e["bc"]:
            continue
        visits = out[e["bc"]]
        if visits and visits[-1][1] == e["m"]:
            continue
        visits.append((e["t"], e["m"]))
    return out


# ------------------------------------------------------------------ analysis

def analyse(
    *,
    machines: list[dict],
    events: list[dict],
    qty: dict[str, int],
    on_date: date,
    now: datetime,
    target: dict,
    slots: dict[int, dict] | None = None,
    plan_efficiency: float | None = None,
    people: dict[str, dict] | None = None,
    skills: dict[int, dict] | None = None,
    defects: dict[int, int] | None = None,
    qc_passes: list[tuple[datetime, int]] | None = None,
    total_smv: float | None = None,
    is_live: bool = False,
    final: bool = False,
) -> dict:
    """The whole dashboard payload from already-loaded data (no I/O)."""
    slots = slots or {}
    people = people or {}
    skills = skills or {}
    defects = defects or {}
    qc_passes = [(t, q) for t, q in (qc_passes or []) if t <= now]

    day0 = datetime.combine(on_date, time(0, 0))
    b0, b1 = target.get("break") or DEFAULT_BREAK
    breaks = [(datetime.combine(on_date, b0), datetime.combine(on_date, b1))]
    yesterday = on_date - timedelta(days=1)
    prev_breaks = [(datetime.combine(yesterday, b0), datetime.combine(yesterday, b1))]

    today = [e for e in events if day0 <= e["t"] <= now]
    before = [e for e in events if e["t"] < day0]
    by_machine: dict[int, list[dict]] = defaultdict(list)
    for e in today:
        by_machine[e["m"]].append(e)

    # the line starts with its first bundle, not with the first early punch-in
    first_event = next((e["t"] for e in today if e["bc"] or e["pulse"]), today[0]["t"] if today else None)
    start_time = target.get("start")
    line_start = (
        datetime.combine(on_date, start_time) if start_time
        else (
            first_event.replace(minute=0, second=0, microsecond=0)
            if first_event else datetime.combine(on_date, time(8, 0))
        )
    )
    hour_target = float(target.get("per_hour") or 0)
    shift_hours = float(target.get("hours") or 0) or 10.0
    shift_end = line_start + timedelta(hours=shift_hours) + (breaks[0][1] - breaks[0][0])
    elapsed = _work_minutes(line_start, now, breaks)
    in_break = any(bs <= now < be for bs, be in breaks)

    w1 = _back(now, WINDOW_MIN, breaks)
    w2 = _back(w1, WINDOW_MIN, breaks)
    # early in the day the window is shorter than an hour: scale it up
    win_minutes = min(WINDOW_MIN, max(elapsed, 1.0))
    scale = 60.0 / win_minutes if elapsed >= 15 else 0.0
    has_prev = _work_minutes(line_start, w1, breaks) >= 45

    paths_today = _paths(today)
    paths_before = _paths(before)
    routes = _routes(paths_today, paths_before, now, breaks + prev_breaks)
    routes["before"] = paths_before
    nexts, move_on = routes["nexts"], routes["move_on"]
    feeders: dict[int, list[dict]] = defaultdict(list)
    for a, outs in nexts.items():
        for o in outs:
            feeders[o["machine_no"]].append({"machine_no": a, "share": o["share"]})

    # how much of a station's work arrives from another scanned station (the
    # rest comes straight from cutting / an unscanned table — no feeder to judge)
    arrivals: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for visits in list(paths_today.values()) + list(routes["before"].values()):
        for k, (_, m) in enumerate(visits):
            arrivals[m][0] += 1
            arrivals[m][1] += 1 if k else 0
    fed_share = {m: (fed / total if total >= 5 else 0.0) for m, (total, fed) in arrivals.items()}

    # bundles last seen at a feeder = waiting for that feeder's main next station
    waiting: dict[int, list[dict]] = defaultdict(list)
    for bc, visits in paths_today.items():
        t, a = visits[-1]
        age = _work_minutes(t, now, breaks)
        if a in nexts and age <= QUEUE_MAX_AGE_MIN:
            waiting[a].append({"age": age, "qty": qty.get(bc, 0)})
    queue: dict[int, dict] = {}
    for a, items in waiting.items():
        # the freshest are the likeliest to be really waiting; stale ones are
        # mostly bundles the next station never scanned
        items.sort(key=lambda x: x["age"])
        keep = items[: int(round(len(items) * move_on.get(a, 0.0)))]
        if not keep:
            continue
        b = nexts[a][0]["machine_no"]
        q = queue.setdefault(b, {"bundles": 0, "pieces": 0, "oldest_min": 0.0, "from": []})
        q["bundles"] += len(keep)
        q["pieces"] += sum(x["qty"] for x in keep)
        q["oldest_min"] = max(q["oldest_min"], keep[-1]["age"])
        q["from"].append({"machine_no": a, "bundles": len(keep)})

    # WIP by the plain ledger: a bundle its previous station has passed today
    # is added to a station; when the station passes it, it comes off. A
    # bundle last scanned at A is therefore WIP at A's next station(s).
    wip_raw: dict[int, dict] = {}
    for bc, visits in paths_today.items():
        a = visits[-1][1]
        outs = nexts.get(a)
        if not outs:
            continue
        total = sum(o["share"] for o in outs) or 1.0
        pcs = qty.get(bc, 0)
        for o in outs:
            part = o["share"] / total
            w = wip_raw.setdefault(o["machine_no"], {"bundles": 0.0, "pieces": 0.0, "from": defaultdict(float)})
            w["bundles"] += part
            w["pieces"] += pcs * part
            w["from"][a] += part
    wip: dict[int, dict] = {
        b: {
            "bundles": int(round(w["bundles"])),
            "pieces": int(round(w["pieces"])),
            "from": [
                {"machine_no": a, "bundles": int(round(n))}
                for a, n in sorted(w["from"].items(), key=lambda kv: -kv[1]) if round(n) >= 1
            ],
        }
        for b, w in wip_raw.items()
    }

    # ---- per station facts ---------------------------------------------
    stations: dict[int, dict] = {}
    for m in machines:
        no = int(m["machin_no"])
        day = _machine_day(by_machine.get(no, []), qty, now, breaks)
        scans = day["scans"]
        pieces = sum(q for _, q in scans)
        # a station that scans a few bundles at a time needs a longer look
        # than an hour, or its pace jumps between zero and double
        look = min(120.0, max(float(WINDOW_MIN), 3.0 * (day["cycle_min"] or 0)))
        look = min(look, max(elapsed, 1.0))
        s1 = _back(now, look, breaks)
        s2 = _back(s1, look, breaks)
        now_pcs = sum(q for t, q in scans if t > s1) * (60.0 / look) if elapsed >= 15 else 0.0
        prev_pcs = sum(q for t, q in scans if s2 < t <= s1) * (60.0 / look)
        has_prev_s = _work_minutes(line_start, s1, breaks) >= 0.75 * look
        hourly: dict[int, int] = defaultdict(int)
        for t, q in scans:
            hourly[t.hour] += q
        # own pace = a good full hour of this station today (75th percentile)
        full = sorted(v for h, v in hourly.items() if h != now.hour and v > 0)
        own_pace = full[min(len(full) - 1, int(len(full) * 0.75))] if len(full) >= 2 else None

        slot = slots.get(no)
        need, basis = None, ""
        if slot and hour_target > 0:
            need, basis = hour_target / max(1, int(slot.get("operator_count") or 1)), "target"
        elif own_pace:
            need, basis = float(own_pace), "own pace"

        last_scan = scans[-1][0] if scans else None
        idle_from = last_scan or day["login_at"]
        person = people.get(day["user"]) or {}
        stations[no] = {
            "machine_no": no,
            "machine_name": (m.get("machin_name") or "").strip(),
            "slot": _slot_view(slot),
            "operator": (
                {
                    "id": day["user"],
                    "name": person.get("operator_name") or day["user"],
                    "designation": person.get("operator_designation") or "",
                    "photo_url": person.get("operator_photo_url"),
                }
                if day["user"] else None
            ),
            "skill": skills.get(no),
            "logged_in": day["logged_in"],
            "login_at": _hm(day["login_at"]),
            "operator_changes": max(0, len(day["users"]) - 1),
            "pieces": pieces,
            "bundles": len(scans),
            "first_scan_at": _hm(scans[0][0]) if scans else "",
            "last_scan_at": _hm(last_scan),
            "rate_now": now_pcs,
            "rate_prev": prev_pcs if has_prev_s else None,
            "look_min": look,
            "fed_share": fed_share.get(no, 0.0),
            "rate_day": pieces / (elapsed / 60.0) if elapsed >= 30 else None,
            "own_pace": own_pace,
            "need": need,
            "need_basis": basis,
            "hourly": dict(sorted(hourly.items())),
            "cycle_min": day["cycle_min"],
            "idle_min": _work_minutes(idle_from, now, breaks) if idle_from else None,
            "npt": day["npt_open"],
            "npt_minutes": day["npt_minutes"],
            "defects": int(defects.get(no, 0)),
            "queue": queue.get(no) or {"bundles": 0, "pieces": 0, "oldest_min": 0.0, "from": []},
            "wip": wip.get(no) or {"bundles": 0, "pieces": 0, "from": []},
            "feeders": feeders.get(no, []),
            "nexts": nexts.get(no, []),
            "has_events": bool(by_machine.get(no)),
        }

    recent_from = _back(now, 30, breaks)
    line_recent = sum(1 for e in today if (e["bc"] or e["pulse"]) and e["t"] > recent_from)
    last_scan_line = max((e["t"] for e in today if e["bc"] or e["pulse"]), default=None)
    if not today:
        line_state = "no_data"
    elif final:
        line_state = "ended"        # a finished day: totals only, nobody to chase
    elif in_break:
        line_state = "break"
    elif line_recent:
        line_state = "running"
    elif now >= shift_end or (last_scan_line and _work_minutes(last_scan_line, now, breaks) > 90):
        line_state = "ended"
    else:
        line_state = "idle"
    judging = line_state in ("running", "idle")
    # late in the shift, with a good part of the line gone home, an empty
    # machine is the end of the day and not a stoppage
    worked = [s for s in stations.values() if s["bundles"] >= 2]
    gone = [s for s in worked if not s["logged_in"]]
    winding_down = bool(worked) and elapsed >= 8 * 60 and len(gone) >= 0.25 * len(worked)

    # ---- now: status, score, reasons -----------------------------------
    for s in stations.values():
        _judge_now(s, judging, plan_efficiency, winding_down)
    _mark_starved(stations, judging)

    # ---- next hour ------------------------------------------------------
    for s in stations.values():
        s["_trend"] = _trend_rate(s)
    for s in stations.values():
        _forecast(s, stations, move_on, judging)

    ranked_now = sorted(
        (s for s in stations.values() if s["score"] >= 35 and s["status"] in ("stopped", "slow")),
        key=lambda s: (-s["score"], -(s["lost_per_hour"] + s["queue"]["pieces"])),
    )
    ranked_next = sorted(
        (s for s in stations.values() if s["forecast"]["score"] >= 35),
        # trouble that is not there yet comes first: that is the warning
        key=lambda s: (not s["forecast"]["is_new"], -s["forecast"]["score"]),
    )
    bottleneck = ranked_now[0] if ranked_now else None
    if bottleneck:
        bottleneck["is_bottleneck"] = True
    for s in stations.values():
        s["action"] = _action(s, stations)

    # ---- line output (QC pass = finished garments) ----------------------
    hourly_out: dict[int, int] = defaultdict(int)
    for t, q in qc_passes:
        hourly_out[t.hour] += q
    output_source = "QC pass"
    if not qc_passes:
        # no QC entry yet: the typical station's throughput stands in
        output_source = "station scans (median)"
        per_hour: dict[int, list[int]] = defaultdict(list)
        for s in stations.values():
            for h, v in s["hourly"].items():
                per_hour[h].append(v)
        hourly_out = defaultdict(int, {h: int(statistics.median(v)) for h, v in per_hour.items()})
        output_now = statistics.median([s["rate_now"] for s in stations.values() if s["bundles"]] or [0])
        output_prev = None
    else:
        output_now = sum(q for t, q in qc_passes if t > w1) * scale
        output_prev = float(sum(q for t, q in qc_passes if w2 < t <= w1)) if has_prev else None
    produced = sum(hourly_out.values())
    forecast_rate = output_now if output_prev is None else 0.65 * output_now + 0.35 * output_prev
    remaining_h = _work_minutes(now, shift_end, breaks) / 60.0 if now < shift_end else 0.0
    day_target = int(target.get("day") or 0)
    target_to_now = min(day_target or 10**9, hour_target * elapsed / 60.0) if hour_target else None

    first_h = line_start.hour
    last_h = max([shift_end.hour - (1 if shift_end.minute == 0 else 0), now.hour, *hourly_out.keys()] or [first_h])
    hours = []
    for h in range(first_h, last_h + 1):
        slot_start = datetime.combine(on_date, time(h, 0))
        is_break = any(bs <= slot_start < be for bs, be in breaks)
        hours.append(
            {
                "hour": h,
                "label": f"{h:02d}",
                "actual": int(hourly_out.get(h, 0)),
                "target": 0 if is_break or slot_start >= shift_end else _r(hour_target),
                "is_break": is_break,
                "is_current": h == now.hour,
                "is_future": slot_start > now,
            }
        )

    present = sum(1 for s in stations.values() if s["logged_in"])
    counts = defaultdict(int)
    for s in stations.values():
        counts[s["status"]] += 1
    efficiency_now = None
    if total_smv and present and output_now:
        efficiency_now = _r(output_now * float(total_smv) / (present * 60.0) * 100, 1)

    order = sorted(
        stations.values(),
        key=lambda s: (0, s["slot"]["slot_no"]) if s["slot"] else (1, s["machine_no"]),
    )
    half = (len(order) + 1) // 2
    for i, s in enumerate(order):
        s["position"] = i + 1
        s["row"] = (s["slot"] or {}).get("row") or ("A" if i < half else "B")

    flows = [
        {
            "from": a, "to": o["machine_no"], "share": _r(o["share"], 2),
            "waiting": next((f["bundles"] for f in stations[o["machine_no"]]["queue"]["from"] if f["machine_no"] == a), 0)
            if o["machine_no"] in stations else 0,
        }
        for a, outs in nexts.items() if a in stations
        for o in outs if o["machine_no"] in stations
    ]

    return {
        "date": on_date.isoformat(),
        "as_of": now.isoformat(timespec="seconds"),
        "as_of_label": _hm(now),
        "is_live": is_live,
        "line_state": line_state,
        "winding_down": winding_down,
        "shift": {"start": _hm(line_start), "end": _hm(shift_end),
                  "break": [breaks[0][0].strftime("%H:%M"), breaks[0][1].strftime("%H:%M")]},
        "target": {"day": day_target, "per_hour": _r(hour_target), "hours": _r(shift_hours, 1),
                   "source": target.get("source") or "", "style": target.get("style") or ""},
        "kpi": {
            "produced": int(produced),
            "target_to_now": _r(target_to_now),
            "gap": _r(produced - target_to_now) if target_to_now is not None else None,
            "output_now": _r(output_now),
            "output_prev": _r(output_prev),
            "output_source": output_source,
            "forecast_next_hour": _r(forecast_rate),
            "projected_eod": _r(produced + forecast_rate * remaining_h),
            "efficiency_now": efficiency_now,
            "operators_present": present,
            "stations": {
                "total": len(stations),
                "ok": counts["ok"] + counts["ahead"],
                "slow": counts["slow"],
                "stopped": counts["stopped"],
                "starved": counts["starved"],
                "unmeasured": counts["unmeasured"],
                "off": counts["off"],
            },
            "waiting_bundles": sum(s["queue"]["bundles"] for s in stations.values()),
            "waiting_pieces": sum(s["queue"]["pieces"] for s in stations.values()),
            "wip_bundles": sum(s["wip"]["bundles"] for s in stations.values()),
            "wip_pieces": sum(s["wip"]["pieces"] for s in stations.values()),
            "npt_open": sum(1 for s in stations.values() if s["npt"]),
            "npt_minutes": _r(sum(s["npt_minutes"] for s in stations.values())),
        },
        "hours": hours,
        "bottleneck": bottleneck["machine_no"] if bottleneck else None,
        "attention_now": [s["machine_no"] for s in ranked_now[:6]],
        "attention_next": [s["machine_no"] for s in ranked_next[:6]],
        "stations": [_station_view(s) for s in order],
        "flows": flows,
    }


def _slot_view(slot: dict | None) -> dict | None:
    if not slot:
        return None
    ops = slot.get("operations") or []
    return {
        # the position number people see: the bulletin's layout id when the
        # layout was arranged by it
        "slot_no": int(slot.get("layout_id") or slot.get("slot_no") or 0),
        "station_no": slot.get("station_no"),
        "operator_count": int(slot.get("operator_count") or 1),
        "machine_type": slot.get("machine_type") or "",
        "operations": [o.get("operation_name") or "" for o in ops],
        "sub_index": slot.get("sub_index"),
        "part": (ops[0].get("part_name") if ops else "") or "",
        "smv": float(slot.get("smv_total") or 0),
        "row": slot.get("row") or "",
    }


def _judge_now(s: dict, judging: bool, plan_efficiency: float | None, winding_down: bool = False) -> None:
    """Status, bottleneck score (0–100) and the reasons behind it."""
    reasons: list[dict] = []
    score = 0.0
    need, rate = s["need"], s["rate_now"]
    scanning = s["bundles"] >= 2
    expected = bool(s["slot"]) or scanning
    cycle = s["cycle_min"]
    stall_after = min(75.0, max(STALL_MIN, 2.5 * cycle)) if cycle else STALL_MIN + 5
    shortfall = max(0.0, (need - rate) / need) if need else 0.0

    s.update(is_bottleneck=False, shortfall=shortfall, stalled=False, absent=False, lost_per_hour=0.0)
    if not expected or (not scanning and s["logged_in"] and not s["npt"]):
        # no bundle scans here (a helper, an iron table, or scanning skipped):
        # there is nothing to measure, whatever the layout says
        s.update(status="unmeasured" if s["logged_in"] or s["has_events"] else "off", score=0.0, reasons=[])
        if s["status"] == "unmeasured":
            s["reasons"] = [{"code": "no_scan", "level": "info",
                             "text": "Operator punched in but no bundle is scanned here — pace cannot be measured."}]
        return
    if not judging:
        s.update(status="ok" if scanning else "off", score=0.0, reasons=[])
        return
    if winding_down and not s["logged_in"] and not s["npt"]:
        left = f" (last bundle {s['last_scan_at']})" if s["last_scan_at"] else ""
        s.update(status="off", score=0.0,
                 reasons=[{"code": "left", "level": "info", "text": f"Operator has left for the day{left}."}])
        return

    if s["npt"]:
        n = s["npt"]
        score += 60 + min(25.0, n["minutes"] / 2.0)
        wait = "" if n["responder_at"] else " — nobody has responded yet"
        reasons.append({"code": f"npt_{n['code']}", "level": "critical",
                        "text": f"{n['category']} stoppage open since {n['since']} ({n['minutes']} min){wait}."})
    if not s["logged_in"]:
        s["absent"] = True
        score += 55
        left = f"; last bundle at {s['last_scan_at']}" if s["last_scan_at"] else ""
        reasons.append({"code": "absent", "level": "critical",
                        "text": f"No operator punched in at this machine{left}."})
    elif not s["npt"] and s["idle_min"] is not None and s["idle_min"] > stall_after:
        s["stalled"] = True
        usual = f" (usually one every {_r(cycle)} min)" if cycle else ""
        if s["idle_min"] > SILENT_MIN:
            # silent this long is more likely a machine no longer used for the
            # running style than a fresh stoppage: rank it below the live ones
            score += 35
            reasons.append({"code": "silent", "level": "warn",
                            "text": f"No bundle scanned here for {_r(s['idle_min'])} min{usual} — "
                                    "check whether this machine is still in use for this style."})
        else:
            score += 45 + min(20.0, (s["idle_min"] - stall_after) / 3.0)
            reasons.append({"code": "stalled", "level": "critical",
                            "text": f"Operator is punched in but no bundle finished for {_r(s['idle_min'])} min{usual}."})

    slow_from = 0.2 if s["need_basis"] == "target" else 0.3
    if need and shortfall >= 0.15:
        # a station that is standing still is already counted above
        score += (20 if score else 50) * min(1.0, shortfall)
        basis = "needs" if s["need_basis"] == "target" else "its own pace today is"
        reasons.append({"code": "slow", "level": "warn" if shortfall < 0.4 else "critical",
                        "text": f"Making {_r(rate)} pcs/hr; {basis} {_r(need)} ({_r(shortfall * 100)}% short)."})
    q = s["queue"]
    if q["pieces"] and need:
        score += min(25.0, q["pieces"] / need * 25.0)
    if q["bundles"] >= 2:
        reasons.append({"code": "queue", "level": "warn",
                        "text": f"≈{q['bundles']} bundles ({q['pieces']} pcs) are waiting in front; oldest ≈{_r(q['oldest_min'])} min."})
    if s["rate_prev"] and rate < 0.7 * s["rate_prev"]:
        score += 8
        reasons.append({"code": "falling", "level": "warn",
                        "text": f"Pace fell from {_r(s['rate_prev'])} to {_r(rate)} pcs/hr in the last hour."})

    slot = s["slot"]
    if slot and slot["smv"] > 0:
        s["efficiency"] = rate * slot["smv"] / 60.0 * 100.0
    if slot and slot["smv"] > 0 and s["need_basis"] == "target":
        cap100 = 60.0 / slot["smv"]
        s["capacity_100"] = cap100
        eff = plan_efficiency or 1.0
        if cap100 * eff < need * 0.98:
            reasons.append({"code": "overloaded", "level": "warn",
                            "text": f"Planned overload: with SMV {slot['smv']:.2f} one operator makes {_r(cap100 * eff)} pcs/hr "
                                    f"at {_r(eff * 100)}% efficiency, but must make {_r(need)}."})
    sk = s.get("skill") or {}
    if sk.get("level") == "red":
        reasons.append({"code": "skill", "level": "warn",
                        "text": "Operator has no matching skill for this operation in the skill matrix."})
    elif sk.get("level") == "yellow" and sk.get("efficiency") is not None and shortfall >= 0.15:
        reasons.append({"code": "skill", "level": "info",
                        "text": f"Operator's graded efficiency on this kind of operation is {sk['efficiency']}%."})
    if s["operator_changes"] and shortfall >= 0.15:
        reasons.append({"code": "changed", "level": "info",
                        "text": f"Operator changed {s['operator_changes']} time(s) today on this machine."})
    if s["defects"] >= 5:
        reasons.append({"code": "defects", "level": "info",
                        "text": f"{s['defects']} defects found at QC from this machine today — rework is costing time."})

    stopped = bool(s["npt"]) or s["absent"] or s["stalled"]
    if stopped:
        status = "stopped"
    elif need and shortfall >= slow_from:
        status = "slow"
    elif need and rate >= 1.2 * need:
        status = "ahead"
    else:
        status = "ok"
    lost = max(0.0, need - rate) if need else 0.0
    s.update(status=status, score=min(100.0, score), reasons=reasons, lost_per_hour=lost)


def _mark_starved(stations: dict[int, dict], judging: bool) -> None:
    """A slow or stalled station with nothing waiting and weak feeders is not
    the problem — its feeder is."""
    if not judging:
        return
    for s in stations.values():
        if s["status"] not in ("slow", "stopped") or s["npt"] or s["absent"]:
            continue
        feeders = [stations[f["machine_no"]] for f in s["feeders"] if f["machine_no"] in stations]
        if not feeders or s["queue"]["bundles"] > 0 or s["fed_share"] < 0.6:
            continue
        weak = [f for f in feeders if f["status"] in ("stopped", "slow") or f["rate_now"] == 0]
        if len(weak) < len(feeders):
            continue
        root = max(weak, key=lambda f: f["score"])
        s["status"] = "starved"
        s["starved_by"] = root["machine_no"]
        s["score"] *= 0.5
        s["reasons"].insert(0, {
            "code": "starved", "level": "warn",
            "text": f"Waiting for work: nothing is queued and its feeder M{root['machine_no']} is "
                    f"{'stopped' if root['status'] == 'stopped' else 'slow'}.",
        })


def _trend_rate(s: dict) -> float:
    """Pace the station is heading to in the next hour if nothing changes."""
    now_rate, prev = s["rate_now"], s["rate_prev"]
    if s.get("status") == "stopped" and (s["npt"] or s["absent"] or s["stalled"]):
        return 0.0
    if prev is None:
        return now_rate
    projected = now_rate + 0.5 * (now_rate - prev)
    return max(0.5 * now_rate, min(projected, 1.3 * max(now_rate, prev)))


def _forecast(s: dict, stations: dict[int, dict], move_on: dict[int, float], judging: bool) -> None:
    need = s["need"]
    f = {"rate": 0.0, "inflow": None, "queue_pieces": s["queue"]["pieces"], "score": 0.0,
         "risk": "none", "reasons": [], "is_new": False}
    s["forecast"] = f
    if not judging or s["status"] in ("off", "unmeasured"):
        return
    reasons = f["reasons"]
    score = 0.0
    capability = s["_trend"]
    if s["status"] == "starved" and s["own_pace"]:
        capability = max(capability, 0.9 * s["own_pace"])

    inflow = None
    feeders = [(stations[x["machine_no"]], x["share"]) for x in s["feeders"] if x["machine_no"] in stations]
    if feeders and s["fed_share"] >= 0.6:
        # share of each feeder's work that comes here, scaled up for the part
        # of this station's work that arrives from somewhere unscanned
        inflow = 0.0
        for fs, _ in feeders:
            out = next((o["share"] for o in fs["nexts"] if o["machine_no"] == s["machine_no"]), 0.0)
            inflow += fs["_trend"] * out * move_on.get(fs["machine_no"], 0.0)
        inflow /= s["fed_share"]
    q0 = s["queue"]["pieces"]
    out = capability if inflow is None else min(capability, q0 + inflow)
    q1 = q0 if inflow is None else max(0.0, q0 + inflow - out)
    f.update(rate=out, inflow=inflow, queue_pieces=q1)

    if s["npt"]:
        score += 55
        reasons.append({"code": "npt", "level": "critical",
                        "text": "Stoppage is still open — no output until it is cleared."})
    elif s["absent"]:
        score += 50
        reasons.append({"code": "absent", "level": "critical", "text": "No operator at the machine."})
    elif s["status"] == "starved":
        score += 40
        reasons.append({"code": "starved", "level": "warn",
                        "text": f"Still waiting for work from M{s.get('starved_by')} — nothing to sew until it moves."})
    elif s["stalled"]:
        score += 40
        reasons.append({"code": "stalled", "level": "critical", "text": "Standing still — no bundle is being finished."})
    if need:
        short = max(0.0, (need - out) / need)
        if short >= 0.15 and not (s["npt"] or s["absent"] or s["stalled"]):
            score += 50 * min(1.0, short)
            reasons.append({"code": "short", "level": "warn" if short < 0.4 else "critical",
                            "text": f"Heading to ≈{_r(out)} pcs/hr against {_r(need)} needed ({_r(short * 100)}% short)."})
        if inflow is not None:
            if q1 > q0 + 0.25 * need:
                score += min(30.0, (q1 - q0) / need * 30.0)
                reasons.append({"code": "queue_grow", "level": "warn",
                                "text": f"Queue will grow ≈{_r(q0)} → {_r(q1)} pcs: receives ≈{_r(inflow)}/hr, clears ≈{_r(capability)}/hr."})
            elif capability > 0 and inflow < 0.6 * min(need, capability) and q0 < 0.5 * need:
                minutes = q0 / capability * 60.0
                weakest = min((fs for fs, _ in feeders), key=lambda x: x["_trend"])
                score += 30
                when = f"Will run out of work in ≈{_r(minutes)} min" if minutes >= 5 else "Has no work waiting"
                reasons.append({"code": "starve", "level": "warn",
                                "text": f"{when}: feeders send only ≈{_r(inflow)} pcs/hr "
                                        f"(weakest M{weakest['machine_no']})."})
            score += min(20.0, q1 / need * 20.0)
    prev = s["rate_prev"]
    if prev and s["rate_now"] < 0.8 * prev and s["rate_now"] > 0:
        score += 10
        reasons.append({"code": "falling", "level": "warn",
                        "text": f"Pace is falling: {_r(prev)} → {_r(s['rate_now'])} pcs/hr, heading to ≈{_r(s['_trend'])}."})

    score = min(100.0, score)
    f["score"] = score
    f["risk"] = "high" if score >= 60 else "medium" if score >= 35 else "low" if score >= 15 else "none"
    f["is_new"] = score >= 35 and s["status"] in ("ok", "ahead")


def _action(s: dict, stations: dict[int, dict]) -> str:
    """One practical next step for the supervisor."""
    codes = [r["code"] for r in s.get("reasons", [])]
    if s["npt"]:
        n = s["npt"]
        who = {"machine": "maintenance", "material": "the material / input team",
               "production": "the production supervisor", "technical": "the technician"}.get(n["code"], "the responder")
        return f"Chase {who}: call open {n['minutes']} min" + ("" if n["responder_at"] else ", nobody responded yet") + "."
    if s.get("absent"):
        return "Put an operator or floater on this machine."
    if s["status"] == "starved":
        return f"Fix M{s.get('starved_by')} first — this station is only waiting for its work."
    if "silent" in codes:
        return "Confirm this machine's role today; if it is in the line, restart scanning or move the operator."
    if s.get("stalled"):
        return "Go to the machine: operator is present but nothing is being finished."
    if "slow" in codes or s["status"] == "slow":
        mtype = (s["slot"] or {}).get("machine_type")
        donors = [
            d for d in stations.values()
            if d["status"] == "ahead" and d["queue"]["bundles"] == 0 and d["machine_no"] != s["machine_no"]
            and (not mtype or (d["slot"] or {}).get("machine_type") == mtype)
        ]
        if donors:
            d = max(donors, key=lambda x: x["rate_now"] - (x["need"] or 0))
            return (f"Add help here: M{d['machine_no']} is ahead by "
                    f"{_r(d['rate_now'] - (d['need'] or 0))} pcs/hr and has nothing waiting.")
        if "skill" in codes:
            return "Consider swapping in an operator skilled on this operation."
        return "Add a helper or split the load — this station cannot keep the pace alone."
    if s["forecast"]["risk"] in ("high", "medium"):
        if any(r["code"] == "starve" for r in s["forecast"]["reasons"]):
            return "Speed up its feeder or move work-in-progress forward before it runs dry."
        if any(r["code"] == "queue_grow" for r in s["forecast"]["reasons"]):
            return "Work is arriving faster than it clears — plan help within the hour."
    return ""


def _station_view(s: dict) -> dict:
    f = s["forecast"]
    return {
        "machine_no": s["machine_no"],
        "machine_name": s["machine_name"],
        "position": s["position"],
        "row": s["row"],
        "slot": s["slot"],
        "operator": s["operator"],
        "skill": s["skill"],
        "logged_in": s["logged_in"],
        "login_at": s["login_at"],
        "operator_changes": s["operator_changes"],
        "pieces": s["pieces"],
        "bundles": s["bundles"],
        "last_scan_at": s["last_scan_at"],
        "rate_now": _r(s["rate_now"]),
        "rate_prev": _r(s["rate_prev"]),
        "rate_day": _r(s["rate_day"]),
        "need": _r(s["need"]),
        "need_basis": s["need_basis"],
        "capacity_100": _r(s.get("capacity_100")),
        "efficiency": _r(s.get("efficiency")),
        "first_scan_at": s["first_scan_at"],
        "hourly": s["hourly"],
        "cycle_min": _r(s["cycle_min"], 1),
        "idle_min": _r(s["idle_min"]),
        "npt": s["npt"],
        "npt_minutes": _r(s["npt_minutes"]),
        "defects": s["defects"],
        "queue": {**s["queue"], "oldest_min": _r(s["queue"]["oldest_min"])},
        "wip": s["wip"],
        "feeders": [{"machine_no": x["machine_no"], "share": _r(x["share"], 2)} for x in s["feeders"]],
        "nexts": [{"machine_no": x["machine_no"], "share": _r(x["share"], 2)} for x in s["nexts"]],
        "status": s["status"],
        "is_bottleneck": s["is_bottleneck"],
        "lost_per_hour": _r(s["lost_per_hour"]),
        "look_min": _r(s["look_min"]),
        "score": _r(s["score"]),
        "reasons": s["reasons"],
        "action": s["action"],
        "forecast": {
            "rate": _r(f["rate"]),
            "inflow": _r(f["inflow"]),
            "queue_pieces": _r(f["queue_pieces"]),
            "score": _r(f["score"]),
            "risk": f["risk"],
            "is_new": f["is_new"],
            "reasons": f["reasons"],
        },
    }


# ------------------------------------------------------------------ entry

def _line_label(floor: int, line_no: int) -> str:
    try:
        from mbm_automation.npt_status import floor_line_labels

        floor_name, line_name = floor_line_labels(floor, line_no)
        if line_name:
            return f"{line_name} ({floor_name})" if floor_name else str(line_name)
    except Exception:
        pass
    return f"Floor {floor} · Line {line_no}"


def build_line_flow(
    *, floor: int, line_no: int, on_date: date | None = None,
    at: time | None = None, obm_id: int | None = None,
) -> dict | None:
    """Load everything for one line and analyse it. None when the line has no
    machines in ``line_layout``."""
    from core.units import current_unit_id
    from mbm_automation.bundle_barcode import bulk_qty_for_barcodes
    from mbm_automation.hr_lookup import lookup_hr_profiles
    from mbm_automation.models import LineLayout
    from mbm_automation.sewing_analysis import _sewing_now_wall

    wall_now = _sewing_now_wall()
    on_date = on_date or wall_now.date()
    is_today = on_date == wall_now.date()
    key = (current_unit_id(), floor, line_no, on_date, at, obm_id)
    hit = _CACHE.get(key)
    if hit and _time.time() - hit[0] < _CACHE_TTL:
        return hit[1]

    machines = list(
        LineLayout.objects.filter(floor=floor, line_no=line_no)
        .order_by("machin_no")
        .values("machin_no", "machin_name", "line_type")
    )
    if not machines:
        return None
    nos = [int(m["machin_no"]) for m in machines]

    events = _load_events(nos, on_date - timedelta(days=1), on_date)
    day0 = datetime.combine(on_date, time(0, 0))
    todays = [e for e in events if e["t"] >= day0]
    if at is not None:
        now = datetime.combine(on_date, at)
    elif is_today:
        now = wall_now
    else:
        now = todays[-1]["t"] if todays else datetime.combine(on_date, time(18, 0))
    is_live = is_today and at is None

    qty = bulk_qty_for_barcodes([e["bc"] for e in events if e["bc"]])
    scope = (current_unit_id(), floor, line_no, on_date)
    target = dict(_slowly(("target", *scope), lambda: _line_target(floor, line_no, nos[0], on_date)))
    candidates = _slowly(("layouts", *scope), lambda: _layout_candidates(floor, line_no))
    layout, how = _pick_layout(floor, line_no, on_date, obm_id, target["styles"] or [target["style"]], candidates)

    slots: dict[int, dict] = {}
    layout_info = None
    plan_eff = total_smv = None
    if layout:
        result = layout["result"]
        ops = result.get("operators") or []
        for slot in ops:
            try:
                no = int(slot.get("machine_no"))
            except (TypeError, ValueError):
                continue
            if no in nos:
                slots[no] = slot
        inputs = result.get("inputs") or {}
        style = result.get("style") or {}
        plan_eff = float(inputs.get("efficiency") or 0) or None
        total_smv = float(result.get("total_smv") or 0) or None
        if not target["per_hour"] and result.get("target_per_hour"):
            target.update(
                per_hour=float(result["target_per_hour"]), day=int(result.get("day_target") or 0),
                hours=float(result.get("working_hours") or 0), source="line layout plan",
            )
        layout_info = {
            "obm_id": layout["obm_id"],
            "style_no": style.get("stl_no") or "",
            "buyer_name": style.get("buyer_name") or "",
            "chosen_by": how,
            "source": layout.get("source"),
            "saved_at": layout.get("saved_at"),
            "slots": len(ops),
            "assigned": len(slots),
            "total_smv": total_smv,
            "takt_min": result.get("takt_time"),
            "manpower": result.get("manpower_used") or inputs.get("manpower"),
            "target_per_hour": _r(float(result.get("target_per_hour") or 0)) or None,
            "day_target": result.get("day_target"),
            "working_hours": result.get("working_hours"),
            "balance_pct": result.get("balance_pct"),
            "planned_bottleneck": result.get("bottleneck_station"),
            "layout_date": layout.get("layout_date"),
            "plan_efficiency": _r(plan_eff * 100) if plan_eff else None,
        }

    def _bulletin():
        # the running style's operation bulletin: total SMV for the efficiency
        # figure even when no layout is saved
        from line_planner import erp_data

        found = None
        running = [x for x in (target["styles"] or [target["style"]]) if x]
        for ob in erp_data.list_styles():
            if str(ob.get("line_id")) == str(line_no) and _same_style(ob.get("stl_no"), running):
                found = {
                    "obm_id": ob.get("obm_id"), "style_no": ob.get("stl_no") or "",
                    "buyer_name": ob.get("buyer_name") or "",
                    "total_smv": float(ob.get("total_smv") or 0) or None,
                    "manpower": ob.get("total_manpower"), "efficiency": ob.get("efficiency"),
                    "pitch_time": ob.get("pitch_time"),
                }
        return found

    plan = None
    try:
        plan = _slowly(("plan", *scope), _bulletin)
        if plan and not total_smv:
            total_smv = plan["total_smv"]
    except Exception:
        pass

    by_machine_user: dict[int, str] = {}
    for e in todays:
        if e["t"] <= now and e["u"] and e["f"][2] and not any(e["f"][i] for i, _, _ in NPT_FLAGS):
            by_machine_user[e["m"]] = e["u"]
    people = lookup_hr_profiles(list(set(by_machine_user.values())))

    skills: dict[int, dict] = {}
    if slots:
        from mbm_automation.skill_matrix import lookup_skill_profile, match_slot

        for no, slot in slots.items():
            hr = people.get(by_machine_user.get(no, ""))
            if not hr:
                continue
            try:
                profile = lookup_skill_profile(hr.get("hr_associate_id"), hr.get("hr_temp_id"))
                m = match_slot(profile, slot.get("operations") or [], slot.get("machine_type"))
            except Exception:
                continue
            eff = (m.get("assigned_skill") or {}).get("efficiency")
            if eff is None and profile:
                eff = profile.get("avg_efficiency")
            skills[no] = {"level": m.get("level"), "reason": m.get("reason"), "efficiency": eff,
                          "grade": (profile or {}).get("process_grade")}

    passes, defects = _qc_rows(floor, line_no, on_date)
    payload = analyse(
        machines=machines, events=events, qty=qty, on_date=on_date, now=now, target=target,
        slots=slots, plan_efficiency=plan_eff, people=people, skills=skills, defects=defects,
        qc_passes=passes, total_smv=total_smv, is_live=is_live,
        final=not is_today and at is None,
    )
    hint = ""
    if not layout:
        hint = ("No saved line layout for the style running today — stations are shown by machine. "
                "Save the layout with machines assigned in Line Layout to see each operation and its SMV."
                if not candidates else
                "None of this line's saved layouts is for the style running today — pick one above, "
                "or stations are shown by machine.")
    elif not slots:
        hint = ("This layout has no machines assigned, so operations cannot be placed on the machines. "
                "Assign the machines in Line Layout and save it.")
    payload.update(
        floor=floor, line_no=line_no, line_label=_line_label(floor, line_no),
        layout=layout_info, layouts=candidates, layout_hint=hint, plan=plan,
        generated_at=timezone.now().isoformat(),
    )
    _CACHE[key] = (_time.time(), payload)
    if len(_CACHE) > 200:
        _CACHE.clear()
    return payload


# ------------------------------------------------------------------ API

from rest_framework.response import Response  # noqa: E402
from rest_framework.views import APIView  # noqa: E402


class LineFlowView(APIView):
    """GET /api/automation/line_flow/?floor=&line_no=&date=&at=HH:MM&obm_id=

    Live bottleneck analysis of one sewing line. ``date`` defaults to today;
    ``at`` replays the day as it stood at that time; ``obm_id`` forces which
    saved line layout names the operations."""

    def get(self, request):
        from mbm_automation.unit_lines import is_unit_line

        p = request.query_params
        try:
            floor, line_no = int(p.get("floor") or 0), int(p.get("line_no") or 0)
        except (TypeError, ValueError):
            return Response({"detail": "floor and line_no must be numbers."}, status=400)
        if not is_unit_line(floor, line_no):
            return Response({"detail": "Line not found."}, status=404)
        on_date = at = obm_id = None
        try:
            if (p.get("date") or "").strip():
                on_date = datetime.strptime(p["date"].strip(), "%Y-%m-%d").date()
            if (p.get("at") or "").strip():
                at = datetime.strptime(p["at"].strip()[:5], "%H:%M").time()
            if (p.get("obm_id") or "").strip():
                obm_id = int(p["obm_id"])
        except (TypeError, ValueError):
            return Response({"detail": "Use date=YYYY-MM-DD, at=HH:MM and a numeric obm_id."}, status=400)
        payload = build_line_flow(floor=floor, line_no=line_no, on_date=on_date, at=at, obm_id=obm_id)
        if payload is None:
            return Response({"detail": "This line has no machines in line_layout yet."}, status=404)
        return Response(payload)
