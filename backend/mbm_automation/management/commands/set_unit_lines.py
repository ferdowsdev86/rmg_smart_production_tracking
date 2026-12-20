"""Put ERP lines on a unit's dashboards before they have stations.

    python manage.py set_unit_lines <unit> <line> [<line> ...]
    python manage.py set_unit_lines <unit> <line> --remove
    python manage.py set_unit_lines <unit> --erp-lines
    python manage.py set_unit_lines --list

``<unit>`` is an ERP unit id or short name (``2`` or ``CEIL``); ``<line>`` is
the ERP line name (``10``) or ``id:<hr_line_id>`` when a name is not unique.
A line with stations in ``line_layout`` is on the dashboards already and
needs no entry here.
"""

from django.core.management.base import BaseCommand, CommandError

from core import units


class Command(BaseCommand):
    help = "Track ERP lines on a unit's dashboards (ERP target, no stations needed)."

    def add_arguments(self, parser):
        parser.add_argument("unit", nargs="?")
        parser.add_argument("lines", nargs="*", help="ERP line names or id:<hr_line_id>")
        parser.add_argument("--remove", action="store_true", help="stop tracking the lines")
        parser.add_argument("--erp-lines", action="store_true", help="show the unit's ERP lines")
        parser.add_argument("--list", action="store_true", help="show every tracked line")

    def handle(self, *args, **options):
        units.ensure_lines_table()

        if options["list"]:
            names = {}
            self.stdout.write("Tracked lines:")
            for unit, floor, line in units._all_tracked():
                if unit not in names:
                    names[unit] = {ln["id"]: ln for ln in units.unit_lines(unit)}
                info = units.unit_info(unit) or {"short_name": f"U{unit}"}
                ln = names[unit].get(line, {})
                self.stdout.write(
                    f"  {info['short_name']:<8} line {ln.get('name', '?'):<12} "
                    f"(hr_line_id {line}, floor {floor} {ln.get('floor_name', '')})"
                )
            return

        if not options["unit"]:
            raise CommandError("unit is required (or use --list)")
        try:
            unit_id = units.resolve_unit_arg(options["unit"])
        except ValueError as exc:
            raise CommandError(str(exc))
        short = (units.unit_info(unit_id) or {}).get("short_name", unit_id)

        if options["erp_lines"]:
            for ln in units.unit_lines(unit_id):
                self.stdout.write(f"  id:{ln['id']:<5} {ln['name']:<16} {ln['floor_name']}")
            return

        if not options["lines"]:
            raise CommandError("give at least one line (or --erp-lines / --list)")
        try:
            lines = [units.resolve_line_arg(unit_id, v) for v in options["lines"]]
        except ValueError as exc:
            raise CommandError(str(exc))

        for ln in lines:
            label = f"{short} line {ln['name']} (hr_line_id {ln['id']}, {ln['floor_name']})"
            if options["remove"]:
                n = units.remove_tracked_line(unit_id, ln["id"])
                self.stdout.write(f"{label}: " + ("removed" if n else "was not tracked"))
            else:
                units.add_tracked_line(unit_id, ln, added_by="set_unit_lines command")
                self.stdout.write(self.style.SUCCESS(f"{label}: tracked"))
