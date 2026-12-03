"""Weekly newsletter — email every member who has email notifications on.

Run on a schedule (e.g. a Render Cron Job, weekly). Iterates per user under
their own RLS context, so it reads only circles that user belongs to — no
bypass role needed.

    python manage.py send_digests
"""
from django.core.management.base import BaseCommand

from accounts.models import User
from core import email as emailmod
from core import models as m
from core import newsletter
from core.db import acting_as


class Command(BaseCommand):
    help = "Email the weekly digest to members who opted into email."

    def handle(self, *args, **options):
        sent = 0
        for user in User.objects.all().iterator():
            if not user.email:
                continue
            with acting_as(user.pk):
                for cm in m.CircleMember.objects.filter(user=user).select_related("circle"):
                    if not (cm.notif_channels or {}).get("email"):
                        continue
                    html = newsletter.weekly_html(cm.circle, user.full_name)
                    if emailmod.send_email(user.email, f"This week in {cm.circle.name}", html):
                        sent += 1
        self.stdout.write(self.style.SUCCESS(f"Digests sent: {sent}"))
