from datetime import datetime, timezone
from unittest.mock import patch

from django.test import override_settings
from rest_framework.test import APITestCase

from coaching.models import CoachClient, WeeklyAnswer
from coaching.tests import make, User
from programs.models import OwnWorkout


@override_settings(ROOT_URLCONF="coaching.weekly_urls")
class WeeklyTests(APITestCase):
    def setUp(self):
        self.coach = make("trainer", User.Roles.COACH)
        self.user = make("runner")
        self.link = CoachClient.objects.create(
            coach=self.coach, client=self.user
        )
        self.settings = dict(client=self.user.pk, enabled=True, hour=18)
        self.body = dict(
            monday="2026-12-21", rating=4, feeling=3, changes="yes"
        )

    def request_as(self, user, path="weekly/", data=None):
        self.client.force_authenticate(user)
        if data is None:
            return self.client.get("/" + path)
        return self.client.post("/" + path, data, format="json")

    def enable(self):
        self.assertEqual(
            self.request_as(
                self.coach, "coach/weekly/", self.settings
            ).status_code,
            200,
        )
        self.body["survey"] = self.request_as(self.user).data["survey"]

    def test_schedule(self):
        self.assertFalse(self.request_as(self.user).data)
        self.enable()
        for day, hour, active in [
            (27, 14, False),
            (27, 15, True),
            (28, 18, True),
            (28, 19, False),
            (29, 12, False),
        ]:
            now = datetime(2026, 12, day, hour, tzinfo=timezone.utc)
            with patch("coaching.weekly.timezone.now", return_value=now):
                self.assertEqual(
                    bool(self.request_as(self.user).data["monday"]), active
                )
                if not active:
                    self.assertEqual(
                        self.request_as(
                            self.user, data=self.body
                        ).status_code,
                        400,
                    )

    @patch(
        "coaching.weekly.timezone.now",
        return_value=datetime(2026, 12, 27, 16, tzinfo=timezone.utc),
    )
    def test_answer(self, clock):
        self.enable()
        OwnWorkout.objects.create(
            user=self.user,
            done_on="2026-12-26",
            kind="run",
            minutes=35,
            effort=7,
            done=True,
        )
        self.assertEqual(
            self.request_as(
                self.user, data=dict(self.body, rating=6)
            ).status_code,
            400,
        )
        for _ in range(2):
            self.assertEqual(
                self.request_as(self.user, data=self.body).status_code, 200
            )
        answer = WeeklyAnswer.objects.get()
        self.assertEqual(answer.stats["minutes"], 35)
        self.assertEqual(answer.stats["rpe"], 7)
        other = make("other", User.Roles.COACH)
        reply = dict(client=self.user.pk, answer=answer.pk, reply="Спасибо")
        self.assertEqual(
            self.request_as(other, "coach/weekly/", reply).status_code, 403
        )
        self.assertEqual(
            self.request_as(self.coach, "coach/weekly/", reply).data[
                "answers"
            ][0]["viewed"],
            True,
        )
        self.assertEqual(
            self.request_as(self.user).data["answers"][0]["reply"],
            "Спасибо",
        )
        self.link.delete()
        self.assertFalse(
            self.request_as(self.coach, "coach/weekly/").data["answers"]
        )
        self.assertFalse(self.request_as(self.user).data)

    @patch(
        "coaching.weekly.timezone.now",
        return_value=datetime(2026, 12, 27, 16, tzinfo=timezone.utc),
    )
    def test_disabled_and_empty(self, clock):
        self.enable()
        self.request_as(
            self.coach, "coach/weekly/", dict(self.settings, enabled=False)
        )
        self.assertIsNone(self.request_as(self.user).data["monday"])
        self.assertEqual(
            self.request_as(self.user, data=self.body).status_code, 400
        )
        self.enable()
        result = self.request_as(self.user, data=self.body).data["answers"][
            0
        ]
        self.assertIsNone(result["stats"]["rpe"])
        self.assertIsNone(result["stats"]["minutes"])
        self.assertEqual(
            self.request_as(self.user, "coach/weekly/").status_code, 403
        )
        self.assertEqual(
            self.request_as(
                self.coach,
                "coach/weekly/",
                dict(client=self.user.pk, answer=result["id"]),
            ).status_code,
            200,
        )
        self.assertTrue(
            self.request_as(self.coach, "coach/weekly/").data["answers"][0][
                "viewed"
            ]
        )
