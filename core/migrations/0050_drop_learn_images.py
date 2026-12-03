from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0049_landingvideo"),
    ]

    operations = [
        migrations.RemoveField(model_name="appconfig", name="learn_images"),
    ]
