# Put the server online

Until now the server runs on your laptop, so routes and places only work while the laptop is on and the phone is on
the same Wi-Fi. Putting it online fixes that. These steps use **Render** as the example (other services work the same
way with the included `Dockerfile`). I could not test a real deployment from here, so follow the host's own pages if
a button has moved.

## What you need
- A free GitHub account and a free Render account (render.com).
- The values from your server `.env` file: `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `AUTH_REQUIRED=true`, `ORS_API_KEY`, and `ORS_BASE_URL=https://api.heigit.org/openrouteservice`.
- Recommended: `SUPABASE_SERVICE_KEY` (Supabase Project Settings > API). With it, the server keeps a saved copy
  of the map data in your own Supabase project, so the public Overpass servers being down no longer breaks the
  app. Run `supabase/migrations/006_osm_places_mirror.sql` (in the app repo) in the Supabase SQL editor first.

## Steps
1. **Keep secrets out of GitHub.** The included `.gitignore` already skips `.env`. Never upload that file.
2. Make a new **private** GitHub repository and upload the `OkuAssistServer` folder (VS Code: Source Control > Publish to GitHub).
3. In Render: **New > Web Service**, pick your repository. Choose the **Docker** language/runtime (it finds the `Dockerfile`) and the **Free** instance type.
4. Under **Environment**, add the five variables above one by one (name and value). Do not add quotes.
5. Create the service. When the build finishes, Render shows a web address like `https://oku-assist.onrender.com`.
6. Open `https://oku-assist.onrender.com/health` in a browser. You should see `"status":"ok"` and `"routing_configured":true`.
7. In the **app** `.env` file, change the server line to that address, with `https` and no `/` at the end:
   ```
   EXPO_PUBLIC_API_URL=https://oku-assist.onrender.com
   ```
   Restart the app with `npx expo start --clear`.

## What to expect on the free plan (from Render's free-plan page)
- The service **sleeps after 15 minutes without requests**. The next request wakes it and takes **about a minute**. The app waits up to 70 seconds and says so.
- 750 free hours a month, and the disk is wiped when it restarts (nothing important is stored on the server; the place list cache restarts empty).
- Render can restart it at any time.

## Other limits to know
- Places come from the public OpenStreetMap Overpass servers (free, shared). The server keeps results for 6 hours so it asks them rarely. If they are busy the app shows the last saved list for that area.
- With `SUPABASE_SERVICE_KEY` set, the server additionally keeps every fetched place in the `osm_places` table in
  your own Supabase project and reads that first. Render wiping the server disk on restart does not matter then:
  the saved copy lives in Supabase. Fill your areas with `python -m app.refresh_mirror` from your computer now
  and then (weekly / monthly). See README.md, "The saved copy of the map data".
- OpenRouteService has its own free usage limits. Check your dashboard there.
- `AUTH_REQUIRED=true` means only logged-in users can use the server. Keep it that way online.
