"""Machine type matching for the line layout planner.

The same machine is named differently in each place it is recorded: the
operation bulletin says ``S/N``, the ERP machine library ``SNLS``, the Machine
List "Single Needle Lock Stitch", and the station rows in ``line_layout``
``SNAL``. Comparing the text never matched, so "Assign machines" assigned
nothing. Here every name is reduced to a *family* (what kind of machine) and a
*variant* (thread count, bar type), and two names match when they mean the
same machine.

Pure functions, no database.
"""

from __future__ import annotations

import re

EXACT = 2        # same machine
COMPATIBLE = 1   # same family, one side does not say which variant
NONE = 0

# family -> {variant -> names}. Names are compared with everything but letters
# and digits removed, upper-cased ("S/N" -> "SN", "Over Lock 4 Thread" ->
# "OVERLOCK4THREAD"). "" is the variant of a name that does not say which.
_FAMILIES: dict[str, dict[str, tuple[str, ...]]] = {
    "SN": {"": (
        "SN", "SNAL", "SNLS", "SNL", "SNLSM", "PM", "PLAIN", "PLAINMACHINE", "LOCKSTITCH",
        "SINGLENEEDLE", "SINGLENEEDLELOCKSTITCH", "SINGLENEEDLEAUTOLOCK",
        "SINGLENEEDLEAUTOLOCKSTITCH", "SINGLENEEDLELOCKSTITCHMACHINE",
    )},
    "VERT": {"": (
        "VERTICAL", "VT", "VERTICALMACHINE", "SNEC", "SINGLENEEDLEEDGECUTTER",
        "VEC1N", "VERTICALEDGECUTTER1N", "VERTICALEDGECUTTER",
    )},
    "SNCS": {"": ("SNCS", "SINGLENEEDLECHAINSTITCH", "CHAINSTITCH")},
    "DN": {
        "": ("DN", "DNLS", "DOUBLENEEDLE", "DOUBLENEEDLELOCKSTITCH", "DOUBLENEEDLELOCKSTITCHA"),
        "SB": ("DNSB", "DNLSS", "DOUBLENEEDLELOCKSTITCHSPLIT", "DOUBLENEEDLESPLITBAR"),
        "FB": ("DNFB", "DNLSF", "DOUBLENEEDLELOCKSTITCHFIX", "DOUBLENEEDLEFIXBAR", "DOUBLENEEDLEFIXEDBAR"),
    },
    "DNCS": {"": ("DNCS", "DOUBLENEEDLECHAINSTITCH")},
    "TNCS": {"": ("TNCS", "THREENEEDLECHAINSTITCH")},
    "OL": {
        "": ("OL", "OLOCK", "OVERLOCK", "OVERLOCKMACHINE"),
        "3": ("3TOL", "OL3T", "OVERLOCK3THREAD", "OVERLOCK03THREAD", "OVERLOCK03THREADMACHINE"),
        "4": ("4TOL", "OL4T", "OVERLOCK4THREAD", "OVERLOCK04THREAD", "OVERLOCK04THREADMACHINE"),
        "5": ("5TOL", "OL5T", "OVERLOCK5THREAD", "OVERLOCK05THREAD", "OVERLOCK05THREADMACHINE"),
        "6": ("6TOL", "OL6T", "OVERLOCK6THREAD", "OVERLOCK06THREAD", "OVERLOCK06THREADMACHINE"),
    },
    "FL": {
        "": ("FL", "FLOCK", "FLATLOCK", "FLATLOCKMACHINE"),
        "CS": ("COVERSTITCH", "CSMN", "COVERSTITCHFLATBED"),
    },
    "KS": {"": (
        "KS", "KNS", "KANSAI", "KANSAISPECIAL", "MNCS", "MULTINEEDLECHAINSTITCH",
        "MULTINEEDLECHAINSTITCHMACHINEKANSAI",
    )},
    "FOA": {"": ("FOA", "FEEDOFFTHEARM", "FEEDOFTHEARM")},
    "BT": {"": ("BT", "BTK", "BARTACK", "BARTACKMACHINE")},
    "BH": {"": ("BH", "BHOLE", "BUTTONHOLE", "BUTTONHOLEMACHINE")},
    "EH": {"": ("EBH", "EYEHOLE", "EYELETHOLE", "EYELETBUTTONHOLE")},
    "EYELET": {"": ("EYELET", "EYELETATTACH")},
    "BA": {"": ("BA", "BATT", "BS", "BUTTONATTACH", "BUTTONSTITCH", "BUTTONSEW", "BUTTONSEWING")},
    "SNAP": {"": ("SNAP", "SB", "SNAPBUTTON", "SNAPBUTTONATTACH")},
    "SST": {"": ("SST", "SZS", "SIZESTAMPING", "STAMPING")},
    "SEAL": {"": ("HEATSEAL", "SS", "SEAMSEALING", "SEAMSEAL")},
    "HP": {"": ("HP", "HEATPRESS")},
    "ZZ": {"": ("ZZ", "ZIGZAG")},
    # work done by hand or at a table: the position needs no sewing machine
    "HELPER": {"": ("HELPER", "MANUAL", "HANDWORK")},
    "IRON": {"": ("IRON", "IRONING", "IRONMAN", "IRONTABLE")},
}
_NO_MACHINE = {"HELPER", "IRON"}

_LOOKUP: dict[str, tuple[str, str]] = {
    name: (family, variant)
    for family, variants in _FAMILIES.items()
    for variant, names in variants.items()
    for name in names
}


def _key(name) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(name or "").upper())


# Names learnt at run time: the ERP machine library gives a short and a full
# name for each machine ("PSM" / "Pocket Setter Machine"), which are the same.
_EXTRA: dict[str, str] = {}


def register_aliases(pairs) -> None:
    """Teach the matcher that each (name, same_as) pair is one machine. Names
    already known above keep their meaning."""
    for name, same_as in pairs:
        a, b = _key(name), _key(same_as)
        if a and b and a != b and a not in _LOOKUP:
            _EXTRA[a] = b


def canonical(name) -> tuple[str, str]:
    """(family, variant) of a machine type name. An unknown name is its own
    family, so two records spelling it the same way still match."""
    key = _key(name)
    if not key:
        return ("", "")
    if key not in _LOOKUP:
        key = _EXTRA.get(key, key)
    return _LOOKUP.get(key, (key, ""))


def needs_machine(name) -> bool:
    """False for helper / iron positions — there is no machine to assign."""
    return canonical(name)[0] not in _NO_MACHINE


def match_level(wanted, have) -> int:
    """How well a machine of type ``have`` serves a position asking for
    ``wanted``: EXACT, COMPATIBLE or NONE."""
    w, h = canonical(wanted), canonical(have)
    if not w[0] or w[0] != h[0]:
        return NONE
    if w[1] == h[1]:
        return EXACT
    return COMPATIBLE if not w[1] or not h[1] else NONE


def assign(slots: list[dict], mine: list[dict], others: list[dict] | None = None) -> dict:
    """Give every position a machine of its type.

    ``mine`` are the line's own machines, ``others`` those of other lines
    (dicts with ``machine_no``, ``machine_type``, ``id``, ``line_no``). Exact
    matches are handed out first across the whole line, so a machine that fits
    one position exactly is not spent on a position it only roughly fits.
    Order of preference per position: own line exact, own line compatible,
    another line exact, another line compatible (a transfer suggestion).
    Positions still without a machine are flagged ``machine_missing``; helper
    and iron positions need none and are never flagged.
    """
    others = others or []
    used: set[str] = set()
    picked: dict[int, tuple[dict, int, bool]] = {}

    def hand_out(pool: list[dict], level: int, borrowed: bool) -> None:
        for i, slot in enumerate(slots):
            if i in picked or not needs_machine(slot.get("machine_type")):
                continue
            for m in pool:
                if m["machine_no"] in used:
                    continue
                if match_level(slot.get("machine_type"), m.get("machine_type")) == level:
                    used.add(m["machine_no"])
                    picked[i] = (m, level, borrowed)
                    break

    hand_out(mine, EXACT, False)
    hand_out(mine, COMPATIBLE, False)
    hand_out(others, EXACT, True)
    hand_out(others, COMPATIBLE, True)

    out, transfers = [], []
    short: dict[str, int] = {}
    counts = {"positions": len(slots), "assigned": 0, "borrowed": 0, "no_machine_needed": 0, "unassigned": 0}
    for i, slot in enumerate(slots):
        row = {**slot, "machine_no": None, "machine_id": None, "transfer": None,
               "machine_missing": False, "machine_actual_type": None, "type_match": None}
        if i in picked:
            m, level, borrowed = picked[i]
            row.update(
                machine_no=m["machine_no"], machine_id=m.get("id"),
                machine_actual_type=m.get("machine_type"),
                type_match="exact" if level == EXACT else "compatible",
            )
            counts["assigned"] += 1
            if borrowed:
                row["transfer"] = {"machine_no": m["machine_no"], "from_line": m.get("line_no")}
                transfers.append({"station_no": slot.get("station_no"), "slot_no": slot.get("slot_no"),
                                  **row["transfer"]})
                counts["borrowed"] += 1
        elif not needs_machine(slot.get("machine_type")):
            counts["no_machine_needed"] += 1
        else:
            row["machine_missing"] = True
            counts["unassigned"] += 1
            name = (slot.get("machine_type") or "").strip() or "?"
            short[name] = short.get(name, 0) + 1
        out.append(row)
    summary = {**counts, "short": [{"machine_type": t, "count": n} for t, n in sorted(short.items())]}
    return {"stations": out, "transfers": transfers, "summary": summary}


def with_listed_machines(slots: list[dict], machines: list[dict]) -> list[dict]:
    """The positions with every assigned machine carrying the id and type it
    has in the machine list now (a machine that was registered again has a
    new id), and the type match that follows from it. A machine that is no
    longer listed keeps what the position had."""
    listed = {str(m["machine_no"]): m for m in machines}
    out = []
    for slot in slots:
        m = listed.get(str(slot.get("machine_no") or ""))
        if m:
            actual = m.get("machine_type") or None
            slot = {**slot, "machine_id": m.get("id"), "machine_actual_type": actual}
            if needs_machine(slot.get("machine_type")):
                level = match_level(slot.get("machine_type"), actual)
                slot["type_match"] = "exact" if level == EXACT else "compatible" if level > NONE else "mismatch"
        out.append(slot)
    return out


def availability(types: list[str], machines: list[dict]) -> dict[str, int | None]:
    """For each wanted type, how many of ``machines`` can serve it (``None``
    when the position needs no machine)."""
    return {
        t: (sum(1 for m in machines if match_level(t, m.get("machine_type")) > NONE) if needs_machine(t) else None)
        for t in types
    }
