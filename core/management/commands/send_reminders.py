"""Fire due reminders (meds / tasks / appointments / dates / journal) as push +
email, once each. Run frequently (e.g. a Render Cron Job every 30 min).

Per-user under their own RLS context; de-dupes with CircleMember.reminders_sent
so the same reminder isn't sent twice in a day.

    python manage.py send_reminders
"""
from django.conf import settings
from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from core import email as emailmod
from core import models as m
from core import push as pushmod
from core import reminders
from core import sms as smsmod
from core.db import acting_as


class Command(BaseCommand):
    help = "Send due reminders via push + email + text, de-duplicated per day."

    def handle(self, *args, **options):
        today = timezone.localdate().isoformat()
        pushed = emailed = texted = 0
        deferred_quiet = failed = 0
        for user in User.objects.all().iterator():
            with acting_as(user.pk):
                for cm in m.CircleMember.objects.filter(user=user).select_related("circle"):
                    alerts = reminders.due_reminders(cm.circle, user)
                    if not alerts:
                        continue
                    done = set((cm.reminders_sent or {}).get(today, []))
                    fresh = [a for a in alerts if a.get("key") and a["key"] not in done]
                    if not fresh:
                        continue
                    url = reverse("circle_detail", args=[cm.circle_id])
                    link = settings.SITE_URL.rstrip("/") + url
                    ch = cm.notif_channels or {}
                    quiet = pushmod.in_quiet_hours(ch)
                    for a in fresh:
                        delivered = False
                        if not quiet:
                            sent = pushmod.send_to_user(user, a["title"], a["sub"], url, tag="reminder")
                            pushed += sent
                            delivered = delivered or sent > 0
                        if ch.get("email") and user.email:
                            if emailmod.send_email(user.email, a["title"], f"<p>{a['sub']}</p>"):
                                emailed += 1
                                delivered = True
                        # Text only outside quiet hours (a text always buzzes the phone).
                        if ch.get("sms") and user.phone and not quiet:
                            if smsmod.send_sms(user.phone, f"{a['title']} — {a['sub']}\n{link}"):
                                texted += 1
                                delivered = True
                        if delivered:
                            done.add(a["key"])
                        elif quiet:
                            deferred_quiet += 1
                        else:
                            failed += 1
                    cm.reminders_sent = {today: sorted(done)}  # keep only today's keys
                    cm.save(update_fields=["reminders_sent"])
        self.stdout.write(self.style.SUCCESS(
            f"Reminders — push:{pushed} email:{emailed} text:{texted} deferred_quiet:{deferred_quiet} failed:{failed}"
        ))
