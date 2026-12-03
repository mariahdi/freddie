import datetime
from unittest.mock import patch

from django.core.management import call_command
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.models import User
from core import models as m
from core.db import acting_as
from core.services import create_circle


class ReminderSendCommandTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create(email="alice@example.com", full_name="Alice", phone="+15555550123")
        with acting_as(self.user):
            self.circle = create_circle(self.user, "A")
            self.cm = m.CircleMember.objects.get(circle=self.circle, user=self.user)
            recip = m.CareRecipient.objects.create(circle=self.circle, name="Grandma", created_by=self.user)
            m.Task.objects.create(
                circle=self.circle,
                care_recipient=recip,
                title="Check BP",
                assigned_to=self.user,
                due_at=timezone.now() - datetime.timedelta(hours=1),
                created_by=self.user,
            )

    def _today_keys(self):
        with acting_as(self.user):
            cm = m.CircleMember.objects.get(circle=self.circle, user=self.user)
            return (cm.reminders_sent or {}).get(timezone.localdate().isoformat(), [])

    @patch("core.management.commands.send_reminders.pushmod.send_to_user", return_value=0)
    @patch("core.management.commands.send_reminders.smsmod.send_sms", return_value=False)
    @patch("core.management.commands.send_reminders.emailmod.send_email", return_value=False)
    def test_does_not_mark_done_when_all_delivery_channels_fail(self, _email, _sms, _push):
        with acting_as(self.user):
            self.cm.notif_channels = {"email": True, "sms": True}
            self.cm.save(update_fields=["notif_channels"])

        call_command("send_reminders")

        self.assertEqual(self._today_keys(), [])

    @patch("core.management.commands.send_reminders.pushmod.send_to_user", return_value=0)
    @patch("core.management.commands.send_reminders.smsmod.send_sms", return_value=True)
    @patch("core.management.commands.send_reminders.emailmod.send_email", return_value=False)
    def test_quiet_hours_defer_instead_of_marking_sent(self, _email, sms_send, _push):
        with acting_as(self.user):
            self.cm.notif_channels = {
                "email": False,
                "sms": True,
                "quiet_from": "00:00",
                "quiet_to": "23:59",
            }
            self.cm.save(update_fields=["notif_channels"])

        call_command("send_reminders")
        self.assertEqual(self._today_keys(), [])
        sms_send.assert_not_called()

        with acting_as(self.user):
            self.cm.notif_channels = {"email": False, "sms": True}
            self.cm.save(update_fields=["notif_channels"])

        call_command("send_reminders")
        self.assertEqual(len(self._today_keys()), 1)
