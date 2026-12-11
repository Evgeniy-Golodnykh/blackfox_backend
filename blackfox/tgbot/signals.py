from django.db.models.signals import post_save
from django.dispatch import receiver

from tgbot import onboarding
from tgbot.models import TelegramAccount
from training.models import Project


@receiver(post_save, sender=Project, dispatch_uid='tgbot_plan_ready')
def offer_reports_when_plan_is_ready(sender, instance, created, **kwargs):
    """The coach just created the plan: tell the client in Telegram (and
    offer the reports if they're off)."""

    if not created:
        return
    user = instance.user
    linked = TelegramAccount.objects.filter(user=user, can_write=True)
    if linked.exists():
        onboarding.send_later(user, onboarding.plan_ready)
