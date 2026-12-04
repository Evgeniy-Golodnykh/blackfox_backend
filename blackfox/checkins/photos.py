"""«Фото прогресса»: once a month a client takes three photos — front, side,
back — and compares any two months. Only the client and their coach see
them: the files sit under a random name, nginx doesn't serve the folder,
and the app gets each photo by a signed link that lasts a few hours.
"""

from datetime import timedelta
from io import BytesIO

from django.core import signing
from django.core.files.base import ContentFile

from checkins.models import ProgressPhoto

MONTHS = ('Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль',
          'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь')
SHORT = ('Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен',
         'Окт', 'Ноя', 'Дек')
SALT = 'progress-photo'
LINK_SECONDS = 6 * 60 * 60
MAX_SIDE = 1600           # px, the longer side once stored
MAX_UPLOAD = 15 * 1024 * 1024


class BadPhoto(ValueError):
    pass


def month_of(day):
    return day.replace(day=1)


def next_month(month):
    return (month + timedelta(days=32)).replace(day=1)


def clean_image(upload):
    """JPEG bytes: turned upright, at most MAX_SIDE, without EXIF (no
    place or phone in the file). BadPhoto if it isn't a picture."""

    from PIL import Image, ImageOps, UnidentifiedImageError

    if upload.size > MAX_UPLOAD:
        raise BadPhoto('Фото слишком большое.')
    try:
        image = Image.open(upload)
        image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError):
        raise BadPhoto('Не похоже на фото — попробуйте другой снимок.')
    image = image.convert('RGB')
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = BytesIO()
    image.save(out, 'JPEG', quality=85, optimize=True)
    return out.getvalue()


def save_photo(user, pose, upload, today):
    """This month's photo of the pose, replacing the one taken before."""

    if pose not in ProgressPhoto.Pose.values:
        raise BadPhoto('Неизвестная поза.')
    data = clean_image(upload)
    month = month_of(today)
    old = ProgressPhoto.objects.filter(user=user, month=month,
                                       pose=pose).first()
    if old is not None:
        old.image.delete(save=False)
        old.delete()
    photo = ProgressPhoto(user=user, month=month, pose=pose)
    photo.image.save('photo.jpg', ContentFile(data), save=True)
    return photo


def delete_photo(photo):
    photo.image.delete(save=False)
    photo.delete()


def photo_link(photo):
    token = signing.dumps(photo.pk, salt=SALT)
    return f'/api/progress-photos/{photo.pk}/image/?s={token}'


def photo_from_link(pk, token):
    """The photo if the link is genuine and fresh, else None."""

    try:
        signed = signing.loads(token or '', salt=SALT, max_age=LINK_SECONDS)
    except signing.BadSignature:
        return None
    if signed != pk:
        return None
    return ProgressPhoto.objects.filter(pk=pk).first()


def month_numbers(user, month):
    """The month's average weight and last waist, for «до и после»."""

    from tgbot.digest import average, weights_by_date
    from training.models import BodyStatsDiary

    end = next_month(month) - timedelta(days=1)
    weight = average(weights_by_date(user, month, end).values())
    waist = (BodyStatsDiary.objects.filter(
        user=user, date__gte=month, date__lte=end, waist__isnull=False,
    ).order_by('-date').values_list('waist', flat=True).first())
    return {'weight': round(weight, 1) if weight is not None else None,
            'waist': waist}


def overview(user, today):
    """What the app's screen shows: the months with photos, newest first,
    and this month even without any."""

    current = month_of(today)
    by_month = {}
    for photo in ProgressPhoto.objects.filter(user=user):
        by_month.setdefault(photo.month, {})[photo.pose] = {
            'id': photo.pk, 'url': photo_link(photo)}
    months = sorted(set(by_month) | {current}, reverse=True)
    return {
        'gender': user.gender,
        'current': current.isoformat(),
        'months': [{
            'month': m.isoformat(),
            'label': f'{MONTHS[m.month - 1]} {m.year}',
            'short': SHORT[m.month - 1],
            'photos': by_month.get(m, {}),
            **month_numbers(user, m),
        } for m in months],
    }


def reminder_message(user, today):
    """The bot's note on the 1st: a client with a plan and no photos this
    month yet. None otherwise."""

    from tgbot.digest import Message
    from training.models import Project

    if (user.role != user.Roles.USER
            or not Project.objects.filter(user=user).exists()
            or ProgressPhoto.objects.filter(user=user,
                                            month=month_of(today)).exists()):
        return None
    month = MONTHS[today.month - 1]
    return Message(
        kind='progress_photo',
        text=f'📸 {month} — время для фото прогресса.\n'
             'Три снимка: анфас, профиль и спина. Утром, до еды, в том же '
             'месте и при том же свете — так разница будет видна честно. '
             'Фото видите только вы и ваш тренер.',
        button=('Сделать фото', '/more/progress-photos'),
    )
