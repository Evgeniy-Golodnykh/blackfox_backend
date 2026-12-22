import json
import re
from pathlib import Path

from django.db import migrations


def load(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding='utf8'))


def apply_catalog(apps, schema_editor, reverse=False):
    db = schema_editor.connection.alias
    movements = apps.get_model('programs', 'Movement').objects.using(db)
    reports = apps.get_model('programs', 'VideoReport').objects.using(db)
    videos = apps.get_model('programs', 'CatalogVideo').objects.using(db)
    changes = load('review_0027.json')
    original = load('movements_0026.json')
    before = {row['key']: row for row in original}
    if not reverse:
        for key, update in changes.items():
            if 'merge' not in update:
                continue
            target = update['merge']
            override = videos.filter(key=key).first()
            if override and override.video:
                current = videos.filter(key=target).first()
                if current and current.video and current.video != override.video:
                    raise ValueError(f'Conflicting video overrides: {key} / {target}')
                videos.update_or_create(key=target, defaults={'video': override.video})
            for report in reports.filter(key=key):
                other = reports.filter(key=target, author_id=report.author_id).first()
                if other:
                    raise ValueError(f'Review pending reports: {key} / {target}')
                reports.filter(pk=report.pk).update(key=target)
            videos.filter(key=key).delete()
            movements.filter(key=key).delete()
    for obj in movements.filter(key__in=list(before)).iterator():
        old = before[obj.key]
        update = changes.get(obj.key, {})
        data = old if reverse else {**old, **update}
        obj.name = data['name']
        obj.aliases = data['aliases']
        obj.movement = data['movement']
        obj.equipment = data['equipment']
        obj.muscles = old['muscles'] if reverse else []
        terms = ' '.join([obj.name, *obj.aliases]).lower().replace('ё', 'е')
        obj.search_text = re.sub(r'[^а-яa-z0-9]+', ' ', terms)
        tags = [*obj.equipment, obj.movement, *obj.muscles, obj.level]
        obj.tags = '|' + '|'.join(tags) + '|'
        obj.save(using=db, update_fields=['name', 'aliases', 'movement', 'equipment',
                                          'muscles', 'search_text', 'tags'])
    if reverse:
        for pos, row in enumerate(original):
            if 'merge' not in changes.get(row['key'], {}):
                continue
            text = ' '.join([row['name'], *row['aliases']]).lower().replace('ё', 'е')
            tags = [*row['equipment'], row['movement'], *row['muscles'], row['level']]
            movements.create(
                id=row['id'], key=row['key'], name=row['name'], aliases=row['aliases'],
                video=row['video'], source=row.get('videoSource', ''),
                movement=row['movement'], equipment=row['equipment'],
                muscles=row['muscles'], level=row['level'], position=pos,
                search_text=re.sub(r'[^а-яa-z0-9]+', ' ', text),
                tags='|' + '|'.join(tags) + '|')


def undo(apps, schema_editor):
    apply_catalog(apps, schema_editor, reverse=True)


class Migration(migrations.Migration):
    dependencies = [('programs', '0026_seed_movements')]
    operations = [migrations.RunPython(apply_catalog, undo)]
