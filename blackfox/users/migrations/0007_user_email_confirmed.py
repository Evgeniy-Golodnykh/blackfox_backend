from datetime import timedelta

from django.db import migrations, models
from django.utils import timezone

PENDING_DAYS = 3


def mark_existing(apps, schema_editor):
    """Everyone who could already log in confirmed their e-mail (the old
    sign-up let nobody in before that), and so did a blocked account. Only
    the last days' sign-ups still waiting for the link stay unconfirmed
    (older ones were removed every night)."""

    User = apps.get_model('users', 'User')
    recent = timezone.now() - timedelta(days=PENDING_DAYS)
    User.objects.exclude(is_active=False, date_joined__gte=recent).update(
        email_confirmed=True)


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0006_user_pd_consent_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='email_confirmed',
            field=models.BooleanField(default=False, verbose_name='почта подтверждена'),
        ),
        migrations.RunPython(mark_existing, migrations.RunPython.noop),
    ]
