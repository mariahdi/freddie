import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

UID = "current_app_user_id()"
MEMBER = f"circle_id IN (SELECT circle_id FROM circle_members WHERE user_id = {UID})"


def _policy(table):
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY circle_isolation ON {table} USING ({MEMBER}) WITH CHECK ({MEMBER})",
    ]


def _drop(table):
    return [
        f"DROP POLICY IF EXISTS circle_isolation ON {table}",
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
    ]


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0045_outings"),
    ]

    operations = [
        migrations.CreateModel(
            name="SuggestionLove",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("circle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="core.circle")),
                ("suggestion", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="loves", to="core.suggestion")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "suggestion_loves"},
        ),
        migrations.AddConstraint(
            model_name="suggestionlove",
            constraint=models.UniqueConstraint(fields=["suggestion", "user"], name="uq_suggestion_love"),
        ),
        migrations.RunSQL(_policy("suggestion_loves"), _drop("suggestion_loves")),
    ]
