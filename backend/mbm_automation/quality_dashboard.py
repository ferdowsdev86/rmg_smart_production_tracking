"""Quality Dashboard — the quality manager's view of one day on the line.

GET /api/automation/quality/dashboard/?date=YYYY-MM-DD[&line=327][&days=14]

One response with:
- kpi        checked / passed / pass % / DHU / repaired / pending / reject and
             QC-pass against the ERP line target (day and expected-by-now)
- hourly     per hour: pass target, passed, checked, defects, DHU
- defects    defect-type Pareto with the 4M cause group of each type
- operators  who made which mistake (operator + station), with the evidence
             behind the likely cause
- machines   stations whose defects point at the machine
- actions    a generated action plan, most urgent first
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
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT d.date, HOUR(h.created_at), h.diffect_sl, h.diffect_code, h.diffect_name, "
            "COALESCE(SUM(h.diffect_qty), 0), d.machin_id, d.operator_id "
            "FROM hour_quality_diffect h JOIN day_qc_diffect d ON d.id = h.day_qc_diffect_id "
            "WHERE d.date BETWEEN %s AND %s" + lines.sql("d.line") + " "
            "GROUP BY d.date, HOUR(h.created_at), h.diffect_sl, h.diffect_code, h.diffect_name, "
            "d.machin_id, d.operator_id HAVING SUM(h.diffect_qty) > 0",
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
                    "types": defaultdict(int), "hours": defaultdict(int),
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
            row["hours"][r["hour"]] += r["qty"]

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

        operators = []
        shift_hours = hours[:slot_count]
        late_hours = set(shift_hours[-2:]) | {h for h in hours if h not in shift_hours}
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
            top_types = [
                {"sl": sl, "code": code, "name": name, "qty": qty, "category": _kb(code)[0]}
                for (sl, code, name), qty in _top(row["types"], 4)
            ]
            dhu = _pct(defect_count, row["checked"])
            reasons = []   # [{kind, text}] — the evidence, strongest first
            main = top_types[0] if top_types else None
            action, owner, main_cat = "", "Line supervisor", OPERATOR
            if main:
                main_cat, cause, action = _kb(main["code"])
                owner = CAUSE_OWNER[main_cat]
                share = _pct(main["qty"], typed, 0)
                reasons.append({
                    "kind": main_cat,
                    "text": (
                        f"{share:.0f}% of this station's defects have no defect type — the cause cannot be traced."
                        if main_cat == UNKNOWN
                        else f"{main['name']} is {share:.0f}% of this station's defects — usual cause: {cause}."
                    ),
                })
                # the same defect on this station on earlier days
                m_days = len(hist_machine.get((mid, main["sl"]), ())) if mid else 0
                c_days = len(hist_card.get((row["rfid"], main["sl"]), ())) if row["rfid"] else 0
                others = machine_type_ops.get((mid, main["sl"]), set()) - {key}
                if others:
                    reasons.append({
                        "kind": MACHINE,
                        "text": "Another operator on the same station made the same defect today — points at the machine or the method, not one person.",
                    })
                    if main_cat == OPERATOR:
                        owner = "Mechanic + Line supervisor"
                if c_days >= 2:
                    reasons.append({
                        "kind": OPERATOR,
                        "text": f"Same operator, same defect on {c_days} of the previous {days - 1} days — a repeating habit; coaching has not fixed it.",
                    })
                elif m_days >= 2:
                    reasons.append({
                        "kind": MACHINE if main_cat == MACHINE else "station",
                        "text": f"This station showed the same defect on {m_days} of the previous {days - 1} days — a standing problem at the station.",
                    })
                elif not (c_days or m_days):
                    reasons.append({"kind": "info", "text": "New today — not seen on this station in the previous days."})
            npt = npt_by_machine.get(mid)
            if mid and npt and npt["minutes"] >= 1:
                reasons.append({
                    "kind": MACHINE,
                    "text": f"The machine had {npt['minutes']:.0f} min of NPT today ({', '.join(sorted(npt['categories'])) or 'stoppage'}) — check its setting after the stop.",
                })
            # QC saves carry the time of the CHECK; small counts say nothing
            if typed >= 8 and len(row["hours"]) >= 1:
                peak_h, peak_q = max(row["hours"].items(), key=lambda kv: kv[1])
                late_q = sum(q for h, q in row["hours"].items() if h in late_hours)
                if peak_q * 100 >= typed * 60:
                    reasons.append({
                        "kind": "time",
                        "text": f"{_pct(peak_q, typed, 0):.0f}% of the defects were found in one hour of checking ({_hour_label(peak_h)}) — look at what changed in the bundles sewn just before (size, lot, thread, machine setting).",
                    })
                elif late_q * 100 >= typed * 50:
                    reasons.append({
                        "kind": "time",
                        "text": "Half or more of the defects were found in the last hours of the shift — fatigue or rushing to reach the target.",
                    })
            if profile and skill is None:
                reasons.append({"kind": OPERATOR, "text": "Not graded in the skill matrix — skill for this operation is unverified."})
            elif skill and (skill.get("process_grade") or skill.get("avg_efficiency")):
                eff = skill.get("avg_efficiency")
                grade = skill.get("process_grade")
                if eff is not None and eff < 60:
                    reasons.append({
                        "kind": OPERATOR,
                        "text": f"Skill matrix: grade {grade or '—'}, average efficiency {eff}% — a low-skill operator on this operation.",
                    })
            if row["note"]:
                reasons.append({"kind": "info", "text": row["note"] + "."})

            operators.append(
                {
                    "key": row["key"],
                    "operator_name": profile.get("operator_name") or "",
                    "operator_id": profile.get("hr_associate_id") or profile.get("hr_temp_id") or "",
                    "designation": profile.get("operator_designation") or "",
                    "photo_url": profile.get("operator_photo_url"),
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
                    "top_types": top_types,
                    "types": {str(sl): qty for (sl, _c, _n), qty in row["types"].items()},
                    "by_hour": {str(h): q for h, q in sorted(row["hours"].items())},
                    "skill_grade": (skill or {}).get("process_grade"),
                    "skill_efficiency": (skill or {}).get("avg_efficiency"),
                    "main_category": main_cat,
                    "reasons": reasons,
                    "action": action,
                    "owner": owner,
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

        actions = _action_plan(kpi, hourly, defect_types, operators, machines, is_today, untyped)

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
                "actions": actions,
                "trend": trend,
            }
        )


def _action_plan(kpi, hourly, defect_types, operators, machines, is_today, untyped) -> list[dict]:
    """What to do first — built from today's figures, most urgent first."""
    plan: list[dict] = []

    def add(priority, area, title, evidence, action, owner):
        plan.append({"priority": priority, "area": area, "title": title,
                     "evidence": evidence, "action": action, "owner": owner})

    if not kpi["checked"]:
        return plan

    # 1. the line as a whole
    if kpi["dhu_pct"] > DHU_AMBER:
        add("high", "Line", f"Line DHU {kpi['dhu_pct']:.2f}% — above the {DHU_AMBER:.0f}% red limit",
            f"{kpi['defect']} defects in {kpi['checked']} checked pieces.",
            "Hold a 10-minute line meeting now with supervisor, QC and mechanic; put an in-line check on the top stations below until the DHU is back under the limit.",
            "Quality manager")
    elif kpi["dhu_pct"] > DHU_LIMIT:
        add("medium", "Line", f"Line DHU {kpi['dhu_pct']:.2f}% — above the {DHU_LIMIT:.0f}% target",
            f"{kpi['defect']} defects in {kpi['checked']} checked pieces.",
            "Line QC to increase in-line checks at the top defect stations for the next two hours.",
            "Line QC")

    # 2. the few defect types that make most of the defects
    vital = [d for d in defect_types if d["cum_pct"] - d["share_pct"] < 80 and d["category"] != UNKNOWN]
    for d in vital[:3]:
        rising = d["prev_per_100"] and d["per_100"] > d["prev_per_100"] * 1.3
        add("high" if d["share_pct"] >= 25 else "medium", CAUSE_LABEL[d["category"]],
            f"{d['name']} — {d['qty']} pcs ({d['share_pct']:.0f}% of defects)",
            f"{d['per_100']:.2f} per 100 checked"
            + (f", up from {d['prev_per_100']:.2f} over the previous days" if rising else "")
            + f". Usual cause: {d['cause']}.",
            d["action"] + ".", d["owner"])

    # 3. the operators / stations behind most of it
    floor_qty = max(3, int(kpi["defect"] * 0.10))
    covered_machines = set()
    for o in [o for o in operators if o["defect"] >= floor_qty][:3]:
        covered_machines.add(o["machin_id"])
        who = o["operator_name"] or f"Station {o['machin_id'] or '—'} (operator not identified)"
        main = o["top_types"][0] if o["top_types"] else None
        repeat = any("repeating habit" in r["text"] for r in o["reasons"])
        add("high" if o["line_share_pct"] >= 20 or repeat else "medium", "Operator",
            f"{who} — {o['defect']} defects ({o['line_share_pct']:.0f}% of the line)",
            (f"Mostly {main['name']} ({main['qty']}). " if main else "")
            + f"Station {o['machin_id'] or '—'} {o['machine_type']}".strip()
            + f", DHU {o['dhu_pct']:.2f}% on {o['checked']} checked.",
            (o["action"] + ". " if o["action"] else "")
            + ("Repeat case — plan a re-training / operation change." if repeat
               else "Supervisor to watch the next bundle at the machine and correct on the spot."),
            o["owner"])

    # 4. machines
    for m in [m for m in machines if m["machine_defect"] >= 3 and m["machin_id"] not in covered_machines][:2]:
        types = ", ".join(f"{t['name']} ({t['qty']})" for t in m["top_types"])
        add("high" if m["repeat_days"] >= 2 else "medium", "Machine",
            f"Machine {m['machin_id']} {m['machine_type']} — {m['machine_defect']} machine-type defects",
            types + (f"; same defect on {m['repeat_days']} earlier days" if m["repeat_days"] else "")
            + (f"; {m['npt_minutes']} min NPT today" if m["npt_minutes"] else "") + ".",
            "Mechanic to check needle, tension, feed and timing and sign off before the next bundle.",
            "Mechanic")

    # 5. repair backlog and rejects
    if kpi["pending"] > 0:
        add("high" if kpi["pending"] * 100 >= kpi["defect"] * 30 and kpi["pending"] >= 5 else "medium", "Repair",
            f"{kpi['pending']} defective pieces not yet repaired",
            f"{kpi['repaired']} of {kpi['defect']} found defects have come back as pass ({kpi['repair_pct']:.0f}%).",
            "Clear the repair table before the shift ends — these pieces are not in today's output yet.",
            "Line supervisor")
    if kpi["reject"] > 0:
        add("medium", "Reject", f"{kpi['reject']} pieces rejected ({kpi['reject_pct']:.2f}%)",
            "Rejects cannot be repaired and reduce the order quantity.",
            "Review each reject with cutting for a replacement panel and record the cause.",
            "Quality manager")

    # 6. hours where quality slipped
    bad = [h for h in hourly if h["complete"] and h["checked"] >= 10 and h["dhu_pct"] > DHU_AMBER]
    if bad:
        add("medium", "Time", "DHU above the red limit in " + ", ".join(h["label"] for h in bad[:4]),
            "; ".join(f"{h['label']}: {h['dhu_pct']:.1f}%" for h in bad[:4]) + ".",
            "Check what changed in these hours — style or size change, new bundle lot, operator change, after-lunch start.",
            "Line QC")

    # 7. QC pass against target
    if kpi["expected_by_now"] and kpi["gap"] < 0 and kpi["ach_pct"] < 90:
        add("medium", "Output", f"QC pass is {abs(kpi['gap'])} pcs behind the target",
            f"{kpi['passed']} passed against {kpi['expected_by_now']} expected {'by now' if is_today else 'for the day'} ({kpi['ach_pct']:.0f}%).",
            "Check whether pieces are waiting at the QC table or in repair before pushing the line for speed.",
            "Line supervisor")

    if untyped > 0:
        add("low", "Data", f"{untyped} defects saved without a defect type",
            "Without the type the cause cannot be traced.",
            "Ask QC to select the defect type on every defect.", "Line QC")

    order = {"high": 0, "medium": 1, "low": 2}
    plan.sort(key=lambda a: order[a["priority"]])
    for i, a in enumerate(plan, 1):
        a["no"] = i
    return plan
