"""The «confirm your e-mail» letter: sent in the background after the
request is done, so a slow mail server never holds up sign-up; a failure
is logged, never shown to the person."""

import logging
import threading
from datetime import timedelta

from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.utils import timezone
from djoser.utils import decode_uid

from users.email import ActivationEmail

logger = logging.getLogger(__name__)
PENDING_DAYS = 3


def send_confirmation(request, user):
    def send():
        try:
            ActivationEmail(request, {'user': user}).send([user.email])
        except Exception as err:
            logger.warning('Confirmation letter to %s failed: %s', user.pk,
                           type(err).__name__)

    transaction.on_commit(
        lambda: threading.Thread(target=send, daemon=True).start())


def user_from_link(model, uid, token):
    """The user the letter's link was made for, or None."""

    try:
        user = model.objects.get(pk=decode_uid(uid))
    except (model.DoesNotExist, ValueError, TypeError, OverflowError):
        return None
    return user if default_token_generator.check_token(user, token) else None


def confirm(user):
    """The link was opened: the e-mail is the person's. A sign-up from
    before (inactive until now) is let in; a blocked account stays
    blocked."""

    if user.email_confirmed:
        return
    user.email_confirmed = True
    # Only a sign-up from before could be inactive while waiting for this
    # link (its link lives 3 days); anyone else inactive was blocked.
    if not user.is_active and user.date_joined >= timezone.now() - timedelta(
            days=PENDING_DAYS):
        user.is_active = True
    user.save(update_fields=['email_confirmed', 'is_active'])
