"""Create (or update) an ordinary app user and grant their units.

    python manage.py create_unit_user <username> <password> <unit> [<unit> ...]
    python manage.py create_unit_user <username> <password> --all

``<unit>`` is an ERP unit id or short name (``2`` or ``CEIL``). A new user is
a normal account (not staff, not superuser). For an existing user the password
is updated and the given units REPLACE the current grants.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from core import units


class Command(BaseCommand):
    help = "Create/update a normal user and set the units they may access."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("password")
        parser.add_argument("units", nargs="*", help="unit ids or short names")
        parser.add_argument("--all", action="store_true", help="grant every unit")

    def handle(self, *args, **options):
        User = get_user_model()
        username = options["username"].strip()
        if not username or not options["password"]:
            raise CommandError("username and password are required")
        if options["all"]:
            wanted = [u["id"] for u in units.all_units()]
        else:
            if not options["units"]:
                raise CommandError("give at least one unit (or --all)")
            try:
                wanted = [units.resolve_unit_arg(v) for v in options["units"]]
            except ValueError as exc:
                raise CommandError(str(exc))

        user = User.objects.filter(username=username).first()
        created = user is None
        if created:
            user = User(username=username, is_staff=False, is_superuser=False)
        user.set_password(options["password"])
        user.is_active = True
        user.save()

        units.ensure_table()
        units.set_user_units(user, wanted, granted_by="create_unit_user command")
        names = ", ".join(u["short_name"] for u in units.user_units(user)) or "no units"
        self.stdout.write(
            self.style.SUCCESS(
                f"{'Created' if created else 'Updated'} user '{username}' "
                f"(password set); units: {names}"
            )
        )
