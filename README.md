# Orbix

Turn a SQL database into read-only REST APIs, or give it its own AI agent,
without writing code. Runs on your own machine.

**[Watch the 2-minute walkthrough](docs/orbix-walkthrough.mp4)**

## Quick start

**1. Install Docker.** Get [Docker Desktop](https://docs.docker.com/get-started/get-docker/)
(macOS, Windows) or Docker Engine (Linux), and check it with `docker --version`.

**2. Start Orbix.**

```bash
git clone https://github.com/VinealShiloh/Orbix-API.git
cd Orbix-API
cp .env.example .env
docker compose up --build
```

There is nothing to edit. The database, the tables and the secret keys are set
up for you.

**3. Open <http://localhost:8000>.**

## Admin login

There is no built-in username or password. **You create the admin account the
first time you open Orbix:**

1. Click **Create a free account**.
2. Choose your own username, email and password.
3. Save the **recovery code** you are shown. It appears only once, and it is how
   you reset a forgotten password.

That account is the admin, and the only account on your install. No email is
sent.

Lost both the password and the recovery code? Run this on the same machine:

```bash
docker compose exec app python -m app.reset_password
```

## Your first API

A small demo database is already connected, so you can try this straight away.

1. Create an API from one of the demo tables.
2. Create an API key.
3. Call it, using the path Orbix shows you:

```bash
curl -H "X-API-Key: YOUR_KEY" "http://localhost:8000/api/YOUR_PATH?limit=10"
```

Then connect your own PostgreSQL, MySQL, MariaDB, SQL Server or ClickHouse
database.

**Is your database on this computer or your local network?** Add this line to
`.env`, then run `docker compose up -d`:

```
ORBIX_ALLOW_PRIVATE_DB_HOSTS=true
```

For a database on this computer, use `host.docker.internal` as the host, not
`localhost`.

**Is your SQL Server on another machine?** Turn on encryption on the SQL Server
itself, or the rows travel to Orbix unencrypted. In SQL Server Configuration
Manager, open **Protocols** for your server, then **Properties**, set **Force
Encryption** to **Yes** and restart SQL Server. Azure SQL already does this.

## Your first AI agent

Ask questions about your database in plain words. Use it in Claude Code, Codex or
GitHub Copilot in VS Code.

1. Open **Databases** and click **Create agent** next to a database.
2. Choose which AI you use: Claude Code, Codex or GitHub Copilot.
3. Click **Create agent** and follow the steps on the page.

Then ask it something, such as "Which product category sells the most units?"

**What the agent can do:** read the one database you chose, and create read-only
APIs from it. It can't change your data or create keys. Every agent key expires,
and you can see what the agent did or switch it off on the **Agents** page.

**Where your data goes:** the rows an agent reads are usually sent to the company
behind your AI app, such as Anthropic, OpenAI or GitHub. Only use databases you are happy
to share that way.

## Stop, start and update

```bash
docker compose down                             # stop, keep your data
docker compose up -d                            # start again
git pull && docker compose up --build -d        # update
```

`docker compose down -v` deletes everything, including your account and saved
connections.

## Licence

[GNU AGPL-3.0](LICENSE)
