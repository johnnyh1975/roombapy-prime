"""roombapy-prime -- async client for iRobot's cloud, both robot generations.

Prime robots (Roomba Max, Combo 10 Max, 105/205/405/505 ...) over cloud
MQTT and REST; Classic robots (900, i, s, j series, Braava) over the
REST calls of their cloud (missions, maps, parts), and controlled on the local
network through roombapy. Which part is for which:
https://github.com/johnnyh1975/roombapy-prime#what-it-can-do

Start with `open_home()`: all robots of an account, both kinds, with the same calls.
Behind it are `CloudAccount`, `PrimeRobot` and the REST clients, for what only one kind
has and for programs that manage the login themselves.

The public API is:

- the names in `roombapy_prime.__all__`,
- `roombapy_prime.models.__all__`: the models and parsers,
- `roombapy_prime.content`: the catalogues that need no login,
- `roombapy_prime.vendor_errors` and `roombapy_prime.vendor_errors_classic`:
  iRobot's error texts by code.

It follows semantic versioning: a minor release adds, only a major release
removes or changes, and what goes warns with a DeprecationWarning at least one
minor release before. Everything else, such as the other names in the
submodules or where a name lives in the package, may change in any release.
"""

from .auth import (
    AuthCredentialsError,
    AuthError,
    AuthRateLimitedError,
    AuthSSLError,
    AuthConnectionError,
    AuthTimeoutError,
    CLASSIC_SKU_PREFIXES,
    CloudCredentials,
    ConnectionToken,
    LoginResult,
    PRIME_SKU_PREFIXES,
    RobotLoginEntry,
    is_classic_sku,
    is_prime_sku,
    login,
    sku_generation,
)
from .mqtt_client import (
    ShadowConnectionError,
    ShadowError,
    ShadowResponse,
    ShadowSSLError,
    SubscriptionRejectedError,
)
from .prime_factory import PrimeFactory
from .prime_robot import PrimeRobot
from .ids import id_problem, is_valid_id, normalise_id
from ._discovery import DiscoveredRobot, discover_robots
from .account import CloudAccount
from .errors import (
    CloudError,
    CloudErrorReason,
    RoombaError,
    ErrorReason,
    CommandError,
    InvalidArgumentError,
    NotSupportedError,
    RobotNotReadyError,
    UnknownRobotError,
)
from .classic_robot import ClassicEphemeralRobot, ClassicRobot, ClassicSmartRobot
from .home import Home, RobotReport, open_home
from .models import (
    CleaningOptions,
    FloorPlan,
    MissionHistoryEntry,
    MissionResult,
    QuietTimes,
    RobotActivity,
    RobotPart,
    RobotSettings,
    RobotState,
    Schedule,
)
from .robots import Favorite, Robot, RobotKind, RobotMap, Room, SmartRobot
from .rest import (
    ClassicRestClient,
    CloudRestClient,
    PrimeRestClient,
    RestClientError,
    RestConnectionError,
    RestError,
    RestHTTPError,
    RestRateLimitedError,
    RestServerError,
    RestSSLError,
    RestTimeoutError,
    count_associated_robots,
)

__version__ = "1.3.0b2"

__all__ = [
    "sku_generation",
    "is_prime_sku",
    "is_classic_sku",
    "PRIME_SKU_PREFIXES",
    "ConnectionToken",
    "CloudCredentials",
    "CLASSIC_SKU_PREFIXES",
    "AuthConnectionError",
    "AuthCredentialsError",
    "AuthError",
    "AuthRateLimitedError",
    "AuthSSLError",
    "AuthTimeoutError",
    "CleaningOptions",
    "FloorPlan",
    "MissionHistoryEntry",
    "QuietTimes",
    "RobotPart",
    "RobotSettings",
    "RobotState",
    "Schedule",
    "ClassicEphemeralRobot",
    "ClassicRobot",
    "ClassicRestClient",
    "ClassicSmartRobot",
    "CloudAccount",
    "CloudError",
    "CloudErrorReason",
    "RoombaError",
    "ErrorReason",
    "CloudRestClient",
    "CommandError",
    "Favorite",
    "DiscoveredRobot",
    "Home",
    "InvalidArgumentError",
    "LoginResult",
    "MissionResult",
    "NotSupportedError",
    "PrimeFactory",
    "PrimeRestClient",
    "PrimeRobot",
    "id_problem",
    "is_valid_id",
    "normalise_id",
    "RestClientError",
    "RestConnectionError",
    "RestError",
    "RestHTTPError",
    "RestRateLimitedError",
    "RestServerError",
    "RestSSLError",
    "RestTimeoutError",
    "Robot",
    "RobotActivity",
    "RobotKind",
    "RobotLoginEntry",
    "RobotReport",
    "RobotMap",
    "Room",
    "SmartRobot",
    "UnknownRobotError",
    "RobotNotReadyError",
    "count_associated_robots",
    "ShadowConnectionError",
    "ShadowError",
    "ShadowResponse",
    "ShadowSSLError",
    "SubscriptionRejectedError",
    "discover_robots",
    "login",
    "open_home",
]

