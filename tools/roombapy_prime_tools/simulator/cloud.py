"""iRobot's cloud around AWS IoT: discovery, the login with Gigya, and the signed REST calls.

The requests and answers are those of docs/protocol/. What nobody has recorded is refused with
404 and kept in `unanswered`, so that a new call is not tested against a guess."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import secrets
import tarfile
import time
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aiohttp import web

from ._mqtt import Hello
from .aws_iot import AwsIot, AwsLimits, Grant
from .classic import SimulatedClassicRobot
from .prime import SimulatedPrimeRobot
from .robots import Room, SimulatedRobot

DISCOVERY_HOST = "disc-prod.iot.irobotapi.com"
CONTENT_HOST = "content-prod.iot.irobotapi.com"
#: Made up. The answer of discovery names them.
HTTP_HOST, AUTH_HOST = "login.irobot.example", "auth.irobot.example"
MQTT_HOST, GIGYA_DOMAIN = "iot.irobot.example", "gigya.irobot.example"
MAPS_HOST = "maps.irobot.example"
HOSTS = (DISCOVERY_HOST, CONTENT_HOST, HTTP_HOST, AUTH_HOST, MQTT_HOST,
         f"accounts.{GIGYA_DOMAIN}", MAPS_HOST)

#: Seen: discovery answers for these without a login service, and nobody can log in there.
UNSERVED = frozenset({"NC", "VU", "SB", "FJ", "NF", "PF", "CN"})
_REGION = "us-east-1"

Answer = Any


@dataclass
class CloudLimits:
    """What iRobot's cloud allows. Change a value to reach a limit sooner."""

    #: Seen: about an hour, for the connection token and for the keys of REST.
    login_seconds: float = 3600.0
    #: Asked for by the app: robots on one connection token.
    devices_per_token: int = 5
    #: Seen: too many wrong passwords lock the account, and each further attempt makes it
    #: longer. The numbers are made up.
    wrong_passwords: int = 5
    locked_seconds: float = 600.0
    #: Seen: "mqtt slot", when many programs are logged in. Off, for the number is not known.
    sessions: int | None = None
    #: Seen: HTTP 429. Off, for the number is not known.
    requests_per_minute: int | None = None


@dataclass
class CloudFaults:
    """What goes wrong on request."""

    #: Every request gets this status instead of an answer.
    status: int | None = None
    #: With the status 429 or 503: what the answer says.
    retry_after: int | None = None
    #: The requests break off.
    unreachable: bool = False


@dataclass(frozen=True)
class _Login:
    """The keys of one login."""

    secret: str
    session_token: str
    expires: float


class Refused(Exception):
    """A request ends with this status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _signature(request: web.BaseRequest, body: str, secret: str) -> str:
    """The signature this request has to have. Written from the description of AWS and not
    with the library, which it checks:
    https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html"""
    def quoted(text: str) -> str:
        return urllib.parse.quote(text, safe="-_.~")

    authorization, at = request.headers.get("Authorization", ""), request.headers.get("x-amz-date", "")
    try:
        sent = datetime.strptime(at, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        raise Refused(403, "Missing Authentication Token") from None
    if abs(time.time() - sent) > 300:
        raise Refused(403, "Signature expired")
    names = authorization.partition("SignedHeaders=")[2].partition(",")[0]
    scope = authorization.partition("Credential=")[2].partition(",")[0].partition("/")[2]
    canonical = "\n".join([
        request.method, urllib.parse.quote(request.rel_url.raw_path, safe="/-_.~"),
        "&".join(sorted(f"{quoted(key)}={quoted(value)}" for key, value in request.query.items())),
        *(f"{name}:{' '.join(request.headers.get(name, '').split())}" for name in names.split(";")),
        "", names, hashlib.sha256(body.encode()).hexdigest(),
    ])
    to_sign = "\n".join([
        "AWS4-HMAC-SHA256", at, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = f"AWS4{secret}".encode()
    for part in (at[:8], _REGION, "execute-api", "aws4_request", to_sign):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return key.hex()


def _bundle(layers: dict[str, Any]) -> bytes:
    """A floor plan as the cloud sends it: an archive with a file for each layer."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, layer in layers.items():
            body = json.dumps(layer).encode()
            entry = tarfile.TarInfo(f"{name}.geojson")
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
    return data.getvalue()


def _walls(at: int, count: int = 1) -> list[list[int]]:
    """Rooms side by side, four metres by five each: the corners from the room `at` on."""
    return [[4 * at, 0], [4 * (at + count), 0], [4 * (at + count), 5], [4 * at, 5]]


def _floor_plan(robot: SimulatedRobot) -> dict[str, Any]:
    rooms = [{
        "type": "Feature", "id": room.id,
        "properties": {"name": room.name, "type": room.type, "adjacentRoomIDs": []},
        "geometry": {"type": "Polygon", "coordinates": [[*_walls(i), _walls(i)[0]]]},
    } for i, room in enumerate(robot.rooms)]
    dock = {"type": "Feature", "id": "dock", "properties": {"orientation": 0.0},
            "geometry": {"type": "Point", "coordinates": [0, 0]}}
    around = _walls(0, len(rooms))
    return {
        "rooms": {"type": "FeatureCollection", "features": rooms},
        # Seen: one feature, without the list that the others have.
        "borders": {"type": "Feature", "id": "0", "properties": {}, "geometry": {
            "type": "MultiPolygon", "coordinates": [[[*around, around[0]]]]}},
        "dockPose": {"type": "FeatureCollection", "features": [dock]},
        "policyZones": {"type": "FeatureCollection", "features": []},
    }


def _umf(robot: SimulatedRobot) -> dict[str, Any]:
    """The floor plan of a Classic robot. The shape is that recorded on an i3+: a room names
    its corners, and has no name."""
    points: dict[tuple[int, ...], str] = {}

    def shape(corners: list[list[int]]) -> dict[str, Any]:
        return {"type": "polygon", "ids": [[
            points.setdefault(tuple(one), str(100000 + len(points))) for one in corners]]}

    regions = [{"id": one.id, "name": "", "region_type": "unspecified", "features": [],
                "geometry": shape(_walls(i))} for i, one in enumerate(robot.rooms)]
    borders = [{"id": "0", "free_type": "free", "geometry": shape(_walls(0, len(robot.rooms)))}]
    return {"maps": [{
        "map_header": {"learning_percentage": 100, "user_orientation_rad": 0.0,
                       "area": 20 * len(robot.rooms)},
        "regions": regions, "borders": borders, "doors": [], "zones": [],
        "points2d": [{"id": name, "coordinates": list(at)} for at, name in points.items()],
    }]}


class IRobotCloud:
    """One iRobot account and everything behind it."""

    def __init__(self, *, username: str, password: str, aws: AwsLimits | None = None) -> None:
        self.username, self.password = username, password
        self.limits = CloudLimits()
        self.faults = CloudFaults()
        self.aws = AwsIot(self._grant, aws)
        self.aws.on_message = self._message
        self.aws.shadows.on_delta = self._delta
        #: The robots of the account, by their id.
        self.robots: dict[str, SimulatedRobot] = {}
        #: Every request, as "METHOD path".
        self.requests: list[str] = []
        #: Those no route knows.
        self.unanswered: list[str] = []
        self.logins = 0
        self.favorites: list[dict[str, Any]] = []
        self.household_id = "household-1"
        self.schedules: list[dict[str, Any]] = []
        self.quiet_times: dict[str, Any] = {}
        self._wrong = 0
        self._locked_until = 0.0
        self._logged_in: dict[str, _Login] = {}
        self._tokens: dict[str, tuple[str, Grant]] = {}
        self._minute: list[float] = []
        self._next_id = 0

    def expire_logins(self) -> None:
        """Every login ends now: REST answers 403, and a new connection is refused."""
        for key, one in self._logged_in.items():
            self._logged_in[key] = _Login(one.secret, one.session_token, 0)
        for key, (client, grant) in self._tokens.items():
            self._tokens[key] = (client, Grant(grant.prefixes, 0, grant.closed))

    # -- MQTT ------------------------------------------------------------------------

    def _grant(self, hello: Hello) -> Grant | None:
        client_id, grant = self._tokens.get(hello.headers.get("x-irobot-auth", ""), ("", None))
        if grant is None or client_id != hello.client_id or grant.expires < time.time():
            return None
        return grant

    def _message(self, prefix: str, blid: str, rest: str, body: dict[str, Any]) -> None:
        robot = self.robots.get(blid)
        # Seen: with the prefix of another robot a message is taken and nothing happens.
        if isinstance(robot, SimulatedPrimeRobot) and robot.prefix == prefix:
            robot.message(rest, body)

    def _delta(self, blid: str, name: str | None, delta: dict[str, Any]) -> None:
        robot = self.robots.get(blid)
        if isinstance(robot, SimulatedPrimeRobot) and name == "rw-settings":
            robot.take_settings(delta)

    # -- the login -----------------------------------------------------------------------

    async def handle(self, request: web.BaseRequest) -> web.StreamResponse:
        """Every request of every host comes here."""
        host = request.host.partition(":")[0]
        if host == MQTT_HOST and request.path == "/mqtt":
            return await self.aws.handle(request)
        # The password and the signatures stand in the body and in the query.
        self.requests.append(f"{request.method} {request.path}")
        if self.faults.unreachable:
            if request.transport is not None:
                request.transport.abort()
            return web.Response(status=503)
        try:
            return await self._answer(host, request)
        except Refused as error:
            headers = {} if self.faults.retry_after is None else {
                "Retry-After": str(self.faults.retry_after)}
            return web.json_response({"message": str(error)}, status=error.status, headers=headers)

    async def _answer(self, host: str, request: web.BaseRequest) -> web.StreamResponse:
        if self.faults.status is not None:
            raise Refused(self.faults.status, "on request")
        if host == MAPS_HOST:
            robot = self.robots.get(request.query.get("robot", ""))
            if robot is not None:
                return web.Response(body=_bundle(_floor_plan(robot)))
        if host == DISCOVERY_HOST:
            return web.json_response(self._discovery(request.query.get("country_code", "")))
        if host == f"accounts.{GIGYA_DOMAIN}" and request.path == "/accounts.login":
            # Seen: JSON that is called text/javascript, with status 200 for a refusal too.
            return web.Response(
                text=json.dumps(self._gigya(dict(await request.post()))),
                content_type="text/javascript")
        if host == HTTP_HOST and (request.method, request.path) == ("POST", "/v2/login"):
            return web.json_response(self._login(await request.json()))
        if host == AUTH_HOST:
            return await self._rest(request)
        raise self._unknown(request)

    def _unknown(self, request: web.BaseRequest) -> Refused:
        self.unanswered.append(f"{request.method} {request.host}{request.path}")
        return Refused(404, "Not Found")

    def _prefixes(self) -> set[str]:
        return {one.prefix for one in self.robots.values() if isinstance(one, SimulatedPrimeRobot)}

    def _discovery(self, country: str) -> Answer:
        def deployment(prefix: str) -> dict[str, Any]:
            return {
                "mqtt": MQTT_HOST, "httpBase": f"https://{HTTP_HOST}", "awsRegion": _REGION,
                "httpBaseAuth": f"https://{AUTH_HOST}", "irbtTopics": prefix, "iotTopics": "$aws",
            }

        answer: dict[str, Any] = {
            "current_deployment": "v007",
            # Both for every home: a program keeps this answer for the next one.
            "deployments": {
                prefix.partition("-")[0]: deployment(prefix)
                for prefix in {"v007-irbthbu", "v011-irbthbu", *self._prefixes()}},
        }
        if country not in UNSERVED:
            answer["gigya"] = {"datacenter_domain": GIGYA_DOMAIN, "api_key": "simulated"}
        return answer

    def _gigya(self, form: dict[str, Any]) -> Answer:
        now = time.monotonic()
        if now < self._locked_until:
            self._locked_until = now + self.limits.locked_seconds
            return {"errorCode": 403041, "errorMessage": "Account temporarily locked out"}
        if (form.get("loginID"), form.get("password")) != (self.username, self.password):
            self._wrong += 1
            if self._wrong >= self.limits.wrong_passwords:
                self._wrong, self._locked_until = 0, now + self.limits.locked_seconds
            return {"errorCode": 403042, "errorMessage": "Invalid LoginID"}
        self._wrong = 0
        return {"errorCode": 0, "UID": "simulated", "UIDSignature": "simulated",
                "signatureTimestamp": str(int(time.time()))}

    def _login(self, body: dict[str, Any]) -> Answer:
        if (body.get("gigya") or {}).get("signature") != "simulated":
            return {"errorCode": "AspenError", "errorMessage": "Invalid signature"}
        expires = time.time() + self.limits.login_seconds
        open_sessions = {client for client, grant in self._tokens.values()
                         if grant.expires > time.time()}
        if self.limits.sessions is not None and len(open_sessions) >= self.limits.sessions:
            return {"errorCode": "AspenError", "errorMessage": "No mqtt slot available"}
        self.logins += 1
        key, secret, session = f"ASIA{self.logins}", secrets.token_hex(20), secrets.token_hex(40)
        self._logged_in[key] = _Login(secret, session, expires)
        return {
            "robots": {blid: self._entry(robot) for blid, robot in self.robots.items()},
            "connection_tokens": self._new_tokens(str(body.get("app_id")), expires),
            "credentials": {
                "AccessKeyId": key, "SecretKey": secret, "SessionToken": session,
                "CognitoId": f"{_REGION}:simulated",
                "Expiration": datetime.fromtimestamp(expires, UTC).isoformat(),
            },
            "mtu": False,
        }

    def _new_tokens(self, app_id: str, expires: float) -> Answer:
        """One token for five robots. The client id is the same for each login of an app, so
        that a second connection ends the first (seen)."""
        tokens, size, blids = [], self.limits.devices_per_token, list(self.robots)
        for start in range(0, max(len(blids), 1), size):
            some, token = blids[start:start + size], secrets.token_hex(16)
            client_id = f"app-{app_id}-{start // size:08d}"
            prefixes = {blid: getattr(self.robots[blid], "prefix", "v007-irbthbu") for blid in some}
            closed = tuple(f"/{blid}/shadow/" for blid in some
                           if self.robots[blid].profile.model == "essential")
            self._tokens[token] = (client_id, Grant(prefixes, expires, closed))
            tokens.append({
                "client_id": client_id, "expires": int(expires), "devices": some,
                "iot_token": token, "iot_signature": "simulated",
                "iot_authorizer_name": "simulated",
            })
        return tokens

    def _entry(self, robot: SimulatedRobot) -> Answer:
        caps = robot.capabilities if isinstance(robot, SimulatedPrimeRobot) else robot.state.get("cap")
        prefix = getattr(robot, "prefix", "v007-irbthbu")
        return {
            "password": robot.password, "sku": robot.profile.sku, "name": robot.name,
            "softwareVer": robot.profile.firmware, "cap": caps, "digiCap": {"appVer": 0},
            "svcDeplId": prefix.partition("-")[0], "user_cert": False,
        }

    # -- REST ------------------------------------------------------------------------------

    def _check_signature(self, request: web.BaseRequest, body: str) -> None:
        """Compute the signature once more, at the time the request names."""
        authorization = request.headers.get("Authorization", "")
        key = authorization.partition("Credential=")[2].partition("/")[0]
        known = self._logged_in.get(key)
        if known is None or known.expires < time.time():
            raise Refused(403, "The security token included in the request is expired")
        if request.headers.get("x-amz-security-token") != known.session_token:
            raise Refused(403, "The security token included in the request is invalid")
        if not hmac.compare_digest(_signature(request, body, known.secret),
                                   authorization.rpartition("Signature=")[2]):
            raise Refused(403, "The request signature we calculated does not match")

    def _count(self) -> None:
        most = self.limits.requests_per_minute
        now = time.monotonic()
        self._minute = [at for at in self._minute if now - at < 60]
        if most is not None and len(self._minute) >= most:
            raise Refused(429, "Too Many Requests")
        self._minute.append(now)

    async def _rest(self, request: web.BaseRequest) -> web.StreamResponse:
        text = await request.text()
        self._check_signature(request, text)
        self._count()
        parts = request.path.strip("/").split("/")[1:]
        body = json.loads(text) if text else {}
        answer = self._route(request, parts, body)
        if answer is None:
            raise self._unknown(request)
        return web.json_response(answer)

    def _route(self, request: web.BaseRequest, parts: list[str], body: Any) -> Answer:
        match parts:
            case ["user", "favorites", *rest]:
                return self._favorites(request.method, rest, body)
            case ["user", "automations"]:
                return {"automations": []}
            case ["user", "associations", "robots"]:
                return []
            case ["user", "households"]:
                return self._households()
            case ["households", self.household_id, "settings", "schedule", *rest]:
                return self._schedule(request.method, rest, body)
            case ["households", self.household_id, "settings", "dnd"]:
                if request.method == "PUT":
                    raise Refused(400, "Bad Request")  # Seen; what it wants is not known.
                return self.quiet_times
            case ["p2maps", *rest]:
                return self._p2maps(request, rest, body)
            case ["robots", blid, "parts"] if blid in self.robots:
                return self._parts(blid)
            case [blid, "missionhistory"] if blid in self.robots:
                return self._history(self.robots[blid], request)
            case [blid, "pmaps"] if blid in self.robots:
                return self._pmaps(self.robots[blid])
            case [blid, "pmaps", map_id, "versions", _version, "umf"] if blid in self.robots:
                robot = self.robots[blid]
                known = isinstance(robot, SimulatedClassicRobot) and robot.map_id == map_id
                return _umf(robot) if known and robot.rooms else None
        return None

    @staticmethod
    def _history(robot: SimulatedRobot, request: web.BaseRequest) -> Answer:
        """Newest first. Seen: only `maxReports` and the time are looked at."""
        missions = robot.history
        if begin := request.query.get("exclusiveStartTimestamp"):
            missions = [one for one in missions if one["timestamp"] < float(begin)]
        return missions[:int(request.query.get("maxReports", "50"))]

    @staticmethod
    def _parts(blid: str) -> Answer:
        part = {
            "part_id": "36", "counter": 37, "minutes_remaining": 5940, "count_type": "minutes",
            "count_remaining": 5940, "count_used": 3450, "counter_category": "replacement",
            "last_updated_ts": int(time.time()) - 86400, "reset_by": "user",
        }
        return {"robot_id": blid, "num_parts": 1, "parts": [part]}

    def _households(self) -> Answer:
        ids = [{"household_id": self.household_id, "entity_id": f"robot#{blid}", "robot_id": blid,
                "creation_timestamp": 1700000000} for blid in self.robots]
        return [{
            "household_id": self.household_id, "household_name": "#AUTO_GENERATED_HOUSEHOLD#",
            "household_robots": ids, "household_users": [],
        }]

    def _new_id(self, kind: str) -> str:
        self._next_id += 1
        return f"{kind}-{self._next_id}"

    def _favorites(self, method: str, rest: list[str], body: Any) -> Answer:
        if method == "GET":
            return self.favorites
        if method == "POST" and not rest:
            new = {**body, "favorite_id": self._new_id("favorite")}
            self.favorites.append(new)
            return {"favorite_id": new["favorite_id"]}
        found = next((one for one in self.favorites if rest and one["favorite_id"] == rest[0]), None)
        if found is None:
            raise Refused(404, "Not Found")
        if method == "DELETE":
            self.favorites.remove(found)
        elif len(rest) == 1:
            found.clear()
            found.update({**body, "favorite_id": rest[0]})
        else:
            return None
        return {"favorite_id": rest[0]}

    def _schedule(self, method: str, rest: list[str], body: Any) -> Answer:
        if method == "GET":
            return {"household_schedules": self.schedules}
        if method == "POST":
            new = {"household_schedule_id": self._new_id("schedules"),
                   # Seen: of several sent at once the cloud keeps the last one.
                   "schedules": self._with_ids((body.get("schedules") or [])[-1:])}
            self.schedules.append(new)
            return new
        found = next((one for one in self.schedules
                      if rest and one["household_schedule_id"] == rest[0]), None)
        if found is None:
            # Seen: 500, also for the id of an entry instead of that of its group.
            raise Refused(500, "Internal Server Error")
        if method == "DELETE":
            self.schedules.remove(found)
            return {}
        found["schedules"] = self._with_ids(body.get("schedules") or [])
        return found

    def _with_ids(self, schedules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**one, "schedule_id": one.get("schedule_id") or self._new_id("schedule")}
                for one in schedules]

    # -- maps --------------------------------------------------------------------------------

    def _p2maps(self, request: web.BaseRequest, rest: list[str], body: Any) -> Answer:
        asked = self.robots.get(request.query.get("robotId", ""))
        if rest == [] and isinstance(asked, SimulatedPrimeRobot):
            return [self._p2map(asked)] if asked.rooms else []
        if rest == ["livemap"] and isinstance(asked, SimulatedPrimeRobot):
            asked.asked_for_live_map()
            return {"mqtt_topic": asked.live_map_topic, "livemap_url": None}
        robot = next((one for one in self.robots.values()
                      if isinstance(one, SimulatedPrimeRobot) and rest and one.map_id == rest[0]), None)
        if robot is None:
            return None
        match request.method, rest[1:]:
            case "GET", []:
                return self._p2map(robot)
            case "GET", ["versions", version]:
                return {"p2map_id": robot.map_id, "p2mapv_id": version, "geojson_details": {
                    "regions": [{"id": one.id, "name": one.name, "region_type": one.type}
                                for one in robot.rooms]}}
            case "GET", ["versions", _version, "geojson"]:
                return {"map_url": f"https://{MAPS_HOST}/plan?robot={robot.blid}"}
            case "POST", ["versions"]:
                return self._edit(robot, body.get("edit_cmd") or {})
        return None

    @staticmethod
    def _p2map(robot: SimulatedPrimeRobot) -> Answer:
        return {
            "p2map_id": robot.map_id, "active_p2mapv_id": robot.map_version, "name": "Home",
            "robot_id": robot.blid, "sku": robot.profile.sku, "state": "active", "visible": True,
            "create_time": 1700000000, "last_p2mapv_ts": int(time.time()),
            "rooms_metadata": [{"room_id": one.id, "room_metadata": {
                "name": one.name, "region_type": "rid", "type": one.type}} for one in robot.rooms],
        }

    @staticmethod
    def _edit(robot: SimulatedPrimeRobot, edit: dict[str, Any]) -> Answer:
        """Rename a room. The other edits are not simulated."""
        params = edit.get("params") or {}
        if edit.get("command") != "set_room_metadata":
            return None
        index = next((i for i, one in enumerate(robot.rooms) if one.id == params.get("room_id")), None)
        if index is None:
            return {"error": {"code": "ROOM_NOT_FOUND", "message": "not found"}}
        old, new = robot.rooms[index], params.get("room_metadata") or {}
        robot.rooms[index] = Room(old.id, new.get("name") or old.name, new.get("type") or old.type)
        now = datetime.now(UTC)
        robot.map_version = f"{now:%y%m%dT%H%M%S}.{now.microsecond // 1000:03d}"
        return {"status": "OK", "p2mapv_id": robot.map_version,
                "map_url": f"https://{MAPS_HOST}/plan?robot={robot.blid}"}

    @staticmethod
    def _pmaps(robot: SimulatedRobot) -> Answer:
        """The map of a Classic robot. The shape is that recorded on an i3+."""
        if not isinstance(robot, SimulatedClassicRobot) or not robot.rooms:
            return []
        return [{
            "pmap_id": robot.map_id, "user_pmapv_id": robot.map_version, "state": "active",
            "robot_pmapv_id": robot.map_version, "active_pmapv_id": robot.map_version,
            "visible": True, "create_time": 1700000000, "sku": robot.profile.sku,
            "robot_id": robot.blid,
            "active_pmapv_details": {
                "active_pmapv": {"pmap_id": robot.map_id, "pmapv_id": robot.map_version,
                                 "creator": "user", "last_user_pmapv_id": robot.map_version},
                "map_header": {"id": robot.map_id, "version": robot.map_version, "name": "Home",
                               "learning_percentage": 100, "user_orientation_rad": 0.0},
                "regions": [{"id": one.id, "name": one.name, "region_type": one.type}
                            for one in robot.rooms],
                "zones": [], "keepoutzones": [], "observed_zones": [],
            },
        }]


