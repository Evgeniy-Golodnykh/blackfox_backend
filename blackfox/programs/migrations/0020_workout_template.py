from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('programs', '0019_lift_max'),
    ]
    operations = [
        migrations.CreateModel(
            name='WorkoutTemplate',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name='ID')),
                ('title', models.CharField(max_length=120)),
                ('kind', models.CharField(max_length=8, choices=[
                    ('day', 'День'), ('block', 'Блок')])),
                ('body', models.TextField(max_length=60000)),
                ('owner', models.ForeignKey(on_delete=models.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
            options={'ordering': ['-id']},
        ),
        migrations.AddConstraint(
            model_name='workouttemplate',
            constraint=models.UniqueConstraint(fields=['owner', 'kind', 'title'],
                                               name='unique_coach_workout_template')),
    ]
