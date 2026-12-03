"""RLS for the suggestion box — circle-scoped, same as greetings.

Scoped by circle membership only (not author), so anonymous suggestions — where
author is null — are still readable/writable by the circle like any other row.
"""
from django.db import migrations

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


class Migration(migrations.Migration):
    dependencies = [("core", "0028_suggestion")]
    operations = [
        migrations.RunSQL(
            [
                "ALTER TABLE suggestions ENABLE ROW LEVEL SECURITY",
                "ALTER TABLE suggestions FORCE ROW LEVEL SECURITY",
                f"CREATE POLICY circle_isolation ON suggestions USING ({MEMBER}) WITH CHECK ({MEMBER})",
            ],
            [
                "DROP POLICY IF EXISTS circle_isolation ON suggestions",
                "ALTER TABLE suggestions NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE suggestions DISABLE ROW LEVEL SECURITY",
            ],
        ),
    ]
