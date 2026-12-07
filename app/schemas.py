from typing import Literal

from pydantic import BaseModel, Field


class ProfileIn(BaseModel):
    name: str = Field(default="", max_length=100)
    disabilities: list[str] = Field(default_factory=list, max_length=10)
    needs: list[str] = Field(default_factory=list, max_length=20)


class TaskIn(BaseModel):
    id: str = ""
    title: str = Field(max_length=200)
    time: str = ""
    date: str
    done: bool = False


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


class ChatPlaceFeature(BaseModel):
    status: Literal["yes", "no", "unknown"]
    source: Literal["official", "community", "ai-photo", "osm"]
    verifiedOn: str | None = Field(default=None, max_length=10)


class ChatFeatureReports(BaseModel):
    problems: int = Field(default=0, ge=0, le=1000)
    oks: int = Field(default=0, ge=0, le=1000)


class ChatPlaceReports(BaseModel):
    features: dict[str, ChatFeatureReports] = Field(default_factory=dict, max_length=20)


class ChatPlace(BaseModel):
    """A place the app has already loaded (OpenStreetMap + your own curated places). The AI may only talk about these."""

    id: str = Field(max_length=100)
    name: str = Field(max_length=150)
    category: str = Field(default="", max_length=80)
    area: str = Field(default="", max_length=150)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    features: dict[str, ChatPlaceFeature] = Field(default_factory=dict, max_length=20)
    reports: ChatPlaceReports | None = None
    phone: str | None = Field(default=None, max_length=40)
    info: str | None = Field(default=None, max_length=400)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    profile: ProfileIn = Field(default_factory=ProfileIn)
    tasks: list[TaskIn] = Field(default_factory=list, max_length=300)
    history: list[HistoryItem] = Field(default_factory=list, max_length=20)
    places: list[ChatPlace] = Field(default_factory=list, max_length=60)
    today: str | None = None  # YYYY-MM-DD from the phone
    now: str | None = None  # HH:MM from the phone


class Action(BaseModel):
    """An instruction for the app to carry out (the app saves the task on the phone)."""

    type: Literal["add_task"]
    title: str
    time: str = ""
    date: str


class ChatResponse(BaseModel):
    reply: str
    actions: list[Action] = Field(default_factory=list)


class DescribeRequest(BaseModel):
    """A photo to describe. The app shrinks it first; the server checks it again."""

    image_base64: str = Field(min_length=100, max_length=8_000_000)
    media_type: Literal["image/jpeg", "image/png", "image/webp"] = "image/jpeg"
    profile: ProfileIn = Field(default_factory=ProfileIn)
    question: str | None = Field(default=None, max_length=300)


class DescribeResponse(BaseModel):
    description: str


# ---------------- routes ----------------


class LatLng(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class RoutePrefsIn(BaseModel):
    step_free: bool = True
    max_slope: Literal["gentle", "moderate", "any"] = "gentle"
    max_distance_m: int | None = Field(default=None, ge=100, le=50_000)
    rest_every_m: int | None = Field(default=None, ge=50, le=2_000)


class RouteRequest(BaseModel):
    origin: LatLng
    destination: LatLng
    prefs: RoutePrefsIn = Field(default_factory=RoutePrefsIn)


class RoutePoint(BaseModel):
    latitude: float
    longitude: float


class RoutePieceOut(BaseModel):
    level: Literal["ok", "steep", "unknown"]
    coordinates: list[RoutePoint]


class RestPointOut(BaseModel):
    latitude: float
    longitude: float
    at_m: int


class RouteStepOut(BaseModel):
    text: str
    distance_m: float


class RouteResponse(BaseModel):
    profile: str
    distance_m: float
    duration_s: float
    ascent_m: float | None = None
    descent_m: float | None = None
    max_slope_label: str | None = None
    slope_limit_applied: bool
    pieces: list[RoutePieceOut]
    rest_points: list[RestPointOut]
    steps: list[RouteStepOut]
    warnings: list[str]
    fallback_note: str | None = None
    start_gap_m: float = 0
    end_gap_m: float = 0
    data_note: str


# ---------------- places ----------------


class FeatureOut(BaseModel):
    status: Literal["yes", "no", "unknown"]
    source: Literal["official", "community", "ai-photo", "osm"]
    verifiedOn: str | None = None
    note: str | None = None


class PlaceOut(BaseModel):
    id: str
    name: str
    category: str
    area: str = ""
    lat: float
    lng: float
    features: dict[str, FeatureOut] = Field(default_factory=dict)
    route: list[dict] = Field(default_factory=list)
    phone: str | None = None
    osmUrl: str | None = None
    info: str | None = None


class PlacesResponse(BaseModel):
    places: list[PlaceOut]
    source: str
    fetched_at: str
    truncated: bool = False
