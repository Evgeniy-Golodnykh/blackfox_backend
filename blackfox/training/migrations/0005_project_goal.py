from django.db import migrations, models


def fill(apps, schema_editor):
    """The goal of the plans made before the field: the questionnaire's
    answer, unless the plan's weights point the other way."""

    from training.goals import initial

    Project = apps.get_model('training', 'Project')
    Questionnaire = apps.get_model('questionnaire', 'Questionnaire')
    for project in Project.objects.all():
        q = Questionnaire.objects.filter(user_id=project.user_id).order_by(
            '-created_at').first()
        answer = (q.answers or {}).get('goal') if q else None
        project.goal = initial(answer, project.start_weight,
                               project.target_weight)
        project.save(update_fields=['goal'])


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0004_hint_pause'),
        ('questionnaire', '0004_link_clients_assigned'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='goal',
            field=models.CharField(
                blank=True, choices=[('lose', 'Снижение веса'),
                                     ('gain', 'Набор массы'),
                                     ('keep', 'Поддержание формы')],
                default='', max_length=4, verbose_name='цель'),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
