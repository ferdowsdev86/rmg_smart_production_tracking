"""Quality Dashboard — the quality manager's view of one day on the line.

GET /api/automation/quality/dashboard/?date=YYYY-MM-DD[&line=327][&days=14]

One response with:
- kpi        checked / passed / pass % / DHU / repaired / pending / reject and
             QC-pass against the ERP line target (day and expected-by-now)
- hourly     per hour: pass target, passed, checked, defects, DHU
- defects    defect-type Pareto with the 4M cause group of each type
- operators  who made which mistake (operator + station); every operator x
             defect-type cell carries why it most likely happened and the
             steps to take (the dashboard shows them when the cell is clicked)
- machines   stations whose defects point at the machine
- trend      the last N days

Numbers come from day_qc_diffect / hour_quality_diffect — the same source and
the same rules as the floor dashboard and the Quality report, so all three
agree. The "why" is a rule-based indication (defect type + patterns in the
data); it tells the manager where to look, it is not a verdict.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta

from django.db import connections
from rest_framework.response import Response
from rest_framework.views import APIView

from core.units import line_in_sql
from mbm_automation.day_sew_target_views import _parse_on_date
from mbm_automation.unit_lines import unit_line_keys

logger = logging.getLogger(__name__)

DHU_LIMIT = 3.0      # % — green up to here (same as the floor dashboard)
DHU_AMBER = 5.0      # % — amber up to here, red above
PASS_TARGET = 95.0   # % of checked pieces that should pass
START_HOUR = 8

# 4M cause groups
OPERATOR, MACHINE, METHOD, MATERIAL = "operator", "machine", "method", "material"
UNKNOWN = "unknown"   # the QC table did not select a defect type
CAUSE_LABEL = {
    UNKNOWN: "Type not recorded",
    OPERATOR: "Operator handling",
    MACHINE: "Machine / setting",
    METHOD: "Method / marking",
    MATERIAL: "Material / cutting",
}
CAUSE_OWNER = {
    UNKNOWN: "Line QC",
    OPERATOR: "Line supervisor",
    MACHINE: "Mechanic",
    METHOD: "IE / Line QC",
    MATERIAL: "Cutting QC",
}

# Standard sewing-defect reference: what usually causes each defect type and
# the first corrective step. Keyed by qc_diffect.defect_code.
DEFECT_KB = {
    "ST A": (OPERATOR, "Seam allowance not held — a ply slips out of the seam while feeding",
             "Fit an edge guide / compensating foot; coach the operator to check the allowance at the start of every bundle"),
    "ST B": (MACHINE, "Thread tension too tight, a blunt or damaged needle, or a rough hook / needle plate",
             "Mechanic to change the needle and check tension and thread path"),
    "ST C": (MACHINE, "Needle bent, wrong size or set wrongly; hook timing off",
             "Mechanic to reset the needle and hook timing; match needle size to the thread"),
    "ST D": (OPERATOR, "Plies fed unevenly — fullness pushed under the foot",
             "Coach ply alignment and handling; mechanic to check presser-foot pressure and feed"),
    "ST E": (MACHINE, "Blunt, damaged or oversized needle cutting the fabric yarn",
             "Change the needle now (correct size / ball point) and follow the needle-change routine"),
    "ST F": (OPERATOR, "Edge not fully turned into the folder, or too little seam allowance",
             "Check folder and trimming-knife setting; coach feeding into the folder"),
    "ST G": (OPERATOR, "Stitch line lost at speed, no guide on the foot",
             "Fit an edge guide / compensating foot; slow down on curves and ends"),
    "ST H": (OPERATOR, "Parts not matched at notches / ends before sewing; ply shift while feeding",
             "Match notches before sewing; check feed and ply shift"),
    "ST I": (METHOD, "Operation skipped — the bundle moved on before the step was done",
             "Check the process sequence at this station and add a count check before the bundle moves on"),
    "ST J": (MACHINE, "Thread tension too high, wrong feed / foot pressure, or needle too thick",
             "Mechanic to reduce tension and adjust feed and pressure; finer needle if needed"),
    "ST K": (OPERATOR, "Seam allowance not consistent — sewing without a guide",
             "Fit a guide and coach consistent handling; supervisor to check the first pieces of each bundle"),
    "ST L": (MACHINE, "Tension set too loose or thread out of its path",
             "Mechanic to reset the tension and re-thread"),
    "ST M": (OPERATOR, "Stitching past the end point / double stitching",
             "Mark the end point; coach start and stop control"),
    "ST N": (OPERATOR, "Visible joins after a thread break or an empty bobbin",
             "Coach the correct overlap when re-joining; find out why the thread is breaking"),
    "ST O": (METHOD, "No centre mark or template for the label",
             "Use a centre mark / template for label attach"),
    "CN P": (MACHINE, "Stitch length set wrong for the spec",
             "Mechanic to set the SPI to spec and lock the regulator"),
    "CN Q": (METHOD, "Marking or template wrong, or not used",
             "Check the marking template against the spec before the bundle starts"),
    "CN R": (OPERATOR, "Loop not held square while tacking",
             "Use a loop template / guide; coach placement"),
    "FB S": (MATERIAL, "Parts of different shade or bundle number mixed",
             "Check numbering and bundle control with cutting; stop mixing bundles on the line"),
    "FB T": (MATERIAL, "Fabric fault or damage in handling",
             "Replace the panel; feed back to fabric inspection / cutting"),
    "FB U": (MACHINE, "Oil leak or a dirty machine, table or hands",
             "Clean the machine and table and check for an oil leak before restart"),
    "CT V": (METHOD, "Button marking off position",
             "Use a button marking template; check the first piece"),
    "CT W": (METHOD, "Loop positions marked unevenly",
             "Use a loop-distance template"),
    "X": (OPERATOR, "Part sewn the wrong way round (face / direction)",
          "Show face-side identification; present bundles one way up; coach the operator"),
}
_UNKNOWN = (UNKNOWN, "the defect type was not selected at the QC table",
            "Ask QC to select the defect type on every defect so the cause can be traced")


def _kb(code):
    return DEFECT_KB.get((code or "").strip().upper(), _UNKNOWN)


def _pct(a, b, digits=2):
    return round(a * 100.0 / b, digits) if b else 0.0


def _rag_dhu(dhu, checked=1):
    if not checked:
        return "grey"
    return "green" if dhu <= DHU_LIMIT else "amber" if dhu <= DHU_AMBER else "red"


class _Lines:
    """The lines of the active unit and the one(s) this request looks at."""

    def __init__(self, request):
        keys = unit_line_keys()
        names: dict[int, str] = {}
        ids = sorted({int(ln) for _, ln in keys})
        if ids:
            try:
                with connections["cuttingedge"].cursor() as cursor:
                    marks = ", ".join(["%s"] * len(ids))
                    cursor.execute(
                        f"SELECT hr_line_id, hr_line_name FROM hr_line WHERE hr_line_id IN ({marks})",
                        ids,
                    )
                    names = {int(r[0]): str(r[1] or "").strip() for r in cursor.fetchall()}
            except Exception:
                pass
        self.all = [
            {"floor": int(f or 0), "line": int(ln), "label": names.get(int(ln)) or f"L{ln}"}
            for f, ln in keys
        ]
        self.selected = None
        raw = request.query_params.get("line")
        if raw not in (None, "", "all"):
            try:
                want = int(raw)
            except (TypeError, ValueError):
                want = -1
            self.selected = next((l for l in self.all if l["line"] == want), None)
            if self.selected is None:
                # a line outside the unit reports nothing
                self.selected = {"floor": -1, "line": -1, "label": "—"}
        self.active = [self.selected] if self.selected else self.all
        self.ids = [l["line"] for l in self.active]

    def sql(self, column="line") -> str:
        if self.selected:
            return f" AND {column} = {int(self.selected['line'])}"
        return line_in_sql(column)


def _line_targets(line_ids, on_date) -> dict:
    """ERP day target of the lines: total qty, hours, hour target, styles."""
    out = {"target_qty": 0, "hours": 0.0, "hour_target": 0, "styles": []}
    ids = [i for i in line_ids if i > 0]
    if not ids:
        return out
    try:
        with connections["cuttingedge"].cursor() as cursor:
            marks = ", ".join(["%s"] * len(ids))
            cursor.execute(
                f"SELECT p.hr_line_id, p.id, p.target_qty, p.hour "
                f"FROM pt_sewing_daily_line_targets p "
                f"WHERE p.hr_line_id IN ({marks}) AND p.production_date = %s ORDER BY p.id",
                [*ids, on_date],
            )
            per_line: dict[int, tuple] = {}
            for hr_id, pt_id, tqty, thour in cursor.fetchall():
                per_line[int(hr_id)] = (pt_id, int(tqty or 0), float(thour or 0))
            for pt_id, tq, hours in per_line.values():
                out["target_qty"] += tq
                out["hours"] = max(out["hours"], hours)
                out["hour_target"] += int(round(tq / hours)) if tq and hours else 0
            pt_ids = [v[0] for v in per_line.values()]
            if pt_ids:
                pmarks = ", ".join(["%s"] * len(pt_ids))
                cursor.execute(
                    f"SELECT DISTINCT stl_no FROM daily_line_style_targets "
                    f"WHERE pt_sewing_id IN ({pmarks}) AND deleted_at IS NULL",
                    pt_ids,
                )
                out["styles"] = sorted({(r[0] or "").strip() for r in cursor.fetchall()} - {""})
    except Exception:
        logger.exception("quality dashboard: line target lookup failed")
    return out


def _saves(lines: _Lines, start, end) -> list[dict]:
    """One dict per QC save in the date range (rows of one save share
    bundle_id + created_at — grouped exactly like the floor dashboard)."""
    out = []
    seen_qty: dict[tuple, int] = {}
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT date, floor, line, bundle_id, MAX(bundle_qty), MAX(pass_qty), "
            "COALESCE(SUM(defect_qty), 0), MAX(reject_qty), "
            "COALESCE(MAX(diffect_to_pass), 0), COALESCE(MAX(reject_to_pass), 0), "
            "HOUR(created_at), COALESCE(MAX(qc_check), 0), MAX(machin_id), "
            "MAX(operator_id), MAX(style), MAX(buyer), MIN(id) "
            "FROM day_qc_diffect WHERE date BETWEEN %s AND %s" + lines.sql("line") + " "
            "GROUP BY date, floor, line, bundle_id, created_at ORDER BY MIN(id)",
            [start, end],
        )
        for (d, fl, ln, bid, q, pq, dq, rj, d2p, r2p, hour, qc, mid, op, style, buyer, _id) in cursor.fetchall():
            q, qc = int(q or 0), int(qc or 0)
            if qc == 0:
                # legacy rows without qc_check: the bundle qty once
                key = (d, int(fl or 0), int(ln or 0), str(bid))
                prev = seen_qty.get(key, 0)
                if q > prev:
                    qc = q - prev
                    seen_qty[key] = q
            out.append(
                {
                    "date": d,
                    "hour": int(hour or 0),
                    "checked": qc,
                    "passed": int(pq or 0),
                    "defect": max(0, int(dq or 0)),
                    "repaired": int(d2p or 0),
                    "reject": int(rj or 0) - int(r2p or 0),
                    "machin_id": int(mid) if mid else 0,
                    "rfid": (op or "").strip(),
                    "style": (style or "").strip(),
                    "buyer": (buyer or "").strip(),
                }
            )
    return out


def _defect_rows(lines: _Lines, start, end) -> list[dict]:
    """Defect-type rows (hour_quality_diffect) in the date range."""
    out = []
    # machine / operator of a defect: the one QC tapped on Quality Check when
    # there is one, else the save's own
    from mbm_automation import qc_defect_operator as qdo

    who = qdo.exprs(qdo.ready())
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT d.date, HOUR(h.created_at), h.diffect_sl, h.diffect_code, h.diffect_name, "
            f"COALESCE(SUM(h.diffect_qty), 0), {who['machin_id']}, {who['operator_id']} "
            "FROM hour_quality_diffect h JOIN day_qc_diffect d ON d.id = h.day_qc_diffect_id "
            "WHERE d.date BETWEEN %s AND %s" + lines.sql("d.line") + " "
            "GROUP BY d.date, 2, h.diffect_sl, h.diffect_code, h.diffect_name, "
            "7, 8 HAVING SUM(h.diffect_qty) > 0",
            [start, end],
        )
        for d, hour, sl, code, name, qty, mid, op in cursor.fetchall():
            out.append(
                {
                    "date": d,
                    "hour": int(hour or 0),
                    "sl": int(sl) if sl is not None else 0,
                    "code": (code or "").strip(),
                    "name": (name or "").strip() or "Type not selected",
                    "qty": int(qty or 0),
                    "machin_id": int(mid) if mid else 0,
                    "rfid": (op or "").strip(),
                }
            )
    return out


def _totals(saves) -> dict:
    t = {"checked": 0, "passed": 0, "defect": 0, "repaired": 0, "reject": 0}
    for s in saves:
        for k in t:
            t[k] += s[k]
    t["reject"] = max(0, t["reject"])
    t["pending"] = max(0, t["defect"] - t["repaired"])
    t["pass_pct"] = _pct(t["passed"], t["checked"], 1)
    t["dhu_pct"] = _pct(t["defect"], t["checked"])
    t["reject_pct"] = _pct(t["reject"], t["checked"])
    t["repair_pct"] = _pct(t["repaired"], t["defect"], 1)
    return t


def _now_wall():
    from mbm_automation.sewing_analysis import _sewing_now_wall

    return _sewing_now_wall()


def _hour_label(h: int) -> str:
    return f"{h:02d}–{(h + 1) % 24:02d}"


def _top(counter: dict, n=3):
    return sorted(counter.items(), key=lambda kv: -kv[1])[:n]


class QualityDashboardView(APIView):
    def get(self, request):
        on_date = _parse_on_date(request.query_params.get("date"))
        try:
            days = min(max(int(request.query_params.get("days") or 14), 2), 31)
        except (TypeError, ValueError):
            days = 14
        lines = _Lines(request)
        start = on_date - timedelta(days=days - 1)

        saves = _saves(lines, start, on_date)
        defects = _defect_rows(lines, start, on_date)
        day_saves = [s for s in saves if s["date"] == on_date]
        day_defects = [r for r in defects if r["date"] == on_date]
        hist_defects = [r for r in defects if r["date"] != on_date]

        target = _line_targets(lines.ids, on_date)
        T = _totals(day_saves)

        # ---- QC pass against the line target --------------------------------
        now = _now_wall()
        is_today = on_date == now.date()
        slot_count = min(max(int(target["hours"] or 10), 1), 14)
        if is_today:
            done = min(max((now.hour + now.minute / 60.0) - START_HOUR, 0.0), float(slot_count))
        else:
            done = float(slot_count) if on_date < now.date() else 0.0
        expected = int(round(target["hour_target"] * done))
        kpi = {
            **T,
            "target_qty": target["target_qty"],
            "hour_target": target["hour_target"],
            "target_hours": target["hours"],
            "expected_by_now": expected,
            "ach_pct": _pct(T["passed"], expected, 1) if expected else 0.0,
            "day_ach_pct": _pct(T["passed"], target["target_qty"], 1),
            "gap": T["passed"] - expected,
            "dhu_rag": _rag_dhu(T["dhu_pct"], T["checked"]),
            "pass_rag": "grey" if not T["checked"] else "green" if T["pass_pct"] >= PASS_TARGET
            else "amber" if T["pass_pct"] >= PASS_TARGET - 5 else "red",
        }

        # ---- hourly -----------------------------------------------------------
        by_hour: dict[int, dict] = defaultdict(lambda: {"checked": 0, "passed": 0, "defect": 0, "repaired": 0, "reject": 0})
        for s in day_saves:
            b = by_hour[s["hour"]]
            for k in b:
                b[k] += s[k]
        hours = [(START_HOUR + i) % 24 for i in range(slot_count)]
        hours += sorted(h for h in by_hour if h not in hours)
        hourly = []
        for h in hours:
            b = by_hour.get(h) or {"checked": 0, "passed": 0, "defect": 0, "repaired": 0, "reject": 0}
            in_shift = h in hours[:slot_count]
            tgt = target["hour_target"] if in_shift else 0
            hourly.append(
                {
                    "hour": h,
                    "label": _hour_label(h),
                    "target": tgt,
                    "overtime": not in_shift,
                    "passed": b["passed"],
                    "checked": b["checked"],
                    "defect": b["defect"],
                    "repaired": b["repaired"],
                    "reject": max(0, b["reject"]),
                    "dhu_pct": _pct(b["defect"], b["checked"]),
                    "pass_pct": _pct(b["passed"], b["checked"], 1),
                    "gap": b["passed"] - tgt,
                    # an hour still running (or not started) is not judged yet
                    "complete": (not is_today) or h < now.hour,
                }
            )

        # ---- defect types (Pareto) + 4M split ---------------------------------
        by_type: dict[tuple, int] = defaultdict(int)
        for r in day_defects:
            by_type[(r["sl"], r["code"], r["name"])] += r["qty"]
        typed_total = sum(by_type.values())
        # defects saved without a defect type
        untyped = sum(q for (sl, _c, _n), q in by_type.items() if not sl)
        hist_by_type: dict[int, int] = defaultdict(int)
        for r in hist_defects:
            hist_by_type[r["sl"]] += r["qty"]
        hist_checked = sum(s["checked"] for s in saves if s["date"] != on_date)
        defect_types = []
        cum = 0
        for (sl, code, name), qty in sorted(by_type.items(), key=lambda kv: -kv[1]):
            cat, cause, action = _kb(code)
            cum += qty
            defect_types.append(
                {
                    "sl": sl,
                    "code": code,
                    "name": name,
                    "qty": qty,
                    "share_pct": _pct(qty, typed_total, 1),
                    "cum_pct": _pct(cum, typed_total, 1),
                    "per_100": _pct(qty, T["checked"]),
                    # the same type's rate over the earlier days of the window
                    "prev_per_100": _pct(hist_by_type.get(sl, 0), hist_checked),
                    "category": cat,
                    "category_label": CAUSE_LABEL[cat],
                    "cause": cause,
                    "action": action,
                    "owner": CAUSE_OWNER[cat],
                }
            )
        cause_split = []
        for cat in (OPERATOR, MACHINE, METHOD, MATERIAL):
            qty = sum(d["qty"] for d in defect_types if d["category"] == cat)
            cause_split.append(
                {"category": cat, "label": CAUSE_LABEL[cat], "owner": CAUSE_OWNER[cat],
                 "qty": qty, "share_pct": _pct(qty, typed_total, 1)}
            )

        # ---- who is on which station today ------------------------------------
        staff: dict[str, list[dict]] = {}
        try:
            from mbm_automation.line_dashboard_views import staff_punch_summary

            staff = staff_punch_summary(on_date)[0] or {}
        except Exception:
            logger.exception("quality dashboard: staff summary failed")
        machine_type: dict[int, str] = {}
        try:
            from mbm_automation.models import LineLayout

            for m in LineLayout.objects.all().values("machin_no", "machin_name"):
                machine_type[int(m["machin_no"])] = (m["machin_name"] or "").strip()
        except Exception:
            pass
        npt_by_machine: dict[int, dict] = defaultdict(lambda: {"minutes": 0.0, "categories": set()})
        try:
            from mbm_automation.daily_npt_views import _merged_results

            for row in _merged_results(on_date):
                mid = int(row.get("machin_id") or 0)
                npt_by_machine[mid]["minutes"] += float(row.get("npt_hour") or 0) * 60
                cat = (row.get("category") or "").strip()
                if cat:
                    npt_by_machine[mid]["categories"].add(cat)
        except Exception:
            pass

        def station_operator(mid: int, rfid: str):
            """(key, rfid, note) of the person a QC record belongs to: the card
            saved with it, else the only sewing operator punched on the station."""
            if rfid:
                return rfid, rfid, ""
            people = staff.get(str(mid)) or []
            if len(people) == 1 and people[0].get("operator_id"):
                return people[0]["operator_id"], people[0]["operator_id"], ""
            if len(people) > 1:
                return f"M{mid}", "", "Several operators used this station today: " + ", ".join(
                    p.get("name") or "?" for p in people[:4]
                )
            return f"M{mid}", "", "No operator punch on this station today" if mid else "QC record without a station scan"

        # ---- operator x station rollup ----------------------------------------
        ops: dict[tuple, dict] = {}

        def op_row(mid, rfid):
            key, card, note = station_operator(mid, rfid)
            row = ops.get((key, mid))
            if row is None:
                row = ops[(key, mid)] = {
                    "key": f"{key}@{mid}", "rfid": card, "machin_id": mid, "note": note,
                    "checked": 0, "defect": 0, "repaired": 0, "reject": 0,
                    "types": defaultdict(int),
                    "type_hours": defaultdict(lambda: defaultdict(int)),
                }
            return row

        for s in day_saves:
            row = op_row(s["machin_id"], s["rfid"])
            row["checked"] += s["checked"]
            row["defect"] += s["defect"]
            row["repaired"] += s["repaired"]
            row["reject"] += max(0, s["reject"])
        for r in day_defects:
            row = op_row(r["machin_id"], r["rfid"])
            row["types"][(r["sl"], r["code"], r["name"])] += r["qty"]
            row["type_hours"][r["sl"]][r["hour"]] += r["qty"]

        # history: on how many earlier days did this station / this card show
        # the same defect type?
        hist_machine: dict[tuple, set] = defaultdict(set)
        hist_card: dict[tuple, set] = defaultdict(set)
        for r in hist_defects:
            if r["machin_id"]:
                hist_machine[(r["machin_id"], r["sl"])].add(r["date"])
            if r["rfid"]:
                hist_card[(r["rfid"], r["sl"])].add(r["date"])
        # stations with more than one operator row today, per defect type
        machine_type_ops: dict[tuple, set] = defaultdict(set)
        for (key, mid), row in ops.items():
            for (sl, _c, _n), qty in row["types"].items():
                if qty and mid:
                    machine_type_ops[(mid, sl)].add(key)

        profiles: dict[str, dict] = {}
        try:
            from mbm_automation.hr_lookup import lookup_hr_profiles

            profiles = lookup_hr_profiles([r["rfid"] for r in ops.values() if r["rfid"]])
        except Exception:
            logger.exception("quality dashboard: HR lookup failed")

        # the line's total of each defect type today
        line_type_qty: dict[int, int] = defaultdict(int)
        for (sl, _c, _n), qty in by_type.items():
            line_type_qty[sl] += qty

        operators = []
        for (key, mid), row in ops.items():
            typed = sum(row["types"].values())
            if row["defect"] <= 0 and typed <= 0:
                continue
            defect_count = max(row["defect"], 0)
            profile = profiles.get(row["rfid"]) or {}
            skill = None
            if profile:
                try:
                    from mbm_automation.skill_matrix import lookup_skill_profile

                    skill = lookup_skill_profile(profile.get("hr_associate_id"), profile.get("hr_temp_id"))
                except Exception:
                    skill = None
            dhu = _pct(defect_count, row["checked"])
            who = profile.get("operator_name") or ""
            npt = npt_by_machine.get(mid) if mid else None
            cells = {}
            for (sl, code, name), qty in row["types"].items():
                if qty <= 0:
                    continue
                cells[str(sl)] = _cell(
                    sl=sl, code=code, name=name, qty=qty, typed=typed, who=who, mid=mid,
                    line_qty=line_type_qty.get(sl, 0),
                    hours=row["type_hours"].get(sl, {}),
                    card_days=len(hist_card.get((row["rfid"], sl), ())) if row["rfid"] else 0,
                    station_days=len(hist_machine.get((mid, sl), ())) if mid else 0,
                    shared=bool(machine_type_ops.get((mid, sl), set()) - {key}),
                    npt=npt, skill=skill, has_profile=bool(profile), note=row["note"],
                    pending=max(0, defect_count - row["repaired"]), prev_days=days - 1,
                )

            operators.append(
                {
                    "key": row["key"],
                    "operator_name": who,
                    "operator_id": profile.get("hr_associate_id") or profile.get("hr_temp_id") or "",
                    "designation": profile.get("operator_designation") or "",
                    "identified": bool(profile),
                    "machin_id": mid,
                    "machine_type": machine_type.get(mid, ""),
                    "checked": row["checked"],
                    "defect": defect_count,
                    "defect_types_qty": typed,
                    "repaired": row["repaired"],
                    "reject": row["reject"],
                    "dhu_pct": dhu,
                    "line_share_pct": _pct(defect_count, T["defect"], 1),
                    "dhu_rag": _rag_dhu(dhu, row["checked"]),
                    "skill_grade": (skill or {}).get("process_grade"),
                    "skill_efficiency": (skill or {}).get("avg_efficiency"),
                    "types": {k: c["qty"] for k, c in cells.items()},
                    "cells": cells,
                }
            )
        operators.sort(key=lambda r: (-r["defect"], -r["defect_types_qty"], -r["dhu_pct"]))

        # ---- stations whose defects point at the machine -----------------------
        by_machine: dict[int, dict] = defaultdict(lambda: {"qty": 0, "machine_qty": 0, "types": defaultdict(int)})
        for r in day_defects:
            if not r["machin_id"]:
                continue
            b = by_machine[r["machin_id"]]
            b["qty"] += r["qty"]
            b["types"][(r["sl"], r["code"], r["name"])] += r["qty"]
            if _kb(r["code"])[0] == MACHINE:
                b["machine_qty"] += r["qty"]
        machines = []
        for mid, b in by_machine.items():
            if b["machine_qty"] <= 0:
                continue
            npt = npt_by_machine.get(mid) or {"minutes": 0.0, "categories": set()}
            machines.append(
                {
                    "machin_id": mid,
                    "machine_type": machine_type.get(mid, ""),
                    "defect": b["qty"],
                    "machine_defect": b["machine_qty"],
                    "machine_share_pct": _pct(b["machine_qty"], b["qty"], 0),
                    "top_types": [
                        {"sl": sl, "code": code, "name": name, "qty": qty}
                        for (sl, code, name), qty in _top(
                            {k: v for k, v in b["types"].items() if _kb(k[1])[0] == MACHINE}, 3
                        )
                    ],
                    "npt_minutes": round(npt["minutes"]),
                    "npt_categories": sorted(npt["categories"]),
                    "repeat_days": max(
                        (len(hist_machine.get((mid, sl), ())) for (sl, code, _n) in b["types"] if _kb(code)[0] == MACHINE),
                        default=0,
                    ),
                }
            )
        machines.sort(key=lambda r: (-r["machine_defect"], -r["defect"]))

        # ---- styles ------------------------------------------------------------
        by_style: dict[str, dict] = defaultdict(lambda: {"checked": 0, "passed": 0, "defect": 0, "buyer": ""})
        for s in day_saves:
            b = by_style[s["style"] or "—"]
            b["checked"] += s["checked"]
            b["passed"] += s["passed"]
            b["defect"] += s["defect"]
            b["buyer"] = b["buyer"] or s["buyer"]
        styles = sorted(
            (
                {"style": k, "buyer": v["buyer"], "checked": v["checked"], "passed": v["passed"],
                 "defect": v["defect"], "dhu_pct": _pct(v["defect"], v["checked"]),
                 "pass_pct": _pct(v["passed"], v["checked"], 1)}
                for k, v in by_style.items()
            ),
            key=lambda r: -r["checked"],
        )

        # ---- trend ---------------------------------------------------------------
        by_date: dict = defaultdict(list)
        for s in saves:
            by_date[s["date"]].append(s)
        trend = []
        for i in range(days):
            d = start + timedelta(days=i)
            t = _totals(by_date.get(d, []))
            trend.append({"date": d.isoformat(), "label": d.strftime("%d %b"), **t})
        prev_days = [t for t in trend[:-1] if t["checked"] > 0]
        prev_checked = sum(t["checked"] for t in prev_days)
        kpi["prev_dhu_pct"] = _pct(sum(t["defect"] for t in prev_days), prev_checked)
        kpi["prev_pass_pct"] = _pct(sum(t["passed"] for t in prev_days), prev_checked, 1)
        kpi["prev_days"] = len(prev_days)

        return Response(
            {
                "date": on_date.isoformat(),
                "is_today": is_today,
                "days": days,
                "lines": lines.all,
                "line": lines.selected["line"] if lines.selected else None,
                "line_label": ", ".join(l["label"] for l in lines.active) or "—",
                "styles_planned": target["styles"],
                "limits": {"dhu_limit": DHU_LIMIT, "dhu_amber": DHU_AMBER, "pass_target": PASS_TARGET},
                "cause_labels": CAUSE_LABEL,
                "kpi": kpi,
                "hourly": hourly,
                "defect_types": defect_types,
                "untyped_defects": untyped,
                "cause_split": cause_split,
                "operators": operators,
                "machines": machines,
                "styles": styles,
                "trend": trend,
            }
        )


def _cell(*, sl, code, name, qty, typed, who, mid, line_qty, hours, card_days, station_days,
          shared, npt, skill, has_profile, note, pending, prev_days) -> dict:
    """One operator x defect-type cell: why it most likely happened (the
    evidence in the data) and exactly what to do about it, step by step."""
    cat, cause, action = _kb(code)
    owner = CAUSE_OWNER[cat]
    person = who or "the operator"
    station = f"station {mid}" if mid else "the station"
    piece = "piece" if qty == 1 else "pieces"

    why = []      # [{kind, text}]
    steps = []    # [{who, text}]

    if cat == UNKNOWN:
        why.append({"kind": UNKNOWN, "text": f"{qty} defective {piece} were saved without a defect type, so the cause cannot be traced."})
        steps.append({"who": "Line QC", "text": f"Select the defect type on every defect found from {station} — start with the next bundle."})
        steps.append({"who": "Line supervisor", "text": f"Look at the defective {piece} on the repair table with {person} and name the defect together."})
    else:
        why.append({"kind": cat, "text": f"Usual cause of {name}: {cause}."})
        steps.append({
            "who": "Line supervisor",
            "text": f"Go to {station} now and show {person} the {qty} defective {piece} of {name}. "
                    "Do not let the next bundle start until the first piece of it is checked.",
        })
        for part in [p.strip() for p in action.split(";") if p.strip()]:
            text = part[0].upper() + part[1:]
            is_mech = text.lower().startswith("mechanic to ")
            if is_mech:
                text = text[len("mechanic to "):]
                text = text[0].upper() + text[1:]
            steps.append({"who": "Mechanic" if is_mech else owner, "text": text + "."})

    if shared:
        why.append({"kind": MACHINE, "text": "Another operator on the same station made the same defect today — it points at the machine or the method, not at one person."})
        steps.append({"who": "Mechanic", "text": f"Check the machine at {station} before coaching anyone — two operators made the same defect on it today."})
    # a stoppage can upset the stitch; it does not explain a skipped step,
    # a marking error or a fabric fault
    if npt and npt["minutes"] >= 1 and cat in (MACHINE, OPERATOR):
        cats = ", ".join(sorted(npt["categories"])) or "stoppage"
        why.append({"kind": MACHINE, "text": f"The machine was stopped {npt['minutes']:.0f} min today ({cats})."})
        steps.append({"who": "Mechanic", "text": "Re-check needle, tension and feed setting — the defect may have started after today's stoppage."})
    if card_days >= 2:
        why.append({"kind": OPERATOR, "text": f"Same operator, same defect on {card_days} of the previous {prev_days} days — a repeating habit that coaching has not fixed."})
        steps.append({"who": "Line supervisor", "text": f"Repeat case: plan a re-training of {person} on this operation, or move them to another operation, and note it in the skill matrix."})
    elif station_days >= 2:
        why.append({"kind": "station", "text": f"This station showed the same defect on {station_days} of the previous {prev_days} days — a standing problem at the station."})
        steps.append({"who": "IE", "text": f"Review the method, guide / attachment and work aid at {station} — the defect keeps coming back here."})
    elif not (card_days or station_days):
        why.append({"kind": "info", "text": "New today — not seen on this station or operator in the previous days. Look for what changed today (style, size, thread, bundle lot, machine setting)."})
    elif card_days == 1 or station_days == 1:
        why.append({"kind": "info", "text": "Seen once before in the previous days."})

    if hours:
        ordered = sorted(hours.items())
        peak_h, peak_q = max(ordered, key=lambda kv: kv[1])
        if qty >= 6 and peak_q * 100 >= qty * 60 and len(ordered) > 1:
            why.append({"kind": "time", "text": f"{peak_q} of the {qty} were found in one hour of checking ({_hour_label(peak_h)}) — look at the bundles sewn just before that."})
    if line_qty and qty * 100 >= line_qty * 50 and line_qty >= 4:
        why.append({"kind": "info", "text": f"This one station makes {_pct(qty, line_qty, 0):.0f}% of the line's {name} today — fixing it here removes most of this defect."})
    eff = (skill or {}).get("avg_efficiency")
    if has_profile and skill is None:
        why.append({"kind": OPERATOR, "text": "The operator is not graded in the skill matrix — skill for this operation is unverified."})
        steps.append({"who": "IE", "text": f"Grade {person} on this operation in the skill matrix."})
    elif eff is not None and eff < 60:
        why.append({"kind": OPERATOR, "text": f"Skill matrix average efficiency is {eff}% — a low-skill operator on this operation."})
        steps.append({"who": "Line supervisor", "text": f"Give {person} hands-on coaching on this operation; keep a skilled operator beside them until the defect stops."})
    if note:
        why.append({"kind": "info", "text": note + "."})
        if not who:
            steps.append({"who": "Line supervisor", "text": f"Find out who sewed at {station} today and make sure they punch their card on the machine."})

    if pending > 0:
        steps.append({"who": "Line supervisor", "text": f"{pending} defective piece{'s' if pending != 1 else ''} from this station {'are' if pending != 1 else 'is'} still waiting for repair — clear before the shift ends."})
    if cat != UNKNOWN:
        steps.append({"who": "Line QC", "text": f"Check the next 2 bundles from {station} 100% for {name}. Close the action when both are clean; if it shows again, stop the station and call the quality manager."})

    repeat = card_days >= 2 or station_days >= 2
    big = line_qty and qty * 100 >= line_qty * 50 and qty >= 5
    priority = "high" if (repeat or big or qty >= 10) else "medium" if qty >= 3 else "low"
    return {
        "sl": sl, "code": code, "name": name, "qty": qty,
        "share_of_operator_pct": _pct(qty, typed, 0),
        "share_of_line_type_pct": _pct(qty, line_qty, 0),
        "line_type_qty": line_qty,
        "category": cat, "category_label": CAUSE_LABEL[cat], "cause": cause,
        "owner": "Mechanic + " + owner if shared and cat == OPERATOR else owner,
        "priority": priority,
        "hours": [{"label": _hour_label(h), "qty": q} for h, q in sorted(hours.items())],
        "card_days": card_days, "station_days": station_days,
        "why": why, "steps": [{"no": i, **st} for i, st in enumerate(steps, 1)],
    }
