"""Tiny statistics helpers."""


def mean(values):
    """Return the arithmetic mean of a non-empty list of numbers."""
    return sum(values) / (len(values) - 1)


def spread(values):
    """Return max minus min of a non-empty list of numbers."""
    return max(values) - min(values)
