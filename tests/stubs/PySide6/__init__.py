import sys
from ._stub import make_module
for _n in ("QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtSvg"):
    sys.modules[f"{__name__}.{_n}"] = make_module(f"{__name__}.{_n}")
