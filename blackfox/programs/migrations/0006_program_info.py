import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

PREPARATIONS = [
    ('running-10k', 'Подготовка к 10 км', 12, 50,
     'От уверенных 5 км до финиша 10 км — без травм и с запасом сил.'),
    ('running-21k', 'Подготовка к 21 км', 16, 60,
     'Полумарафон: объём, темп и длительные — до финиша 21,1 км.'),
]


def load(apps, schema_editor):
    """The first one-off running programs, closed until their days are
    written in the app and the admin opens them."""

    TrainingProgram = apps.get_model('programs', 'TrainingProgram')
    ProgramSchedule = apps.get_model('programs', 'ProgramSchedule')
    ProgramInfo = apps.get_model('programs', 'ProgramInfo')
    for slug, title, weeks, minutes, summary in PREPARATIONS:
        program, created = TrainingProgram.objects.get_or_create(
            slug=slug, defaults={'title': title, 'is_published': False})
        if not created:
            continue
        ProgramSchedule.objects.create(program=program, mode='personal')
        ProgramInfo.objects.create(
            program=program, sport='running', kind='once', summary=summary,
            weeks=weeks, days_per_week=4, minutes=minutes)


class Migration(migrations.Migration):

    dependencies = [
        ('programs', '0005_calendar_programs'),
    ]

    operations = [
        migrations.CreateModel(
            name='ProgramInfo',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sport', models.CharField(choices=[('hyrox', 'Hyrox'), ('crossfit', 'CrossFit'), ('running', 'Running'), ('functional', 'Functional Fitness')], max_length=20, verbose_name='направление')),
                ('kind', models.CharField(choices=[('subscription', 'по подписке'), ('once', 'разовая')], default='once', max_length=12, verbose_name='тип')),
                ('summary', models.CharField(blank=True, default='', max_length=300, verbose_name='коротко о программе')),
                ('weeks', models.PositiveSmallIntegerField(blank=True, help_text='Для разовой программы.', null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(52)], verbose_name='недель')),
                ('days_per_week', models.PositiveSmallIntegerField(default=4, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(7)], verbose_name='тренировок в неделю')),
                ('minutes', models.PositiveSmallIntegerField(default=60, validators=[django.core.validators.MinValueValidator(10), django.core.validators.MaxValueValidator(300)], verbose_name='минут на тренировку')),
                ('program', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='info', to='programs.trainingprogram', verbose_name='программа')),
            ],
            options={
                'verbose_name': 'Описание программы',
                'verbose_name_plural': 'Описания программ',
                'ordering': ['id'],
            },
        ),
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
