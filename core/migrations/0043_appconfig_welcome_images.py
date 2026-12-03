from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0042_circlemember_reminders_sent"),
    ]

    operations = [
        migrations.AddField(
            model_name="appconfig",
            name="welcome_images",
            field=models.JSONField(default=dict),
        ),
    ]
