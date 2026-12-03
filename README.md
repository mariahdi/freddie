# Habbaday

Family caregiving coordination — circles, tasks, medications, journal, money,
invites, and coordination meetings. Django + Postgres, with tenant isolation
enforced in the database (Row-Level Security). See [CLAUDE.md](CLAUDE.md) for the
full brief and `docs/adr/` for decisions.

## Local development

The virtualenv lives **outside** this folder on purpose — the repo is in iCloud
Drive, and iCloud evicts files inside a repo-local `.venv`, which corrupts it.

```bash
# one-time
python3 -m venv ~/.venvs/habbaday
~/.venvs/habbaday/bin/pip install -r requirements.txt

# Postgres (Homebrew). The app role is intentionally NOT a superuser so RLS
# actually applies. See .env.example for the connection string.
brew services start postgresql@16

# run — port 8001 because Neo uses 8000
~/.venvs/habbaday/bin/python manage.py migrate
~/.venvs/habbaday/bin/python manage.py runserver 127.0.0.1:8001

# tests (the circle-isolation qualification suite)
~/.venvs/habbaday/bin/python manage.py test core

# seed a demo login + circle to browse
~/.venvs/habbaday/bin/python manage.py shell < scripts/dev_seed.py
```

Copy `.env.example` to `.env` and fill in `SECRET_KEY` + `DATABASE_URL`.

## Deploy (Render)

The app runs on a single ordinary Postgres role, so it deploys to managed hosts.

1. Push this repo to GitHub.
2. In [Render](https://render.com): **New → Blueprint**, connect the repo. It
   reads [`render.yaml`](render.yaml): provisions Postgres, generates a
   `SECRET_KEY`, runs `build.sh` (install → collectstatic → migrate), and serves
   with gunicorn. You get a public `https://…onrender.com` URL.

Free tiers: the web service sleeps after ~15 min idle (cold start on next
visit), and free Postgres expires after 90 days — upgrade before relying on it.
