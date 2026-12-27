from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('aicoach', '0007_alter_aiusage_kind')]
    operations = [
        migrations.AddField('aiprefs', 'revision',
                            models.PositiveIntegerField(default=0)),
        migrations.AddField('aiprefs', 'use_devices',
                            models.BooleanField(default=False)),
        migrations.AddField('aimessage', 'sources',
                            models.JSONField(default=list, blank=True)),
        migrations.AddField('aiusage', 'scenario',
                            models.CharField(max_length=32, blank=True,
                                             default='')),
    ]
