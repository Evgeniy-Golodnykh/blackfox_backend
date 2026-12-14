"""Once: applications of clients who already came to a coach by a link
(before this was tracked) stop waiting as «Новые» — they become «Назначен
тренер» with that coach. Clients with a plan already count as «На ведении»
on their own; closed applications are left as they are."""

from django.db import migrations
from django.utils import timezone

OPEN = ('new', 'contacted')


def mark(apps, schema_editor):
    CoachClient = apps.get_model('coaching', 'CoachClient')
    Project = apps.get_model('training', 'Project')
    Questionnaire = apps.get_model('questionnaire', 'Questionnaire')
    Progress = apps.get_model('questionnaire', 'ApplicationProgress')
    now = timezone.now()
    with_plan = set(Project.objects.values_list('user_id', flat=True))
    links = CoachClient.objects.exclude(source='admin').exclude(
        client_id__in=with_plan)
    for link in links:
        for questionnaire in Questionnaire.objects.filter(
                user_id=link.client_id):
            progress = Progress.objects.filter(
                questionnaire=questionnaire).first()
            if progress is None:
                if questionnaire.status != 'new':
                    continue  # the old status says it was handled
                progress = Progress(questionnaire=questionnaire)
            elif progress.stage not in OPEN:
                continue
            progress.stage = 'assigned'
            progress.coach_id = link.coach_id
            progress.first_response_at = progress.first_response_at or now
            progress.assigned_at = progress.assigned_at or now
            progress.stage_changed_at = now
            progress.save()


class Migration(migrations.Migration):

    dependencies = [
        ('questionnaire', '0003_application_invite'),
        ('coaching', '0004_referral'),
        ('training', '0002_initial'),
    ]

    operations = [
        migrations.RunPython(mark, migrations.RunPython.noop),
    ]
