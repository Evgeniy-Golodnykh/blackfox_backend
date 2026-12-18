"""Where a value stands against the lab's own norm: «в норме», «на
границе» (within 10 % of the norm's width from its edge) or «вне нормы».
Without a printed norm — no verdict; we don't invent «optimal» ranges."""

EDGE = 0.1


def status(value, low, high, sign=''):
    if sign:
        return 'none'
    if value is None or (low is None and high is None):
        return 'none'
    if (low is not None and value < low) or (
            high is not None and value > high):
        return 'out'
    if low is not None and high is not None:
        width = high - low
        if width > 0 and (value - low < EDGE * width
                          or high - value < EDGE * width):
            return 'edge'
        return 'ok'
    if high is not None:
        return 'edge' if value > high * (1 - EDGE) else 'ok'
    return 'edge' if value < low * (1 + EDGE) else 'ok'


def ref_text(low, high):
    def num(x):
        text = f'{x:g}'
        return text.replace('.', ',')

    if low is not None and high is not None:
        return f'{num(low)}–{num(high)}'
    if high is not None:
        return f'< {num(high)}'
    if low is not None:
        return f'> {num(low)}'
    return ''
