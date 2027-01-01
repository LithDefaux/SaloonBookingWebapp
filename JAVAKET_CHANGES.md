# Javaket changes

## 2027-01-01: project split into service folders

Branch: `organise-services`, based on commit `0dc6409` (Version 1.0).

Only the structure of th project changed. Pg addresses, content, emails n database tables are the same as before

## Old struct

All Python files in `app/` and all pages in `templates/` folder

```
webapp/
├── app/
│   ├── main.py              builds the app
│   ├── db.py                connection, all tables, settings, starting data
│   ├── auth.py              passwords, login, roles, csrf, rate limits
│   ├── web.py               forms, formatting, timetable, emails
│   ├── clock.py             time helpers
│   ├── mail.py              sends email
│   ├── scheduling.py        free times
│   ├── bookings.py          booking rules
│   ├── public.py            customer pages
│   ├── staff.py             specialist pages
│   ├── admin.py             admin pages
│   ├── testsite.py          test logins, sample data, test inbox
│   ├── static/              css, icon, fonts
│   └── templates/           all pages
├── tests/
│   └── test_salon.py
└── try_site.py
```

Problem:

- Pg were grouped by who uses them, so one feature was spread over many files
- SQL mixed into the pg code.
- `db.py`, `web.py` n `auth.py` each did several unrelated jobs

## New struct

```
webapp/
├── app/
│   ├── main.py              builds the app, connects the services
│   ├── bootstrap.py         creates tables, starting data, first admin
│   ├── services/
│   │   ├── identity/        accounts, login, roles, team
│   │   │   ├── routes.py
│   │   │   ├── admin_routes.py
│   │   │   ├── access.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── templates/identity/
│   │   ├── catalog/         activities, services, home page
│   │   │   ├── routes.py
│   │   │   ├── admin_routes.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── templates/catalog/
│   │   ├── scheduling/      working hours, time off, free times
│   │   │   ├── routes.py
│   │   │   ├── timetable.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── templates/scheduling/
│   │   ├── bookings/        book, move, cancel
│   │   │   ├── routes.py
│   │   │   ├── admin_routes.py
│   │   │   ├── service.py
│   │   │   ├── repository.py
│   │   │   └── templates/bookings/
│   │   ├── notifications/   customer emails
│   │   │   ├── service.py
│   │   │   └── mail.py
│   │   └── settings/        salon name, opening hours, rules
│   │       ├── routes.py
│   │       ├── service.py
│   │       ├── repository.py
│   │       └── templates/settings/
│   ├── shared/              used by all services
│   │   ├── clock.py
│   │   ├── db.py
│   │   ├── forms.py
│   │   ├── formatting.py
│   │   ├── security.py
│   │   ├── errors.py
│   │   └── booking_status.py
│   ├── testsite/            test logins, sample data, test inbox
│   │   ├── data.py
│   │   ├── inbox.py
│   │   └── templates/testsite/
│   ├── static/              not changed
│   └── templates/           shared layout and error pages
├── tests/
│   ├── test_salon.py
│   └── test_architecture.py
└── try_site.py
```

Files inside a service:

| File | Job |
| :--- | :--- |
| `routes.py` | Pages: reads forms, shows results |
| `admin_routes.py` | Same, for admin pages (`settings` has only admin pages, so they are in `routes.py`) |
| `service.py` | The rules |
| `repository.py` | The SQL |
| `templates/` | The HTML of this service |

(thank you jarvis too lazy 2 write all that)

## What went where

### Python files

Paths r in `app/`. `services/` is left out

 so `identity/` means `app/services/identity/`

| Old file | Part | New place |
| :--- | :--- | :--- |
| `public.py` | Home page | `catalog/routes.py` |
| | Activity page, book, move, cancel, my bookings | `bookings/routes.py` |
| | Login, register, logout, account | `identity/routes.py` |
| | New password check | `identity/service.py` |
| `staff.py` | Schedule, working hours, time off | `scheduling/routes.py` |
| | Mark a booking confirmed, completed or no-show | `bookings/routes.py` |
| `admin.py` | Overview, all bookings | `bookings/admin_routes.py` |
| | Activities and services | `catalog/admin_routes.py` |
| | Team | `identity/admin_routes.py` |
| | Settings, holidays | `settings/routes.py` |
| | Admin-only check | `identity/access.py` |
| `bookings.py` | Booking rules | `bookings/service.py` |
| | Finding a bookable service | `catalog/repository.py` |
| `scheduling.py` | Free times | `scheduling/service.py` |
| | Check for bookings that no longer fit | `bookings/service.py` |
| `auth.py` | Passwords | `identity/service.py` |
| | Login session, role checks | `identity/access.py` |
| | Csrf, safe redirects, rate limits | `shared/security.py` |
| `web.py` | Reading forms | `shared/forms.py` |
| | Showing dates, times, prices | `shared/formatting.py` |
| | Booking status names | `shared/booking_status.py` |
| | Form error | `shared/errors.py` |
| | Week timetable | `scheduling/timetable.py` |
| | Text of the customer email | `notifications/service.py` |
| `db.py` | Connection, transactions | `shared/db.py` |
| | Tables | `repository.py` of the service that owns them (`rate_events` is in `shared/security.py`) |
| | Settings and their defaults | `settings/service.py`, `settings/repository.py` |
| | Starting data, first admin | `bootstrap.py` |
| `mail.py` | Sending email | `notifications/mail.py` |
| `clock.py` | All of it | `shared/clock.py` |
| `testsite.py` | Logins, sample bookings | `testsite/data.py` |
| | Test inbox | `testsite/inbox.py` |
| `main.py` | All of it | Same file, now loads the services |

The SQL from `public.py`, `staff.py`, `admin.py`, `bookings.py`, `scheduling.py` n `auth.py` went to the `repository.py` files, except the rate lim SQL, which is in `shared/security.py`

### Pages

| Old file in `app/templates/` | New place in `app/` |
| :--- | :--- |
| `login.html` | `services/identity/templates/identity/login.html` |
| `register.html` | `services/identity/templates/identity/register.html` |
| `account.html` | `services/identity/templates/identity/account.html` |
| `admin_staff.html` | `services/identity/templates/identity/team.html` |
| `home.html` | `services/catalog/templates/catalog/home.html` |
| `_shelf.svg` | `services/catalog/templates/catalog/_shelf.svg` |
| `admin_activities.html` | `services/catalog/templates/catalog/activities.html` |
| `staff_schedule.html` | `services/scheduling/templates/scheduling/schedule.html` |
| `activity.html` | `services/bookings/templates/bookings/activity.html` |
| `book.html` | `services/bookings/templates/bookings/book.html` |
| `manage.html` | `services/bookings/templates/bookings/manage.html` |
| `my_bookings.html` | `services/bookings/templates/bookings/my_bookings.html` |
| `reschedule.html` | `services/bookings/templates/bookings/reschedule.html` |
| `admin_bookings.html` | `services/bookings/templates/bookings/all_bookings.html` |
| `admin_overview.html` | `services/bookings/templates/bookings/overview.html` |
| `admin_settings.html` | `services/settings/templates/settings/settings.html` |
| `test_inbox.html` | `testsite/templates/testsite/inbox.html` |
| `base.html`, `_parts.html`, `error.html`, `error_plain.html` | Not moved ///only links updated |

### Other files

| File | Change |
| :--- | :--- |
| `tests/test_salon.py` | Imports and the names of moved functions |
| `tests/test_architecture.py` | New, checks the folder rules |
| `try_site.py` | One import |
| `README.md` | New layout and design choices |

### idea

| Idea | Where |
| :--- | :--- |
| Domain partitioning | 1 folder per business|
| Layered architecture | `routes.py` -> `service.py` -> `repository.py` |
| modular monolith (ty Vasi for sdt theory)| 1 app n 1 database, so a booking is 1 ACID transaction |
| high cohesion| `db.py`, `web.py` n `auth.py` split by job|
| dependency inversion | `catalog` n `identity` get the bookings check passed in -----> no loop dependency |

Except `scheduling/repository.py` reads taken times straight from the `bookings` table, cuz importing `bookings` would be circular


## Things 2 change

- Website struct: not a fan of it rn, will prob change in the future
- Color palette: not happy w how its used, in some places its not appealing to the eye
- Database: move from SQLite to PostgreSQL n use pgAdmin for database intervention
- User profile: we need some sort of profile n some data from the user
