from rest_framework import serializers


class Attempt(serializers.Serializer):
    kg = serializers.FloatField(min_value=0, max_value=2000, allow_null=True)
    value = serializers.IntegerField(min_value=1, max_value=86400)
    rpe = serializers.FloatField(min_value=1, max_value=10, allow_null=True)

    def validate(self, attrs):
        if set(attrs) != set(self.fields):
            raise serializers.ValidationError('Заполните все поля')
        from math import isfinite
        if any(v is not None and not isfinite(v) for v in attrs.values()):
            raise serializers.ValidationError('Проверьте числа')
        return attrs


class ExerciseResult(serializers.Serializer):
    key = serializers.RegexField(r'^[0-9]+-[0-9]+$', max_length=30)
    name = serializers.CharField(max_length=200)
    plan = serializers.CharField(max_length=300, allow_blank=True)
    unit = serializers.ChoiceField(choices=['повт', 'сек', 'м'])
    sets = serializers.ListField(child=Attempt(), max_length=50)
    question = serializers.CharField(max_length=600, allow_blank=True)
    thread = serializers.RegexField(r'^[a-z0-9-]+$', max_length=60)

    def validate(self, attrs):
        if set(attrs) != set(self.fields):
            raise serializers.ValidationError('Заполните все поля')
        if not attrs['sets'] and not attrs['question']:
            raise serializers.ValidationError('Нет результата')
        return attrs


def summary(log):
    parts = [log.result] if log.result else []
    for row in getattr(log, 'exercises', []):
        values = [
            (f"{s['kg']:g}кг×" if s['kg'] is not None else '')
            + str(s['value']) + (f" RPE{s['rpe']:g}" if s['rpe'] else '')
            for s in row['sets']
        ]
        if values:
            parts.append(row['name'] + ' ' + ', '.join(values) + row['unit'])
    return ' · '.join(parts)[:300]
