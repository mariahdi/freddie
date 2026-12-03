from unittest.mock import patch

from django.test import RequestFactory, TransactionTestCase

from accounts.models import User
from core import models as m
from core import views as cv
from core.db import acting_as
from core.services import create_circle


class GreetingFeedbackTests(TransactionTestCase):
    def setUp(self):
        self.rf = RequestFactory()
        self.alice = User.objects.create(email="alice@example.com", full_name="Alice", phone="+15555550124")
        self.bob = User.objects.create(email="bob@example.com", full_name="Bob")
        with acting_as(self.alice):
            self.circle = create_circle(self.alice, "A")
            owner_cm = m.CircleMember.objects.get(circle=self.circle, user=self.alice)
            owner_cm.notif_channels = {"email": True, "sms": True}
            owner_cm.save(update_fields=["notif_channels"])
            self.greeting = m.Greeting.objects.create(
                circle=self.circle,
                author=self.alice,
                body="Welcome to the village",
            )
        with acting_as(self.bob):
            m.CircleMember.objects.create(
                circle=self.circle,
                user=self.bob,
                role=m.CircleRole.CAREGIVER,
            )

    def test_favorite_toggle(self):
        with acting_as(self.bob):
            req = self.rf.post("/")
            req.user = self.bob
            cv.favorite_greeting(req, self.circle.id, self.greeting.id)
            self.assertTrue(m.GreetingFavorite.objects.filter(greeting=self.greeting, user=self.bob).exists())

        with acting_as(self.bob):
            req = self.rf.post("/")
            req.user = self.bob
            cv.favorite_greeting(req, self.circle.id, self.greeting.id)
            self.assertFalse(m.GreetingFavorite.objects.filter(greeting=self.greeting, user=self.bob).exists())

    def test_comment_on_greeting(self):
        with acting_as(self.bob):
            req = self.rf.post("/", data={"body": "So glad to be here"})
            req.user = self.bob
            cv.comment_greeting(req, self.circle.id, self.greeting.id)
            comment = m.GreetingComment.objects.filter(greeting=self.greeting, author=self.bob).first()
            self.assertIsNotNone(comment)
            self.assertEqual(comment.body, "So glad to be here")

    @patch("core.views.smsmod.send_sms", return_value=True, create=True)
    @patch("core.views.emailmod.send_email", return_value=True, create=True)
    @patch("core.views.pushmod.send_to_user", return_value=1)
    def test_favorite_notifies_author_channels(self, push_send, email_send, sms_send):
        with acting_as(self.bob):
            req = self.rf.post("/")
            req.user = self.bob
            cv.favorite_greeting(req, self.circle.id, self.greeting.id)
        self.assertTrue(push_send.called)
        self.assertTrue(email_send.called)
        self.assertTrue(sms_send.called)

    @patch("core.views.smsmod.send_sms", return_value=True, create=True)
    @patch("core.views.emailmod.send_email", return_value=True, create=True)
    @patch("core.views.pushmod.send_to_user", return_value=1)
    def test_comment_notifies_author_channels(self, push_send, email_send, sms_send):
        with acting_as(self.bob):
            req = self.rf.post("/", data={"body": "You are loved"})
            req.user = self.bob
            cv.comment_greeting(req, self.circle.id, self.greeting.id)
        self.assertTrue(push_send.called)
        self.assertTrue(email_send.called)
        self.assertTrue(sms_send.called)
