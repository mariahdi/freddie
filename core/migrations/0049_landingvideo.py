import django.db.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0048_circle_facetime_link"),
    ]

    operations = [
        migrations.CreateModel(
            name="LandingVideo",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("content_type", models.CharField(max_length=100)),
                ("size", models.PositiveIntegerField(default=0)),
                ("data", models.BinaryField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"db_table": "landing_video"},
        ),
    ]
