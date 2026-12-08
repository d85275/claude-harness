"""Report A: one line per item."""


def format_money(cents):
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return "%s$%s.%02d" % (sign, format(cents // 100, ","), cents % 100)


def line(name, cents):
    return "%s: %s" % (name, format_money(cents))
