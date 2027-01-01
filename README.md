# Salon booking

A booking website for one salon. A customer picks a service, sees that specialist's timetable and books a free time.
Server-rendered pages (Flask), one container, one SQLite file in WAL mode on the `/data` volume.

## Try it without email

A test site has ready-made logins and sample bookings, and never sends email. Use either way to start it:

- With Docker: `docker compose -f compose.test.yaml up --build`, then open http://localhost:8001
- With Python 3.12 or newer: `pip install -r requirements.txt`, then `python try_site.py`, then open http://localhost:8000

The login page has a one-click button for each account. The password is always `salon-test-login`.

| Account | Email |
| :--- | :--- |
| Customer | `customer@test.example` |
| Hair stylist | `hair@salon.example` |
| Massage therapist | `massage@salon.example` |
| Nail technician | `nails@salon.example` |
| Admin | `admin@test.example` |

Emails show up on the **test inbox** page, linked at the top of every page. You can also register or book as a guest with any made-up address, such as `me@test.example`.

The test site keeps its own data, and the real site refuses to open it, so these logins never reach a real launch. It runs only on your own computer, and attempt limits are off. For a clean start, restart `try_site.py`, or run `docker compose -f compose.test.yaml down` first with Docker.

## Start it

You need Docker.

1. Copy `.env.example` to `.env` and set `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`.
2. Run `docker compose up -d --build`.
3. Open http://localhost:8000 and log in with that email and password.

Then, in the admin area:

- **Settings and holidays:** replace the sample salon name, and check opening hours and currency.
- **Activities and services:** replace the sample prices.
- **Team:** set each specialist's real name, email and password. They can't log in before that.

To add an activity: add the specialist under Team, then the activity and its services, then the timetable.

## Before opening it to the public

- Put it behind a reverse proxy with HTTPS. Set `BASE_URL` to the `https://` address and `TRUST_PROXY=1`.
- Set the `SMTP_` values. Until then no email is sent; messages, including guests' private links, go to `docker compose logs web`.
- Back up the database: `docker compose exec web python -c "import sqlite3; sqlite3.connect('/data/salon.db').execute(\"VACUUM INTO '/data/backup.db'\")"`, then copy it with `docker compose cp web:/data/backup.db .`. Remove or rename an old `/data/backup.db` first.

There is no "forgot password" page yet.

## Tests

    python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
    .venv/bin/python -m pytest

## Where things are

The site is a **modular monolith**: one app and one database, split by business capability (domain partitioning).

| Folder in `app/services/` | Responsibility | Tables it owns |
| :--- | :--- | :--- |
| `identity` | Accounts, login, roles, the team | `users` |
| `catalog` | Activities and services, home page | `activities`, `services` |
| `scheduling` | Working hours, time off, holidays, which times are free | `availability_rules`, `time_off` |
| `bookings` | Booking, moving, cancelling, double-booking checks | `bookings` |
| `notifications` | Messages to customers | none |
| `settings` | Salon name, opening hours, booking rules | `business_settings` |

Inside each service the code is layered, and each layer uses only the one below it:

| File | Layer |
| :--- | :--- |
| `routes.py`, `admin_routes.py`, `templates/` | Presentation: reads forms, shows pages |
| `service.py` | Business rules, and the only way in for other services |
| `repository.py` | Data access: the service's tables and all its SQL |

The rest of `app/`:

| Path | Purpose |
| :--- | :--- |
| `main.py` | Builds the app and connects the services |
| `bootstrap.py` | Creates tables, starting data and the first admin |
| `shared/` | Used by every service: time, database connection, forms, formatting, security |
| `templates/`, `static/` | Page layout, shared page parts, styles and fonts |
| `testsite/` | Test logins, sample bookings and test inbox |

### Design choices

- **Monolith, not microservices.** A booking checks and writes in one ACID transaction, which is what prevents double booking. Separate databases would need a saga for that.
- **No circular dependencies.** `bookings` uses `catalog`, `scheduling` and `settings`, never the other way round. When `catalog` or `identity` must check for bookings first, the page passes that check in (dependency inversion).
- **Shared database, with exceptions.** Repositories may join other services' tables to read names. `scheduling` also reads taken times from `bookings`. Only the owner writes to a table.
- **Replaceable email.** `main.py` chooses real email or the test inbox; `notifications` doesn't know which.

`tests/test_architecture.py` fails when code breaks the layering or adds a circular dependency.

Two columns go beyond the original blueprint: `bookings.price_cents` keeps the price agreed at booking time, and `services.price_is_placeholder` marks sample prices. `rate_events` counts attempts for rate limiting.
