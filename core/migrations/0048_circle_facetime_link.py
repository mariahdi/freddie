from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0047_drop_video"),
    ]

    operations = [
        migrations.AddField(
            model_name="circle",
            name="facetime_link",
            field=models.URLField(blank=True, max_length=500),
        ),
    ]
