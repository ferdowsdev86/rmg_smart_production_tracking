"""Add the "who made the defect" columns to ``hour_quality_diffect``.

Quality Check stores the operator the QC inspector tapped with every defect
row of the save. Run once per database (idempotent):
    python manage.py add_qc_defect_operator_columns
"""

from django.core.management.base import BaseCommand

from mbm_automation import qc_defect_operator


class Command(BaseCommand):
    help = "Add hour_quality_diffect operator / machine / station / process columns (raw DDL, idempotent)."

    def handle(self, *args, **options):
        added = qc_defect_operator.ensure_columns()
        self.stdout.write(
            self.style.SUCCESS(
                f"Added to {qc_defect_operator.TABLE}: {', '.join(added)}"
                if added
                else f"{qc_defect_operator.TABLE} already has the operator columns"
            )
        )
