"""Unit-wise data separation.

A *unit* is an ERP factory unit (``cuttingedgedb.hr_unit`` — MBM, CEIL, AQL …).
Every logged-in user is granted one or more units (table ``user_unit_access``
in the default DB) and works inside exactly one *active* unit at a time:

* the frontend sends the active unit in the ``X-Unit-Id`` request header;
* ``HasUnitAccess`` (a global DRF permission) validates it against the user's
  grants — 403 when the user has no unit or asks for one they were not given —
  and stores it for the rest of the request (``current_unit_id()``);
* data access is then narrowed to that unit: ``LineLayout`` rows through its
  unit-scoped manager, raw SQL through ``line_in_sql()``, the machine library
  through its ``unit`` column, the line planner through ``hr_unit_id``.

A station belongs to the unit in ``line_layout.unit_id``; a sewing line belongs
to the unit of its ERP line (``line_layout.line_no`` IS ``hr_line.hr_line_id``,
whose ``hr_line_unit_id`` is the unit).

Outside an authenticated API request (device ingestion endpoints, websocket
consumers, management commands, the Django admin) no unit is active and
nothing is filtered.

The table is created with raw DDL (``init_unit_access_table``) because this
venv's MySQL driver blocks migrations; grants are managed with the
``set_user_units`` command or the Settings page (superusers).

Tracked lines: a line normally shows up on the dashboards because it has
stations in ``line_layout``. A line that has no stations yet can still be put
on its unit's dashboards — with its ERP day target — by registering it in
``unit_tracked_line`` (``set_unit_lines`` command).
"""

from __future__ import annotations

import contextvars
import time

from django.db import connections
from rest_framework.permissions import BasePermission

_CONN = "default"
_ERP = "cuttingedge"
TABLE = "user_unit_access"
HEADER = "HTTP_X_UNIT_ID"

_CREATE = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  hr_unit_id INT NOT NULL,
  granted_by VARCHAR(150) NULL,
  created_at DATETIME NULL,
  UNIQUE KEY uq_user_unit (user_id, hr_unit_id),
  KEY idx_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

LINES_TABLE = "unit_tracked_line"
_CREATE_LINES = f"""
CREATE TABLE IF NOT EXISTS {LINES_TABLE} (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  hr_unit_id INT NOT NULL,
  hr_floor_id INT NOT NULL,
  hr_line_id INT NOT NULL,
  added_by VARCHAR(150) NULL,
  created_at DATETIME NULL,
  UNIQUE KEY uq_unit_line (hr_unit_id, hr_line_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_UNITS_TTL = 600.0
_GRANT_TTL = 15.0
_TRACKED_TTL = 30.0

_units_cache: tuple[float, list[dict]] | None = None
_lines_cache: dict[int, tuple[float, tuple[int, ...]]] = {}
_grant_cache: dict[int, tuple[float, tuple[int, ...]]] = {}
# every tracked line: (unit, floor, line)
_tracked_cache: tuple[float, tuple[tuple[int, int, int], ...]] | None = None

# the unit the current request works in (None = unscoped)
_current_unit: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "current_unit_id", default=None
)


# --------------------------------------------------------------------------
# active unit (per request)
# --------------------------------------------------------------------------
def current_unit_id() -> int | None:
    return _current_unit.get()


def set_current_unit(unit_id: int | None) -> None:
    _current_unit.set(int(unit_id) if unit_id is not None else None)


class UnitContextMiddleware:
    """Start and finish every request with no active unit, so a unit chosen by
    one request can never leak into the next one served by the same thread."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_current_unit(None)
        try:
            return self.get_response(request)
        finally:
            set_current_unit(None)


# --------------------------------------------------------------------------
# unit master data (ERP)
# --------------------------------------------------------------------------
def all_units() -> list[dict]:
    """Every ERP unit: ``[{id, name, short_name}]`` (cached 10 min)."""
    global _units_cache
    if _units_cache and (time.time() - _units_cache[0]) < _UNITS_TTL:
        return _units_cache[1]
    units: list[dict] = []
    try:
        with connections[_ERP].cursor() as cur:
            cur.execute(
                "SELECT hr_unit_id, hr_unit_name, hr_unit_short_name "
                "FROM hr_unit WHERE deleted_at IS NULL ORDER BY hr_unit_id"
            )
            for uid, name, short in cur.fetchall():
                units.append(
                    {
                        "id": int(uid),
                        "name": (name or "").strip(),
                        "short_name": (short or "").strip() or f"U{uid}",
                    }
                )
    except Exception:
        if _units_cache:
            return _units_cache[1]
        return []
    _units_cache = (time.time(), units)
    return units


def unit_info(unit_id) -> dict | None:
    try:
        unit_id = int(unit_id)
    except (TypeError, ValueError):
        return None
    return next((u for u in all_units() if u["id"] == unit_id), None)


def unit_line_ids(unit_id) -> tuple[int, ...]:
    """ERP line ids (``hr_line_id`` == ``line_layout.line_no``) of one unit."""
    try:
        unit_id = int(unit_id)
    except (TypeError, ValueError):
        return ()
    hit = _lines_cache.get(unit_id)
    if hit and (time.time() - hit[0]) < _UNITS_TTL:
        return hit[1]
    try:
        with connections[_ERP].cursor() as cur:
            cur.execute(
                "SELECT hr_line_id FROM hr_line WHERE hr_line_unit_id = %s", [unit_id]
            )
            found = {int(r[0]) for r in cur.fetchall()}
    except Exception:
        return hit[1] if hit else ()
    try:
        # line_layout carries its own unit_id per station — honour it too
        with connections["mbm_automation"].cursor() as cur:
            cur.execute(
                "SELECT DISTINCT line_no FROM line_layout WHERE unit_id = %s", [unit_id]
            )
            found |= {int(r[0]) for r in cur.fetchall() if r[0] is not None}
    except Exception:
        pass
    ids = tuple(sorted(found))
    _lines_cache[unit_id] = (time.time(), ids)
    return ids


def scoped_line_ids() -> tuple[int, ...] | None:
    """Line ids of the active unit, or ``None`` when no unit is active."""
    unit = current_unit_id()
    if unit is None:
        return None
    return unit_line_ids(unit)


def line_allowed(line) -> bool:
    """May the current request touch this line? (always True when unscoped)"""
    ids = scoped_line_ids()
    if ids is None:
        return True
    try:
        return int(line) in ids
    except (TypeError, ValueError):
        return False


def line_in_sql(column: str = "line") -> str:
    """SQL fragment narrowing ``column`` to the active unit's lines.

    Returns ``""`` when no unit is active, `` AND <column> IN (…)`` otherwise
    (`` AND 1=0`` for a unit without lines). The ids are integers read from
    the ERP, so they are inlined — no query parameters to keep in order.
    """
    ids = scoped_line_ids()
    if ids is None:
        return ""
    if not ids:
        return " AND 1=0"
    return f" AND {column} IN ({', '.join(str(int(i)) for i in ids)})"


# --------------------------------------------------------------------------
# tracked lines (lines on a unit's dashboards before they have stations)
# --------------------------------------------------------------------------
def ensure_lines_table() -> None:
    with connections[_CONN].cursor() as cur:
        cur.execute(_CREATE_LINES)


def _all_tracked() -> tuple[tuple[int, int, int], ...]:
    global _tracked_cache
    hit = _tracked_cache
    if hit and (time.time() - hit[0]) < _TRACKED_TTL:
        return hit[1]

    def _read():
        with connections[_CONN].cursor() as cur:
            cur.execute(
                f"SELECT hr_unit_id, hr_floor_id, hr_line_id FROM {LINES_TABLE} "
                f"ORDER BY hr_unit_id, hr_floor_id, hr_line_id"
            )
            return tuple((int(u), int(f), int(l)) for u, f, l in cur.fetchall())

    try:
        rows = _read()
    except Exception:
        if hit:
            return hit[1]  # database hiccup: keep the last known list
        try:
            ensure_lines_table()  # fresh environment: table not there yet
            rows = _read()
        except Exception:
            return ()
    _tracked_cache = (time.time(), rows)
    return rows


def tracked_line_keys(unit_id=None) -> list[tuple[int, int]]:
    """``(floor, line)`` of the tracked lines of ``unit_id`` — by default the
    active unit; every unit's when no unit is active."""
    unit = current_unit_id() if unit_id is None else int(unit_id)
    return [(f, l) for u, f, l in _all_tracked() if unit is None or u == unit]


def unit_lines(unit_id) -> list[dict]:
    """ERP lines of a unit: ``[{id, name, floor_id, floor_name}]``."""
    with connections[_ERP].cursor() as cur:
        cur.execute(
            "SELECT l.hr_line_id, l.hr_line_name, l.hr_line_floor_id, f.hr_floor_name "
            "FROM hr_line l LEFT JOIN hr_floor f ON f.hr_floor_id = l.hr_line_floor_id "
            "WHERE l.hr_line_unit_id = %s AND l.deleted_at IS NULL "
            "ORDER BY f.hr_floor_name, l.hr_line_id",
            [int(unit_id)],
        )
        return [
            {
                "id": int(r[0]),
                "name": (r[1] or "").strip(),
                "floor_id": int(r[2] or 0),
                "floor_name": (r[3] or "").strip(),
            }
            for r in cur.fetchall()
        ]


def resolve_line_arg(unit_id, value) -> dict:
    """A line of the unit by its ERP name (``10``, ``A09``) or ``id:<hr_line_id>``."""
    text = str(value).strip()
    lines = unit_lines(unit_id)
    if text.lower().startswith("id:"):
        hits = [ln for ln in lines if str(ln["id"]) == text[3:].strip()]
    else:
        hits = [ln for ln in lines if ln["name"].upper() == text.upper()]
    if not hits:
        raise ValueError(f"Line '{value}' not found in this unit.")
    if len(hits) > 1:
        choices = ", ".join(f"id:{ln['id']} ({ln['floor_name']})" for ln in hits)
        raise ValueError(f"Several lines are named '{value}' — use one of: {choices}.")
    return hits[0]


def add_tracked_line(unit_id, line: dict, added_by=None) -> None:
    from django.utils import timezone

    ensure_lines_table()
    with connections[_CONN].cursor() as cur:
        cur.execute(
            f"INSERT INTO {LINES_TABLE} "
            f"(hr_unit_id, hr_floor_id, hr_line_id, added_by, created_at) "
            f"VALUES (%s, %s, %s, %s, %s) "
            f"ON DUPLICATE KEY UPDATE hr_floor_id = VALUES(hr_floor_id)",
            [int(unit_id), line["floor_id"], line["id"], added_by,
             timezone.now().replace(tzinfo=None)],
        )
    _clear_tracked_cache()


def remove_tracked_line(unit_id, line_id) -> int:
    ensure_lines_table()
    with connections[_CONN].cursor() as cur:
        cur.execute(
            f"DELETE FROM {LINES_TABLE} WHERE hr_unit_id = %s AND hr_line_id = %s",
            [int(unit_id), int(line_id)],
        )
        removed = cur.rowcount
    _clear_tracked_cache()
    return removed


def _clear_tracked_cache() -> None:
    global _tracked_cache
    _tracked_cache = None


# --------------------------------------------------------------------------
# grants
# --------------------------------------------------------------------------
def ensure_table() -> None:
    with connections[_CONN].cursor() as cur:
        cur.execute(_CREATE)


def user_unit_ids(user) -> tuple[int, ...]:
    """Unit ids granted to the user. Grants are explicit for everybody —
    being a superuser does not add units (superusers can grant themselves)."""
    if not user or not getattr(user, "is_authenticated", False):
        return ()
    hit = _grant_cache.get(user.id)
    if hit and (time.time() - hit[0]) < _GRANT_TTL:
        return hit[1]
    def _read() -> tuple[int, ...]:
        with connections[_CONN].cursor() as cur:
            cur.execute(
                f"SELECT hr_unit_id FROM {TABLE} WHERE user_id = %s ORDER BY hr_unit_id",
                [user.id],
            )
            return tuple(int(r[0]) for r in cur.fetchall())

    try:
        ids = _read()
    except Exception:
        # A database hiccup must never look like "this user has no units":
        # keep the last known grants; otherwise make sure the table exists
        # (fresh environment) and read again — a real outage then surfaces
        # as an error instead of silently locking the user out.
        if hit:
            return hit[1]
        ensure_table()
        ids = _read()
    _grant_cache[user.id] = (time.time(), ids)
    return ids


def user_units(user) -> list[dict]:
    """Granted units with their names, for the unit switcher."""
    out = []
    for uid in user_unit_ids(user):
        info = unit_info(uid)
        out.append(info or {"id": uid, "name": f"Unit {uid}", "short_name": f"U{uid}"})
    return out


def set_user_units(user, unit_ids, granted_by=None) -> tuple[int, ...]:
    """Replace the user's grants with ``unit_ids`` (unknown ids are rejected)."""
    from django.utils import timezone

    known = {u["id"] for u in all_units()}
    wanted: list[int] = []
    for raw in unit_ids or []:
        uid = int(raw)
        if uid not in known:
            raise ValueError(f"Unknown unit id {uid}.")
        if uid not in wanted:
            wanted.append(uid)
    by = granted_by.get_username() if hasattr(granted_by, "get_username") else granted_by
    ensure_table()
    with connections[_CONN].cursor() as cur:
        cur.execute(f"DELETE FROM {TABLE} WHERE user_id = %s", [user.id])
        for uid in wanted:
            cur.execute(
                f"INSERT INTO {TABLE} (user_id, hr_unit_id, granted_by, created_at) "
                f"VALUES (%s, %s, %s, %s)",
                [user.id, uid, by, timezone.now().replace(tzinfo=None)],
            )
    _grant_cache.pop(user.id, None)
    return tuple(sorted(wanted))


def resolve_unit_arg(value) -> int:
    """Accept a unit id or short name (``3`` / ``AQL``) → unit id."""
    text = str(value).strip()
    for u in all_units():
        if text == str(u["id"]) or text.upper() == u["short_name"].upper():
            return u["id"]
    raise ValueError(f"Unknown unit '{value}'.")


# --------------------------------------------------------------------------
# DRF permission
# --------------------------------------------------------------------------
class HasUnitAccess(BasePermission):
    """Resolve + enforce the request's active unit (see module docstring).

    Views that must work before a unit is chosen (``/api/auth/me/``, the
    unit-access admin endpoints) set ``unit_exempt = True``.
    """

    message = "You do not have access to this unit."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return True  # IsAuthenticated answers for anonymous requests
        if getattr(view, "unit_exempt", False):
            return True

        allowed = user_unit_ids(user)
        if not allowed:
            self.message = "No unit is assigned to your account. Ask an administrator for access."
            return False

        raw = request.META.get(HEADER) or request.query_params.get("unit_id")
        if raw in (None, ""):
            unit_id = allowed[0]
        else:
            try:
                unit_id = int(raw)
            except (TypeError, ValueError):
                self.message = "Invalid unit."
                return False
            if unit_id not in allowed:
                return False

        set_current_unit(unit_id)
        request.unit_id = unit_id
        return True
