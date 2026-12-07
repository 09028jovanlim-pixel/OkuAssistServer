# OKU Assist server (FastAPI)

Python server for the OKU Assist app. It:

1. Checks the caller is logged in (Supabase token).
2. Runs the AI agent with your accessibility rules.
3. Gives the agent safe tools: search places, assess a place, directions, list tasks, add task.

The reliability rule lives in `app/accessibility.py`. The AI cannot override it.

## Run it (Windows, VS Code)

1. Install **Python 3.11 or newer** from python.org. Tick "Add Python to PATH".
2. Open this folder (`OkuAssistServer`) in VS Code and open a terminal.
3. Create and start a virtual environment, then install:
   ```
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
4. Copy `.env.example` to `.env` and fill it in (see below).
5. Start the server:
   ```
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```
6. Open http://localhost:8000/health in a browser. You should see `{"status":"ok", ...}`.
7. Open http://localhost:8000/docs to try the routes in your browser.

## The AI model

**Ollama (free, on your computer):** install from ollama.com, then run `ollama pull llama3.1:8b`.
Ollama starts by itself and listens on port 11434. An 8B model needs roughly 8 GB of free memory and is slow without a graphics card.

**Cloud service:** change `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` in `.env`. Any service that supports the "OpenAI chat" format and tool calling will work.

## Connect the phone app

1. Find your computer's address: run `ipconfig` and read **IPv4 Address** (like `192.168.1.23`).
2. In the app's `.env` add: `EXPO_PUBLIC_API_URL=http://192.168.1.23:8000`
3. Phone and computer must be on the same Wi-Fi. Test by opening `http://192.168.1.23:8000/health` in the phone's browser.
4. If it does not load, Windows Firewall is probably blocking port 8000. Allow Python when Windows asks, or add an inbound rule for port 8000.
5. Restart the app with `npx expo start --clear`.

## Testing without Supabase

If the app is still in demo mode, set `AUTH_REQUIRED=false` in the server `.env`. **Never** deploy with this off: anyone could then use your AI.

## Routes

| Route | What it does |
|---|---|
| `GET /health` | Is the server running? |
| `GET /me` | Who am I? (needs login token) |
| `POST /chat` | Ask the agent (needs login token) |

## Files

```
app/main.py            Routes and error messages
app/auth.py            Login check with Supabase
app/agent.py           The AI loop
app/tools.py           The tools the AI can use
app/prompt.py          The AI's instruction sheet (edit the Rules here)
app/accessibility.py   suitable / check / unsuitable logic
app/places_data.py     Demo places (replace with a database later)
app/places_osm.py      Live places from the public Overpass servers
app/places_mirror.py   Saved copy of places in Supabase (read first, write back)
app/refresh_mirror.py  Script that fills/refreshes the saved copy
app/schemas.py         Shapes of requests and replies
app/config.py          Settings from .env
```

## Not built yet

Photo description (`/describe`), saving tasks and alarms in Supabase, a places database, limits per user (rate limiting), and deployment to the internet.

## Route planning (`POST /route`)

The app asks this server for a drawn route; the server asks OpenRouteService (wheelchair profile) and
sends back the path split into "within your slope limit / steeper / no slope data", rest points, and plain-language warnings.

1. Make a free account at openrouteservice.org (the account page is at account.heigit.org) and create an API token.
2. Put it in `.env`:  `ORS_API_KEY=your_key_here`  (the key stays on the server, never in the app).
3. Restart the server. `http://localhost:8000/health` should show `"routing_configured": true`.
4. Run the tests (no internet needed):  `python -m unittest discover -s tests -v`

Honest limits: routes come from OpenStreetMap. In Malaysia, steps, kerbs, broken pavement and lifts may be missing,
so the app always shows a warning and never calls a route "safe". Check ORS's current free usage limits before relying on it.

## Real places (`GET /places`)

`GET /places?lat=3.15&lng=101.7&radius=1000` returns real places near a point from OpenStreetMap (Overpass API):
places that mappers tagged with `wheelchair=...`, plus named hospitals, clinics, banks, malls, stations and similar
(shown as "unknown" when nobody mapped their accessibility). Only facts the map really contains are filled in:
step-free entrance (`wheelchair`), accessible toilet (`toilets:wheelchair`), automatic door, OKU parking
(`capacity:disabled`), tactile paving. Map data comes from public Overpass servers: `overpass.private.coffee` first, then the main `overpass-api.de` (whose own policy says apps are strongly discouraged there, so for real use run your own server or use a provider meant for apps). **A lift is never reported as working**, and a map edit date is never treated as a
check date. Live results are cached for 6 hours.

## The saved copy of the map data (permanent fix for Overpass outages)

The shared public Overpass servers are sometimes down or busy for hours. To make that invisible, a copy of every
place the server has fetched is kept in a table in your own Supabase project (`osm_places`, migration
`supabase/migrations/006_osm_places_mirror.sql` in the **app** repo). `/places` answers in this order:

1. the saved copy in Supabase (fast; the public servers are not contacted at all),
2. the live public servers — and a success is saved into the copy in the background, so that area is safe forever after,
3. when every public server is down: the saved copy again, then the normal error.

Set up (once):
1. Run `supabase/migrations/006_osm_places_mirror.sql` in the Supabase SQL editor.
2. Put `SUPABASE_SERVICE_KEY` in the server `.env` (Supabase Project Settings > API). That key may only live on the server — never in the app.
3. Restart the server; `http://localhost:8000/health` should show `"places_mirror_configured": true`.

Refresh the areas you care about now and then (weekly / monthly is plenty):

    python -m app.refresh_mirror                       (14 default areas: Klang Valley, Penang, Ipoh, Melaka, Kuantan, Seremban, JB, Kuching, KK)
    python -m app.refresh_mirror 2.7258,101.9378,3000  (your own: latitude,longitude,radius)

Honest limits: the copy is only as fresh as your last refresh and only covers the areas you fetched or refreshed.
Areas nobody ever looked at still need the live servers. Your `curated_places` rows still override this data on the
phone, exactly as before.

## Check routing from your computer

    python -m app.check_route
    python -m app.check_route 3.1579,101.7116 3.1490,101.7134     (your start, then your destination, as lat,lng)

It prints every attempt (wheelchair profile, wider search, walking fallback) and the exact reason if it fails.

## Put it online

See `DEPLOY.md`.
