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
        ("core", "0044_mediaasset"),
    ]

    operations = [
        migrations.AddField(
            model_name="circlemember",
            name="organizer_requested",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="Outing",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("title", models.CharField(max_length=200)),
                ("category", models.CharField(default="other", max_length=20)),
                ("notes", models.CharField(blank=True, max_length=500)),
                ("when_at", models.DateTimeField(blank=True, null=True)),
                ("when_text", models.CharField(blank=True, max_length=120)),
                ("capacity", models.PositiveSmallIntegerField(default=1)),
                ("status", models.CharField(default="open", max_length=10)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("circle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="outings", to="core.circle")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("completed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("source_appointment", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="core.appointment")),
            ],
            options={"db_table": "outings", "ordering": ["status", "when_at", "-created_at"]},
        ),
        migrations.CreateModel(
            name="OutingSignup",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("circle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="core.circle")),
                ("outing", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="signups", to="core.outing")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "outing_signups"},
        ),
        migrations.AddConstraint(
            model_name="outingsignup",
            constraint=models.UniqueConstraint(fields=["outing", "user"], name="uq_outing_user"),
        ),
        migrations.RunSQL(_policy("outings"), _drop("outings")),
        migrations.RunSQL(_policy("outing_signups"), _drop("outing_signups")),
    ]
