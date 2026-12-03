"""RLS for the village greetings wall — same circle-scoped policy as other data."""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


class Migration(migrations.Migration):
    dependencies = [("core", "0009_greeting")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE greetings ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE greetings FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY circle_isolation ON greetings USING ({MEMBER}) WITH CHECK ({MEMBER})",
            ],
            [
                "DROP POLICY IF EXISTS circle_isolation ON greetings",
                "ALTER TABLE greetings NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE greetings DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
