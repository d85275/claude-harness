"""Report B: a total over several amounts."""


def format_money(cents):
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return "%s$%s.%02d" % (sign, format(cents // 100, ","), cents % 100)


def total(amounts):
    return "Total: %s" % format_money(sum(amounts))
