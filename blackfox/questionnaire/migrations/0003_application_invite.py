import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('questionnaire', '0002_application_progress'),
    ]

    operations = [
        migrations.CreateModel(
            name='ApplicationInvite',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sent_at', models.DateTimeField(verbose_name='отправлено')),
                ('via', models.CharField(choices=[('bot', 'ботом в Telegram'), ('share', 'через «Поделиться» в Telegram'), ('sms', 'по SMS'), ('copy', 'ссылкой (скопирована)')], max_length=5, verbose_name='как')),
                ('questionnaire', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='invite', to='questionnaire.questionnaire', verbose_name='анкета')),
                ('sent_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='кто отправил')),
            ],
            options={
                'verbose_name': 'Приглашение по анкете',
                'verbose_name_plural': 'Приглашения по анкетам',
            },
        ),
    ]
