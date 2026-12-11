from django.db import migrations

# Library articles whose topic the course now covers (calories, deficit,
# weight swings, protein, where fat goes): hidden from the clients' list.
# Unhide in the admin if needed.
COVERED = (
    'Kalorii-Schitat-ili-net',
    'Kak-pravilno-schitat-kalorii',
    'Kak-pravilno-vystraivat-deficit-ili-proficit',
    'Pochemu-skachet-ves',
    'Kak-zhir-pokidaet-telo',
    'Belok-skolko-veshat',
    'Normy-i-istochniki-belka',
    'Istochniki-belka-CHto-est',
)


# The same articles by title, in case a link was cleared once the text
# moved to our server.
COVERED_TITLES = (
    'Считать или нет',
    'Как правильно считать калории',
    'дефицит или профицит',
    'Почему скачет вес',
    'Как жир покидает тело',
    'сколько вешать в граммах',
    'Нормы и источники белка',
    'Источники белка',
)


def hide(apps, schema_editor):
    Article = apps.get_model('content', 'Article')
    for slug in COVERED:
        Article.objects.filter(link__icontains=slug).update(is_hidden=True)
    for title in COVERED_TITLES:
        Article.objects.filter(title__icontains=title).update(is_hidden=True)


class Migration(migrations.Migration):

    dependencies = [
        ('content', '0003_article_is_hidden'),
    ]

    operations = [
        migrations.RunPython(hide, migrations.RunPython.noop),
    ]
