import datetime as dt

from course.progress import local_today
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from coaching.access import target_user
from fatsecret.tools import (
    CALLBACK_URL, PARAMS_FOOD_DAILY, PARAMS_FOOD_MONTHLY, PARAMS_WEIGHT,
    fatsecret, get_weekly_food_nutrients, listed_entries, unix_date_converter,
)
from fatsecret.tools import read_day
from users.serializers import CustomUserSerializer

User = get_user_model()

error_date_message = 'Incorrect date format, should be YYYY-MM-DD or YYYYMMDD'
error_request_message = 'Missing FatSecret verification code or request tokens'
fatsecret_account_not_exists_message = 'Please link your Fatsecret account'


class RequestTokenView(APIView):
    """A view to request FatSecret token."""

    def get(self, request):
        request_token, request_token_secret = fatsecret.get_request_token(
            method='GET', params={'oauth_callback': CALLBACK_URL}
        )
        authorize_url = fatsecret.get_authorize_url(request_token)
        cache.set(request_token, (request_token_secret, request.user), 900)
        return Response(
            {'authorize_url': authorize_url},
            status=status.HTTP_200_OK
        )


class AccessTokenView(APIView):
    """A view to access FatSecret token."""

    def get(self, request):
        verifier = request.query_params.get('oauth_verifier')
        request_token = request.query_params.get('oauth_token')
        request_token_secret, user = cache.get(request_token, (None, None))
        if not (verifier and request_token and request_token_secret):
            return Response(
                {'message': error_request_message},
                status=status.HTTP_400_BAD_REQUEST
            )
        session = fatsecret.get_auth_session(
            request_token, request_token_secret,
            method='POST', data={'oauth_verifier': verifier}
        )
        user.fatsecret_token = session.access_token
        user.fatsecret_secret = session.access_token_secret
        user.save()
        session.close()
        cache.delete(request_token)
        return Response(
            CustomUserSerializer(user).data,
            status=status.HTTP_200_OK,
        )


class FatsecretDataView(APIView):
    """A view for obtaining FatSecret user data."""

    params = None

    def get(self, request):
        user = target_user(request)
        access_token = user.fatsecret_token
        access_token_secret = user.fatsecret_secret
        if not access_token or not access_token_secret:
            return Response(
                {'message': fatsecret_account_not_exists_message},
                status=status.HTTP_400_BAD_REQUEST
            )
        session = fatsecret.get_session(
            token=(access_token, access_token_secret)
        )
        date = request.query_params.get('date')
        if date:
            try:
                params = {**self.params, 'date': unix_date_converter(date)}
            except ValueError:
                return Response(
                    {'message': error_date_message},
                    status=status.HTTP_400_BAD_REQUEST
                )
        try:
            fatsecret_data = session.get(
                fatsecret.base_url, params=params if date else self.params,
                timeout=6)
        finally:
            session.close()
        return Response(listed_entries(fatsecret_data.json()),
                        status=status.HTTP_200_OK)


class FoodDiaryDailyView(FatsecretDataView):
    """The day's dishes: FatSecret's diary plus those added in the app
    that stay with us; without FatSecret — ours only."""

    params = PARAMS_FOOD_DAILY

    def get(self, request):
        user = target_user(request)
        try:
            day = requested_day(user, request)
        except ValueError:
            return Response({'detail': error_date_message}, status=400)
        from meals.portions import known_weight

        entries, failed = read_day(user, day, reconcile=True)
        for entry in entries:
            grams = known_weight(entry, user)
            if grams:
                entry['grams'] = f'{grams:g}'
        return Response({'food_entries': {'food_entry': entries}
                         if entries else None, 'partial': failed})


def requested_day(user, request):
    date = request.query_params.get('date')
    return dt.date.fromisoformat(date) if date else local_today(user)


class FoodDiaryMonthlyView(FatsecretDataView):
    params = PARAMS_FOOD_MONTHLY

    def get(self, request):
        from meals.services import linked
        from fatsecret.tools import merged_month

        user = target_user(request)
        try:
            day = requested_day(user, request)
        except ValueError:
            return Response({'detail': error_date_message}, status=400)
        data = {}
        if linked(user):
            try:
                data = super().get(request).data
            except Exception:  # noqa: B902
                data = {}
        return Response(merged_month(user, day, data))


class WeightDiaryView(FatsecretDataView):
    params = PARAMS_WEIGHT


class WeeklyFoodsView(APIView):
    """A view to aggregate weekly foods."""

    def get(self, request):
        user = target_user(request)
        foods, partial = get_weekly_food_nutrients(user)
        if request.query_params.get('meta') == '1':
            return Response({'foods': foods, 'partial': partial})
        return Response(foods)
