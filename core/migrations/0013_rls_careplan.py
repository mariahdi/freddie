"""RLS for care_plans — circle-scoped like all tenant data."""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


class Migration(migrations.Migration):
    dependencies = [("core", "0012_careplan")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE care_plans ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE care_plans FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY circle_isolation ON care_plans USING ({MEMBER}) WITH CHECK ({MEMBER})",
            ],
            [
                "DROP POLICY IF EXISTS circle_isolation ON care_plans",
                "ALTER TABLE care_plans NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE care_plans DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
