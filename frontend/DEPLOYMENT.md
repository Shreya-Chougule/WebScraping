# Frontend deployment notes

ScrapeScout's frontend is a Create React App build. For Vercel, set the project root to `frontend`, use `npm ci` as the install command, `npm run build` as the build command, and `build` as the output directory. The frontend-scoped `vercel.json` rewrites client-side routes to `index.html` so a refreshed route can load the React application.

Set this build-time environment variable in the Vercel project:

```text
REACT_APP_API_BASE_URL=https://scrapescout-api.onrender.com
```

The value must be the HTTPS origin of the approved backend deployment, with no trailing slash. Create React App embeds `REACT_APP_*` values into the static bundle, so only public service URLs belong here. Never put Gemini, ScraperAPI, Supabase service-role, or other private keys in frontend environment variables.

Before inviting users, the backend owner must allow the final Vercel origin in the backend CORS configuration and verify Supabase authentication redirects for that origin. These server-side settings are outside the frontend workstream. This note does not represent a deployment; no Vercel project or production service was changed.
