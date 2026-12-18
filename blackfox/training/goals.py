"""The client's goal — what the plan is for: losing, gaining or keeping.

The coach sets it in the plan. Plans made before the field (or saved
without it) fall back to the questionnaire and the plan's weights."""

LOSE, GAIN, KEEP = 'lose', 'gain', 'keep'
CHOICES = [(LOSE, 'Снижение веса'), (GAIN, 'Набор массы'),
           (KEEP, 'Поддержание формы')]
LABELS = dict(CHOICES)

# The questionnaire's «Какая главная цель?».
FROM_ANSWER = {
    'Снизить вес': LOSE,
    'Набрать мышечную массу': GAIN,
    'Поддерживать форму': KEEP,
}


def by_weights(start, target):
    if not start or not target or target == start:
        return KEEP
    return LOSE if target < start else GAIN


def initial(answer, start, target):
    """The questionnaire's goal, unless the coach's weights point the other
    way (the answer «lose» with a target above the start); without an
    answer — the weights."""

    weights = by_weights(start, target)
    goal = FROM_ANSWER.get(answer or '')
    if goal is None:
        return weights
    if KEEP not in (goal, weights) and goal != weights:
        return weights
    return goal


def answer_of(user):
    from questionnaire.models import Questionnaire

    q = Questionnaire.objects.filter(user=user).order_by(
        '-created_at').first()
    return (q.answers or {}).get('goal') if q else None


def goal_of(project):
    """lose, gain or keep; keep without a plan."""

    if project is None:
        return KEEP
    return project.goal or by_weights(project.start_weight,
                                      project.target_weight)
