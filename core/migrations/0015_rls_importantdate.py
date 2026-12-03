"""RLS for important_dates — circle-scoped like all tenant data."""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


class Migration(migrations.Migration):
    dependencies = [("core", "0014_importantdate")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE important_dates ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE important_dates FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY circle_isolation ON important_dates USING ({MEMBER}) WITH CHECK ({MEMBER})",
            ],
            [
                "DROP POLICY IF EXISTS circle_isolation ON important_dates",
                "ALTER TABLE important_dates NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE important_dates DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
