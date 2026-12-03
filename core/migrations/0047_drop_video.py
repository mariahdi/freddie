from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0046_suggestion_loves"),
    ]

    operations = [
        migrations.DeleteModel(name="MediaAsset"),
        migrations.RemoveField(model_name="appconfig", name="learn_videos"),
        migrations.RemoveField(model_name="appconfig", name="walkthrough_url"),
    ]
