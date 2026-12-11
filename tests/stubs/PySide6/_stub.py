"""Заглушки Qt для проверки логики без графического окружения: любое имя — подклассируемый «что угодно»."""
import types


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _Any()

    def __or__(cls, o):
        return cls

    def __ror__(cls, o):
        return cls


class _Any(metaclass=_Meta):
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name in ("text", "toPlainText", "currentText", "title", "windowTitle"):
            return lambda *a, **k: ""
        return _Any()

    def __call__(self, *a, **k):
        if len(a) == 1 and not k and isinstance(a[0], types.FunctionType):    # @Slot() и подобные декораторы
            return a[0]
        return _Any()

    def __or__(self, o):
        return self

    __ror__ = __and__ = __rand__ = __or__
    # арифметика с размерами (ширина окна минус поля и т. п.) — тоже «что угодно»
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __or__
    __truediv__ = __rtruediv__ = __floordiv__ = __rfloordiv__ = __or__

    def __neg__(self):
        return self

    __invert__ = __neg__

    def __iter__(self):
        return iter(())

    def __bool__(self):
        return True

    def __int__(self):
        return 0

    def __float__(self):
        return 0.0

    def __index__(self):
        return 0

    def __lt__(self, o):
        return False

    __le__ = __gt__ = __ge__ = __lt__


def make_module(name):
    m = types.ModuleType(name)
    cache = {}

    def __getattr__(attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if attr not in cache:
            cache[attr] = _Meta(attr, (_Any,), {})
        return cache[attr]
    m.__getattr__ = __getattr__
    return m
