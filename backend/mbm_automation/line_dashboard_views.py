"""Line day dashboard — real-data feed for the Floor Dashboard page.

GET /api/automation/line_day_dashboard/?floor=1&line=1[&date=YYYY-MM-DD]

Combines:
- day_line_target      → style / target_qty / target_hour / start & break time
- machin_production_count → day qty / defect / reject (production = qty-d-r)
- sewing_log (flag9)   → hourly production buckets
- line_layout          → machines on the line
"""

from __future__ import annotations

from collections import defaultdict

from django.db import connections
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from floors.models import DayLineTarget
from mbm_automation.bundle_barcode import (
    bulk_qty_for_barcodes,
    flag9_is_empty,
    production_qty_for_flag9,
)
from core.units import current_unit_id, line_in_sql
from mbm_automation.unit_lines import unit_line_keys
from mbm_automation.day_sew_target_views import _calc_hour_target, _parse_on_date
from mbm_automation.hr_lookup import lookup_hr_profile, sewing_department_ids
from mbm_automation.models import LineLayout, SewingLog
from mbm_automation.sewing_analysis import (
    _flag1_runtime,
    _is_flag3_only_login_log,
    _iso_to_local_ampm,
    _operator_display_name,
    _sewing_now_wall,
    _sewing_wall_datetime,
)


_UNIT_KEY_CACHE: dict[int, str] = {}


def _unit_smv_key(unit_id) -> str:
    """hr_unit short name lowercased — the key inside mr_style's
    unit_wise_* JSON columns (e.g. 1→mbm, 2→ceil, 3→aql)."""
    try:
        unit_id = int(unit_id or 0)
    except (TypeError, ValueError):
        return ""
    if not unit_id:
        return ""
    if unit_id in _UNIT_KEY_CACHE:
        return _UNIT_KEY_CACHE[unit_id]
    key = ""
    try:
        with connections["cuttingedge"].cursor() as cursor:
            cursor.execute(
                "SELECT hr_unit_short_name FROM hr_unit WHERE hr_unit_id = %s",
                [unit_id],
            )
            row = cursor.fetchone()
            key = (row[0] or "").strip().lower() if row else ""
    except Exception:
        key = ""
    _UNIT_KEY_CACHE[unit_id] = key
    return key


def smv_for_styles(style_names, unit_id=None) -> dict[str, float]:
    """Production SMV per style from mr_style, the way the ERP shows it:
    the UNIT-WISE production SMV (unit_wise_production_smv JSON keyed by
    hr_unit short name) wins over the plain production_smv column, then
    unit-wise style SMV, then stl_smv. Rows with 0 never overwrite a
    positive value from a duplicate stl_no row."""
    import json as _json

    names = sorted({str(s).strip() for s in style_names if s and str(s).strip()})
    if not names:
        return {}
    key = _unit_smv_key(unit_id)
    out: dict[str, float] = {}
    try:
        with connections["cuttingedge"].cursor() as cursor:
            marks = ", ".join(["%s"] * len(names))
            cursor.execute(
                f"SELECT stl_no, production_smv, stl_smv, "
                f"unit_wise_production_smv, unit_wise_stl_smv "
                f"FROM mr_style WHERE stl_no IN ({marks})",
                names,
            )
            for stl, psmv, ssmv, uw_p, uw_s in cursor.fetchall():
                stl = str(stl or "").strip()

                def _unit_val(raw):
                    if not key or not raw:
                        return 0.0
                    try:
                        return float(_json.loads(raw).get(key) or 0)
                    except (ValueError, TypeError, AttributeError):
                        return 0.0

                for v in (
                    _unit_val(uw_p),
                    float(psmv or 0),
                    _unit_val(uw_s),
                    float(ssmv or 0),
                ):
                    if v > 0:
                        if out.get(stl, 0) <= 0:
                            out[stl] = v
                        break
    except Exception:
        pass
    return out


def _hour_in_break(hour: int, break_st, break_end) -> bool:
    if break_st is None or break_end is None or break_st == break_end:
        return False
    return break_st.hour <= hour < max(break_end.hour, break_st.hour + 1)


class LineDayDashboardView(APIView):
    """Aggregated line/day numbers for the Floor Dashboard hero page."""

    def get(self, request):
        try:
            floor = int(request.query_params.get("floor") or 0)
            line = int(request.query_params.get("line") or 0)
        except (TypeError, ValueError):
            return Response({"detail": "Invalid floor/line."}, status=400)
        on_date = _parse_on_date(request.query_params.get("date"))

        machines = list(
            LineLayout.objects.filter(floor=floor, line_no=line)
            .order_by("machin_no")
            .values_list("machin_no", flat=True)
        )
        if not machines:
            return Response({"detail": "Line not found in line_layout."}, status=404)

        target = (
            DayLineTarget.objects.filter(floor=floor, line=line, date=on_date)
            .order_by("-id")
            .first()
            or DayLineTarget.objects.filter(line=line, date=on_date)
            .order_by("-id")
            .first()
        )
        style = (target.style or "") if target else ""
        target_qty = int(target.target_qty or 0) if target else 0
        target_hour = int(target.target_hour or 0) if target else 0
        start_time = target.start_time if target else None
        break_st = target.break_st if target else None
        break_end = target.break_end if target else None
        layout_id = (target.layout_id or None) if target else None
        hour_target = (
            _calc_hour_target(target_qty, target_hour, break_st, break_end)
            if target
            else 0
        )

        # Day totals (QC-adjusted) from machin_production_count.
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(SUM(bundle_qty),0), COALESCE(SUM(defect),0), "
                "COALESCE(SUM(reject),0) FROM machin_production_count "
                "WHERE floor=%s AND line=%s AND date=%s",
                [floor, line, on_date],
            )
            qty, defect, reject = [int(v) for v in cursor.fetchone()]

        # Hourly production buckets from sewing_log flag9 (bundle qty / +1 pulse).
        cache: dict[str, int] = {}
        per_hour: dict[int, int] = defaultdict(int)
        logs = list(
            SewingLog.objects.filter(
                machin_id__in=list(machines), logged_at__date=on_date
            )
            .exclude(flag9__in=["", "0"])
            .values_list("logged_at", "flag9")
        )
        cache.update(bulk_qty_for_barcodes([f9 for _, f9 in logs]))
        for logged_at, flag9 in logs:
            wall = _sewing_wall_datetime(logged_at)
            hour = (wall or logged_at).hour
            per_hour[hour] += production_qty_for_flag9(flag9, cache=cache)

        start_hour = start_time.hour if start_time else 8
        slot_count = target_hour if target_hour > 0 else 10
        slot_count = min(max(slot_count, 1), 14)
        hours = []
        for i in range(slot_count):
            h = (start_hour + i) % 24
            is_break = _hour_in_break(h, break_st, break_end)
            hours.append(
                {
                    "hour": h,
                    "label": f"{h:02d}–{(h + 1) % 24:02d}",
                    "target": 0 if is_break else hour_target,
                    "actual": int(per_hour.get(h, 0)),
                    "is_break": is_break,
                }
            )
        extra = sorted(
            hh for hh in per_hour
            if hh not in {s["hour"] for s in hours} and per_hour[hh] > 0
        )
        for h in extra:
            hours.append(
                {
                    "hour": h,
                    "label": f"{h:02d}–{(h + 1) % 24:02d}",
                    "target": 0,
                    "actual": int(per_hour[h]),
                    "is_break": False,
                    "overtime": True,
                }
            )

        return Response(
            {
                "floor": floor,
                "line": line,
                "date": on_date.isoformat(),
                "style": style,
                "layout_id": layout_id,
                "target_qty": target_qty,
                "target_hour": target_hour,
                "hour_target": hour_target,
                "start_time": str(start_time) if start_time else None,
                "break_st": str(break_st) if break_st else None,
                "break_end": str(break_end) if break_end else None,
                "machine_count": len(machines),
                "machines": [int(m) for m in machines],
                "day": {
                    "qty": qty,
                    "defect": defect,
                    "reject": reject,
                    "production": max(0, qty - defect - reject),
                },
                "hours": hours,
            }
        )


class FloorOverviewView(APIView):
    """GET /api/automation/floor_overview/?date= — factory-wide live
    production & quality dashboard in ONE response:
    per-line performance, hourly buckets, quality summary, machine
    quality ranking, NPT by category. All from real tables."""

    def get(self, request):
        on_date = _parse_on_date(request.query_params.get("date"))
        start_hour = 8

        # Heal scans whose cutting slip synced after the scan (throttled 60s).
        try:
            from mbm_automation.bundle_barcode import backfill_unknown_bundles

            backfill_unknown_bundles(on_date)
        except Exception:
            pass

        layout = list(
            LineLayout.objects.all().values("floor", "line_no", "machin_no")
        )
        # lines with stations + lines tracked for this unit without stations
        # yet (they still get their ERP day target)
        line_keys = unit_line_keys()
        machines_by_line = {
            key: sorted(r["machin_no"] for r in layout if (r["floor"], r["line_no"]) == key)
            for key in line_keys
        }
        all_machines = sorted({r["machin_no"] for r in layout})

        # --- ERP line names + day targets (one query each) -----------------
        line_ids = sorted({ln for _, ln in line_keys})
        names: dict[int, str] = {}
        targets: dict[int, dict] = {}
        try:
            with connections["cuttingedge"].cursor() as cursor:
                marks = ", ".join(["%s"] * len(line_ids))
                cursor.execute(
                    f"SELECT hr_line_id, hr_line_name FROM hr_line WHERE hr_line_id IN ({marks})",
                    line_ids,
                )
                names = {int(r[0]): str(r[1] or "").strip() for r in cursor.fetchall()}
                cursor.execute(
                    f"SELECT p.hr_line_id, p.id, p.target_qty, p.hour, p.layout_id, p.hr_unit_id "
                    f"FROM pt_sewing_daily_line_targets p "
                    f"WHERE p.hr_line_id IN ({marks}) AND p.production_date = %s "
                    f"ORDER BY p.id",
                    [*line_ids, on_date],
                )
                pt_ids = []
                for hr_id, pt_id, tqty, thour, lay, unit_id in cursor.fetchall():
                    targets[int(hr_id)] = {
                        "pt_id": pt_id,
                        "target_qty": int(tqty or 0),
                        "hours": float(thour or 0),
                        "layout_id": lay,
                        "unit_id": unit_id,
                        "styles": [],
                    }
                    pt_ids.append(pt_id)
                if pt_ids:
                    pmarks = ", ".join(["%s"] * len(pt_ids))
                    cursor.execute(
                        f"SELECT pt_sewing_id, stl_no FROM daily_line_style_targets "
                        f"WHERE pt_sewing_id IN ({pmarks}) AND deleted_at IS NULL",
                        pt_ids,
                    )
                    by_pt: dict[int, list[str]] = defaultdict(list)
                    for pid, stl in cursor.fetchall():
                        name = (stl or "").strip()
                        if name and name not in by_pt[pid]:
                            by_pt[pid].append(name)
                    for t in targets.values():
                        t["styles"] = by_pt.get(t["pt_id"], [])
        except Exception:
            pass

        # --- production counts per machine (one query) ----------------------
        per_machine: dict[int, dict] = {}
        if all_machines:
            mmarks = ", ".join(["%s"] * len(all_machines))
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    f"SELECT machin_id, COALESCE(SUM(bundle_qty),0), "
                    f"COALESCE(SUM(defect),0), COALESCE(SUM(reject),0), "
                    f"COALESCE(SUM(CASE WHEN qc_checked=1 "
                    f"THEN bundle_qty - defect - reject ELSE 0 END),0) "
                    f"FROM machin_production_count "
                    f"WHERE machin_id IN ({mmarks}) AND date = %s GROUP BY machin_id",
                    [*all_machines, on_date],
                )
                for mid, q, d, r, p in cursor.fetchall():
                    per_machine[int(mid)] = {
                        "scanned": int(q),
                        "defect": int(d),
                        "reject": int(r),
                        "passed": max(0, int(p)),
                    }

        # --- hourly buckets + active stations from sewing_log --------------
        cache: dict[str, int] = {}
        hour_actual: dict[int, int] = defaultdict(int)
        machine_hour: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        last_flag3: dict[int, int] = {}
        logs = list(
            SewingLog.objects.filter(
                machin_id__in=all_machines, logged_at__date=on_date
            ).order_by("id").values_list("machin_id", "logged_at", "flag3", "flag9")
        )
        # ONE batch query for every barcode's qty instead of a per-barcode
        # ERP lookup (which timed out once a day had a few hundred scans).
        cache.update(bulk_qty_for_barcodes([f9 for _, _, _, f9 in logs]))
        # style of every scanned bundle (local mirror — no ERP round trip) so
        # each machine's pieces can be valued with that style's line layout
        barcode_style: dict[str, str] = {}
        if all_machines:
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute(
                        f"SELECT bundle_id, style FROM machin_production_count "
                        f"WHERE date = %s AND machin_id IN ({mmarks})",
                        [on_date, *all_machines],
                    )
                    for bid, stl in cursor.fetchall():
                        if stl:
                            barcode_style[str(bid).strip()] = str(stl).strip()
            except Exception:
                pass
        machine_style_hour: dict[int, dict[str, dict[int, int]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(int))
        )
        machine_last_style: dict[int, str] = {}
        for mid, logged_at, flag3, flag9 in logs:
            last_flag3[int(mid)] = int(flag3 or 0)
            key = (flag9 or "").strip() if isinstance(flag9, str) else str(flag9 or "")
            if key not in ("", "0"):
                wall = _sewing_wall_datetime(logged_at)
                hour = (wall or logged_at).hour
                pieces = production_qty_for_flag9(flag9, cache=cache)
                hour_actual[hour] += pieces
                machine_hour[int(mid)][hour] += pieces
                style = barcode_style.get(key, "")
                machine_style_hour[int(mid)][style][hour] += pieces
                if style:
                    machine_last_style[int(mid)] = style

        # --- QC numbers from day_qc_diffect (matches the Quality report) -----
        # output  = SUM(pass_qty)                       (per-save, unit/date wise)
        # defect  = SUM(defect_qty)  (total defects found; repairs shown separately)
        # reject  = SUM(reject_qty)  - SUM(reject_to_pass)
        # Rows written by one save share bundle_id + created_at, so group per
        # save first (pass/reject/to_pass repeat on every row of a save).
        qc_line: dict = {}
        qc_tot = {"checked": 0, "passed": 0, "defect": 0, "reject": 0}
        qc_hour_pass: dict[int, int] = defaultdict(int)
        bundle_qty_seen: dict[tuple, int] = {}
        try:
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    "SELECT floor, line, bundle_id, MAX(bundle_qty), "
                    "MAX(pass_qty), COALESCE(SUM(defect_qty), 0), "
                    "MAX(reject_qty), COALESCE(MAX(diffect_to_pass), 0), "
                    "COALESCE(MAX(reject_to_pass), 0), HOUR(created_at), "
                    "COALESCE(MAX(qc_check), 0) "
                    "FROM day_qc_diffect WHERE date = %s " + line_in_sql("line") + " "
                    "GROUP BY floor, line, bundle_id, created_at",
                    [on_date],
                )
                single_line = line_keys[0] if len(line_keys) == 1 else None
                for fl, ln, bid, q, pq, d, rj, d2p, r2p, qh, qc in cursor.fetchall():
                    key = (int(fl or 0), int(ln or 0))
                    # QC rows without a station scan (0,0) belong to the only line
                    if key == (0, 0) and single_line is not None:
                        key = (int(single_line[0]), int(single_line[1]))
                    st = qc_line.setdefault(
                        key, {"checked": 0, "passed": 0, "defect": 0, "reject": 0}
                    )
                    q, pq, d = int(q or 0), int(pq or 0), int(d or 0)
                    rj, d2p, r2p = int(rj or 0), int(d2p or 0), int(r2p or 0)
                    # checked = pieces inspected in each save (qc_check);
                    # legacy rows without qc_check fall back to bundle qty once
                    qc = int(qc or 0)
                    if qc == 0:
                        bkey = (key, str(bid))
                        prev_q = bundle_qty_seen.get(bkey, 0)
                        if q > prev_q:
                            qc = q - prev_q
                            bundle_qty_seen[bkey] = q
                    st["checked"] += qc
                    qc_tot["checked"] += qc
                    st["passed"] += pq
                    st["defect"] += d            # total defects FOUND (repairs not deducted)
                    st["reject"] += rj - r2p
                    qc_tot["passed"] += pq
                    qc_tot["defect"] += d
                    qc_tot["reject"] += rj - r2p
                    # hourly PASS bucket (hour this save happened)
                    qc_hour_pass[int(qh or 0)] += pq
            for st in list(qc_line.values()) + [qc_tot]:
                st["defect"] = max(0, st["defect"])
                st["reject"] = max(0, st["reject"])
        except Exception:
            pass

        # --- per line rollup -------------------------------------------------
        lines_out = []
        for floor, line_no in line_keys:
            machines = machines_by_line[(floor, line_no)]
            t = targets.get(int(line_no), {})
            scanned = sum(per_machine.get(m, {}).get("scanned", 0) for m in machines)
            # Quality numbers come from day_qc_diffect — the same source as
            # the Quality report, so both always agree.
            qc = qc_line.get(
                (floor, line_no), {"checked": 0, "passed": 0, "defect": 0, "reject": 0}
            )
            defect = qc["defect"]
            reject = qc["reject"]
            checked = qc["checked"]
            # Line OUTPUT = quality-PASSED pieces only.
            output = qc["passed"]
            tq = t.get("target_qty", 0)
            hours = t.get("hours", 0)
            lines_out.append(
                {
                    "floor": floor,
                    "line": line_no,
                    "label": names.get(int(line_no)) or f"L{line_no}",
                    "style": ", ".join(t.get("styles", [])),
                    "target_qty": tq,
                    "hours": hours,
                    "hour_target": int(round(tq / hours)) if tq and hours else 0,
                    "layout_id": t.get("layout_id"),
                    "scanned": scanned,
                    "checked": checked,
                    "defect": defect,
                    "reject": reject,
                    "output": output,
                    "ach_pct": round(output / tq * 100, 1) if tq else 0.0,
                    "rft_pct": round(output / checked * 100, 1) if checked else 100.0,
                    "dhu_pct": round(defect / checked * 100, 2) if checked else 0.0,
                    "reject_pct": round(reject / checked * 100, 2) if checked else 0.0,
                    "active_stations": sum(
                        1 for m in machines if last_flag3.get(m, 0) != 0
                    ),
                    "station_count": len(machines),
                }
            )

        # --- totals -----------------------------------------------------------
        T = {
            "target": sum(l["target_qty"] for l in lines_out),
            "scanned": sum(l["scanned"] for l in lines_out),
            "checked": qc_tot["checked"],
            "passed": qc_tot["passed"],
            "output": qc_tot["passed"],
            "defect": qc_tot["defect"],
            "reject": qc_tot["reject"],
            "active_stations": sum(l["active_stations"] for l in lines_out),
            "station_count": sum(l["station_count"] for l in lines_out),
        }
        T["ach_pct"] = round(T["output"] / T["target"] * 100, 1) if T["target"] else 0.0
        T["rft_pct"] = (
            round(T["passed"] / T["checked"] * 100, 1) if T["checked"] else 100.0
        )
        T["dhu_pct"] = round(T["defect"] / T["checked"] * 100, 2) if T["checked"] else 0.0
        T["reject_pct"] = (
            round(T["reject"] / T["checked"] * 100, 2) if T["checked"] else 0.0
        )

        # --- hourly table (targets = sum of line hour targets) ----------------
        slot_count = int(max((l["hours"] for l in lines_out if l["hours"]), default=10))
        slot_count = min(max(slot_count, 1), 14)
        hour_target_sum = sum(l["hour_target"] for l in lines_out)
        hourly = []
        for i in range(slot_count):
            h = (start_hour + i) % 24
            hourly.append(
                {
                    "hour": h,
                    "label": f"{h:02d}–{(h + 1) % 24:02d}",
                    "target": hour_target_sum,
                    # QC-passed pieces in this hour (day_qc_diffect.created_at)
                    "actual": int(qc_hour_pass.get(h, 0)),
                    "scanned": int(hour_actual.get(h, 0)),
                }
            )
        covered = {s["hour"] for s in hourly}
        for h in sorted(set(hour_actual) | set(qc_hour_pass)):
            if h not in covered and (hour_actual.get(h, 0) > 0 or qc_hour_pass.get(h, 0) > 0):
                hourly.append(
                    {
                        "hour": h,
                        "label": f"{h:02d}–{(h + 1) % 24:02d}",
                        "target": 0,
                        "actual": int(qc_hour_pass.get(h, 0)),
                        "scanned": int(hour_actual.get(h, 0)),
                        "overtime": True,
                    }
                )

        # --- machine quality ranking ------------------------------------------
        machine_rank = sorted(
            (
                {
                    "machin_id": m,
                    **per_machine.get(m, {"scanned": 0, "defect": 0, "reject": 0}),
                    "dhu_pct": round(
                        per_machine.get(m, {}).get("defect", 0)
                        / per_machine.get(m, {}).get("scanned", 1)
                        * 100,
                        2,
                    )
                    if per_machine.get(m, {}).get("scanned", 0)
                    else 0.0,
                }
                for m in all_machines
            ),
            key=lambda r: (-r["dhu_pct"], -r["defect"]),
        )

        # --- NPT: summary + category / station breakdown + event rows -----------
        npt_categories: list[dict] = []
        npt_machines: list[dict] = []
        npt_rows: list[dict] = []
        npt_total_min = 0
        npt_events = 0
        npt_open = 0
        try:
            from mbm_automation.daily_npt_views import _merged_results

            by_cat: dict[str, float] = defaultdict(float)
            cat_events: dict[str, int] = defaultdict(int)
            by_machine: dict[int, float] = defaultdict(float)
            for row in _merged_results(on_date):
                mins = float(row.get("npt_hour") or 0) * 60
                cat = (row.get("category") or "Other").strip() or "Other"
                by_cat[cat] += mins
                cat_events[cat] += 1
                by_machine[int(row.get("machin_id") or 0)] += mins
                npt_events += 1
                if row.get("is_open"):
                    npt_open += 1
                npt_rows.append(
                    {
                        "machin_id": row.get("machin_id"),
                        "category": cat,
                        "reason": (row.get("npt_reason") or "").strip(),
                        "start_at": str(row.get("start_at") or "")[-8:],
                        "stop_at": str(row.get("stop_at") or "")[-8:],
                        "minutes": int(round(mins)),
                        "is_open": bool(row.get("is_open")),
                    }
                )
            npt_categories = [
                {"category": k, "minutes": int(round(v)), "events": cat_events[k]}
                for k, v in sorted(by_cat.items(), key=lambda x: -x[1])
            ]
            npt_machines = [
                {"machin_id": m, "minutes": int(round(v))}
                for m, v in sorted(by_machine.items(), key=lambda x: -x[1])
                if v > 0
            ]
            npt_rows.sort(key=lambda r: (-r["is_open"], -r["minutes"]))
            npt_total_min = int(round(sum(by_cat.values())))
        except Exception:
            pass

        # --- realtime line efficiency (SMV based) -------------------------------
        # efficiency% = earned minutes / available minutes × 100
        #   earned    = Σ (style-wise QC output × style SMV from mr_style)
        #   available = Σ active machines' punch minutes (counting starts
        #               at 08:00, 1h break deducted per machine); falls
        #               back to fixed manpower × wall-clock when punches
        #               are unavailable
        efficiency = {"pct": 0.0, "smv": 0.0, "earned_min": 0, "avail_min": 0,
                      "manpower": 0, "worked_min": 0}
        try:
            from zoneinfo import ZoneInfo

            from django.utils import timezone as _tz

            style_out: dict[str, int] = defaultdict(int)
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    "SELECT COALESCE(style, ''), MAX(pass_qty) "
                    "FROM day_qc_diffect WHERE date = %s " + line_in_sql("line") + " "
                    "GROUP BY style, bundle_id, created_at",
                    [on_date],
                )
                for stl, pq in cursor.fetchall():
                    style_out[(stl or "").strip()] += int(pq or 0)
            style_names = [s for s in style_out if s]
            line_unit_id = next(
                (t.get("unit_id") for t in targets.values() if t.get("unit_id")), None
            )
            smv_map = smv_for_styles(style_names, line_unit_id)
            avg_smv = (sum(smv_map.values()) / len(smv_map)) if smv_map else 0.0
            earned = sum(
                qty * smv_map.get(stl, avg_smv) for stl, qty in style_out.items()
            )
            # Available minutes from actual machine punches (per-machine
            # counting starts at 08:00, 1h break deducted).
            avail = 0
            manpower = 0
            worked = 0
            try:
                _pm, _pt, _persons, _machine_hours = staff_punch_summary(on_date)
                avail = int(sum(v["actual_seconds"] for v in _machine_hours.values()) // 60)
                manpower = len(_persons)
                worked = int(avail / len(_machine_hours)) if _machine_hours else 0
            except Exception:
                pass
            if avail <= 0:
                # fallback: fixed manpower × wall-clock worked minutes
                from core.env import config as _cfg

                try:
                    manpower = int(_cfg("LINE_EFFICIENCY_MANPOWER", default="45"))
                except (TypeError, ValueError):
                    manpower = 45
                day_hours = (
                    max((float(t.get("hours") or 0) for t in targets.values()), default=0)
                    if targets else 0
                )
                day_min = int((day_hours or 10) * 60)
                now_dhk = _tz.now().astimezone(ZoneInfo("Asia/Dhaka"))
                if str(on_date) == now_dhk.date().isoformat():
                    start_dt = now_dhk.replace(
                        hour=start_hour, minute=0, second=0, microsecond=0
                    )
                    worked = int((now_dhk - start_dt).total_seconds() // 60)
                    worked = max(0, min(worked, day_min))
                else:
                    worked = day_min
                avail = manpower * worked
            efficiency = {
                "pct": round(earned / avail * 100, 1) if avail > 0 else 0.0,
                "smv": round(avg_smv, 2),
                "earned_min": int(round(earned)),
                "avail_min": int(avail),
                "manpower": manpower,
                "worked_min": worked,
            }
        except Exception:
            pass

        # --- last-hour performers: good (top output, no defect) vs bad ----------
        # Photo / name from ERP HR (hr_as_basic_info via sewing_log RFID login).
        performers = {"hour": None, "good": [], "bad": []}
        try:
            last_hour = max(
                (h for m in all_machines for h, v in machine_hour[m].items() if v > 0),
                default=None,
            )
            if last_hour is not None:
                from mbm_automation.sewing_analysis import resolve_active_machin_user

                def _hr_person(mid: int) -> dict:
                    op = ""
                    try:
                        op = resolve_active_machin_user(int(mid), on_date) or ""
                    except Exception:
                        pass
                    name = pic = assoc = None
                    if op:
                        try:
                            with connections["cuttingedge"].cursor() as cur:
                                cur.execute(
                                    "SELECT as_name, associate_id, as_pic "
                                    "FROM hr_as_basic_info "
                                    "WHERE as_rfid_code = %s AND deleted_at IS NULL "
                                    "ORDER BY as_id DESC LIMIT 1",
                                    [op],
                                )
                                row = cur.fetchone()
                                if row:
                                    name, assoc, pic = row[0], row[1], row[2]
                        except Exception:
                            pass
                    return {
                        "operator_id": op,
                        "name": name,
                        "associate_id": assoc,
                        "photo": pic,
                    }

                stats = []
                for m in all_machines:
                    pieces_last = int(machine_hour[m].get(last_hour, 0))
                    day_total = int(sum(machine_hour[m].values()))
                    defect = int(per_machine.get(m, {}).get("defect", 0))
                    if day_total > 0 or defect > 0:
                        stats.append(
                            {
                                "machin_id": int(m),
                                "pieces": pieces_last,
                                "day_total": day_total,
                                "defect": defect,
                            }
                        )
                hh = f"{int(last_hour):02d}"
                used: set = set()
                good: list[dict] = []
                bad: list[dict] = []
                for s in sorted(
                    (s for s in stats if s["defect"] == 0 and s["pieces"] > 0),
                    key=lambda s: -s["pieces"],
                )[:2]:
                    good.append(
                        {**s, **_hr_person(s["machin_id"]),
                         "reason": f"Top output {s['pieces']} pcs in {hh}h · 0 defect"}
                    )
                    used.add(s["machin_id"])
                for s in sorted(
                    (s for s in stats if s["defect"] > 0), key=lambda s: -s["defect"]
                )[:2]:
                    bad.append(
                        {**s, **_hr_person(s["machin_id"]),
                         "reason": f"High defect · {s['defect']} pcs today"}
                    )
                    used.add(s["machin_id"])
                if len(bad) < 2:
                    for s in sorted(
                        (s for s in stats if s["machin_id"] not in used),
                        key=lambda s: s["pieces"],
                    )[: 2 - len(bad)]:
                        if good and s["pieces"] >= good[0]["pieces"]:
                            continue
                        bad.append(
                            {**s, **_hr_person(s["machin_id"]),
                             "reason": f"Low output · {s['pieces']} pcs in {hh}h"}
                        )
                performers = {"hour": int(last_hour), "good": good, "bad": bad}
        except Exception:
            pass

        # --- machine-wise actual efficiency from the saved line layouts --------
        # earned minutes (pieces × the SMV of the process the layout puts on
        # the machine, per style) ÷ worked minutes (punch; clock when none)
        machine_eff: dict[str, dict] = {}
        machine_eff_summary: dict = {}
        line_station_plans: list[dict] = []
        try:
            from mbm_automation import machine_efficiency as _me

            line_of_machine: dict[int, tuple[int, int]] = {}
            for r in layout:
                key = (r["floor"], r["line_no"])
                if key in machines_by_line:
                    line_of_machine.setdefault(int(r["machin_no"]), key)
            line_last_style: dict[tuple[int, int], str] = {}
            for mid, _at, _f3, flag9 in logs:  # logs are in scan order
                stl = barcode_style.get(str(flag9 or "").strip(), "")
                if stl and int(mid) in line_of_machine:
                    line_last_style[line_of_machine[int(mid)]] = stl

            try:
                _pm, _pt, _persons, punch_hours = staff_punch_summary(on_date)
            except Exception:
                punch_hours = {}
            day_hours = max((float(t.get("hours") or 0) for t in targets.values()), default=0)
            clock_min = _me.clock_minutes(
                _sewing_now_wall(timezone.now()),
                on_date,
                start_hour=start_hour,
                day_minutes=int((day_hours or 10) * 60),
                break_minutes=STAFF_BREAK_SECONDS // 60,
                break_from_hour=BREAK_COUNTS_FROM_HOUR,
            )
            worked_min: dict[int, tuple[float, str]] = {}
            for m in line_of_machine:
                punch = punch_hours.get(str(m))
                if punch and punch.get("actual_seconds", 0) > 0:
                    worked_min[m] = (punch["actual_seconds"] / 60, "punch")
                else:
                    worked_min[m] = (clock_min, "clock")

            layout_index = _me.build_index(
                _me.load_layout_rows(machines_by_line.keys(), on_date)
            )
            machine_eff = _me.compute(
                machines=line_of_machine,
                pieces=machine_style_hour,
                index=layout_index,
                worked=worked_min,
                last_style=machine_last_style,
                line_last_style=line_last_style,
            )
            machine_eff_summary = _me.summarise(machine_eff)
            # the layout each line is listed by: stations in line order
            line_station_plans = _me.station_plans(
                index=layout_index,
                machines=line_of_machine,
                per_machine=machine_eff,
                line_last_style=line_last_style,
            )
        except Exception:
            pass

        # --- per-machine hourly output matrix ---------------------------------
        machine_hours = [
            {
                "machin_id": int(m),
                "by_hour": {str(h): int(v) for h, v in sorted(machine_hour[m].items())},
                "total": int(sum(machine_hour[m].values())),
            }
            for m in all_machines
        ]

        from django.utils import timezone as _tz

        return Response(
            {
                "date": on_date.isoformat(),
                "generated_at": _tz.now().isoformat(),
                "totals": T,
                "lines": lines_out,
                "hourly": hourly,
                "machines": machine_rank,
                "machine_hours": machine_hours,
                "machine_eff": machine_eff,
                "machine_eff_summary": machine_eff_summary,
                "line_station_plans": line_station_plans,
                "performers": performers,
                "efficiency": efficiency,
                "npt": {
                    "categories": npt_categories,
                    "total_minutes": npt_total_min,
                    "events": npt_events,
                    "open_events": npt_open,
                    "machines": npt_machines,
                    "rows": npt_rows,  # hourly station totals need every stop
                },
            }
        )


class FloorOverviewDetailView(APIView):
    """GET /api/automation/floor_overview_detail/?kind=output|defect|reject[&date=]

    Drill-down lists behind the dashboard KPI cards, all from day_qc_diffect:
    - output: per style/order/po — qty, pass, defect, reject
    - defect: per process(part)/bundle/defect type — pcs, machine, operator, hour
    - reject: per bundle with rejected pieces
    """

    def get(self, request):
        kind = (request.query_params.get("kind") or "output").strip().lower()
        on_date = _parse_on_date(request.query_params.get("date"))

        # machine / operator of a defect: the one QC tapped on Quality Check
        # when there is one, else the save's own
        from mbm_automation import qc_defect_operator as qdo

        who = qdo.exprs(qdo.ready())
        with connections["default"].cursor() as cursor:
            if kind == "defect":
                cursor.execute(
                    "SELECT d.part_no, d.bundle_id, h.diffect_code, h.diffect_name, "
                    f"COALESCE(SUM(h.diffect_qty),0), MAX({who['machin_id']}), MAX({who['machin_code']}), "
                    f"MAX({who['operator_id']}), HOUR(MIN(h.created_at)), MAX(d.style) "
                    "FROM hour_quality_diffect h "
                    "JOIN day_qc_diffect d ON d.id = h.day_qc_diffect_id "
                    "WHERE d.date = %s AND h.diffect_qty > 0 " + line_in_sql("d.line") + " "
                    "GROUP BY d.part_no, d.bundle_id, h.diffect_code, h.diffect_name "
                    "ORDER BY 5 DESC",
                    [on_date],
                )
                rows = [
                    {
                        "process": r[0] or "—",
                        "bundle_id": r[1],
                        "defect_code": r[2] or "—",
                        "defect_name": r[3] or "Unspecified",
                        "pcs": int(r[4]),
                        "machin_id": r[5],
                        "machin_code": r[6] or "",
                        "operator_id": r[7] or "",
                        "hour": f"{int(r[8]):02d}–{(int(r[8]) + 1) % 24:02d}" if r[8] is not None else "—",
                        "style": r[9] or "—",
                    }
                    for r in cursor.fetchall()
                ]
                return Response({"kind": kind, "date": str(on_date), "rows": rows})

            # bundle-level state (shared by output / reject):
            # per-save rows first (pass/reject/to_pass repeat per row of one
            # save), then rolled up per bundle in Python.
            cursor.execute(
                "SELECT bundle_id, MAX(style), MAX(part_no), MAX(bundle_qty), "
                "MAX(pass_qty), COALESCE(SUM(defect_qty), 0), MAX(reject_qty), "
                "COALESCE(MAX(diffect_to_pass), 0), COALESCE(MAX(reject_to_pass), 0) "
                "FROM day_qc_diffect WHERE date = %s " + line_in_sql("line") + " "
                "GROUP BY bundle_id, created_at",
                [on_date],
            )
            per_bundle: dict[str, dict] = {}
            for bid, style, part, q, pq, d, rj, d2p, r2p in cursor.fetchall():
                b = per_bundle.setdefault(
                    str(bid),
                    {"style": style, "part": part, "qty": 0, "pass": 0,
                     "defect": 0, "reject": 0},
                )
                b["style"] = b["style"] or style
                b["part"] = b["part"] or part
                b["qty"] = max(b["qty"], int(q or 0))
                b["pass"] += int(pq or 0)
                b["defect"] += int(d or 0)  # defects found
                b["reject"] += int(rj or 0) - int(r2p or 0)
            bundles = [
                (bid, b["style"], b["part"], b["qty"], b["pass"],
                 max(0, b["reject"]), max(0, b["defect"]))
                for bid, b in per_bundle.items()
            ]

            po_map: dict[str, tuple] = {}
            if bundles:
                ids = [b[0] for b in bundles]
                marks = ", ".join(["%s"] * len(ids))
                cursor.execute(
                    f"SELECT bundle_id, MAX(po_no), MAX(`order`) "
                    f"FROM machin_production_count WHERE bundle_id IN ({marks}) "
                    f"GROUP BY bundle_id",
                    ids,
                )
                po_map = {r[0]: (r[1] or "—", r[2] or "—") for r in cursor.fetchall()}

        if kind == "reject":
            rows = []
            for bid, style, part, q, p, rj, _d in bundles:
                if int(rj or 0) > 0:
                    po, order = po_map.get(bid, ("—", "—"))
                    rows.append(
                        {
                            "bundle_id": bid,
                            "style": style or "—",
                            "process": part or "—",
                            "po_no": po,
                            "order_no": order,
                            "qty": int(q or 0),
                            "pass_qty": int(p or 0),
                            "reject": int(rj or 0),
                        }
                    )
            rows.sort(key=lambda r: -r["reject"])
            return Response({"kind": kind, "date": str(on_date), "rows": rows})

        # kind == output (default): group by style / order / po
        groups: dict = {}
        for bid, style, _part, q, p, rj, d in bundles:
            po, order = po_map.get(bid, ("—", "—"))
            key = (style or "—", order, po)
            g = groups.setdefault(
                key,
                {"style": key[0], "order_no": order, "po_no": po,
                 "qty": 0, "pass_qty": 0, "defect": 0, "reject": 0, "bundles": 0},
            )
            g["qty"] += int(q or 0)
            g["pass_qty"] += int(p or 0)
            g["reject"] += int(rj or 0)
            g["defect"] += int(d or 0)
            g["bundles"] += 1
        rows = sorted(groups.values(), key=lambda g: -g["qty"])
        return Response({"kind": "output", "date": str(on_date), "rows": rows})


class TargetOutputReportView(APIView):
    """GET /api/automation/target_output_report/?from=&to=

    Date-wise target vs output report behind the Target / Output KPI cards:
    - summary: one row per date (target, output, achieve%, checked, defect, reject)
    - details: one row per date + style + order + po + color (day_qc_diffect)
    """

    def get(self, request):
        d_from = _parse_on_date(request.query_params.get("from"))
        d_to = _parse_on_date(request.query_params.get("to"))
        if d_to < d_from:
            d_from, d_to = d_to, d_from
        if (d_to - d_from).days > 62:
            return Response({"detail": "Date range too large (max 62 days)."}, status=400)

        line_ids = sorted({ln for _, ln in unit_line_keys()})

        # date-wise floor target = latest target row per line per date, summed
        target_by_date: dict[str, int] = defaultdict(int)
        if line_ids:
            try:
                with connections["cuttingedge"].cursor() as cursor:
                    marks = ", ".join(["%s"] * len(line_ids))
                    cursor.execute(
                        f"SELECT hr_line_id, production_date, target_qty "
                        f"FROM pt_sewing_daily_line_targets "
                        f"WHERE hr_line_id IN ({marks}) "
                        f"AND production_date BETWEEN %s AND %s ORDER BY id",
                        [*line_ids, d_from, d_to],
                    )
                    latest: dict[tuple, int] = {}
                    for hr_id, pdate, tqty in cursor.fetchall():
                        latest[(int(hr_id), str(pdate))] = int(tqty or 0)
                    for (_hr, pdate), tq in latest.items():
                        target_by_date[pdate] += tq
            except Exception:
                pass

        # QC output per save, grouped date/style/order/po/color (pass repeats
        # on every row of one save → per-save first via bundle_id+created_at)
        groups: dict[tuple, dict] = {}
        date_sum: dict[str, dict] = {}
        bundle_seen: dict[tuple, int] = {}
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT date, COALESCE(style, '—'), COALESCE(mbm_order, '—'), "
                "COALESCE(po, '—'), COALESCE(color, '—'), bundle_id, "
                "MAX(bundle_qty), MAX(pass_qty), COALESCE(SUM(defect_qty), 0), "
                "MAX(reject_qty), COALESCE(MAX(diffect_to_pass), 0), "
                "COALESCE(MAX(reject_to_pass), 0), COALESCE(MAX(qc_check), 0) "
                "FROM day_qc_diffect WHERE date BETWEEN %s AND %s " + line_in_sql("line") + " "
                "GROUP BY date, style, mbm_order, po, color, bundle_id, created_at",
                [d_from, d_to],
            )
            for dt, style, order, po, color, bid, q, pq, dq, rj, d2p, r2p, qc in cursor.fetchall():
                dkey = str(dt)
                gkey = (dkey, style, order, po, color)
                g = groups.setdefault(
                    gkey,
                    {"date": dkey, "style": style, "order_no": order, "po_no": po,
                     "color": color, "bundles": set(), "checked": 0, "output": 0,
                     "defect": 0, "reject": 0},
                )
                s = date_sum.setdefault(
                    dkey, {"checked": 0, "output": 0, "defect": 0, "reject": 0}
                )
                q, pq, dq = int(q or 0), int(pq or 0), int(dq or 0)
                rj, d2p, r2p = int(rj or 0), int(d2p or 0), int(r2p or 0)
                qc = int(qc or 0)
                if qc == 0:  # legacy rows: bundle qty once
                    bkey = (gkey, str(bid))
                    prev_q = bundle_seen.get(bkey, 0)
                    if q > prev_q:
                        qc = q - prev_q
                        bundle_seen[bkey] = q
                g["checked"] += qc
                s["checked"] += qc
                g["bundles"].add(str(bid))
                g["output"] += pq
                s["output"] += pq
                g["defect"] += dq  # defects found
                s["defect"] += dq
                g["reject"] += rj - r2p
                s["reject"] += rj - r2p

        details = [
            {**g, "bundles": len(g["bundles"]),
             "defect": max(0, g["defect"]), "reject": max(0, g["reject"])}
            for g in groups.values()
        ]
        details.sort(key=lambda r: (r["date"], r["style"], r["po_no"], r["color"]))

        summary = []
        for dkey in sorted(set(date_sum) | set(target_by_date)):
            s = date_sum.get(dkey, {"checked": 0, "output": 0, "defect": 0, "reject": 0})
            tq = int(target_by_date.get(dkey, 0))
            out = int(s["output"])
            summary.append(
                {"date": dkey, "target": tq, "output": out,
                 "ach_pct": round(out / tq * 100, 1) if tq else 0.0,
                 "checked": int(s["checked"]),
                 "defect": max(0, int(s["defect"])),
                 "reject": max(0, int(s["reject"]))}
            )
        tot = {
            "target": sum(r["target"] for r in summary),
            "output": sum(r["output"] for r in summary),
            "checked": sum(r["checked"] for r in summary),
            "defect": sum(r["defect"] for r in summary),
            "reject": sum(r["reject"] for r in summary),
        }
        tot["ach_pct"] = round(tot["output"] / tot["target"] * 100, 1) if tot["target"] else 0.0

        return Response(
            {"from": str(d_from), "to": str(d_to),
             "summary": summary, "totals": tot, "details": details}
        )


def _hm_display(seconds: int) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def _ampm(dt) -> str:
    return dt.strftime("%I:%M %p").lstrip("0") if dt else "—"


STAFF_BREAK_SECONDS = 3600  # 1 hour lunch break per staff
BREAK_COUNTS_FROM_HOUR = 14  # lunch ends 2 PM — before that no break is shown/deducted


def _break_seconds(work: int, end_dt) -> int:
    """The 1h lunch break counts only once the span reaches 2 PM — before
    that (live view in the morning, or someone who left before lunch) no
    break is shown or deducted."""
    if end_dt is None or end_dt.hour < BREAK_COUNTS_FROM_HOUR:
        return 0
    return min(work, STAFF_BREAK_SECONDS)

# floor_overview polls every 8s and also needs punches now — cache the
# (fairly heavy) summary for a short while per date.
_STAFF_CACHE: dict[str, tuple[float, tuple]] = {}
_STAFF_CACHE_TTL_SECONDS = 30.0


def _staff_cache_key(on_date) -> str:
    """The summary covers the machines of the active unit only, so it is
    cached per unit + date."""
    return f"{current_unit_id() or 0}:{on_date.isoformat()}"


def staff_punch_summary(on_date) -> tuple[dict[str, list[dict]], dict, dict[str, dict]]:
    """Per-machine SEWING-staff punch rows + line totals for one day.

    Shared by FloorOverviewStaffView (live dashboard heatmap) and the
    day efficiency report. See the view docstring for the rules.

    Returns (machines, totals, persons, machine_hours). A person who
    punched several machines shows on each machine row, but `persons`
    and `totals` count them ONCE — one span from their earliest in to
    latest out, one 1h break — so manpower matches the real headcount.
    `machine_hours` aggregates per MACHINE the same way (first in to
    last out on that machine, one 1h break) for machine-hour sums."""
    import time as _time

    cache_key = _staff_cache_key(on_date)
    hit = _STAFF_CACHE.get(cache_key)
    if hit and (_time.time() - hit[0]) < _STAFF_CACHE_TTL_SECONDS:
        return hit[1]

    all_machines = sorted(
        set(LineLayout.objects.all().values_list("machin_no", flat=True))
    )
    now = timezone.now()
    today = _sewing_now_wall(now).date()
    sewing_depts = sewing_department_ids()

    logs_by_machine: dict[int, list] = defaultdict(list)
    qs = SewingLog.objects.filter(
        machin_id__in=all_machines, logged_at__date=on_date
    ).order_by("logged_at", "id")
    for log in qs:
        logs_by_machine[int(log.machin_id)].append(log)

    from mbm_automation.station_people import operator_pieces

    # bundle qty of every scan of the day (one batch query) so each
    # operator's own output on a machine can be counted from their scans
    qty_cache: dict[str, int] = {}
    try:
        qty_cache.update(
            bulk_qty_for_barcodes(
                [log.flag9 for mlogs in logs_by_machine.values() for log in mlogs]
            )
        )
    except Exception:
        pass

    machines: dict[str, list[dict]] = {}
    person_raw: dict[str, dict] = {}
    machine_raw: dict[str, dict] = {}
    sew_start_by_machine: dict[str, object] = {}

    for mid, mlogs in sorted(logs_by_machine.items()):
        # sewing start = first production evidence on the machine
        # (machine-run seconds in flag1, or a bundle scan in flag9)
        for log in mlogs:
            if _flag1_runtime(log) > 0 or not flag9_is_empty(getattr(log, "flag9", None)):
                sew_dt = _sewing_wall_datetime(log.logged_at)
                if sew_dt:
                    sew_start_by_machine[str(mid)] = sew_dt
                break
        by_user: dict[str, list] = defaultdict(list)
        order: list[str] = []
        for log in mlogs:
            uid = (log.machin_user or "").strip()
            if not uid:
                continue
            if uid not in by_user:
                order.append(uid)
            by_user[uid].append(log)

        rows: list[dict] = []
        for uid in order:
            profile = lookup_hr_profile(uid)
            dept = profile.get("hr_new_department_id") if profile else None
            if sewing_depts and dept not in sewing_depts:
                continue
            ulogs = by_user[uid]
            login_log = next((l for l in ulogs if _is_flag3_only_login_log(l)), None)
            first = login_log or ulogs[0]
            in_dt = _sewing_wall_datetime(first.logged_at)
            if not in_dt:
                continue
            in_display = _iso_to_local_ampm(first.logged_at.isoformat())

            still_in = on_date == today and int(ulogs[-1].flag3 or 0) != 0
            if still_in:
                out_display = "—"
                end_dt = _sewing_now_wall(now)
            else:
                last = ulogs[-1]
                end_dt = _sewing_wall_datetime(last.logged_at) or in_dt
                out_display = (
                    _iso_to_local_ampm(last.logged_at.isoformat())
                    if last.logged_at
                    else "—"
                )

            work = max(0, int((end_dt - in_dt).total_seconds()))
            # only sessions over 2 minutes count as a real shift
            if work <= 120:
                continue
            brk = _break_seconds(work, end_dt)
            name = (profile or {}).get("operator_name") or _operator_display_name(uid)
            designation = (profile or {}).get("operator_designation") or "—"
            pcs, pcs_by_hour = operator_pieces(
                [(l.logged_at, l.flag9) for l in ulogs],
                lambda f9: production_qty_for_flag9(f9, cache=qty_cache),
                _sewing_wall_datetime,
            )
            rows.append(
                {
                    "operator_id": uid,
                    "name": name,
                    "designation": designation,
                    "in_time": in_display,
                    "out_time": out_display,
                    "still_in": still_in,
                    # this operator's own output on this machine (their scans)
                    "pcs": pcs,
                    "pcs_by_hour": pcs_by_hour,
                    "working_seconds": work,
                    "working_display": _hm_display(work),
                    "actual_seconds": work - brk,
                    "actual_display": _hm_display(work - brk),
                }
            )
            # one entry per PERSON across machines: earliest in, latest out
            p = person_raw.setdefault(
                uid,
                {"name": name, "in_dt": in_dt, "end_dt": end_dt, "still_in": False, "machines": []},
            )
            p["in_dt"] = min(p["in_dt"], in_dt)
            p["end_dt"] = max(p["end_dt"], end_dt)
            p["still_in"] = p["still_in"] or still_in
            p["machines"].append(str(mid))
            # per MACHINE: first in to last out across its operators
            mrow = machine_raw.setdefault(
                str(mid), {"in_dt": in_dt, "end_dt": end_dt, "still_in": False}
            )
            mrow["in_dt"] = min(mrow["in_dt"], in_dt)
            mrow["end_dt"] = max(mrow["end_dt"], end_dt)
            mrow["still_in"] = mrow["still_in"] or still_in

        if rows:
            machines[str(mid)] = rows

    persons: dict[str, dict] = {}
    for uid, p in person_raw.items():
        work = max(0, int((p["end_dt"] - p["in_dt"]).total_seconds()))
        brk = _break_seconds(work, p["end_dt"])
        persons[uid] = {
            "name": p["name"],
            "machines": p["machines"],
            "still_in": p["still_in"],
            "working_seconds": work,
            "working_display": _hm_display(work),
            "actual_seconds": work - brk,
            "actual_display": _hm_display(work - brk),
        }

    # manual COUNT FROM overrides set by authorised users (default DB)
    from mbm_automation import manhour_override

    overrides = manhour_override.get_overrides(on_date)

    machine_hours: dict[str, dict] = {}
    for mid, m in machine_raw.items():
        # counting starts at 08:00 — a punch before 8 counts from 8, a
        # later punch counts from when that machine actually started —
        # unless an authorised user has manually overridden COUNT FROM.
        ov = overrides.get(int(mid))
        if ov is not None:
            start_dt = m["in_dt"].replace(hour=ov.hour, minute=ov.minute, second=0, microsecond=0)
        else:
            eight = m["in_dt"].replace(hour=8, minute=0, second=0, microsecond=0)
            start_dt = max(m["in_dt"], eight)
        work = max(0, int((m["end_dt"] - start_dt).total_seconds()))
        brk = _break_seconds(work, m["end_dt"])
        machine_hours[mid] = {
            "still_in": m["still_in"],
            "operators": [r["name"] for r in machines.get(mid, [])],
            "in_time": _ampm(m["in_dt"]),
            "count_from": _ampm(start_dt),
            "count_from_time": f"{start_dt.hour:02d}:{start_dt.minute:02d}",
            "count_from_overridden": ov is not None,
            "sewing_start": _ampm(sew_start_by_machine.get(mid)),
            "out_time": "—" if m["still_in"] else _ampm(m["end_dt"]),
            "break_seconds": brk,
            "break_display": _hm_display(brk),
            "working_seconds": work,
            "working_display": _hm_display(work),
            "actual_seconds": work - brk,
            "actual_display": _hm_display(work - brk),
        }

    # line totals are MACHINE based so every surface (heatmap summary,
    # efficiency gauge, day efficiency report) shows the same man hours
    m_work = sum(v["working_seconds"] for v in machine_hours.values())
    m_actual = sum(v["actual_seconds"] for v in machine_hours.values())
    totals = {
        "staff": len(persons),
        "machines": len(machine_hours),
        "working_seconds": m_work,
        "working_display": _hm_display(m_work),
        "break_seconds": m_work - m_actual,
        "break_display": _hm_display(m_work - m_actual),
        "actual_seconds": m_actual,
        "actual_display": _hm_display(m_actual),
    }
    result = (machines, totals, persons, machine_hours)
    if len(_STAFF_CACHE) > 40:
        _STAFF_CACHE.clear()
    _STAFF_CACHE[cache_key] = (_time.time(), result)
    return result


class FloorOverviewStaffView(APIView):
    """GET /api/automation/floor_overview_staff/[?date=YYYY-MM-DD]

    Per-machine staff punch times for the live dashboard heatmap. Every
    machin_user who logged into a machine that day gets a row — so two
    operators on the same machine show up as two entries:

    - only staff whose HR department is SEWING (hr_department_new via
      new_department_id); others — QC, IE, mechanics — are left out
    - in_time  = first clean login punch (flag3=1, every other flag 0),
                 falling back to the user's first scan of the day
    - out_time = the user's last row when they have logged out (latest
                 flag3=0) or the date is in the past; "—" while still in
    - working  = out (or now) − in; actual = working − 1h lunch break
    - sessions of 2 minutes or less are skipped (misread cards)

    totals = line-wide sums: staff count, working, break (1h per staff,
    clamped to that person's working time) and actual working hours.
    """

    def get(self, request):
        on_date = _parse_on_date(request.query_params.get("date"))
        machines, totals, _persons, machine_hours = staff_punch_summary(on_date)
        from mbm_automation.manhour_override import can_edit

        return Response(
            {
                "date": on_date.isoformat(),
                "break_per_staff_seconds": STAFF_BREAK_SECONDS,
                "machines": machines,
                "machine_hours": machine_hours,
                "totals": totals,
                "can_edit_count_from": can_edit(request.user),
            }
        )


# HR + skill-matrix lookups for a whole line are slow over the ERP link and
# change rarely — the assembled answer is cached per unit + date + layouts.
_PEOPLE_CACHE: dict[tuple, tuple[float, dict]] = {}
_PEOPLE_CACHE_TTL_SECONDS = 60.0


class FloorOverviewPeopleView(APIView):
    """GET /api/automation/floor_overview_people/?date=&plans=FLOOR:LINE:OBM[,…]&each=…

    For the line layouts the dashboard lists its machines by (``plans`` =
    ``line_station_plans`` of floor_overview): per station the employee the
    Operation Bulletin ASSIGNS to its process and everyone WORKING on its
    machine today — each with photo, card no. and whether they have the
    skill for the process. Machines outside the layout list their people
    with the station the bulletin assigns them to. Unit-scoped: only lines
    of the active unit and bulletins it may see are answered.

    ``each`` (same form as ``plans``) asks for the same answer of every
    layout on its own, under ``by_plan["FLOOR:LINE:OBM"]`` — for the list of
    the line's machines, where every machine stands in the layout of the
    style it is sewing.
    """

    def get(self, request):
        import time as _time

        from line_planner import erp_bulletin, erp_data
        from mbm_automation import machine_efficiency as _me
        from mbm_automation import station_people
        from mbm_automation.hr_lookup import lookup_hr_profile_by_associate
        from mbm_automation.skill_matrix import lookup_skill_profile, match_slot

        on_date = _parse_on_date(request.query_params.get("date"))
        own_lines = {(int(f), int(ln)) for f, ln in unit_line_keys()}

        def asked(name: str) -> list[tuple[int, int, int]]:
            out: list[tuple[int, int, int]] = []
            for part in str(request.query_params.get(name) or "").split(","):
                bits = part.strip().split(":")
                try:
                    floor, line_no, obm_id = (int(b) for b in bits)
                except ValueError:
                    continue
                if (floor, line_no) in own_lines and (floor, line_no, obm_id) not in out:
                    out.append((floor, line_no, obm_id))
            return out

        wanted = asked("plans")
        each = asked("each")[:12]

        try:
            staff = staff_punch_summary(on_date)[0]
        except Exception:
            staff = {}
        # who is punched where is part of the key: when someone takes over a
        # machine the answer is rebuilt at once (HR / skill lookups are cached)
        punched = tuple(
            sorted((str(mid), str(r.get("operator_id"))) for mid, rows in staff.items() for r in rows)
        )
        cache_key = (current_unit_id() or 0, on_date.isoformat(), tuple(wanted), tuple(each), punched)
        hit = _PEOPLE_CACHE.get(cache_key)
        if hit and (_time.time() - hit[0]) < _PEOPLE_CACHE_TTL_SECONDS:
            return Response(hit[1])

        index = _me.build_index(
            _me.load_layout_rows({(f, ln) for f, ln, _ in [*wanted, *each]}, on_date)
        )
        row_employees: dict[int, dict] = {}

        def plans_of(keys) -> list[dict]:
            plans = []
            for floor, line_no, obm_id in keys:
                entry = next(
                    (e for (f, ln, _s), e in index.items()
                     if (f, ln) == (floor, line_no) and e["obm_id"] == obm_id),
                    None,
                )
                if entry is None:
                    continue
                plans.append({"floor": floor, "line": line_no, "obm_id": obm_id,
                              "style": entry["style_no"], "stations": entry["slots"]})
                if obm_id not in row_employees:
                    try:
                        ok = erp_data.get_style(obm_id)  # the active unit's bulletin only
                        row_employees[obm_id] = erp_bulletin.row_employees(obm_id) if ok else {}
                    except Exception:
                        row_employees[obm_id] = {}
            return plans

        def build(plans: list[dict]) -> dict:
            return station_people.build(
                plans=plans,
                row_employees=row_employees,
                staff=staff,
                hr_for_uid=lookup_hr_profile,
                hr_for_associate=lookup_hr_profile_by_associate,
                skill_profile=lookup_skill_profile,
                match=match_slot,
            )

        payload = build(plans_of(wanted))
        if each:
            payload["by_plan"] = {
                f"{p['floor']}:{p['line']}:{p['obm_id']}": build([p]) for p in plans_of(each)
            }
        payload["date"] = on_date.isoformat()
        if len(_PEOPLE_CACHE) > 40:
            _PEOPLE_CACHE.clear()
        _PEOPLE_CACHE[cache_key] = (_time.time(), payload)
        return Response(payload)


class ManHourCountFromView(APIView):
    """POST /api/automation/manhour/count_from/

    Body: ``{date, machin_no, count_from}`` where count_from is 'HH:MM' (24h) or
    empty/null to clear the override. Only members of the ``manhour_editor``
    group (plus superusers) may edit; everyone else gets 403. Overriding COUNT
    FROM recomputes that machine's Working Hour and Man Hour.
    """

    def post(self, request):
        from rest_framework import status as drf_status

        from mbm_automation import manhour_override

        if not manhour_override.can_edit(request.user):
            return Response(
                {"detail": "You do not have access to edit COUNT FROM."},
                status=drf_status.HTTP_403_FORBIDDEN,
            )

        d = request.data or {}
        on_date = _parse_on_date(d.get("date"))
        machin_no = d.get("machin_no")
        try:
            machin_no = int(machin_no)
        except (TypeError, ValueError):
            return Response({"detail": "machin_no is required."}, status=400)

        if not LineLayout.objects.filter(machin_no=machin_no).exists():
            return Response({"detail": "Machine not found in this unit."}, status=404)

        count_from = d.get("count_from")
        if count_from not in (None, "") and manhour_override._parse_hhmm(count_from) is None:
            return Response({"detail": "count_from must be HH:MM (24h)."}, status=400)

        saved = manhour_override.set_override(
            on_date, machin_no, count_from, user=request.user, note=(d.get("note") or None)
        )
        # the day's summary is cached ~30s — drop it so the new man hours show
        _STAFF_CACHE.pop(_staff_cache_key(on_date), None)

        machines, totals, _persons, machine_hours = staff_punch_summary(on_date)
        return Response(
            {
                "date": on_date.isoformat(),
                "saved": saved,
                "row": machine_hours.get(str(machin_no)),
                "totals": totals,
            }
        )
