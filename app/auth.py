import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from .config import settings

_bearer = HTTPBearer(auto_error=False)


class CurrentUser(BaseModel):
    id: str
    email: str | None = None


async def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    """
    Accept the request only if it carries a valid Supabase login token.
    We ask Supabase itself to confirm the token, so it works whatever signing method the project uses.
    This is what stops strangers from using (and running up the bill on) your AI.
    """
    if not settings.auth_required:
        return CurrentUser(id="dev-user")  # local testing only

    if creds is None:
        raise HTTPException(status_code=401, detail="Please log in.")
    if not settings.supabase_url or not settings.supabase_anon_key:
        raise HTTPException(status_code=500, detail="Server is missing its Supabase settings.")

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{settings.supabase_url.rstrip('/')}/auth/v1/user",
                headers={
                    "Authorization": f"Bearer {creds.credentials}",
                    "apikey": settings.supabase_anon_key,
                },
            )
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Could not reach the login service.")

    if r.status_code != 200:
        raise HTTPException(status_code=401, detail="Your login has expired. Please log in again.")

    data = r.json()
    return CurrentUser(id=data["id"], email=data.get("email"))
