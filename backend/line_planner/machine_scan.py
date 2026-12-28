"""What a scanned code says about which machine (IoT device) it is.

A station of the line layout gets its IoT device by scanning the label on the
machine, by a scanner gun / typing, or by picking it from the line's machines.
Two kinds of code are understood:

* the QR code the Machine List prints — ``"<name> <brand> <model>, id:<n>"``,
  where ``n`` is the Machine List row;
* the machine / device number itself — ``310021`` or ``M310021``.
"""

from __future__ import annotations

import re

_LIBRARY_ID = re.compile(r"\bid\s*[:=]\s*(\d+)\s*$", re.IGNORECASE)
_MACHINE_NO = re.compile(r"^\s*(?:M(?:C|/C)?[\s\-#:]*)?(\d{2,9})\s*$", re.IGNORECASE)


def parse_code(code) -> tuple[str, int] | None:
    """``("library_id", n)`` for a Machine List QR, ``("machine_no", n)`` for a
    plain machine number, ``None`` when the code is neither."""
    text = str(code or "").strip()
    if not text:
        return None
    m = _LIBRARY_ID.search(text)
    if m:
        return ("library_id", int(m.group(1)))
    m = _MACHINE_NO.match(text)
    if m:
        return ("machine_no", int(m.group(1)))
    return None


def describe(machine: dict, *, line_no, wanted_type, match_level) -> dict:
    """The machine as the layout page needs it: is it on this line, and does
    its type serve the station's machine type."""
    return {
        **machine,
        "same_line": str(machine.get("line_no")) == str(line_no),
        "type_match": bool(wanted_type) and match_level(wanted_type, machine.get("machine_type")) > 0,
    }
