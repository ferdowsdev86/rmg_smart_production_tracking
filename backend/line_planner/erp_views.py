"""ERP-live endpoints for the Sewing Line Layout Planner.

Styles + OB come from mbm_ie; machines from mbm_automation.line_layout. These
are read-only against the live DB (no local tables needed) — except the
Operation Bulletin (``erp_bulletin``), which edits the ERP's operation
breakdown itself.
"""

from datetime import datetime

from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from line_planner import bulletin_sync, erp_bulletin, erp_data, layout_store, machine_types
from line_planner.balancer import (
    balance_line, bulletin_employee, layout_from_bulletin, layout_id_status,
)


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@api_view(["GET"])
def erp_styles_view(request):
    """GET /api/line-planner/erp/styles/ — OB masters to pick from."""
    rows = erp_data.list_styles()
    q = (request.query_params.get("search") or "").strip().lower()
    if q:
        rows = [
            r for r in rows
            if q in str(r.get("stl_no") or "").lower()
            or q in str(r.get("buyer_name") or "").lower()
            or q in str(r.get("hr_line_name") or "").lower()
        ]
    return Response({"count": len(rows), "results": rows})


@api_view(["GET"])
def erp_lines_view(request):
    """GET /api/line-planner/erp/lines/ — lines that have machines."""
    return Response(erp_data.available_lines())


@api_view(["GET"])
def erp_machines_view(request):
    """GET /api/line-planner/erp/machines/?line_no=&floor= — a line's machines."""
    p = request.query_params
    line_no = _i(p.get("line_no"))
    if not line_no:
        return Response({"detail": "line_no is required."}, status=400)
    machines = erp_data.line_machines(line_no, _i(p.get("floor")))
    out = {"count": len(machines), "results": machines}
    # ?types=S/N|4TOL — how many of these machines can serve each wanted type
    types = [t for t in (p.get("types") or "").split("|") if t.strip()]
    if types:
        out["available_by_type"] = machine_types.availability(types, machines)
    return Response(out)


@api_view(["GET"])
def erp_ob_view(request, obm_id: int):
    """GET /api/line-planner/erp/ob/<obm_id>/ — the style master + operations."""
    style = erp_data.get_style(obm_id)
    if not style:
        return Response({"detail": "OB master not found."}, status=404)
    return Response({"style": style, "operations": erp_data.ob_operations(obm_id)})


@api_view(["POST"])
def erp_generate_view(request):
    """POST /api/line-planner/erp/generate/

    Body: {obm_id, line_no?, floor?, manpower?, target_per_hour?, efficiency?,
    working_hours?, shape?, arrange?, assign?}. When every operation of the
    bulletin has a Layout ID the line is arranged by it (each row at its own
    position); ``arrange="auto"``, or a bulletin without layout ids, balances
    the operations instead. When assign=true, also assigns machines from
    line_layout ("Generate and assign").
    """
    d = request.data or {}
    obm_id = _i(d.get("obm_id"))
    if not obm_id:
        return Response({"detail": "obm_id is required."}, status=400)
    style = erp_data.get_style(obm_id)
    if not style:
        return Response({"detail": "OB master not found."}, status=404)

    operations = erp_data.ob_operations(obm_id)
    if not operations:
        return Response({"detail": "This OB has no operations."}, status=400)

    line_no = _i(d.get("line_no"), style.get("line_id"))
    floor = _i(d.get("floor"), style.get("floor_id"))
    # sensible defaults straight from the ERP OB master
    manpower = _i(d.get("manpower"))
    target = _f(d.get("target_per_hour"))
    if not manpower and not target:
        manpower = _i(style.get("total_manpower")) or _i(style.get("no_of_operator"))
    efficiency = _f(d.get("efficiency"))
    if efficiency is None:
        eff = _f(style.get("efficiency"), 60) or 60
        efficiency = eff / 100.0 if eff > 1 else eff
    working_hours = _f(d.get("working_hours"), _f(style.get("planed_working_hour"), 8.0))
    shape = (d.get("shape") or "straight").strip()

    arrange = "auto" if (d.get("arrange") or "").strip() == "auto" else "bulletin"
    layout_ids = layout_id_status(operations)
    try:
        if arrange == "bulletin" and layout_ids["complete"]:
            result = layout_from_bulletin(
                operations,
                target_per_hour=target,
                efficiency=efficiency,
                working_hours=working_hours,
            )
        else:
            result = balance_line(
                operations,
                manpower=manpower,
                target_per_hour=target,
                efficiency=efficiency,
                working_hours=working_hours,
                shape=shape,
            )
            result["arranged_by"] = "auto"
    except ValueError as e:
        return Response({"detail": str(e)}, status=400)
    result["layout_ids"] = layout_ids

    result["style"] = style
    result["line"] = {"line_no": line_no, "floor": floor}
    result["inputs"] = {
        "obm_id": obm_id, "line_no": line_no, "floor": floor, "manpower": manpower,
        "target_per_hour": target, "efficiency": efficiency,
        "working_hours": working_hours, "shape": shape, "arrange": arrange,
    }
    # one card per operator (= manpower), so every operator can be assigned a machine
    operators = result.get("operators") or erp_data.operator_slots(result["stations"])
    result["transfers"] = []
    if d.get("assign"):
        assigned = erp_data.assign_machines(line_no, operators, floor)
        operators = assigned["stations"]
        result["transfers"] = assigned["transfers"]
        result["assign_summary"] = assigned["summary"]
    result["operators"] = operators
    return Response(result)


@api_view(["POST"])
def erp_assign_view(request):
    """POST /api/line-planner/erp/assign/  Body: {line_no, floor?, operators:[...]}.

    Assigns one machine per operator slot. Accepts ``operators`` (preferred) or
    legacy ``stations``; returns the assigned slots under both keys.
    """
    d = request.data or {}
    line_no = _i(d.get("line_no"))
    slots = d.get("operators")
    if not isinstance(slots, list):
        slots = d.get("stations")
    if not line_no or not isinstance(slots, list):
        return Response({"detail": "line_no and operators[] are required."}, status=400)
    res = erp_data.assign_machines(line_no, slots, _i(d.get("floor")))
    return Response({"operators": res["stations"], "stations": res["stations"],
                     "transfers": res["transfers"], "summary": res["summary"]})


@api_view(["POST"])
def erp_operators_view(request):
    """POST /api/line-planner/erp/operators/

    Body: ``{date?, obm_id?, machines:[{key?, no?, machine_type,
    operations:[{id?, operation_id, operation_name}]}]}`` (or the older
    ``{date?, machine_nos:[...]}``).

    Who works at each position, with name, designation and photo from HR and
    the skill-matrix fit for the position's operation(s) (top skill, assigned
    skill, red/yellow/green level):

    * the employee the Operation Bulletin assigns — when ``obm_id`` is given
      and a row of the position (``operations[].id``) carries an Employee ID;
    * otherwise whoever punched into the position's machine on ``date``.

    Returns a map keyed by ``key`` (or the machine number when no key is sent);
    each operator says where it came from in ``source`` (bulletin | punch).
    """
    # imported lazily so the live-ERP planner has no hard dependency on the
    # sewing-automation app unless this endpoint is actually called
    from mbm_automation.hr_lookup import lookup_hr_profile, lookup_hr_profile_by_associate
    from mbm_automation.sewing_analysis import resolve_active_machin_user
    from mbm_automation.skill_matrix import lookup_skill_profile, match_slot

    d = request.data or {}
    machines = d.get("machines")
    if isinstance(machines, list):
        # normalise {key, no, machine_type, operations[]} entries
        entries = []
        for m in machines:
            if not isinstance(m, dict):
                continue
            entries.append({
                "key": m.get("key"),
                "no": m.get("no"),
                "machine_type": m.get("machine_type"),
                "operations": m.get("operations") or [],
            })
    else:
        machine_nos = d.get("machine_nos") or []
        if not isinstance(machine_nos, list):
            return Response({"detail": "machine_nos[] or machines[] is required."}, status=400)
        entries = [{"key": None, "no": n, "machine_type": None, "operations": []} for n in machine_nos]

    # the bulletin's own assignment — only of a bulletin the active unit may see
    row_employees: dict = {}
    obm_id = _i(d.get("obm_id"))
    if obm_id and erp_data.get_style(obm_id):
        row_employees = erp_bulletin.row_employees(obm_id)

    # unit-wise separation: only machines of the active unit are looked up
    from core.units import current_unit_id

    own_machines = None
    if current_unit_id() is not None:
        from mbm_automation.models import LineLayout

        own_machines = {str(m) for m in LineLayout.objects.values_list("machin_no", flat=True)}

    date_str = (d.get("date") or "").strip()
    try:
        on_date = (
            datetime.strptime(date_str, "%Y-%m-%d").date() if date_str else timezone.localdate()
        )
    except ValueError:
        on_date = timezone.localdate()

    def person(uid, hr):
        hr = hr or {}
        return {
            "operator_id": uid,
            "name": hr.get("operator_name") or uid,
            "designation": hr.get("operator_designation") or "",
            "photo_url": hr.get("operator_photo_url"),
            "_profile": lookup_skill_profile(hr.get("hr_associate_id") or None, hr.get("hr_temp_id")),
        }

    # resolved people cached within the request: per employee id / per machine
    by_employee: dict[str, dict] = {}
    by_machine: dict[int, dict | None] = {}

    def punched(raw):
        if own_machines is not None and str(raw) not in own_machines:
            return None
        try:
            machin_id = int(raw)
        except (TypeError, ValueError):
            return None
        if machin_id not in by_machine:
            uid = resolve_active_machin_user(machin_id, on_date)
            by_machine[machin_id] = person(uid, lookup_hr_profile(uid)) if uid else None
        return by_machine[machin_id]

    operators: dict[str, dict | None] = {}
    for ent in entries:
        key = str(ent["key"] if ent.get("key") not in (None, "") else ent["no"])
        emp = bulletin_employee(ent["operations"], row_employees)
        if emp:
            if emp not in by_employee:
                by_employee[emp] = person(emp, lookup_hr_profile_by_associate(emp))
            base, source = by_employee[emp], "bulletin"
        else:
            base, source = punched(ent["no"]), "punch"

        if base is None:
            operators[key] = None
            continue

        profile = base.get("_profile")
        skill = match_slot(profile, ent["operations"], ent.get("machine_type"))
        # efficiency badge: the assigned operation's efficiency, else the avg
        eff = None
        if skill.get("assigned_skill"):
            eff = skill["assigned_skill"].get("efficiency")
        if eff is None and profile:
            eff = profile.get("avg_efficiency")

        operators[key] = {
            "operator_id": base["operator_id"],
            "name": base["name"],
            "designation": base["designation"],
            "photo_url": base["photo_url"],
            "grade": (profile or {}).get("process_grade"),
            "efficiency": eff,
            "skill": skill,
            "source": source,
        }

    return Response({"date": on_date.isoformat(), "operators": operators})


def _with_latest_machines(result: dict) -> dict:
    """The planner result with every station's device carrying the id and
    type its machine has in the machine list now."""
    key = "operators" if result.get("operators") else "stations"
    return {**result, key: machine_types.with_listed_machines(result.get(key) or [], erp_data.all_machines())}


@api_view(["POST"])
def erp_save_layout_view(request):
    """POST /api/line-planner/erp/save-layout/  Body: {result}.

    Upserts the master layout (mastar_line_layout), writes the date-wise
    snapshot (child_line_layout) and the IoT device of every station
    (line_layout_iot_device). Each device is saved with the id and type its
    machine has in ``line_layout`` now.

    ``expect_new``: the screen holds a layout that was never saved — 409 when
    one was saved meanwhile (by another screen) instead of replacing it.
    ``keep_devices``: the layout is saved already, so the stations keep the
    devices stored now; a device is changed with ``station-device/``.
    The answer carries the layout as it is saved (``result``).
    """
    d = request.data or {}
    result = d.get("result")
    if not isinstance(result, dict) or not result.get("operators"):
        return Response({"detail": "result with operators[] is required."}, status=400)
    # unit-wise separation: the style (OB master) must belong to the active unit
    obm_id = layout_store._summary_cols(result).get("obm_id")
    if obm_id and not erp_data.get_style(obm_id):
        return Response({"detail": "OB master not found."}, status=404)
    # a save is written under the server's day. A ``date`` in the body is not
    # used: a screen left open overnight (or one showing another punch date)
    # would write the save into the wrong day's snapshot.
    layout_date = timezone.localdate()

    user = getattr(request.user, "username", None) or None
    # the layout follows its bulletin: the stored one first, then what the
    # screen sent (a screen can hold the stations of an older bulletin)
    if obm_id:
        cols = layout_store._summary_cols(result)
        bulletin_sync.quiet_sync(obm_id, cols["line_no"], cols["floor"], user=user, refresh=_with_latest_machines)
        try:
            followed = bulletin_sync.follow(result, erp_data.ob_operations(obm_id))
        except Exception:
            followed = None
        if followed:
            result = followed[0]
    try:
        result = _with_latest_machines(result)
    except Exception:
        pass  # the machine list is unreachable: save the devices as they were sent
    try:
        saved = layout_store.save_layout(
            result,
            layout_date=layout_date.isoformat(),
            user=user,
            expect_new=bool(d.get("expect_new")),
            keep_devices=bool(d.get("keep_devices")),
        )
    except layout_store.LayoutExists:
        return Response(
            {"detail": "A layout was saved for this style on another screen meanwhile.", "reason": "exists"},
            status=409,
        )
    except ValueError as e:
        return Response({"detail": str(e)}, status=400)
    return Response(saved)


@api_view(["POST"])
def erp_station_device_view(request):
    """POST /api/line-planner/erp/station-device/
    Body: {obm_id, line_no, floor, slot_no, device, station_no?}.

    One station of a saved layout gets its IoT device — ``device``:
    {machine_no, machine_id, machine_actual_type, type_match, transfer} — or
    loses it (``device: null``). Only that station changes: the change is made
    on the layout as it is stored now, so screens that have the same layout
    open cannot wipe each other's devices. ``station_no`` is the number the
    screen shows for the station: when the layout was rearranged meanwhile
    (its bulletin changed) and another station stands there, nothing is saved
    (409). The answer carries the layout as it is saved (``result``).
    """
    d = request.data or {}
    obm_id, slot_no = _i(d.get("obm_id")), _i(d.get("slot_no"))
    if not obm_id or slot_no is None:
        return Response({"detail": "obm_id and slot_no are required."}, status=400)
    # unit-wise separation: the style (OB master) must belong to the active unit
    if not erp_data.get_style(obm_id):
        return Response({"detail": "OB master not found."}, status=404)
    device = d.get("device")
    if device is not None and not (isinstance(device, dict) and str(device.get("machine_no") or "").strip()):
        return Response({"detail": "device needs a machine_no (or null to remove it)."}, status=400)
    # written under the server's day, whatever day the screen has (see save-layout)
    layout_date = timezone.localdate()
    user = getattr(request.user, "username", None) or None
    line_no, floor = _i(d.get("line_no"), 0), _i(d.get("floor"), 0)
    # the layout follows its bulletin before a station of it is changed
    bulletin_sync.quiet_sync(obm_id, line_no, floor, user=user, refresh=_with_latest_machines)
    try:
        saved = layout_store.save_station_device(
            obm_id, line_no, floor, slot_no, device,
            layout_date=layout_date.isoformat(),
            user=user,
            refresh=_with_latest_machines,
            station_no=_i(d.get("station_no")),
        )
    except layout_store.NotSaved:
        return Response({"detail": "No layout is saved for this style and line.", "reason": "not_saved"}, status=404)
    except layout_store.NoSuchStation:
        return Response(
            {"detail": "The saved layout has no such station — it was changed on another screen.", "reason": "station"},
            status=409,
        )
    return Response(saved)


@api_view(["GET"])
def erp_load_layout_view(request):
    """GET /api/line-planner/erp/saved-layout/?obm_id=&line_no=&floor=

    Returns the layout as it is saved now, with the IoT device of every
    station, or {saved: false} when nothing is stored for this style+line.
    The page works on the current layout only, so a ``date`` (sent by a
    screen that was opened before this was so) is not used: it gave such a
    screen an earlier day's snapshot, without the devices saved since.

    A layout arranged by the bulletin is first brought up to it — a station
    per Layout ID as the bulletin has them now, each device with its process;
    ``bulletin_sync`` then tells what changed.
    """
    p = request.query_params
    obm_id = _i(p.get("obm_id"))
    if not obm_id:
        return Response({"detail": "obm_id is required."}, status=400)
    line_no = _i(p.get("line_no"), 0)
    floor = _i(p.get("floor"), 0)
    # unit-wise separation: only layouts of the active unit's styles
    if not erp_data.get_style(obm_id):
        return Response({"saved": False})
    synced = bulletin_sync.quiet_sync(
        obm_id, line_no, floor,
        user=getattr(request.user, "username", None) or None, refresh=_with_latest_machines,
    )
    found = layout_store.get_layout(obm_id, line_no, floor)
    if not found:
        return Response({"saved": False})
    return Response({
        "saved": True,
        **found,
        "bulletin_sync": synced[0] if synced else None,
        "dates": layout_store.list_saved_dates(obm_id, line_no, floor),
    })


@api_view(["GET"])
def erp_available_machines_view(request):
    """GET /api/line-planner/erp/available-machines/?line_no=&type=&exclude=&floor="""
    p = request.query_params
    line_no = _i(p.get("line_no"))
    code = (p.get("type") or "").strip()
    if not line_no or not code:
        return Response({"detail": "line_no and type are required."}, status=400)
    exclude = [x for x in (p.get("exclude") or "").split(",") if x]
    return Response(
        erp_data.available_machines(line_no, code, exclude=exclude, floor=_i(p.get("floor")))
    )


@api_view(["GET"])
def erp_resolve_machine_view(request):
    """GET /api/line-planner/erp/resolve-machine/?code=&line_no=&type=

    Which machine (IoT device) a scanned or typed code names — the Machine
    List QR (``…, id:<n>``) or the machine number itself — so a station of the
    line layout can be given its device by scanning it. Only machines of the
    active unit are answered; ``same_line`` / ``type_match`` say whether it
    stands on this line and serves the station's machine type.
    """
    p = request.query_params
    code = (p.get("code") or "").strip()
    line_no = _i(p.get("line_no"))
    if not code or not line_no:
        return Response({"detail": "code and line_no are required."}, status=400)
    machine, reason = erp_data.resolve_machine(code, line_no, (p.get("type") or "").strip())
    if machine is None:
        detail = (
            "This code is not a machine code — scan the machine's QR label or enter its number."
            if reason == "unreadable"
            else "No IoT machine with this code is registered in this unit."
        )
        return Response({"detail": detail, "reason": reason}, status=404)
    return Response(machine)


# ---------------------------------------------------------------- operation bulletin

@api_view(["GET", "PUT"])
def erp_bulletin_view(request, obm_id: int):
    """GET / PUT /api/line-planner/erp/bulletin/<obm_id>/

    The ERP operation breakdown of one style + line: master figures and the
    operations grouped by part. PUT body: {master:{…}, parts:[{part_id,
    operations:[…]}], removed_ids:[…]} — saved to the ERP tables.
    """
    if request.method == "PUT":
        try:
            data = erp_bulletin.save(obm_id, request.data or {})
        except erp_bulletin.BulletinError as e:
            return Response({"detail": str(e)}, status=e.status)
        # the saved line layouts of this bulletin follow its Layout IDs
        synced = bulletin_sync.quiet_sync(
            obm_id, user=getattr(request.user, "username", None) or None, refresh=_with_latest_machines,
        )
        if isinstance(data, dict):
            data = {**data, "layout_sync": synced}
        return Response(data)
    data = erp_bulletin.detail(obm_id)
    if not data:
        return Response({"detail": "Operation bulletin not found."}, status=404)
    return Response(data)


@api_view(["POST"])
def erp_bulletin_create_view(request):
    """POST /api/line-planner/erp/bulletin/ — a new bulletin (the ERP's "Add
    New"). Body: {master:{buyer_id, style_id, line_id, …}, parts:[…]}."""
    try:
        return Response(erp_bulletin.create(request.data or {}), status=201)
    except erp_bulletin.BulletinError as e:
        return Response({"detail": str(e)}, status=e.status)


@api_view(["GET"])
def erp_bulletin_attributes_view(request):
    """GET /api/line-planner/erp/bulletin-attributes/ — the bulletin's pick
    lists: parts, pressure foots, folders, guides, layout ids, and (for a new
    bulletin) the active unit, its lines and the buyers."""
    try:
        return Response(erp_bulletin.attributes())
    except erp_bulletin.BulletinError as e:
        return Response({"detail": str(e)}, status=e.status)


@api_view(["GET"])
def erp_bulletin_part_operations_view(request):
    """GET /api/line-planner/erp/bulletin-part-operations/?part_id=

    The active unit's configured operations of one part ("Add Operations")."""
    from core.units import current_unit_id

    part_id = _i(request.query_params.get("part_id"))
    unit_id = current_unit_id()
    if not part_id or unit_id is None:
        return Response({"detail": "part_id is required."}, status=400)
    return Response(erp_bulletin.part_operations(unit_id, part_id))


@api_view(["GET"])
def erp_bulletin_styles_view(request):
    """GET /api/line-planner/erp/bulletin-styles/?buyer_id=&search= — a buyer's
    styles (new bulletin). With style_id= it returns that style's order qty."""
    p = request.query_params
    style_id = _i(p.get("style_id"))
    if style_id:
        return Response({"qty": erp_bulletin.style_qty(style_id)})
    buyer_id = _i(p.get("buyer_id"))
    if not buyer_id:
        return Response({"detail": "buyer_id is required."}, status=400)
    return Response(erp_bulletin.style_search(buyer_id, (p.get("search") or "").strip()))


@api_view(["GET"])
def erp_bulletin_employees_view(request):
    """GET /api/line-planner/erp/bulletin-employees/?search=&line_id= — the
    active unit's employees for the bulletin's "Employee ID" column."""
    try:
        unit_id = erp_bulletin._active_unit()
    except erp_bulletin.BulletinError as e:
        return Response({"detail": str(e)}, status=e.status)
    p = request.query_params
    return Response(
        erp_bulletin.employee_search(
            unit_id, (p.get("search") or "").strip()[:40], _i(p.get("line_id"))
        )
    )


@api_view(["POST"])
def erp_bulletin_skilled_employees_view(request):
    """POST /api/line-planner/erp/bulletin-skilled-employees/ — an employee of
    the bulletin's line for each row that has none: the best-skilled by the
    skill matrix first, then the rest of the line by priority
    (:mod:`line_planner.skill_pick`). Body: ``{line_id, rows: [{key,
    operation_id, operation_name, machine_name, layout_id, employee_id}]}``.
    Nothing is stored: the screen sets the employees and the user saves (or
    changes them first)."""
    from line_planner import skill_pick

    try:
        unit_id = erp_bulletin._active_unit()
    except erp_bulletin.BulletinError as e:
        return Response({"detail": str(e)}, status=e.status)
    line_id = _i(request.data.get("line_id"))
    if not line_id:
        return Response({"detail": "Select the line first."}, status=400)
    rows = [
        {"key": r.get("key"), "operation_id": _i(r.get("operation_id")),
         "operation_name": r.get("operation_name"), "machine_name": r.get("machine_name"),
         "layout_id": r.get("layout_id"), "employee_id": r.get("employee_id")}
        for r in (request.data.get("rows") or [])[:500] if isinstance(r, dict)
    ]
    people = erp_bulletin.line_people(unit_id, line_id)
    out = skill_pick.pick(rows, people)
    names = {p["employee_id"]: p["employee_name"] for p in people}
    missing = sorted({p["employee_id"] for p in out["picks"] if p["employee_id"] not in names})
    if missing:
        names.update(erp_bulletin._employee_names(missing))
    for p in out["picks"]:
        p["employee_name"] = names.get(p["employee_id"]) or ""
    out["line_people"] = len(people)
    out["graded"] = sum(1 for p in people if p["skills"])
    return Response(out)


@api_view(["GET"])
def erp_bulletin_shipment_view(request, obm_id: int):
    """GET /api/line-planner/erp/bulletin/<obm_id>/shipment/ — first sewing
    date and first shipment date of the bulletin's style (details view)."""
    m = erp_bulletin.master(obm_id)
    if not m:
        return Response({"detail": "Operation bulletin not found."}, status=404)
    return Response(erp_bulletin.shipment_info(m["style_id"]))
