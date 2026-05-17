# Email Agent — Gmail Multi-Agent Triage Dashboard

## 1. What it is

A Gmail triage and draft-reply dashboard powered by a LangGraph multi-agent
supervisor. A FastAPI backend ingests new mail (Gmail push or polling fallback),
a supervisor agent routes each thread through specialists (Triage classifies
intent + priority, Drafter writes a reply, Critic reviews it), and a Next.js
dashboard streams live updates over a WebSocket so a human can approve, edit,
or send. Short-term agent state lives in a SQLite checkpointer; long-term
preferences and prior sent replies live in a LangGraph Store.

## 2. Architecture

```
                  +------------------------------+
                  |  Next.js dashboard (browser) |
                  +---------------+--------------+
                                  | REST + WebSocket
                                  v
                  +------------------------------+
                  |       FastAPI backend        |
                  |  /api  /ws  /gmail/webhook   |
                  +---+----------+-----------+---+
                      |          |           |
            LangGraph |          | Gmail API |  SQLite
                      v          v           v
   +----------------------+  +--------+  +-----------------+
   |    Supervisor        |  | Gmail  |  | checkpoints.db  |
   |        |             |  | watch  |  | store.db        |
   |        v             |  | + REST |  | app.db          |
   |  Triage -> Drafter   |  +--------+  +-----------------+
   |             -> Critic|
   +----------+-----------+
              |
              v
           OpenAI
```

## 3. LangGraph memory model

- **Short-term — per-thread checkpointer.** A `SqliteSaver` keyed on the Gmail
  `thread_id` persists each supervisor run so the graph can resume mid-flow
  (e.g. after a human-in-the-loop pause). DB file: `data/checkpoints.sqlite`.
- **Long-term — Store with namespaces.** A LangGraph SQLite `Store`
  (`data/store.sqlite`) keeps:
  - `("sent_replies", <thread_id>)` — every approved/sent reply, used by the
    Drafter as few-shot context for the same thread or similar future threads.
  - `("user_prefs",)` — global preferences (tone, signature, do-not-reply
    senders, escalation rules) learned from human edits.

## 4. Local development setup

### Prereqs

- Python 3.11+
- Node 20+
- A Google Cloud project with the Gmail API enabled
- OpenAI API key (and optional LangSmith key for tracing)

### Backend

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate         # Windows
# source .venv/bin/activate    # macOS / Linux
pip install -e .
cp .env.example .env
# edit .env: OPENAI_API_KEY, LANGSMITH_API_KEY, Gmail paths, etc.
```

Gmail OAuth:

1. In Google Cloud Console, create an OAuth client ID of type **Desktop app**.
2. Download the JSON and save it as
   `backend/credentials/gmail_client_secret.json`.
3. First run of the backend will open a browser to consent; the resulting
   token is cached in `backend/credentials/gmail_token.json`.

Run the backend:

```bash
cd backend
.venv\Scripts\activate
python -m app.main
# or: uvicorn app.main:app --reload
```

### Frontend

```bash
cd frontend
npm install
cp .env.local.example .env.local   # set NEXT_PUBLIC_API_BASE / WS URL
npm run dev
```

Open <http://localhost:3000>.

## 5. Production deployment to `mail.callsphere.site` on Hostinger

Assumes a Hostinger VPS reachable over SSH, with `nginx`, `python3.11`,
`nodejs >= 20`, and `certbot` (with the nginx plugin) installed.

### a) One-time DNS

From your dev machine, with `HOSTINGER_API_TOKEN` in `backend/.env`:

```bash
cd backend
.venv\Scripts\activate
python -m scripts.hostinger_cli vps-list
python -m scripts.hostinger_cli dns-ensure-a \
    --domain callsphere.site --host mail --ip <VPS_PUBLIC_IP>
```

`dns-ensure-a` is idempotent: it updates the existing A record if one is
already there, otherwise it creates it.

### b) Code

```bash
ssh root@<VPS_IP>
sudo mkdir -p /opt/email-agent
sudo chown -R "$USER":"$USER" /opt/email-agent
git clone <repo-url> /opt/email-agent
cd /opt/email-agent
cp backend/.env.example backend/.env
# Fill in production secrets in backend/.env
bash deploy/deploy.sh
```

### c) systemd units

```bash
sudo cp deploy/email-agent-backend.service  /etc/systemd/system/
sudo cp deploy/email-agent-frontend.service /etc/systemd/system/
sudo chown -R www-data:www-data /opt/email-agent
sudo systemctl daemon-reload
sudo systemctl enable --now email-agent-backend email-agent-frontend
```

### d) nginx + TLS

```bash
sudo cp deploy/nginx.conf /etc/nginx/sites-available/mail.callsphere.site
sudo ln -s /etc/nginx/sites-available/mail.callsphere.site \
           /etc/nginx/sites-enabled/mail.callsphere.site
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d mail.callsphere.site
```

After this, `https://mail.callsphere.site` serves the dashboard and proxies
`/api`, `/ws`, and `/gmail/webhook` to the backend.

To redeploy after a code change:

```bash
ssh root@<VPS_IP>
cd /opt/email-agent && git pull && bash deploy/deploy.sh
```

## 6. Gmail push notifications (optional)

Setting `PUSH_ENABLED=true` switches the backend from a 60-second polling loop
to Gmail Pub/Sub push.

1. In the same Google Cloud project, enable the Pub/Sub API.
2. Create a topic, e.g. `projects/<project-id>/topics/gmail-watch`, and grant
   `gmail-api-push@system.gserviceaccount.com` the `Pub/Sub Publisher` role.
3. Create a **push** subscription with endpoint:
   `https://mail.callsphere.site/gmail/webhook?token=<GMAIL_WEBHOOK_TOKEN>`
4. Set in `backend/.env`:
   ```
   PUSH_ENABLED=true
   GMAIL_PUBSUB_TOPIC=projects/<project-id>/topics/gmail-watch
   GMAIL_WEBHOOK_TOKEN=<a long random string matching the URL above>
   ```
5. Restart the backend; on startup it calls `users.watch` so Gmail begins
   posting notifications to the topic, which Pub/Sub then pushes to the
   webhook.

## 7. Environment variables

| Variable                | Default                                        | Description                                                  |
| ----------------------- | ---------------------------------------------- | ------------------------------------------------------------ |
| `OPENAI_API_KEY`        | —                                              | OpenAI key used by all LangChain calls.                      |
| `OPENAI_MODEL`          | `gpt-4o-mini`                                  | Model for triage + critic (cheap path).                      |
| `OPENAI_DRAFT_MODEL`    | `gpt-4o`                                       | Model for the drafter (quality path).                        |
| `LANGSMITH_TRACING`     | `true`                                         | Toggle LangSmith tracing.                                    |
| `LANGSMITH_API_KEY`     | —                                              | LangSmith key. Tracing is disabled unless this is set.       |
| `LANGSMITH_PROJECT`     | `email-agent`                                  | LangSmith project name.                                      |
| `LANGSMITH_ENDPOINT`    | `https://api.smith.langchain.com`              | LangSmith endpoint.                                          |
| `GMAIL_CREDENTIALS_FILE`| `./credentials/gmail_client_secret.json`       | OAuth client secrets JSON downloaded from Google Cloud.      |
| `GMAIL_TOKEN_FILE`      | `./credentials/gmail_token.json`               | Cached OAuth token; auto-created on first run.               |
| `GMAIL_USER_ID`         | `me`                                           | Gmail user ID (`me` = the authenticated account).            |
| `PUSH_ENABLED`          | `false`                                        | `true` to use Pub/Sub push; `false` to poll every 60s.       |
| `GMAIL_PUBSUB_TOPIC`    | —                                              | Full topic, e.g. `projects/foo/topics/gmail-watch`.          |
| `GMAIL_WEBHOOK_TOKEN`   | `change-me`                                    | Shared secret on the push subscription URL.                  |
| `APP_HOST`              | `0.0.0.0`                                      | Backend bind host (overridden to `127.0.0.1` in production). |
| `APP_PORT`              | `8000`                                         | Backend port.                                                |
| `ALLOWED_ORIGINS`       | `http://localhost:3000,https://mail.callsphere.site` | Comma-separated CORS + WebSocket origins.              |
| `DATA_DIR`              | `./data`                                       | Where SQLite DBs are stored.                                 |
| `HOSTINGER_API_TOKEN`   | —                                              | Token for the deployment CLI (DNS + VPS info).               |
| `HOSTINGER_API_BASE`    | `https://developers.hostinger.com/api`         | API base URL; rarely needs changing.                         |

## 8. Project structure

```
langGraph/
├── backend/                FastAPI + LangGraph service
│   ├── app/                Application package (agents, api, gmail, memory, ws, deploy)
│   ├── scripts/            CLI utilities (hostinger_cli)
│   ├── credentials/        Gmail OAuth client + token (gitignored)
│   ├── data/               SQLite DBs (gitignored)
│   ├── .env.example
│   └── pyproject.toml
├── frontend/               Next.js 14 dashboard
│   ├── app/                Routes
│   ├── components/         UI
│   └── lib/                API + WS client
├── deploy/                 nginx.conf, systemd units, deploy.sh
└── README.md
```
