"""«Еда по фото»: /api/meals/…"""

from django.contrib.auth import get_user_model
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from meals import base, catalog, portions, reading, services
from meals.models import FoodEntry

User = get_user_model()

CONSENT = ('Чтобы распознать, отправим это ИИ-сервису. Фото не '
           'сохраняем.')


def yes(value):
    return str(value).lower() in ('1', 'true', 'yes', 'on')


def refused(text, code=http.HTTP_400_BAD_REQUEST):
    return Response({'detail': text}, status=code)


class ClientView(APIView):
    permission_classes = (IsAuthenticated,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.client_only = request.user.role == User.Roles.USER

    def run(self, job):
        if not self.client_only:
            return refused('Еду вносит клиент.', http.HTTP_403_FORBIDDEN)
        try:
            return Response(job())
        except reading.ConsentNeededError:
            return Response({'consent_needed': True, 'detail': CONSENT},
                            status=http.HTTP_409_CONFLICT)
        except (reading.ReadError, services.BadEntryError) as error:
            return refused(str(error))
        except services.FatSecretError as error:
            return refused(str(error), http.HTTP_502_BAD_GATEWAY)
        except base.BaseError:
            return refused('База продуктов сейчас не отвечает — попробуйте '
                           'чуть позже.', http.HTTP_502_BAD_GATEWAY)


class PhotoView(ClientView):
    """POST /api/meals/photo/ (photo, consent) → dishes and grams."""

    def post(self, request):
        upload = request.FILES.get('photo')
        if upload is None:
            return refused('Нет фото.')
        return self.run(lambda: reading.from_photo(
            request.user, upload, yes(request.data.get('consent'))))


class TextView(ClientView):
    """POST /api/meals/text/ {text, consent} → dishes and grams."""

    def post(self, request):
        return self.run(lambda: reading.from_text(
            request.user, request.data.get('text'),
            yes(request.data.get('consent'))))


class SearchView(ClientView):
    """GET /api/meals/search/?q=&consent= → foods with Russian names."""

    def get(self, request):
        params = request.query_params
        return self.run(lambda: {'results': reading.search(
            request.user, params.get('q'), yes(params.get('consent')))})


class BarcodeView(ClientView):
    """GET /api/meals/barcode/<code>/ → the product, or 404."""

    def get(self, request, code):
        def job():
            return catalog.lookup(request.user, code)

        answer = self.run(job)
        if answer.status_code == 200 and answer.data is None:
            return refused('Такого штрихкода нет в базе — сфотографируйте '
                           'этикетку.', http.HTTP_404_NOT_FOUND)
        return answer


class LabelView(ClientView):
    """POST /api/meals/label/ (photo, consent) → the product of a pack."""

    def post(self, request):
        upload = request.FILES.get('photo')
        if upload is None:
            return refused('Нет фото.')
        return self.run(lambda: reading.from_label(
            request.user, upload, yes(request.data.get('consent')),
            request.data.get('barcode', '')))


class MealsView(ClientView):
    """GET /api/meals/ → «Повторить» and how the day is kept;
    POST {date, meal, source, items} → saved into the diary."""

    def get(self, request):
        if self.client_only:
            services.match_recent(request.user)
        return self.run(lambda: {
            'recent': services.recent(request.user),
            'fatsecret': services.linked(request.user),
            'ai': reading.ai_ready(),
        })

    def post(self, request):
        def job():
            entries, failed = services.save(request.user, request.data)
            return {'saved': [e.id for e in entries], 'failed': failed,
                    'missed': len(failed),
                    'kcal': round(sum(e.kcal for e in entries)),
                    'in_fatsecret': sum(e.in_fatsecret for e in entries)}

        answer = self.run(job)
        if answer.status_code == 200:
            answer.status_code = http.HTTP_201_CREATED
        return answer


class EntryView(ClientView):
    """DELETE /api/meals/<id>/ — out of the diary (FatSecret's too)."""

    def patch(self, request, pk):
        return self.run(lambda: portions.change_local(
            request.user, pk, request.data))

    def delete(self, request, pk):
        entry = FoodEntry.objects.filter(user=request.user, pk=pk).first()
        if entry is None:
            return refused('Нет такого блюда.', http.HTTP_404_NOT_FOUND)
        try:
            services.delete(request.user, entry)
        except services.FatSecretError as error:
            return refused(str(error), http.HTTP_502_BAD_GATEWAY)
        return Response(status=http.HTTP_204_NO_CONTENT)


class FatSecretEntryView(ClientView):
    """DELETE /api/meals/fatsecret/<id>/?date= — a dish of the client's
    FatSecret diary, wherever it was added."""

    def patch(self, request, entry_id):
        return self.run(lambda: portions.change_remote(
            request.user, entry_id, request.data))

    def delete(self, request, entry_id):
        if not self.client_only:
            return refused('Еду удаляет клиент.', http.HTTP_403_FORBIDDEN)
        try:
            date = services.check_date(request.user,
                                       request.query_params.get('date'))
            services.delete_fatsecret_entry(request.user, entry_id, date)
        except services.BadEntryError as error:
            return refused(str(error))
        except services.FatSecretError as error:
            return refused(str(error), http.HTTP_502_BAD_GATEWAY)
        return Response(status=http.HTTP_204_NO_CONTENT)


class OwnView(ClientView):
    """POST /api/meals/own/ {name, per100} — the client's own dish."""

    def post(self, request):
        def job():
            return reading.own_food(
                services.add_own(request.user, request.data))

        return self.run(job)


class ServingView(ClientView):
    def get(self, request, food_id, serving_id):
        return self.run(lambda: {'unit_grams': portions.serving_size(
            food_id, serving_id)})
