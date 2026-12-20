"""Grant a user the units they may work in (unit-wise separation).

    python manage.py set_user_units <username> <unit> [<unit> ...]
    python manage.py set_user_units <username> --all
    python manage.py set_user_units <username> --none
    python manage.py set_user_units --list

``<unit>`` is an ERP unit id or short name (``3`` or ``AQL``). The given units
REPLACE the user's current grants. A user with several units gets a unit
switcher after login; a user with one unit only ever sees that unit; a user
with none cannot use the app.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from core import units


class Command(BaseCommand):
    help = "Set the units a user may access (replaces their current grants)."

    def add_arguments(self, parser):
        parser.add_argument("username", nargs="?")
        parser.add_argument("units", nargs="*", help="unit ids or short names")
        parser.add_argument("--all", action="store_true", help="grant every unit")
        parser.add_argument("--none", action="store_true", help="remove every grant")
        parser.add_argument("--list", action="store_true", help="show units and grants")

    def handle(self, *args, **options):
        User = get_user_model()
        units.ensure_table()

        if options["list"]:
            self.stdout.write("Units:")
            for u in units.all_units():
                self.stdout.write(f"  {u['id']:>3}  {u['short_name']:<8} {u['name']}")
            self.stdout.write("Grants:")
            for user in User.objects.order_by("username"):
                names = ", ".join(u["short_name"] for u in units.user_units(user)) or "—"
                self.stdout.write(f"  {user.get_username():<20} {names}")
            return

        username = (options["username"] or "").strip()
        if not username:
            raise CommandError("username is required (or use --list)")
        user = User.objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"User '{username}' does not exist.")

        if options["none"]:
            wanted = []
        elif options["all"]:
            wanted = [u["id"] for u in units.all_units()]
        else:
            if not options["units"]:
                raise CommandError("give at least one unit (or --all / --none)")
            try:
                wanted = [units.resolve_unit_arg(v) for v in options["units"]]
            except ValueError as exc:
                raise CommandError(str(exc))

        units.set_user_units(user, wanted, granted_by="set_user_units command")
        names = ", ".join(u["short_name"] for u in units.user_units(user)) or "no units"
        self.stdout.write(self.style.SUCCESS(f"{username}: {names}"))
