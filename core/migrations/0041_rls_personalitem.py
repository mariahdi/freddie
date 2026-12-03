"""RLS for personal notes/to-dos — user-scoped (only the owner ever sees them)."""
from django.db import migrations

UID = "current_app_user_id()"
OWN = f"user_id = {UID}"


class Migration(migrations.Migration):
    dependencies = [("core", "0040_circlemember_loved_config_personalitem")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE personal_items ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE personal_items FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY own_only ON personal_items USING ({OWN}) WITH CHECK ({OWN})",
            ],
            [
                "DROP POLICY IF EXISTS own_only ON personal_items",
                "ALTER TABLE personal_items NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE personal_items DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
