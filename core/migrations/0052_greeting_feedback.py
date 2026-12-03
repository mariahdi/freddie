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
        ("core", "0051_alter_outing_category_alter_outing_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="GreetingComment",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("body", models.CharField(max_length=500)),
                ("author", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("circle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="core.circle")),
                ("greeting", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="comments", to="core.greeting")),
            ],
            options={"db_table": "greeting_comments", "ordering": ["created_at"]},
        ),
        migrations.CreateModel(
            name="GreetingFavorite",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("circle", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to="core.circle")),
                ("greeting", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="favorites", to="core.greeting")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "greeting_favorites"},
        ),
        migrations.AddConstraint(
            model_name="greetingfavorite",
            constraint=models.UniqueConstraint(fields=["greeting", "user"], name="uq_greeting_favorite"),
        ),
        migrations.RunSQL(_policy("greeting_comments"), _drop("greeting_comments")),
        migrations.RunSQL(_policy("greeting_favorites"), _drop("greeting_favorites")),
    ]
