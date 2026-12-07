import logging

import openai
from fastapi import Depends, FastAPI, HTTPException, Query

from .agent import run_agent
from .auth import CurrentUser, get_current_user
from .config import settings
from .llm_anthropic import LlmError
from .places_mirror import mirror_configured, nearby_places_with_mirror
from .places_osm import PlacesError
from .routing import RouteError, get_route
from .schemas import (
    ChatRequest,
    ChatResponse,
    DescribeRequest,
    DescribeResponse,
    PlacesResponse,
    RouteRequest,
    RouteResponse,
)
from .vision import describe_photo

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("oku")

app = FastAPI(title="OKU Assist API", version="0.3.0")


@app.get("/health")
async def health() -> dict:
    """Open this in a browser to check the server is running."""
    return {
        "status": "ok",
        "auth_required": settings.auth_required,
        "model": settings.llm_model,
        "llm_provider": settings.llm_provider,
        "routing_configured": bool(settings.ors_api_key),
        "places_mirror_configured": mirror_configured(),
    }


@app.get("/me")
async def me(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Returns who the server thinks you are. Good for testing the login token."""
    return user


@app.post("/route", response_model=RouteResponse)
async def route(req: RouteRequest, user: CurrentUser = Depends(get_current_user)) -> dict:
    """A path from the user's position to a place, following their OKU route settings."""
    try:
        return await get_route(
            (req.origin.lat, req.origin.lng),
            (req.destination.lat, req.destination.lng),
            req.prefs.model_dump(),
        )
    except RouteError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


@app.get("/places", response_model=PlacesResponse, response_model_exclude_none=True)
async def places(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    radius: int = Query(default=1000, ge=200, le=3000),
    include_unknown: bool = True,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Real places near a point: the saved Supabase copy first, then OpenStreetMap live."""
    try:
        return await nearby_places_with_mirror(lat, lng, radius, include_unknown)
    except PlacesError as e:
        raise HTTPException(status_code=e.status, detail=e.message)


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, user: CurrentUser = Depends(get_current_user)) -> ChatResponse:
    try:
        return await run_agent(req)
    except LlmError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    except openai.APIConnectionError:
        log.exception("Could not reach the AI model")
        raise HTTPException(
            status_code=503,
            detail="Could not reach the AI model. If you use Ollama, check that it is running.",
        )
    except openai.APIStatusError as e:
        log.exception("AI model returned an error")
        raise HTTPException(
            status_code=502,
            detail=f"The AI model returned an error ({e.status_code}). "
            "Check LLM_MODEL, and that the model supports tool calling.",
        )


@app.post("/describe", response_model=DescribeResponse)
async def describe(req: DescribeRequest, user: CurrentUser = Depends(get_current_user)) -> DescribeResponse:
    """Describes a photo for the user. The photo is not stored."""
    try:
        text = await describe_photo(
            req.image_base64,
            req.media_type,
            req.profile.name,
            req.profile.disabilities,
            req.profile.needs,
            req.question,
            user.id,
        )
        return DescribeResponse(description=text)
    except LlmError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
