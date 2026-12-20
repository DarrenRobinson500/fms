"""VDA 5050 2.x messages as pydantic models (build spec section 6, FMS spec 13.2).

Inbound (robot to FMS): State, Visualization, Connection, Factsheet. Outbound (FMS to robot): Order,
InstantActions. Field names, required fields and enumerations follow the VDA 5050 2.0 JSON schemas; the
ICD with the robot team fixes the exact version, custom actions and topics (FMS-DEV-02), and changes land
here.

Every inbound message is validated against these before anything else sees it. Fields the schema does not
know are ignored (vendors add their own), but every field it does know must be right: types, enumerations
and ranges. A robot is not trusted to report a battery of 140 % or a heading of 7 radians."""
import math
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

# Custom instant actions agreed for the ICD (build spec section 6).
CUSTOM_ACTIONS = ('startIrradiation', 'stopIrradiation', 'startAirTreatment', 'stopAirTreatment', 'fmsHeartbeat')
# Map distribution (VDA 5050 2.1's downloadMap and enableMap, with the FMS's sequence and signature added:
# build spec rule 6). downloadMap: mapId, mapVersion, sequence, mapHash, mapDownloadLink, signature.
MAP_ACTIONS = ('downloadMap', 'enableMap')
# Scanning a floor (ICD Draft 4, Maps: Scanning a floor): the FMS starts, resumes and stops a robot's scan, and sends
# the goals a person asks for (ICD Draft 6); it never steers the robot.
SCAN_ACTIONS = ('startMapping', 'resumeExploring', 'stopMapping', 'exploreToward', 'returnToStart')

Theta = Annotated[float, Field(ge=-math.pi, le=math.pi, allow_inf_nan=False)]
Metres = Annotated[float, Field(allow_inf_nan=False)]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Counter = Annotated[int, Field(ge=0, le=4294967295)]


class Model(BaseModel):
    model_config = ConfigDict(extra='ignore', populate_by_name=True, frozen=True)


class Inbound(Model):
    """The header every message carries."""
    headerId: Counter
    timestamp: datetime
    version: str
    manufacturer: str = Field(min_length=1)
    serialNumber: str = Field(min_length=1)

    @field_validator('version')
    @classmethod
    def major_version_2(cls, v):
        if not v.startswith('2.'):
            raise ValueError(f'VDA 5050 version {v} is not 2.x')
        return v

    @field_validator('timestamp')
    @classmethod
    def has_time_zone(cls, v):
        if v.tzinfo is None:
            raise ValueError('timestamp must be ISO 8601 in UTC, ending in Z')
        return v.astimezone(timezone.utc)


# Enumerations.

class OperatingMode(str, Enum):
    AUTOMATIC = 'AUTOMATIC'
    SEMIAUTOMATIC = 'SEMIAUTOMATIC'
    MANUAL = 'MANUAL'
    SERVICE = 'SERVICE'
    TEACHIN = 'TEACHIN'


class EStop(str, Enum):
    AUTOACK = 'AUTOACK'
    MANUAL = 'MANUAL'
    REMOTE = 'REMOTE'
    NONE = 'NONE'


class ActionStatus(str, Enum):
    WAITING = 'WAITING'
    INITIALIZING = 'INITIALIZING'
    RUNNING = 'RUNNING'
    PAUSED = 'PAUSED'
    FINISHED = 'FINISHED'
    FAILED = 'FAILED'


class ErrorLevel(str, Enum):
    WARNING = 'WARNING'
    FATAL = 'FATAL'


class ConnectionState(str, Enum):
    ONLINE = 'ONLINE'
    OFFLINE = 'OFFLINE'
    CONNECTIONBROKEN = 'CONNECTIONBROKEN'


class BlockingType(str, Enum):
    NONE = 'NONE'
    SOFT = 'SOFT'
    HARD = 'HARD'


# Parts of State.

class AgvPosition(Model):
    x: Metres
    y: Metres
    theta: Theta
    mapId: str
    positionInitialized: bool
    localizationScore: Annotated[float, Field(ge=0, le=1)] | None = None
    deviationRange: NonNegative | None = None
    mapDescription: str | None = None


class Velocity(Model):
    vx: float | None = None
    vy: float | None = None
    omega: float | None = None


class NodePosition(Model):
    x: Metres
    y: Metres
    theta: Theta | None = None
    allowedDeviationXY: NonNegative | None = None
    allowedDeviationTheta: Annotated[float, Field(ge=0, le=math.pi)] | None = None
    mapId: str
    mapDescription: str | None = None


class NodeState(Model):
    nodeId: str
    sequenceId: Counter
    released: bool
    nodeDescription: str | None = None
    nodePosition: NodePosition | None = None


class EdgeState(Model):
    edgeId: str
    sequenceId: Counter
    released: bool
    edgeDescription: str | None = None
    trajectory: dict[str, Any] | None = None


class ActionState(Model):
    actionId: str
    actionType: str | None = None
    actionDescription: str | None = None
    actionStatus: ActionStatus
    resultDescription: str | None = None


class BatteryState(Model):
    batteryCharge: Annotated[float, Field(ge=0, le=100)]
    charging: bool
    batteryVoltage: float | None = None
    batteryHealth: Annotated[int, Field(ge=0, le=100)] | None = None
    reach: Annotated[int, Field(ge=0)] | None = None


class Reference(Model):
    referenceKey: str
    referenceValue: str


class Error(Model):
    errorType: str
    errorLevel: ErrorLevel
    errorReferences: list[Reference] = []
    errorDescription: str | None = None


class InfoReference(Model):
    referenceKey: str
    referenceValue: str


class Information(Model):
    infoType: str
    infoLevel: Literal['INFO', 'DEBUG']
    infoReferences: list[InfoReference] = []
    infoDescription: str | None = None


class SafetyState(Model):
    eStop: EStop
    fieldViolation: bool


class Load(Model):
    loadId: str | None = None
    loadType: str | None = None
    loadPosition: str | None = None
    weight: NonNegative | None = None


# Inbound messages.

class State(Inbound):
    orderId: str
    orderUpdateId: Counter
    zoneSetId: str | None = None
    lastNodeId: str
    lastNodeSequenceId: Counter
    driving: bool
    paused: bool | None = None
    newBaseRequest: bool | None = None
    distanceSinceLastNode: NonNegative | None = None
    operatingMode: OperatingMode
    nodeStates: list[NodeState]
    edgeStates: list[EdgeState]
    agvPosition: AgvPosition | None = None
    velocity: Velocity | None = None
    loads: list[Load] = []
    actionStates: list[ActionState]
    batteryState: BatteryState
    errors: list[Error]
    information: list[Information] = []
    safetyState: SafetyState


class Visualization(Inbound):
    agvPosition: AgvPosition | None = None
    velocity: Velocity | None = None


class Connection(Inbound):
    connectionState: ConnectionState


class Factsheet(Inbound):
    """What a robot says it is. Only the parts the FMS reads are checked; the rest is kept as sent."""
    model_config = ConfigDict(extra='allow', frozen=True)
    typeSpecification: dict[str, Any]
    physicalParameters: dict[str, Any]


class Candidate(Model):
    """One thing a robot saw that is not on its map (FMS spec 5.1). geometry is a GeoJSON Point in the map
    frame and extentM its radius. kind hazard is a spill, a drop-off, a cable on the floor or a door that no
    longer opens: the FMS blocks the way at once (FMS spec 5.2)."""
    candidateId: str
    observedAt: datetime
    mapId: str
    geometry: dict[str, Any]
    extentM: Annotated[float, Field(ge=0, le=50, allow_inf_nan=False)] | None = None
    kind: Literal['obstacle', 'free_space', 'localisation', 'hazard'] = 'obstacle'
    confidence: Annotated[float, Field(ge=0, le=1)]

    @field_validator('geometry')
    @classmethod
    def _point(cls, geometry):
        coords = geometry.get('coordinates') if geometry.get('type') == 'Point' else None
        if not (isinstance(coords, list) and len(coords) == 2
                and all(isinstance(c, (int, float)) and math.isfinite(c) for c in coords)):
            raise ValueError('geometry must be a GeoJSON Point with two finite coordinates')
        return geometry


class ScanGrid(Model):
    """The map so far, as the map package's grid: an 8-bit PNG (0 occupied, 254 free, 205 unknown), base64."""
    png_base64: str = Field(max_length=240_000)
    resolution_m: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    origin: list[Annotated[float, Field(allow_inf_nan=False)]] = Field(min_length=3, max_length=3)


class ScanMap(Inbound):
    """Custom topic scanMap (ICD Draft 4, Scanning a floor): the map so far, every 5 s while a robot scans, at no
    finer than 0.1 m a cell. The bridge keeps only the latest, for the live view."""
    scanId: str = Field(min_length=1)
    grid: ScanGrid
    agvPosition: AgvPosition | None = None


class MapChanges(Inbound):
    """Custom topic mapChanges (ICD): change candidates from robots, about once a second while something
    differs (FMS spec 5.1). The bridge queues them for fleetcore (apps.map.changes)."""
    candidates: list[Candidate] = Field(min_length=1)


INBOUND = {'state': State, 'visualization': Visualization, 'connection': Connection, 'factsheet': Factsheet}
# Custom inbound topics agreed in the ICD.
CUSTOM_INBOUND = {'mapChanges': MapChanges, 'scanMap': ScanMap}

# ICD conventions inside state.information: the UV lamp and its sensor (FMS-SAF-01 telemetry).
INFO_LAMP = 'lampState'          # infoReferences: lamp = ON | OFF
INFO_UV_SENSOR = 'uvIrradiance'  # infoReferences: irradiance_w_m2 = <number>
INFO_SCAN = 'scan'               # infoReferences: scanId, phase, area_m2, distance_m, frontiers (Scanning a floor)
INFO_WIFI = 'wifi'               # infoReferences: rssi_dbm = <number>, bssid (proposed, for the coverage map)
SCAN_PHASES = ('exploring', 'driving', 'travelling', 'waiting', 'explored', 'held', 'lowBattery', 'timeUp', 'saving',
               'uploading')


# Outbound messages.

class ActionParameter(Model):
    key: str
    value: Any


class Action(Model):
    actionType: str
    actionId: str
    blockingType: BlockingType
    actionDescription: str | None = None
    actionParameters: list[ActionParameter] = []


class OrderNode(Model):
    nodeId: str
    sequenceId: Counter
    released: bool
    nodePosition: NodePosition | None = None
    actions: list[Action] = []


class CorridorRefPoint(str, Enum):
    KINEMATICCENTER = 'KINEMATICCENTER'
    CONTOUR = 'CONTOUR'


class Corridor(Model):
    """VDA 5050 2.1: how far either side of the line between its nodes the robot may go (ICD, Corridors)."""
    leftWidth: NonNegative
    rightWidth: NonNegative
    corridorRefPoint: CorridorRefPoint = CorridorRefPoint.KINEMATICCENTER


class OrderEdge(Model):
    edgeId: str
    sequenceId: Counter
    released: bool
    startNodeId: str
    endNodeId: str
    maxSpeed: NonNegative | None = None
    orientation: Theta | None = None
    corridor: Corridor | None = None
    actions: list[Action] = []


class Outbound(Model):
    headerId: Counter
    timestamp: datetime
    version: str = '2.1.0'   # ICD Draft 3: VDA 5050 2.1 throughout (robots may send any 2.x)
    manufacturer: str
    serialNumber: str

    @field_serializer('timestamp')
    def as_vda_time(self, v):
        # The ICD: up to 3 decimal places from the FMS. pydantic's own form has 6 (.434000Z).
        return vda_time(v)


class Order(Outbound):
    orderId: str
    orderUpdateId: Counter
    zoneSetId: str | None = None
    nodes: list[OrderNode] = Field(min_length=1)
    edges: list[OrderEdge]


class InstantActions(Outbound):
    actions: list[Action] = Field(min_length=1)


OUTBOUND = {'order': Order, 'instantActions': InstantActions}


def vda_time(dt):
    """VDA 5050 timestamps: ISO 8601 in UTC with milliseconds and a Z."""
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + f'{dt.microsecond // 1000:03d}Z'
