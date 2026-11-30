"""Tiny helpers so every sentence the system shows gets its grammar right.

Feed and chat lines embed counts all over the place ("1 cars moved" was a
real bug). Route every count + noun through here instead of f-stringing a
bare plural.
"""


def counted(n, one, many=None):
    """Return '1 car' / '5 cars' — the number with the right noun form."""
    if many is None:
        many = one + "s"
    return f"{n} {one if n == 1 else many}"


def cars(n):
    return counted(n, "car")


def ambulances(n):
    return counted(n, "ambulance")


def seconds(n):
    return counted(n, "second")


def has_have(n):
    return "has" if n == 1 else "have"


def is_are(n):
    return "is" if n == 1 else "are"


def its_their(n):
    return "its" if n == 1 else "their"
