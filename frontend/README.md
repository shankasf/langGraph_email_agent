# Email Agent Frontend

Next.js 14 (App Router) dashboard for the Gmail multi-agent triage backend.

## Run

```bash
cp .env.local.example .env.local
npm install
npm run dev
```

Open http://localhost:3000. The dashboard talks to the FastAPI backend at
`NEXT_PUBLIC_API_BASE` and subscribes to live updates at
`${NEXT_PUBLIC_WS_BASE}/ws`.

## Production

Set in the deployment environment:

```
NEXT_PUBLIC_API_BASE=https://mail.callsphere.site
NEXT_PUBLIC_WS_BASE=wss://mail.callsphere.site
```

Then `npm run build && npm start`.
