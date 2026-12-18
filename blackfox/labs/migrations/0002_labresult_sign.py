from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('labs', '0001_initial')]
    operations = [
        migrations.AddField(
            model_name='labresult',
            name='sign',
            field=models.CharField(blank=True, default='', max_length=1),
        ),
    ]
