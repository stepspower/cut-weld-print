"""code-cad: brief -> part.py -> make -> checked STEP, STL/3MF, drawing PDF and report."""
from .api import Assembly, Bought, DrawingSpec, Keep, Params, Part  # noqa: F401
from .geom import F  # noqa: F401
from .weld import Joint, Plate, plane  # noqa: F401
from .fasteners import Bolt  # noqa: F401
from .inserts import Insert, insert_hole  # noqa: F401

__version__ = "0.1.0"
