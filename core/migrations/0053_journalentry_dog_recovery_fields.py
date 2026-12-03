from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0052_greeting_feedback"),
    ]

    operations = [
        migrations.AddField(
            model_name="journalentry",
            name="walk_minutes",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="incision_ok",
            field=models.BooleanField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="cone_on",
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
