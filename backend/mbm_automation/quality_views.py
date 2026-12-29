"""Quality monitoring APIs — scan bundle barcode, record defect / reject per part.

GET  /api/automation/quality/bundle/?barcode=...
     Bundle header (style / order / po / size) + one entry per PART of the
     bundle (sibling cut slips share bcss_id + bcm_id), each with its own
     barcode and current defect / reject / pass from machin_production_count.

POST /api/automation/quality/check/   {barcode, defect, reject[, mode]}
     barcode is the PART's slip barcode; updates machin_production_count
     defect / reject bundle_id-wise (insert when the part was never scanned).
"""

from __future__ import annotations

import logging

from django.db import connections
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from core.units import current_unit_id, line_allowed
from mbm_automation.bundle_barcode import lookup_bundle_by_barcode

logger = logging.getLogger(__name__)

_OTHER_UNIT = {"found": False, "detail": "This bundle belongs to another unit."}


def _outside_unit(lines) -> bool:
    """Unit-wise separation: True when the bundle was scanned at stations and
    none of those lines belongs to the active unit."""
    if current_unit_id() is None:
        return False
    seen = {int(l or 0) for l in lines} - {0}
    return bool(seen) and not any(line_allowed(l) for l in seen)

def _sibling_parts(barcode: str) -> list[dict]:
    """All parts of the scanned bundle: [{barcode, part_name}, ...].

    Two indexed lookups instead of a self-join on the 10M-row
    bundle_cut_slips table (barcode index, then idx_bcs_bcss_bcm).
    """
    try:
        with connections["mbm_automation"].cursor() as cursor:
            cursor.execute(
                "SELECT bcss_id, bcm_id FROM mbm_production.bundle_cut_slips "
                "WHERE barcode = %s LIMIT 1",
                [barcode],
            )
            row = cursor.fetchone()
            if not row:
                return []
            cursor.execute(
                "SELECT barcode, part FROM mbm_production.bundle_cut_slips "
                "WHERE bcss_id = %s AND bcm_id = %s ORDER BY id ASC",
                [row[0], row[1]],
            )
            return [
                {"barcode": str(r[0]), "part_name": (r[1] or "").strip() or "—"}
                for r in cursor.fetchall()
            ]
    except Exception:
        return []


def _count_rows(barcode: str) -> list[dict]:
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT machin_id, floor, line, date, bundle_qty, defect, reject, "
            "part_no, qc_checked "
            "FROM machin_production_count WHERE bundle_id = %s",
            [barcode],
        )
        cols = [d[0] for d in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _count_rows_many(barcodes: list[str]) -> dict[str, list[dict]]:
    """One query for all parts' count rows (keeps latency low over the
    remote-DB link), keyed by bundle_id."""
    result: dict[str, list[dict]] = {b: [] for b in barcodes}
    if not barcodes:
        return result
    marks = ", ".join(["%s"] * len(barcodes))
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT bundle_id, machin_id, floor, line, date, bundle_qty, defect, "
            f"reject, part_no, qc_checked FROM machin_production_count WHERE bundle_id IN ({marks})",
            barcodes,
        )
        cols = [d[0] for d in cursor.description]
        for row in cursor.fetchall():
            r = dict(zip(cols, row))
            result.setdefault(str(r.pop("bundle_id")), []).append(r)
    return result


def _part_summary(
    part_barcode: str, part_name: str, qty: int, rows: list[dict] | None = None
) -> dict:
    if rows is None:
        rows = _count_rows(part_barcode)
    defect = sum(int(r["defect"] or 0) for r in rows)
    reject = sum(int(r["reject"] or 0) for r in rows)
    real_scans = [r for r in rows if int(r["machin_id"] or 0) > 0]
    return {
        "barcode": part_barcode,
        "part_name": part_name,
        "qty": qty,
        "defect": defect,
        "reject": reject,
        "pass_qty": max(0, qty - defect - reject),
        # Part is QC-able only when it already exists in machin_production_count.
        "scanned": bool(rows),
        "checked": any(int(r.get("qc_checked") or 0) for r in rows),
        "stations": [
            {
                "machin_id": r["machin_id"],
                "floor": r["floor"],
                "line": r["line"],
                "date": r["date"].isoformat() if r["date"] else None,
            }
            for r in real_scans
        ],
    }


def _attach_scanners(part_list: list[dict], style_no) -> None:
    """Add ``operators`` to every part: who scanned it at the stations — name,
    card no. and photo from HR, the machine and time of the scan, and the
    process the saved line layout of the bundle's style gives that machine.

    The part's stations (machine + date, from the production count) narrow the
    sewing-log read to its indexed machine + time range. Never raises: on any
    failure the parts keep their plain ``stations``.
    """
    for part in part_list:
        part["operators"] = []
    try:
        from datetime import datetime, time, timedelta

        from mbm_automation import machine_efficiency as me
        from mbm_automation import part_scanners
        from mbm_automation.hr_lookup import lookup_hr_profile
        from mbm_automation.models import SewingLog
        from mbm_automation.sewing_analysis import _aware, _sewing_wall_datetime

        machines, days = set(), set()
        for part in part_list:
            for st in part.get("stations") or []:
                machines.add(int(st["machin_id"]))
                if st.get("date"):
                    days.add(datetime.fromisoformat(st["date"]).date())
        if not machines:
            return

        scans: dict[str, list[tuple]] = {}
        qs = SewingLog.objects.filter(
            machin_id__in=sorted(machines),
            flag9__in=[p["barcode"] for p in part_list],
        )
        if days:  # a day either side: the log is in UTC, the count date is the factory's
            qs = qs.filter(
                logged_at__gte=_aware(datetime.combine(min(days) - timedelta(days=1), time.min)),
                logged_at__lt=_aware(datetime.combine(max(days) + timedelta(days=2), time.min)),
            )
        for mid, uid, logged_at, flag9 in qs.values_list("machin_id", "machin_user", "logged_at", "flag9"):
            scans.setdefault(str(flag9), []).append((mid, uid, logged_at))

        wanted = me.style_key(style_no)
        indexes: dict[tuple, dict] = {}

        def process_for(mid, floor, line, day):
            try:
                line_key = (int(floor or 0), int(line or 0))
            except (TypeError, ValueError):
                return None
            if not wanted or not line_key[1] or not day:
                return None
            ck = (line_key, str(day))
            if ck not in indexes:
                indexes[ck] = me.build_index(me.load_layout_rows([line_key], day))
            entry = indexes[ck].get((*line_key, me.resolve(indexes[ck], line_key, wanted)[0]))
            slot = (entry or {}).get("machines", {}).get(int(mid))
            if not slot:
                return None
            return {
                "station_no": slot.get("station_no"),
                "names": [o["name"] for o in slot.get("operations") or [] if o.get("name")],
                "smv": slot.get("smv"),
            }

        for part in part_list:
            stations = [
                {**st, "date": datetime.fromisoformat(st["date"]).date() if st.get("date") else None}
                for st in part.get("stations") or []
            ]
            part["operators"] = part_scanners.build(
                stations,
                scans.get(str(part["barcode"]), []),
                hr_for_uid=lookup_hr_profile,
                process_for=process_for,
                wall=_sewing_wall_datetime,
            )
    except Exception:
        logger.exception("quality bundle: could not resolve who scanned the parts")


def _attach_marked(part_list: list[dict]) -> None:
    """Add ``marked_defects`` to every operator of every part: the defect pcs
    QC has already put against that person on that part. Never raises."""
    try:
        from mbm_automation import qc_defect_operator as qdo

        barcodes = [str(p["barcode"]) for p in part_list if p.get("operators")]
        if not barcodes or not qdo.ready():
            return
        marks = ", ".join(["%s"] * len(barcodes))
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT qrcode, machin_id, operator_id, COALESCE(SUM(diffect_qty), 0) "
                f"FROM hour_quality_diffect WHERE qrcode IN ({marks}) "
                "AND operator_id IS NOT NULL GROUP BY qrcode, machin_id, operator_id",
                barcodes,
            )
            done = {(str(r[0]), int(r[1] or 0), str(r[2])): int(r[3] or 0) for r in cursor.fetchall()}
        for part in part_list:
            for o in part.get("operators") or []:
                key = (str(part["barcode"]), int(o.get("machin_id") or 0), str(o.get("operator_id") or ""))
                o["marked_defects"] = done.get(key, 0)
    except Exception:
        logger.exception("quality bundle: could not read the defects marked per operator")


def _defect_operators(defects: list, style_no) -> dict[str, dict]:
    """Part barcode → the operator QC tapped for that part's defects, checked
    against the people who really scanned the part (machine + card), with the
    station and process of the line layout. Empty when nobody was tapped or
    the defect rows cannot hold the operator yet. Never raises."""
    try:
        from mbm_automation import qc_defect_operator as qdo
        from mbm_automation.models import LineLayout

        asked = qdo.wanted(defects)
        if not asked or not qdo.ready():
            return {}
        rows = _count_rows_many(sorted(asked))
        if _outside_unit(r.get("line") for lst in rows.values() for r in lst):
            return {}
        part_list = [_part_summary(b, "", 0, rows=rows.get(b, [])) for b in asked]
        _attach_scanners(part_list, style_no)
        picked = qdo.match(asked, {str(p["barcode"]): p["operators"] for p in part_list})
        if picked:
            codes = dict(
                LineLayout.objects.filter(
                    machin_no__in={w["machin_id"] for w in picked.values()}
                ).values_list("machin_no", "machin_name")
            )
            for who in picked.values():
                who["machin_code"] = (codes.get(who["machin_id"]) or "")[:50] or None
        return picked
    except Exception:
        logger.exception("quality check: could not resolve the tapped operators")
        return {}


def _prev_pass_many(barcodes: list[str]) -> dict[str, int]:
    """Cumulative QC pass already saved TODAY for each PART barcode
    (day_qc_diffect.bundle_id). Rows written by one save share
    bundle_id + created_at (one row per defect type), so group per save
    first (MAX) and sum the per-save passes."""
    from zoneinfo import ZoneInfo

    from django.utils import timezone as _tz

    result = {b: 0 for b in barcodes}
    if not barcodes:
        return result
    today = _tz.now().astimezone(ZoneInfo("Asia/Dhaka")).date()
    try:
        marks = ", ".join(["%s"] * len(barcodes))
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT bundle_id, COALESCE(SUM(p), 0) FROM ("
                "SELECT bundle_id, created_at, MAX(pass_qty) AS p FROM day_qc_diffect "
                f"WHERE date = %s AND bundle_id IN ({marks}) "
                "GROUP BY bundle_id, created_at) t GROUP BY bundle_id",
                [today, *barcodes],
            )
            for bid, p in cursor.fetchall():
                result[str(bid)] = int(p or 0)
    except Exception:
        pass
    return result


def _group_total_pass(bundle: dict, barcode: str | None = None) -> int:
    """Pass already recorded today for THIS physical bundle: new rows are
    keyed by bcss_id (bundle_id stays NULL), legacy rows by the part
    barcodes — both are counted, per save (GROUP BY created_at)."""
    from zoneinfo import ZoneInfo

    from django.utils import timezone as _tz

    key = str(barcode or bundle.get("barcode") or "")
    bcss = bundle.get("bcss_id") or 0
    sibs = _sibling_parts(key) if key else []
    bcs = [p["barcode"] for p in sibs] or ([key] if key else [])
    if not bcs and not bcss:
        return 0
    today = _tz.now().astimezone(ZoneInfo("Asia/Dhaka")).date()
    try:
        marks = ", ".join(["%s"] * len(bcs)) or "''"
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(SUM(p), 0) FROM ("
                "SELECT created_at, MAX(pass_qty) AS p FROM day_qc_diffect "
                f"WHERE date = %s AND (bcss_id = %s OR bundle_id IN ({marks})) "
                "GROUP BY created_at) t",
                [today, bcss, *bcs],
            )
            return int(cursor.fetchone()[0] or 0)
    except Exception:
        return 0


def _bundle_net_defect_reject(bundle: dict, barcode: str | None = None) -> tuple[int, int]:
    """CURRENT defect / reject of the physical bundle from day_qc_diffect,
    summed per bcss_id (legacy per-part rows counted by their barcodes):
    defect = SUM(defect_qty) - SUM(diffect_to_pass), reject likewise."""
    key = str(barcode or bundle.get("barcode") or "")
    bcss = bundle.get("bcss_id") or 0
    sibs = _sibling_parts(key) if key else []
    bcs = [p["barcode"] for p in sibs] or ([key] if key else [])
    if not bcs and not bcss:
        return 0, 0
    try:
        marks = ", ".join(["%s"] * len(bcs)) or "''"
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT COALESCE(SUM(defect_qty),0) - COALESCE(SUM(diffect_to_pass),0), "
                "COALESCE(SUM(reject_qty),0) - COALESCE(SUM(reject_to_pass),0) "
                f"FROM day_qc_diffect WHERE (bcss_id = %s OR bundle_id IN ({marks}))",
                [bcss, *bcs],
            )
            d, r = cursor.fetchone()
            return max(0, int(d or 0)), max(0, int(r or 0))
    except Exception:
        return 0, 0


class QualityBundleView(APIView):
    """GET quality/bundle/?barcode= — header + per-part QC state."""

    def get(self, request):
        barcode = (request.query_params.get("barcode") or "").strip()
        if not barcode:
            return Response({"detail": "barcode is required."}, status=400)

        bundle = lookup_bundle_by_barcode(barcode)
        if not bundle:
            return Response(
                {"found": False, "barcode": barcode, "detail": "Bundle not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        qty = int(bundle.get("qty") or 0)
        parts = _sibling_parts(barcode) or [
            {"barcode": barcode, "part_name": bundle.get("part_name") or "—"}
        ]
        rows_by_barcode = _count_rows_many([p["barcode"] for p in parts])
        if _outside_unit(r.get("line") for lst in rows_by_barcode.values() for r in lst):
            return Response(
                {**_OTHER_UNIT, "barcode": barcode}, status=status.HTTP_404_NOT_FOUND
            )
        # Pass is bundle-level now (one day_qc row per save, keyed by
        # bcss_id; legacy per-part rows still counted inside the helper).
        bundle_pass = _group_total_pass(bundle, barcode)
        # Defect / reject shown from day_qc_diffect per bcss_id (net:
        # found - repaired) — machin_production_count is no longer the source.
        bundle_defect, bundle_reject = _bundle_net_defect_reject(bundle, barcode)
        part_list = []
        for p in parts:
            summary = _part_summary(
                p["barcode"], p["part_name"], qty,
                rows=rows_by_barcode.get(p["barcode"], []),
            )
            summary["total_pass"] = bundle_pass
            part_list.append(summary)
        _attach_scanners(part_list, bundle.get("stl_no"))
        _attach_marked(part_list)

        # Today's QC history for the whole bundle (so defects stay visible
        # after a repair brings the live counter back to 0): found/repaired/
        # reject totals + defect types per part from day_qc/hour_quality.
        today_hist = {"found": 0, "repaired": 0, "reject": 0, "reject_repaired": 0, "types": []}
        try:
            from zoneinfo import ZoneInfo

            from django.utils import timezone as _tz

            today = _tz.now().astimezone(ZoneInfo("Asia/Dhaka")).date()
            bcs = [p["barcode"] for p in parts]
            marks = ", ".join(["%s"] * len(bcs))
            with connections["default"].cursor() as cursor:
                # one save writes the SAME garment count to every selected
                # part, so the bundle's figure is the MAX of per-part sums
                # (a plain sum would count one garment once per part)
                cursor.execute(
                    f"SELECT COALESCE(MAX(f),0), COALESCE(MAX(rp),0), "
                    f"COALESCE(MAX(rj),0), COALESCE(MAX(rjp),0) FROM ("
                    f"SELECT COALESCE(bcss_id, bundle_id) grp, SUM(defect_qty) f, "
                    f"SUM(diffect_to_pass) rp, SUM(reject_qty) rj, SUM(reject_to_pass) rjp "
                    f"FROM day_qc_diffect WHERE date=%s AND "
                    f"(bcss_id = %s OR bundle_id IN ({marks})) "
                    f"GROUP BY COALESCE(bcss_id, bundle_id)) t",
                    [today, bundle.get("bcss_id") or 0, *bcs],
                )
                f, rp, rj, rjp = cursor.fetchone()
                today_hist.update(
                    found=int(f or 0), repaired=int(rp or 0),
                    reject=int(rj or 0), reject_repaired=int(rjp or 0),
                )
                cursor.execute(
                    f"SELECT COALESCE(h.qrcode, d.bundle_id), h.diffect_name, "
                    f"COALESCE(SUM(h.diffect_qty),0) "
                    f"FROM hour_quality_diffect h "
                    f"JOIN day_qc_diffect d ON d.id = h.day_qc_diffect_id "
                    f"WHERE d.date=%s AND (d.bcss_id = %s OR d.bundle_id IN ({marks})) "
                    f"AND h.diffect_qty > 0 AND h.diffect_name IS NOT NULL "
                    f"GROUP BY 1, h.diffect_name ORDER BY 3 DESC",
                    [today, bundle.get("bcss_id") or 0, *bcs],
                )
                name_by_bc = {str(pp["barcode"]): pp["part_name"] for pp in parts}
                today_hist["types"] = [
                    {"part": name_by_bc.get(str(r[0] or ""), str(r[0] or "—")),
                     "name": r[1], "qty": int(r[2])}
                    for r in cursor.fetchall()
                ]
        except Exception:
            pass

        return Response(
            {
                "found": True,
                "barcode": barcode,
                "style": bundle.get("stl_no"),
                "order_no": bundle.get("order_no"),
                "po_no": bundle.get("po_no"),
                "size_no": bundle.get("size_no"),
                "bundle_no": bundle.get("bundle_no"),
                "bcss_id": bundle.get("bcss_id"),
                "start_ply": bundle.get("start_ply"),
                "end_ply": bundle.get("end_ply"),
                "qty": qty,
                "total_pass": bundle_pass,
                "defect": bundle_defect,
                "reject": bundle_reject,
                "parts": part_list,
                "today": today_hist,
            }
        )


class QualityCheckView(APIView):
    """POST quality/check/ — record defect/reject for ONE part (its slip barcode).

    mode "add" (default) increments; "set" overwrites. When the part has no
    machin_production_count row yet (never scanned at a station), a QC row is
    inserted with machin_id = 0.
    """

    def post(self, request):
        barcode = str(request.data.get("barcode") or "").strip()
        if not barcode:
            return Response({"detail": "barcode is required."}, status=400)
        try:
            defect = max(0, int(request.data.get("defect") or 0))
            reject = max(0, int(request.data.get("reject") or 0))
        except (TypeError, ValueError):
            return Response({"detail": "defect / reject must be numbers."}, status=400)
        mode = str(request.data.get("mode") or "add").strip().lower()

        bundle = lookup_bundle_by_barcode(barcode)
        if not bundle:
            return Response(
                {"found": False, "detail": "Bundle part not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        qty = int(bundle.get("qty") or 0)
        part_name = (bundle.get("part_name") or "").strip()
        rows = _count_rows(barcode)
        if _outside_unit(r.get("line") for r in rows):
            return Response(_OTHER_UNIT, status=status.HTTP_404_NOT_FOUND)
        if not rows:
            # Part never scanned at a station — create a QC-only row
            # (machin_id=0) so every part of the bundle can be checked and
            # saved under its OWN barcode. Floor/line borrowed from any
            # scanned sibling part of the same bundle.
            sib_floor = sib_line = 0
            try:
                sibs = _sibling_parts(barcode)
                sib_rows = _count_rows_many([p["barcode"] for p in sibs]) if sibs else {}
                for rr in (r for lst in sib_rows.values() for r in lst):
                    if int(rr.get("machin_id") or 0) > 0:
                        sib_floor = int(rr.get("floor") or 0)
                        sib_line = int(rr.get("line") or 0)
                        break
            except Exception:
                pass
            if _outside_unit([sib_line]):
                return Response(_OTHER_UNIT, status=status.HTTP_404_NOT_FOUND)
            from django.utils import timezone as _qtz

            with connections["default"].cursor() as cursor:
                cursor.execute(
                    "INSERT INTO machin_production_count "
                    "(floor, line, date, style, bundle_qty, defect, reject, "
                    "machin_id, bundle_id, po_no, `order`, size, part_no, qc_checked) "
                    "VALUES (%s, %s, %s, %s, %s, 0, 0, 0, %s, %s, %s, %s, %s, 0)",
                    [
                        sib_floor,
                        sib_line,
                        _qtz.localdate(),
                        str(bundle.get("stl_no") or "")[:100],
                        qty,
                        barcode,
                        str(bundle.get("po_no") or "")[:100] or "",
                        str(bundle.get("order_no") or "")[:100] or "",
                        str(bundle.get("size_no") or "")[:50] or "",
                        part_name[:100] or "",
                    ],
                )
            rows = _count_rows(barcode)
        # CURRENT defect/reject from day_qc_diffect per bcss_id (net) — the
        # same source the screen shows; machin_production_count no longer
        # drives the counters.
        current_defect, current_reject = _bundle_net_defect_reject(bundle, barcode)
        new_defect = defect if mode == "set" else current_defect + defect
        new_reject = reject if mode == "set" else current_reject + reject
        # Once the group's total pass reaches the bundle qty, no further
        # defect / reject can be recorded.
        total_pass = _group_total_pass(bundle, barcode)
        remaining = max(0, qty - total_pass)
        # Partial check: pieces inspected in THIS save (default = all
        # remaining). check_qty=0 is VALID — a type-only save from a part
        # that does not carry the garment counts ("or" would turn 0 into
        # remaining and double-count the bundle).
        raw_check = request.data.get("check_qty")
        try:
            check_qty = remaining if raw_check in (None, "") else int(raw_check)
        except (TypeError, ValueError):
            return Response({"detail": "check_qty must be a number."}, status=400)
        check_qty = max(0, min(check_qty, remaining))
        if total_pass >= qty and (
            new_defect > current_defect or new_reject > current_reject
        ):
            return Response({"detail": "Already total qty was pass"}, status=400)
        if new_defect + new_reject > qty:
            return Response(
                {
                    "detail": (
                        f"defect + reject ({new_defect + new_reject}) cannot exceed "
                        f"part qty ({qty})."
                    )
                },
                status=400,
            )
        inc_defect = max(0, new_defect - current_defect)
        inc_reject = max(0, new_reject - current_reject)
        # A repaired piece passes only when it is RE-CHECKED in this save:
        # the defect/reject decrease can never exceed the pcs checked now
        # (repairing 3 while checking 1 left 2 garments in limbo).
        repair_total = max(0, current_defect - new_defect) + max(0, current_reject - new_reject)
        if repair_total > check_qty:
            return Response(
                {
                    "detail": (
                        f"repair ({repair_total}) cannot exceed QC check qty "
                        f"({check_qty}) — a repaired piece must be re-checked to pass."
                    )
                },
                status=400,
            )
        if inc_defect + inc_reject > check_qty:
            return Response(
                {
                    "detail": (
                        f"new defect + reject ({inc_defect + inc_reject}) cannot exceed "
                        f"QC check qty ({check_qty})."
                    )
                },
                status=400,
            )

        # A part scanned on several machines has SEVERAL rows for the same
        # barcode, and the summary SUMS them — so the value must live on ONE
        # row (the latest), never be written to every row (3 on 4 rows showed
        # as 12).
        with connections["default"].cursor() as cursor:
            if mode == "set":
                cursor.execute(
                    "UPDATE machin_production_count "
                    "SET defect=0, reject=0, qc_checked=1 WHERE bundle_id=%s",
                    [barcode],
                )
                cursor.execute(
                    "UPDATE machin_production_count "
                    "SET defect=%s, reject=%s "
                    "WHERE bundle_id=%s ORDER BY date DESC LIMIT 1",
                    [defect, reject, barcode],
                )
            else:
                cursor.execute(
                    "UPDATE machin_production_count SET qc_checked=1 WHERE bundle_id=%s",
                    [barcode],
                )
                cursor.execute(
                    "UPDATE machin_production_count "
                    "SET defect = defect + %s, reject = reject + %s "
                    "WHERE bundle_id=%s ORDER BY date DESC LIMIT 1",
                    [defect, reject, barcode],
                )

        # Day-wise QC record with the selected defect types.
        # pass = in - defect - reject - (pass already saved today for this
        # date/style/order/po/color/size group) → only the NEW pass is stored.
        # pass this save = pieces checked now - NEW defects - NEW rejects,
        # capped at bundle qty - (total pass + defect + reject): pieces still
        # defective (unrepaired) or rejected can not pass. Repaired pieces
        # come back through a later re-check save.
        pass_to_save = max(
            0,
            min(
                remaining,
                check_qty - inc_defect - inc_reject,
                qty - total_pass - new_defect - new_reject,
            ),
        )
        # Increases land in the defect/reject columns; ONLY decreases (pcs
        # repaired back to pass) are recorded in the *_to_pass columns.
        defect_to_pass = max(0, current_defect - new_defect)
        reject_to_pass = max(0, current_reject - new_reject)
        defects_in = request.data.get("defects") or []
        if not isinstance(defects_in, list):
            defects_in = []
        # the person QC tapped on a part → kept with that part's defect rows
        from mbm_automation import qc_defect_operator as qdo

        asked_operators = qdo.wanted(defects_in)
        operators = _defect_operators(defects_in, bundle.get("stl_no")) if asked_operators else {}
        qc_saved = _save_day_qc_diffect(
            barcode=barcode,
            bundle=bundle,
            rows=rows,
            qty=qty,
            total_defect=new_defect,
            total_reject=new_reject,
            defects=defects_in,
            operators=operators,
            prev_defect=current_defect,
            prev_reject=current_reject,
            pass_qty=pass_to_save,
            defect_to_pass=defect_to_pass,
            reject_to_pass=reject_to_pass,
            # QC check = pieces inspected in this save
            qc_check=check_qty,
        )

        # Push updated summaries to every machine/date this bundle touched.
        from mbm_automation.board_notify import notify_sewing_board
        from mbm_automation.production_summary import publish_machine_summary

        seen = set()
        for r in rows:
            mid = int(r["machin_id"] or 0)
            if mid > 0 and (mid, r["date"]) not in seen:
                seen.add((mid, r["date"]))
                publish_machine_summary(mid, r["date"])

        # Always ping boards even when no machin_id rows were touched.
        notify_sewing_board(reason="quality_check")

        return Response(
            {
                "message": "Saved",
                **_part_summary(barcode, part_name or "—", qty),
                "pass_qty": pass_to_save,
                "check_qty": check_qty,
                "qc_saved": bool(qc_saved),
                **({"warning": "QC history row could not be saved — please re-save."} if not qc_saved else {}),
                "total_pass": total_pass + pass_to_save,
                "diffect_to_pass": defect_to_pass,
                "reject_to_pass": reject_to_pass,
                # parts whose defects were saved against the tapped operator
                "operator_marked": len(operators) if qc_saved else 0,
                **(
                    {
                        "operator_warning": (
                            "The defect was saved, but not against the selected operator"
                            + (
                                " — run: python manage.py add_qc_defect_operator_columns"
                                if not qdo.ready()
                                else " — that person did not scan this part."
                            )
                        )
                    }
                    if len(asked_operators) > len(operators)
                    else {}
                ),
            }
        )


class QualityDefectTypesView(APIView):
    """GET quality/defect_types/ — defect list from qc_diffect (sl, code, name)."""

    def get(self, request):
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT sl, defect_code, defect_name FROM qc_diffect ORDER BY sl"
            )
            rows = [
                {"sl": int(r[0]), "defect_code": r[1], "defect_name": r[2]}
                for r in cursor.fetchall()
            ]
        return Response({"defects": rows})


def _save_day_qc_diffect(
    *,
    barcode: str,
    bundle: dict,
    rows: list[dict],
    qty: int,
    total_defect: int,
    total_reject: int,
    defects: list[dict],
    operators: dict[str, dict] | None = None,
    prev_defect: int = 0,
    prev_reject: int = 0,
    pass_qty: int | None = None,
    defect_to_pass: int = 0,
    reject_to_pass: int = 0,
    qc_check: int | None = None,
) -> bool:
    """One day_qc_diffect row per selected defect type (or a single summary
    row when no type was selected). Best effort — never blocks the QC save.

    ``operators`` — part barcode → the operator QC tapped for that part (see
    ``_defect_operators``): stored with the part's defect-type rows. When the
    whole save is against one person, they are the save's own machine /
    operator as well."""
    try:
        from zoneinfo import ZoneInfo

        from django.utils import timezone as _tz

        factory_tz = ZoneInfo("Asia/Dhaka")

        floor = line = 0
        machin_id = None
        for r in rows:
            if int(r.get("machin_id") or 0) > 0:
                floor = int(r.get("floor") or 0)
                line = int(r.get("line") or 0)
                machin_id = int(r.get("machin_id"))
                break
        if machin_id is None and rows:
            floor = int(rows[0].get("floor") or 0)
            line = int(rows[0].get("line") or 0)
        if not floor and not line:
            # Part never scanned at a station: attribute the QC record to the
            # layout's line when the factory runs a single line, so line
            # reports and dashboard totals stay identical.
            try:
                from mbm_automation.unit_lines import unit_line_keys

                lines = unit_line_keys()
                if len(lines) == 1:
                    floor, line = int(lines[0][0] or 0), int(lines[0][1] or 0)
            except Exception:
                pass
        machin_code = ""
        operator_id = ""
        if machin_id:
            try:
                from mbm_automation.models import LineLayout
                from mbm_automation.sewing_analysis import resolve_active_machin_user

                lrow = LineLayout.objects.filter(machin_no=machin_id).first()
                machin_code = (lrow.machin_name or "") if lrow else ""
                operator_id = resolve_active_machin_user(machin_id, _tz.now().astimezone(factory_tz).date()) or ""
            except Exception:
                pass

        # Resolve selected defect types against qc_diffect (authoritative).
        # Each entry keeps the qr/barcode of the PART it was selected on.
        entries: list[tuple] = []
        if defects:
            sls = [int(d.get("sl") or 0) for d in defects if int(d.get("sl") or 0) > 0]
            names: dict[int, tuple] = {}
            if sls:
                marks = ", ".join(["%s"] * len(sls))
                with connections["default"].cursor() as cursor:
                    cursor.execute(
                        f"SELECT sl, defect_code, defect_name FROM qc_diffect "
                        f"WHERE sl IN ({marks})",
                        sls,
                    )
                    names = {int(r[0]): (r[1], r[2]) for r in cursor.fetchall()}
            for d in defects:
                sl = int(d.get("sl") or 0)
                dqty = max(0, int(d.get("qty") or 0))
                qr = str(d.get("barcode") or barcode)[:100]
                if sl in names and dqty > 0:
                    entries.append((sl, names[sl][0], names[sl][1], dqty, qr))
        # QC pointed at who made the defect: when the whole save is against
        # ONE person, they replace the guess on the save's own row too.
        from mbm_automation import qc_defect_operator as qdo

        operators = operators or {}
        chosen = qdo.day_owner([e[4] for e in entries], operators)
        if chosen:
            machin_id = chosen["machin_id"]
            machin_code = chosen.get("machin_code") or ""
            operator_id = chosen["operator_id"]
        # New DEFECTIVE GARMENTS this save = the manual counter's delta —
        # the user sets it with +/- and it saves AS ENTERED. Selected defect
        # types are the name-wise breakdown only (one garment can carry
        # several defect types, so their pcs may exceed the garment count).
        garment_delta = max(0, total_defect - prev_defect)
        typeless_new = 0 if entries else garment_delta
        new_defect_total = garment_delta
        # The day row carries only the save TOTALS — bundle_id/part_no and
        # defect sl/code/name stay NULL; the defect types live in
        # hour_quality_diffect (one row each, with that part's qrcode).
        d_sl = d_code = d_name = None

        if pass_qty is None:
            pass_qty = max(0, qty - total_defect - total_reject)
        # reject_qty stores the NEW rejects of this save (delta), same as
        # defect_qty — decreases go to reject_to_pass instead.
        reject_delta = max(0, total_reject - prev_reject)
        now = _tz.now().astimezone(factory_tz)
        with connections["default"].cursor() as cursor:
            # qc_check = bundle qty - pass already recorded today for this
            # part (pieces presented for checking at this save).
            if qc_check is None:
                cursor.execute(
                    "SELECT COALESCE(SUM(p), 0) FROM (SELECT MAX(pass_qty) AS p "
                    "FROM day_qc_diffect WHERE date = %s AND "
                    "(bcss_id = %s OR bundle_id = %s) GROUP BY created_at) t",
                    [now.date(), bundle.get("bcss_id") or 0, barcode],
                )
                qc_check = max(0, qty - int(cursor.fetchone()[0] or 0))

            # ONE row per QC save in day_qc_diffect with the save TOTALS
            cursor.execute(
                "INSERT INTO day_qc_diffect "
                "(date, unit, buyer, style, floor, line, bundle_id, bcss_id, part_no, "
                "defect_sl, defect_code, defect_name, bundle_qty, pass_qty, "
                "defect_qty, reject_qty, created_at, machin_id, machin_code, operator_id, "
                "mbm_order, po, color, size, diffect_to_pass, reject_to_pass, qc_check) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    now.date(),
                    (bundle.get("unit_name") or "")[:100] or None,
                    (bundle.get("buyer_name") or "")[:100] or None,
                    (bundle.get("stl_no") or "")[:100] or None,
                    floor,
                    line,
                    "",
                    bundle.get("bcss_id"),
                    None,
                    d_sl,
                    d_code,
                    d_name,
                    qty,
                    pass_qty,
                    new_defect_total,
                    reject_delta,
                    now.strftime("%Y-%m-%d %H:%M:%S"),
                    machin_id,
                    machin_code[:50] or None,
                    operator_id[:50] or None,
                    (bundle.get("order_no") or "")[:100] or None,
                    (bundle.get("po_no") or "")[:100] or None,
                    (bundle.get("color_name") or "")[:100] or None,
                    (str(bundle.get("size_no") or ""))[:50] or None,
                    int(defect_to_pass),
                    int(reject_to_pass),
                    int(qc_check),
                ],
            )
            dqd_id = cursor.lastrowid

            # Defect-name-wise breakdown → hour_quality_diffect (one row per
            # defect type of this save, all linked to the single day row).
            ledger = [
                (sl, code, name, dqty, 0, 0, 0, qr)
                for (sl, code, name, dqty, qr) in entries
            ]
            who_ready = bool(operators) and qdo.ready()
            if not entries or defect_to_pass or reject_delta or reject_to_pass:
                ledger.append(
                    (None, None, None, typeless_new,
                     int(defect_to_pass), reject_delta, int(reject_to_pass),
                     barcode[:100])
                )
            for sl, code, name, dq, dp, rq, rp, qr in ledger:
                try:
                    who = operators.get(qr) if who_ready and sl is not None else None
                    if who:
                        cursor.execute(
                            "INSERT INTO hour_quality_diffect "
                            "(day_qc_diffect_id, qrcode, diffect_sl, diffect_code, diffect_name, "
                            "diffect_qty, diffect_pass, reject_qty, reject_pass, created_at, "
                            "operator_id, machin_id, machin_code, station_no, process_name) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            [dqd_id, qr, sl, code, name, dq, dp, rq, rp,
                             now.strftime("%Y-%m-%d %H:%M:%S"),
                             who["operator_id"], who["machin_id"], who.get("machin_code"),
                             who.get("station_no"), who.get("process_name")],
                        )
                        continue
                    cursor.execute(
                        "INSERT INTO hour_quality_diffect "
                        "(day_qc_diffect_id, qrcode, diffect_sl, diffect_code, diffect_name, "
                        "diffect_qty, diffect_pass, reject_qty, reject_pass, created_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        [dqd_id, qr, sl, code, name, dq, dp, rq, rp,
                         now.strftime("%Y-%m-%d %H:%M:%S")],
                    )
                except Exception:
                    logger.exception("hour_quality_diffect insert failed for %s", barcode)
        return True
    except Exception:
        logger.exception("day_qc_diffect save FAILED for barcode %s", barcode)
        return False
