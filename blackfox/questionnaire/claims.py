"""Linking an application sent before there was an account to the account:
by the one-time token the device kept (or an admin's invite link)."""

from django.utils import timezone

from questionnaire import flow
from questionnaire.models import Questionnaire
from questionnaire.tokens import hash_claim_token


def claim(user, token):
    """The application behind this token, now the user's — or None if the
    token is unknown, used or expired."""

    if not token:
        return None
    questionnaire = Questionnaire.objects.filter(
        claim_token_hash=hash_claim_token(token),
        user__isnull=True,
        claim_token_expires_at__gt=timezone.now(),
    ).first()
    # Conditional update: two claims at once can't both win.
    claimed = questionnaire is not None and Questionnaire.objects.filter(
        pk=questionnaire.pk, user__isnull=True,
    ).update(
        user=user,
        claim_token_hash='',
        claim_token_expires_at=None,
    )
    if not claimed:
        return None
    questionnaire.refresh_from_db()
    flow.follow_assigned_coach(questionnaire)
    # Came by a coach's link before sending it: it's that coach's.
    from coaching.access import coach_of

    coach = coach_of(user)
    if coach is not None:
        flow.mark_joined(user, coach)
    return questionnaire
