from django.contrib.auth.password_validation import validate_password
from django.utils import timezone
from djoser.compat import get_user_email_field_name
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from users.mixins import UserValidationMixin, error_signup_email_message
from users.models import CoachProfile, User

error_match_password_message = 'Password confirmation does not match'
error_consent_message = 'Нужно согласие на обработку персональных данных.'


class CoachProfileSerializer(serializers.ModelSerializer):
    """A serializer to read CoachProfile instances."""

    class Meta:
        model = CoachProfile
        exclude = ('user',)


class CustomLoginSerializer(TokenObtainPairSerializer):
    """A serializer to login User."""

    def validate(self, attrs):
        attrs['email'] = attrs.get('email').strip().lower()
        data = super().validate(attrs)
        data.update(
            CustomUserSerializer(self.user, context=self.context,).data
        )
        return data


class CustomUserSerializer(serializers.ModelSerializer):
    """A serializer to read User instances."""

    image = serializers.ImageField(read_only=True)
    coach = serializers.SerializerMethodField(read_only=True)
    coach_telegram = serializers.SerializerMethodField(read_only=True)
    fatsecret_account = serializers.SerializerMethodField(read_only=True)
    coach_profile = CoachProfileSerializer(read_only=True)
    duties = serializers.SerializerMethodField(read_only=True)
    ai_coach = serializers.SerializerMethodField(read_only=True)
    ai_workout = serializers.SerializerMethodField(read_only=True)
    ai_tools = serializers.SerializerMethodField(read_only=True)
    sign_in_email = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = User
        fields = (
            'id',
            'email',
            'sign_in_email',
            'date_joined',
            'username',
            'first_name',
            'last_name',
            'image',
            'gender',
            'role',
            'coach',
            'coach_telegram',
            'email_confirmed',
            'fatsecret_account',
            'coach_profile',
            'duties',
            'ai_coach',
            'ai_workout',
            'ai_tools',
        )
        read_only_fields = ('date_joined',)

    def get_sign_in_email(self, obj):
        """A client's own coach account is signed in to through the client
        account: its e-mail, not the coach account's. None for the rest."""

        return obj.owner.email if obj.owner_id else None

    def get_ai_coach(self, obj):
        """Whether Фокс, the AI coach, is on for this client."""

        from aicoach.coach import enabled_for

        return enabled_for(obj)

    def get_ai_workout(self, obj):
        from aicoach.coach import workout_preview_for
        return workout_preview_for(obj)

    def get_ai_tools(self, obj):
        """Фокс's help for the admin and coaches: «Оформить с Фоксом»."""

        from aicoach.providers import name

        return bool(name()) and obj.role in ('admin', 'coach')

    def get_duties(self, obj):
        """Coaches and admins: whether they lead nutrition and/or
        programs (the app's menu); None for clients."""

        from programs.staff import duties_of

        return duties_of(obj)

    def get_coach(self, obj):
        from coaching.access import coach_of

        coach = coach_of(obj)
        return coach.username if coach else None

    def get_coach_telegram(self, obj):
        """The coach's Telegram username, for «Написать тренеру»."""

        from coaching.access import coach_of
        from coaching.contact import telegram_handles

        coach = coach_of(obj)
        return telegram_handles([coach.pk]).get(coach.pk) if coach else None

    def get_fatsecret_account(self, obj):
        return bool(obj.fatsecret_token)


class CustomUserCreateSerializer(
    UserValidationMixin, serializers.ModelSerializer
):
    """A serializer to create User instances."""

    password = serializers.CharField(
        write_only=True,
        required=True,
        max_length=150,
        validators=[validate_password],
    )
    confirm_password = serializers.CharField(write_only=True, required=True)
    first_name = serializers.CharField(write_only=True, required=True)
    last_name = serializers.CharField(write_only=True, required=True)
    gender = serializers.CharField(write_only=True, required=True)
    role = serializers.CharField(write_only=True, required=True)
    # The «Согласен на обработку персональных данных» box (152-FZ).
    consent = serializers.BooleanField(write_only=True, required=True)
    # The application this device sent before signing up: linked right
    # away, so it isn't lost if the first login happens elsewhere (the
    # e-mail link opened on the phone, the app opened from Telegram).
    claim_token = serializers.CharField(write_only=True, required=False,
                                        allow_blank=True, max_length=128)

    class Meta:
        model = User
        fields = (
            'email',
            'username',
            'password',
            'confirm_password',
            'first_name',
            'last_name',
            'gender',
            'role',
            'consent',
            'claim_token',
        )

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError(error_signup_email_message)
        return value

    def validate_consent(self, value):
        if not value:
            raise serializers.ValidationError(error_consent_message)
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['confirm_password']:
            raise serializers.ValidationError(error_match_password_message)
        return attrs

    def create(self, validated_data):
        validated_data.pop('confirm_password')
        validated_data.pop('consent')
        claim_token = validated_data.pop('claim_token', '')
        password = validated_data.pop('password')
        # In right away; the e-mail is confirmed later by the letter's link.
        user = User(**validated_data, is_active=True, email_confirmed=False,
                    pd_consent_at=timezone.now())
        user.set_password(password)
        user.save()
        if claim_token and user.role == User.Roles.USER:
            from questionnaire.claims import claim
            claim(user, claim_token)
        return user

    def to_representation(self, instance):
        return CustomUserSerializer(instance, context=self.context).data


class CustomUserUpdateSerializer(
    UserValidationMixin, serializers.ModelSerializer
):
    """A serializer to update User instances."""

    coach_profile = CoachProfileSerializer(required=False)

    class Meta:
        model = User
        fields = (
            'email',
            'username',
            'first_name',
            'last_name',
            'gender',
            'image',
            'coach_profile',
        )

    def update(self, instance, validated_data):
        email_field = get_user_email_field_name(User)
        instance.email_changed = False
        coach_profile_data = validated_data.pop('coach_profile', None)
        if (email_field in validated_data
                and validated_data[email_field] != getattr(instance,
                                                           email_field)):
            # Still logged in; the new address waits for its link.
            instance.email_confirmed = False
            instance.email_changed = True
        if coach_profile_data and instance.is_coach:
            coach_profile, _ = CoachProfile.objects.update_or_create(
                user=instance,
                defaults=coach_profile_data,
            )
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        return CustomUserSerializer(instance, context=self.context).data


class CustomUserDeleteSerializer(serializers.Serializer):
    """A serializer to delete User instances."""

    class Meta:
        model = User
