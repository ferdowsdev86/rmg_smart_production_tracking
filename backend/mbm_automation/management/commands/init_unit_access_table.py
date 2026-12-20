"""Create the ``user_unit_access`` table (unit-wise separation, see core/units.py).

    python manage.py init_unit_access_table

Idempotent (``CREATE TABLE IF NOT EXISTS``). Raw DDL because this venv's MySQL
driver blocks migrations.
"""

from django.core.management.base import BaseCommand

from core import units


class Command(BaseCommand):
    help = "Create the user_unit_access table (per-user unit grants)."

    def handle(self, *args, **options):
        units.ensure_table()
        self.stdout.write(self.style.SUCCESS(f"Table '{units.TABLE}' is ready."))
