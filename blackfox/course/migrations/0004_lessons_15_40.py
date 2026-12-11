from django.db import migrations


def load(apps, schema_editor):
    """«Дальше: дни 15–40». A lesson that already exists for the day is
    left as it is (edited in the admin)."""

    from course.lessons_15_40 import LESSONS

    Lesson = apps.get_model('course', 'Lesson')
    for data in LESSONS:
        Lesson.objects.get_or_create(day=data['day'], defaults=data)


class Migration(migrations.Migration):

    dependencies = [
        ('course', '0003_quiz_and_action_check'),
    ]

    operations = [
        migrations.RunPython(load, migrations.RunPython.noop),
    ]
