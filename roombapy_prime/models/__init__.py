"""What iRobot's cloud and the robots send, as objects.

One module per topic; all public names can be imported from here. The
meaning of the fields is in
https://github.com/johnnyh1975/roombapy-prime/blob/main/docs/protocol/README.md
"""

from .error_texts import *  # noqa: F401,F403
from .geometry import *  # noqa: F401,F403
from .floor_plan import *  # noqa: F401,F403
from .classic_maps import *  # noqa: F401,F403
from .links import *  # noqa: F401,F403
from .enums_common import *  # noqa: F401,F403
from .livemap import *  # noqa: F401,F403
from .map_bundle import *  # noqa: F401,F403
from .map_editing import *  # noqa: F401,F403
from .mission_control import *  # noqa: F401,F403
from .favorites import *  # noqa: F401,F403
from .schedules_dnd import *  # noqa: F401,F403
from .obstacle_review import *  # noqa: F401,F403
from .mission_history import *  # noqa: F401,F403
from .robot_info import *  # noqa: F401,F403
from .cleaning_options import *  # noqa: F401,F403
from .rooms import *  # noqa: F401,F403

# Named one by one, or a caller under `mypy --strict` is told that this package
# does not export them.
from .time_estimates import (  # noqa: E402
    TimeEstimate as TimeEstimate,
    TimeEstimates as TimeEstimates,
)
from . import (  # noqa: E402
    classic_maps as _classic_maps,
    cleaning_options as _cleaning_options,
    enums_common as _enums_common,
    error_texts as _error_texts,
    favorites as _favorites,
    floor_plan as _floor_plan,
    geometry as _geometry,
    links as _links,
    livemap as _livemap,
    map_bundle as _map_bundle,
    map_editing as _map_editing,
    mission_control as _mission_control,
    mission_history as _mission_history,
    obstacle_review as _obstacle_review,
    robot_info as _robot_info,
    rooms as _rooms,
    schedules_dnd as _schedules_dnd,
    time_estimates as _time_estimates,
)

# The public models, in the order of the imports.
__all__: list[str] = []
__all__ += _error_texts.__all__
__all__ += _geometry.__all__
__all__ += _floor_plan.__all__
__all__ += _classic_maps.__all__
__all__ += _links.__all__
__all__ += _enums_common.__all__
__all__ += _livemap.__all__
__all__ += _map_bundle.__all__
__all__ += _map_editing.__all__
__all__ += _mission_control.__all__
__all__ += _favorites.__all__
__all__ += _schedules_dnd.__all__
__all__ += _obstacle_review.__all__
__all__ += _mission_history.__all__
__all__ += _robot_info.__all__
__all__ += _cleaning_options.__all__
__all__ += _rooms.__all__
__all__ += _time_estimates.__all__
