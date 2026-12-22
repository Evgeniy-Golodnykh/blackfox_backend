import json
import re
from pathlib import Path

from django.db import migrations


def seed(apps, schema_editor):
    movement = apps.get_model('programs', 'Movement')
    data = json.loads(Path(__file__).with_name('movements_0026.json').read_text(encoding='utf8'))
    items = []
    for pos, row in enumerate(data):
        terms = ' '.join([row['name'], *row['aliases']]).lower().replace('ё', 'е')
        tags = [*row['equipment'], row['movement'], *row['muscles'], row['level']]
        items.append(movement(
            id=row['id'], name=row['name'], key=row['key'], aliases=row['aliases'],
            video=row['video'], source=row.get('videoSource', ''),
            equipment=row['equipment'], movement=row['movement'],
            muscles=row['muscles'], level=row['level'], position=pos,
            search_text=re.sub(r'[^а-яa-z0-9]+', ' ', terms),
            tags='|' + '|'.join(tags) + '|'))
    movement.objects.using(schema_editor.connection.alias).bulk_create(items, batch_size=200)


def undo(apps, schema_editor):
    movement = apps.get_model('programs', 'Movement')
    data = json.loads(Path(__file__).with_name('movements_0026.json').read_text(encoding='utf8'))
    for start in range(0, len(data), 200):
        movement.objects.using(schema_editor.connection.alias).filter(
            id__in=[x['id'] for x in data[start:start + 200]]).delete()


class Migration(migrations.Migration):
    dependencies = [('programs', '0025_movement_catalog')]
    operations = [migrations.RunPython(seed, undo)]
