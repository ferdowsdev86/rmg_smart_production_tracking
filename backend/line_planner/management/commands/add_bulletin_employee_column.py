"""Add the Operation Bulletin's ``employee_id`` column to the ERP table
``mbm_ie.operation_breakdown_child`` (after ``layout_id``).

Run once per database (idempotent):
    python manage.py add_bulletin_employee_column
"""

from django.core.management.base import BaseCommand

from line_planner import erp_bulletin


class Command(BaseCommand):
    help = "Add operation_breakdown_child.employee_id (raw DDL, idempotent)."

    def handle(self, *args, **options):
        added = erp_bulletin.ensure_employee_column()
        self.stdout.write(
            self.style.SUCCESS(
                "Added mbm_ie.operation_breakdown_child.employee_id"
                if added
                else "mbm_ie.operation_breakdown_child.employee_id is already there"
            )
        )
