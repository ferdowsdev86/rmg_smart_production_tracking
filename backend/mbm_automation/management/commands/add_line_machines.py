"""Put station machines on a sewing line (and in the Machine List).

    python manage.py add_line_machines <unit> <line> <machine> [<machine> ...] --type SNAL
    python manage.py add_line_machines CEIL 10 20001 20002 --type SNAL

``<unit>`` is an ERP unit id or short name; ``<line>`` the ERP line name
(``10``) or ``id:<hr_line_id>``. Each machine gets a station row in
``mbm_automation.line_layout`` — from then on its punches and scans show on
that unit's dashboards — and an entry in ``machin_library`` (Machine List)
unless ``--no-machine-list`` is given. Machines already present are left as
they are, apart from the type when ``--type`` is given.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone

from core import units


class Command(BaseCommand):
    help = "Add station machines to a line of a unit."

    def add_arguments(self, parser):
        parser.add_argument("unit")
        parser.add_argument("line")
        parser.add_argument("machines", nargs="+", type=int)
        parser.add_argument("--type", default="", help="machine type, e.g. SNAL")
        parser.add_argument("--no-machine-list", action="store_true")

    def handle(self, *args, **options):
        try:
            unit_id = units.resolve_unit_arg(options["unit"])
            line = units.resolve_line_arg(unit_id, options["line"])
        except ValueError as exc:
            raise CommandError(str(exc))
        mtype = options["type"].strip()
        short = (units.unit_info(unit_id) or {}).get("short_name", unit_id)
        where = f"{short} line {line['name']} ({line['floor_name']})"

        with connections["mbm_automation"].cursor() as cur:
            cur.execute(
                "SELECT COALESCE(MAX(m_sl), 0) FROM line_layout WHERE line_no = %s",
                [line["id"]],
            )
            next_sl = int(cur.fetchone()[0] or 0)
            for m in options["machines"]:
                cur.execute(
                    "SELECT line_no, unit_id FROM line_layout WHERE machin_no = %s", [m]
                )
                row = cur.fetchone()
                if row and (int(row[0]), int(row[1] or 0)) != (line["id"], unit_id):
                    raise CommandError(
                        f"Machine {m} is already on another line "
                        f"(hr_line_id {row[0]}, unit {row[1]}) — not changed."
                    )
                if row:
                    if mtype:
                        cur.execute(
                            "UPDATE line_layout SET machin_name = %s WHERE machin_no = %s",
                            [mtype, m],
                        )
                    self.stdout.write(f"{m}: already on {where}")
                    continue
                next_sl += 1
                cur.execute(
                    "INSERT INTO line_layout (line_type, line_no, floor, machin_no, "
                    "machin_name, m_sl, layout_id, unit_id) "
                    "VALUES (1, %s, %s, %s, %s, %s, 0, %s)",
                    [line["id"], line["floor_id"], m, mtype, next_sl, unit_id],
                )
                self.stdout.write(self.style.SUCCESS(f"{m}: added to {where}"))

        if options["no_machine_list"]:
            return
        with connections["default"].cursor() as cur:
            for m in options["machines"]:
                cur.execute("SELECT id FROM machin_library WHERE machin_no = %s", [m])
                if cur.fetchone():
                    if mtype:
                        cur.execute(
                            "UPDATE machin_library SET machin_name = %s "
                            "WHERE machin_no = %s AND unit = %s",
                            [mtype, m, unit_id],
                        )
                    self.stdout.write(f"{m}: already in the Machine List")
                    continue
                cur.execute(
                    "INSERT INTO machin_library (machin_no, machin_name, brand, model_no, "
                    "floor, is_active, created_at, owner, unit, line, supplier_name, "
                    "install_date) VALUES (%s, %s, '', '', %s, 1, %s, NULL, %s, %s, '', "
                    "'0000-00-00')",
                    [m, mtype, line["floor_id"], timezone.now().replace(tzinfo=None),
                     unit_id, line["id"]],
                )
                self.stdout.write(self.style.SUCCESS(f"{m}: added to the Machine List"))
