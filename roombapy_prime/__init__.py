"""roombapy-prime -- async client for iRobot's cloud, both robot generations.

Prime robots (Roomba Max, Combo 10 Max, 105/205/405/505 ...) over cloud
MQTT and REST; Classic robots (900, i, s, j series, Braava) over the
cloud REST endpoints they share (mission history, maps, part counters).
Status per feature: README.md, "Confidence & known gaps".

THE PUBLIC API (1.0) is:

- the names in `roombapy_prime.__all__` below,
- `roombapy_prime.models.__all__`: the models and parsers,
- `roombapy_prime.content`: the catalogues that need no login,
- `roombapy_prime.vendor_errors` and `roombapy_prime.vendor_errors_classic`:
  iRobot's error texts by code.

From 1.0 these follow semantic versioning: a minor release adds, only a
major release removes or changes, and what goes is deprecated with a
DeprecationWarning at least one minor release before. Everything else
-- the submodules' other names, anything starting with an underscore,
the location of a name inside the package -- may change in any release.

Entry point: `CloudAccount.login()`, then `account.prime_robot(blid)`
for a Prime robot and `account.rest(blid)` for the REST calls of
either generation.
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
from .account import CloudAccount
from .errors import (
    CloudError,
    CloudErrorReason,
    InvalidArgumentError,
    RobotNotReadyError,
    UnknownRobotError,
)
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

__version__ = "1.1.1"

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
    "ClassicRestClient",
    "CloudAccount",
    "CloudError",
    "CloudErrorReason",
    "CloudRestClient",
    "InvalidArgumentError",
    "LoginResult",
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
    "RobotLoginEntry",
    "UnknownRobotError",
    "RobotNotReadyError",
    "count_associated_robots",
    "ShadowConnectionError",
    "ShadowError",
    "ShadowResponse",
    "ShadowSSLError",
    "SubscriptionRejectedError",
    "login",
]

