"""Each test maps to a rule in the project's verification checklist."""

import re
import threading
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.main import create_app
from app.services.catalog import service as catalog
from app.services.identity.service import hash_password
from app.services.scheduling import service as scheduling
from app.services.settings import service as settings_service
from app.shared import clock, db
from app.testsite import data as testsite

TZ = ZoneInfo("Europe/Bucharest")
NOW = datetime(2027, 1, 4, 8, 0, tzinfo=TZ)  # a Monday
HAIRCUT, COLORING, MASSAGE, NECK, MANICURE, PEDICURE = range(1, 7)
HAIR, THERAPIST, NAILS = 1, 2, 3
PASSWORD = "correct horse battery"
HASH = hash_password(PASSWORD)


@pytest.fixture
def now(monkeypatch):
    state = {"now": NOW}
    monkeypatch.setattr(clock, "now", lambda: state["now"].astimezone(clock.UTC))
    return state


@pytest.fixture
def app(tmp_path, now, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "admin@salon.example")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", PASSWORD)
    app = create_app(DATABASE=str(tmp_path / "salon.db"), RATE_LIMITS=False)
    con = db.connect(app.config["DATABASE"])
    con.execute("UPDATE users SET password_hash = ? WHERE role = 'staff'", (HASH,))
    for name in ("ana", "dan"):
        con.execute("INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'customer', '')",
                    (name, f"{name}@example.com", HASH))
    con.close()
    return app


@pytest.fixture
def con(app):
    connection = db.connect(app.config["DATABASE"])
    yield connection
    connection.close()


class Browser:
    def __init__(self, app, email=None):
        self.client = app.test_client()
        if email:
            assert self.post("/login", email=email, password=PASSWORD).status_code == 302

    def get(self, url, **kwargs):
        return self.client.get(url, **kwargs)

    def post(self, url, csrf=True, **data):
        if csrf:
            page = self.client.get("/login").text
            data["csrf"] = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        return self.client.post(url, data=data)

    def book(self, service, start, **data):
        return self.post("/book", service=service, start=start, **{"name": "Guest", "email": "guest@example.com", **data})


def at(day, hhmm, month=1, year=2027):
    hour, minute = map(int, hhmm.split(":"))
    return clock.iso(datetime(year, month, day, hour, minute, tzinfo=TZ))


def free(con, service, day, month=1, year=2027):
    settings = settings_service.get_settings(con)
    row = catalog.get_service(con, service)
    _, slots = scheduling.day_slots(con, settings, row, datetime(year, month, day).date())
    return [s.astimezone(TZ).strftime("%H:%M") for s in slots]


def rows(con, sql="SELECT * FROM bookings ORDER BY id", *params):
    return con.execute(sql, params).fetchall()


# --- timetables ------------------------------------------------------------

def test_each_activity_shows_its_own_specialist(app):
    page = Browser(app)
    for activity, own, other in ((1, "Hair stylist", "Nail technician"), (2, "Massage therapist", "Hair stylist"),
                                 (3, "Nail technician", "Massage therapist")):
        text = page.get(f"/activities/{activity}").text
        assert own in text and other not in text


def test_breaks_and_closing_time(con):
    slots = free(con, HAIRCUT, 5)  # Tuesday; 45 minutes plus a 10 minute buffer
    assert slots[0] == "09:00"
    assert "12:00" in slots and "12:15" not in slots  # must end, buffer included, before 13:00
    assert not [s for s in slots if "12:05" < s < "14:00"]
    assert slots[-1] == "17:00"
    assert free(con, HAIRCUT, 4) == []  # the stylist doesn't work on Mondays


def test_business_hours_limit_the_timetable(con):
    settings = settings_service.get_settings(con)
    settings["business_hours"][1] = ["10:00", "12:00"]
    settings_service.save_settings(con, settings)
    slots = free(con, HAIRCUT, 5)
    assert (slots[0], slots[-1]) == ("10:00", "11:00")


def test_buffer_after_a_booking_and_independent_specialists(app, con):
    nails_before = free(con, MANICURE, 6)
    assert Browser(app).book(HAIRCUT, at(6, "10:00")).status_code == 302
    slots = free(con, HAIRCUT, 6)
    assert "09:00" in slots and "09:15" not in slots  # 09:15 plus its own buffer would reach 10:10
    assert "10:45" not in slots and "11:00" in slots  # cleaned up at 10:55
    assert free(con, MANICURE, 6) == nails_before


def test_time_off_and_holidays(app, con):
    stylist = Browser(app, "hair@salon.example")
    stylist.post("/staff/time-off", start="2027-01-05T10:00", end="2027-01-05T12:00")
    slots = free(con, HAIRCUT, 5)
    assert "09:00" in slots and "09:15" not in slots and "11:45" not in slots and "12:00" in slots
    admin = Browser(app, "admin@salon.example")
    assert admin.post("/admin/holidays/add", first="2027-01-06").status_code == 302
    assert free(con, HAIRCUT, 6) == free(con, MASSAGE, 6) == free(con, MANICURE, 6) == []
    assert free(con, HAIRCUT, 7)


def test_past_and_horizon(con, now):
    now["now"] = datetime(2027, 1, 5, 11, 0, tzinfo=TZ)
    assert free(con, HAIRCUT, 5)[0] == "11:15"
    assert free(con, HAIRCUT, 6, month=3) and not free(con, HAIRCUT, 9, month=3)


# --- daylight saving -------------------------------------------------------

@pytest.mark.parametrize("today, before, after", [
    ((2027, 3, 26), (27, 3), (30, 3)),    # clocks go forward on 28 March 2027
    ((2027, 10, 29), (30, 10), (2, 11)),  # clocks go back on 31 October 2027
])
def test_working_hours_stay_the_same_across_dst(app, con, now, today, before, after):
    now["now"] = datetime(*today, 8, 0, tzinfo=TZ)
    assert free(con, HAIRCUT, *before) == free(con, HAIRCUT, *after)
    first, second = at(before[0], "09:00", before[1]), at(after[0], "09:00", after[1])
    assert first[11:13] != second[11:13]  # different UTC hours
    assert ">09:00</a>" in Browser(app).get(f"/activities/1?day=2027-{after[1]:02}-{after[0]:02}").text


def test_skipped_and_repeated_local_times():
    def convert(*parts, **kw):
        return clock.iso(clock.local_to_utc(datetime(*parts), TZ, **kw))
    assert convert(2027, 3, 28, 3, 30) == convert(2027, 3, 28, 4, 0) == "2027-03-28T01:00:00Z"
    assert convert(2027, 10, 31, 3, 30) == "2027-10-31T00:30:00Z"
    assert convert(2027, 10, 31, 3, 30, end=True) == "2027-10-31T01:30:00Z"


def test_night_window_skips_missing_hour(con, now):
    now["now"] = datetime(2027, 3, 26, 8, 0, tzinfo=TZ)
    settings = settings_service.get_settings(con)
    settings["business_hours"][6] = ["02:00", "06:00"]
    settings_service.save_settings(con, settings)
    con.execute("INSERT INTO availability_rules (staff_id, day_of_week, start_time, end_time) VALUES (1, 6, '02:00', '06:00')")
    slots = free(con, HAIRCUT, 28, month=3)
    assert "02:45" in slots and "04:00" in slots and not [s for s in slots if s.startswith("03")]


# --- double booking --------------------------------------------------------

@pytest.mark.parametrize("second", ["10:00", "10:30"])
def test_concurrent_requests_give_one_success_and_one_409(app, con, second):
    browsers, results, gate = [Browser(app), Browser(app)], [], threading.Barrier(2)

    def go(browser, start):
        page = browser.get("/login").text
        token = re.search(r'name="csrf" value="([^"]+)"', page)[1]
        gate.wait()
        results.append(browser.client.post("/book", data={
            "csrf": token, "service": HAIRCUT, "start": at(5, start), "name": "G", "email": "g@example.com"}))

    threads = [threading.Thread(target=go, args=pair) for pair in zip(browsers, ("10:00", second))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(r.status_code for r in results) == [302, 409]
    assert "Someone just took that time" in next(r.text for r in results if r.status_code == 409)
    assert len(rows(con)) == 1


def test_customer_cannot_overlap_across_specialists(app, con):
    ana = Browser(app, "ana@example.com")
    assert ana.book(HAIRCUT, at(6, "12:00")).status_code == 302
    clash = ana.book(MASSAGE, at(6, "12:30"))
    assert clash.status_code == 409 and "already have another appointment" in clash.text
    assert ana.book(MASSAGE, at(6, "12:45")).status_code == 302  # right after the haircut ends
    assert Browser(app, "dan@example.com").book(MANICURE, at(6, "12:00")).status_code == 302


def test_server_ignores_client_prices_and_rejects_bad_times(app, con):
    browser = Browser(app)
    browser.book(HAIRCUT, at(5, "10:00"), price_cents=1, staff_id=3, end_at=at(5, "10:01"))
    booking = rows(con)[0]
    assert (booking["price_cents"], booking["staff_id"], booking["end_at"]) == (12000, HAIR, at(5, "10:45"))
    for start in (at(5, "13:15"), at(5, "11:07"), at(4, "10:00"), at(1, "10:00")):
        assert browser.book(HAIRCUT, start).status_code == 409


# --- changing bookings -----------------------------------------------------

def guest_link(app, service, start):
    return Browser(app).book(service, start).headers["Location"]


def test_cancelling_frees_the_slot_and_keeps_history(app, con):
    link = guest_link(app, HAIRCUT, at(6, "10:00"))
    assert "10:00" not in free(con, HAIRCUT, 6)
    assert Browser(app).post(f"{link}/cancel").status_code == 302
    assert "10:00" in free(con, HAIRCUT, 6)
    assert rows(con)[0]["status"] == "cancelled"


def test_guest_reschedules_and_link_expires(app, con, now):
    link = guest_link(app, HAIRCUT, at(6, "10:00"))
    assert Browser(app).post(f"{link}/reschedule", start=at(6, "10:15")).status_code == 302  # overlaps only itself
    assert rows(con)[0]["start_at"] == at(6, "10:15")
    assert link.rsplit("/", 1)[1] not in str([tuple(r) for r in rows(con)])  # only a hash is stored
    assert Browser(app).get("/manage/wrong").status_code == 404
    now["now"] = datetime(2027, 1, 6, 11, 1, tzinfo=TZ)
    assert Browser(app).get(link).status_code == 404


def test_cutoff_binds_customers_but_not_staff(app, con, now):
    ana = Browser(app, "ana@example.com")
    ana.book(HAIRCUT, at(6, "10:00"))
    link = guest_link(app, HAIRCUT, at(6, "11:00"))
    now["now"] = datetime(2027, 1, 5, 11, 30, tzinfo=TZ)
    assert ana.post("/bookings/1/cancel").status_code == 403
    assert ana.post("/bookings/1/reschedule", start=at(8, "10:00")).status_code == 403
    assert Browser(app).post(f"{link}/cancel").status_code == 403
    stylist = Browser(app, "hair@salon.example")
    assert stylist.post("/bookings/1/reschedule", start=at(8, "10:00")).status_code == 302
    assert stylist.post("/bookings/2/cancel").status_code == 302
    assert [(r["status"], r["start_at"]) for r in rows(con)] == [("confirmed", at(8, "10:00")), ("cancelled", at(6, "11:00"))]


def test_staff_move_renews_the_guest_link(app, capsys):
    link = guest_link(app, HAIRCUT, at(6, "10:00"))
    capsys.readouterr()
    Browser(app, "hair@salon.example").post("/bookings/1/reschedule", start=at(7, "10:00"))
    fresh = re.search(r"http://localhost:8000(/manage/\S+)", capsys.readouterr().out)[1]
    assert Browser(app).get(link).status_code == 404
    assert Browser(app).get(fresh).status_code == 200


# --- permissions -----------------------------------------------------------

def test_role_boundaries(app, con):
    Browser(app, "ana@example.com").book(HAIRCUT, at(6, "10:00"))
    dan, guest, nails = Browser(app, "dan@example.com"), Browser(app), Browser(app, "nails@salon.example")
    for url in ("/staff/schedule", "/admin", "/admin/activities", "/admin/staff", "/admin/bookings", "/admin/settings"):
        assert dan.get(url).status_code == 403
        assert guest.get(url).status_code == 302
    for url in ("/admin/settings/save", "/admin/staff/save", "/admin/services/save", "/admin/activities/save",
                "/admin/holidays/add", "/staff/availability", "/staff/time-off", "/staff/bookings/1/status"):
        assert dan.post(url).status_code == 403
    for browser in (dan, nails):  # not theirs
        assert browser.post("/bookings/1/cancel").status_code == 404
        assert browser.get("/bookings/1/reschedule").status_code == 404
    assert nails.get("/admin").status_code == 403
    assert nails.post("/staff/bookings/1/status", status="completed").status_code == 404
    nails.post("/staff/time-off", staff=HAIR, start="2027-01-08T10:00", end="2027-01-08T12:00")
    assert [r["staff_id"] for r in rows(con, "SELECT * FROM time_off")] == [NAILS]  # always their own
    assert rows(con)[0]["status"] == "confirmed"


def test_public_pages_hide_customer_details(app):
    Browser(app, "ana@example.com").book(HAIRCUT, at(6, "10:00"), name="Private Person", notes="secret note")
    text = Browser(app).get("/activities/1?day=2027-01-06").text
    assert "Private Person" not in text and "secret note" not in text and "ana@example.com" not in text


def test_csrf_and_cookies(app, con):
    browser = Browser(app)
    refused = browser.post("/book", csrf=False, service=HAIRCUT, start=at(6, "10:00"), name="G", email="g@example.com")
    assert refused.status_code == 400 and not rows(con)
    cookie = browser.get("/login").headers.get("Set-Cookie") or Browser(app).get("/login").headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    login = browser.post("/login", email="ana@example.com", password=PASSWORD, next="//evil.example")
    assert login.headers["Location"] == "/my/bookings"


def test_rate_limits(app):
    app.config["RATE_LIMITS"] = True
    browser = Browser(app)
    codes = [browser.post("/login", email="ana@example.com", password="wrong").status_code for _ in range(7)]
    assert codes == [401] * 6 + [429]
    codes = [browser.book(HAIRCUT, at(4, "10:00")).status_code for _ in range(11)]
    assert codes == [409] * 10 + [429]


def test_completed_and_no_show(app, con, now):
    guest_link(app, HAIRCUT, at(6, "10:00"))
    stylist = Browser(app, "hair@salon.example")
    assert stylist.post("/staff/bookings/1/status", status="completed").status_code == 409  # not over yet
    now["now"] = datetime(2027, 1, 6, 10, 50, tzinfo=TZ)
    assert stylist.post("/staff/bookings/1/status", status="completed").status_code == 302
    assert rows(con)[0]["status"] == "completed"


# --- schedule changes and administration -----------------------------------

def test_conflicting_changes_list_bookings_and_save_nothing(app, con):
    link = guest_link(app, HAIRCUT, at(6, "10:00"))
    stylist, admin = Browser(app, "hair@salon.example"), Browser(app, "admin@salon.example")
    rules = [tuple(r) for r in rows(con, "SELECT * FROM availability_rules")]
    time_off = {"start": "2027-01-06T09:00", "end": "2027-01-06T12:00"}
    attempts = [
        stylist.post("/staff/availability", start1="09:00", end1="18:00"),
        stylist.post("/staff/time-off", **time_off),
        admin.post("/admin/holidays/add", first="2027-01-06"),
        admin.post("/admin/settings/save", salon_name="S", timezone="Europe/Bucharest", currency="RON",
                   cancellation_cutoff_hours=24, slot_step_minutes=15, booking_horizon_days=60),
        admin.post("/admin/staff/save", id=HAIR, name="Hair stylist", email="hair@salon.example"),
        admin.post("/admin/services/save", id=HAIRCUT, name="Cut", duration_minutes=45, buffer_minutes=10, price="120"),
        admin.post("/admin/activities/save", id=1, name="Hair", specialist_id=HAIR),
    ]
    for response in attempts:
        assert response.status_code == 409 and "Nothing was saved" in response.text and "Guest" in response.text
    assert [tuple(r) for r in rows(con, "SELECT * FROM availability_rules")] == rules
    assert not rows(con, "SELECT * FROM time_off")
    Browser(app).post(f"{link}/cancel")
    assert stylist.post("/staff/time-off", **time_off).status_code == 302


def test_new_activity_is_only_data_entry(app, con):
    admin = Browser(app, "admin@salon.example")
    admin.post("/admin/staff/save", name="Facialist", email="face@salon.example", password=PASSWORD, is_active=1)
    staff_id = rows(con, "SELECT id FROM users WHERE email = 'face@salon.example'")[0]["id"]
    admin.post("/admin/activities/save", name="Facials", specialist_id=staff_id)
    activity_id = rows(con, "SELECT id FROM activities WHERE name = 'Facials'")[0]["id"]
    admin.post("/admin/services/save", activity_id=activity_id, name="Express facial", duration_minutes=30,
               buffer_minutes=5, price="99.50")
    admin.post("/staff/availability", staff=staff_id, start3="10:00", end3="12:00")
    text = Browser(app).get("/").text
    assert "Facials" in text and "Express facial" in text and "99.50 RON" in text
    service_id = rows(con, "SELECT id FROM services WHERE name = 'Express facial'")[0]["id"]
    assert free(con, service_id, 7)[0] == "10:00"
    assert Browser(app).book(service_id, at(7, "10:00")).status_code == 302


def test_restart_keeps_data_and_one_admin(app, con):
    con.execute("UPDATE services SET name = 'Renamed' WHERE id = 1")
    create_app(DATABASE=app.config["DATABASE"])
    assert rows(con, "SELECT name FROM services WHERE id = 1")[0]["name"] == "Renamed"
    assert rows(con, "SELECT COUNT(*) AS n FROM users WHERE role = 'admin'")[0]["n"] == 1


def test_pending_when_auto_confirm_is_off(app, con):
    settings_service.save_settings(con, {"auto_confirm": False})
    guest_link(app, HAIRCUT, at(6, "10:00"))
    assert rows(con)[0]["status"] == "pending" and "10:00" not in free(con, HAIRCUT, 6)
    Browser(app, "hair@salon.example").post("/staff/bookings/1/status", status="confirmed")
    assert rows(con)[0]["status"] == "confirmed"


# --- the test site ---------------------------------------------------------

@pytest.fixture
def test_site(tmp_path, now, monkeypatch):
    monkeypatch.setenv("TEST_MODE", "1")
    monkeypatch.setenv("SMTP_HOST", "smtp.invalid")  # must be ignored
    monkeypatch.setattr("smtplib.SMTP", lambda *a, **k: pytest.fail("the test site tried to send email"))
    return create_app(DATABASE=str(tmp_path / "test.db"))


def test_every_test_login_works_and_has_something_to_see(test_site):
    for (role, email), page in zip(testsite.ACCOUNTS, ("/my/bookings", *["/staff/schedule"] * 3, "/admin")):
        browser = Browser(test_site)
        assert email in browser.get("/login").text
        assert browser.post("/login", email=email, password=testsite.PASSWORD).headers["Location"] == page, role
        assert browser.get(page).status_code == 200
    con = db.connect(test_site.config["DATABASE"])
    assert len(rows(con, "SELECT * FROM bookings WHERE end_at < ?", clock.iso(clock.now()))) == 3
    assert len(rows(con, "SELECT * FROM bookings WHERE start_at > ?", clock.iso(clock.now()))) == 2
    con.close()


def test_guest_link_arrives_in_the_test_inbox(test_site):
    guest = Browser(test_site)
    assert guest.book(HAIRCUT, at(8, "10:00"), email="me@test.example").status_code == 302
    inbox = guest.get("/test/inbox").text
    assert "me@test.example" in inbox
    link = re.search(r'href="http://localhost:8000(/manage/[^"]+)"', inbox)[1]
    assert Browser(test_site).post(f"{link}/cancel").status_code == 302
    assert "Your appointment is cancelled." in guest.get("/test/inbox").text


def test_real_site_has_no_trace_of_the_test_site(app, con):
    browser = Browser(app)
    assert browser.get("/test/inbox").status_code == 404
    assert testsite.PASSWORD not in browser.get("/login").text and "Test site" not in browser.get("/").text
    for _, email in testsite.ACCOUNTS:
        assert browser.post("/login", email=email, password=testsite.PASSWORD).status_code == 401
    assert not rows(con, "SELECT name FROM sqlite_master WHERE name = 'test_emails'")


def test_real_and_test_sites_refuse_each_others_database(app, test_site, monkeypatch):
    users = "SELECT id, email, password_hash FROM users"
    con = db.connect(app.config["DATABASE"])
    before = [tuple(r) for r in rows(con, users)]
    with pytest.raises(SystemExit, match="real site"):  # TEST_MODE is still set here
        create_app(DATABASE=app.config["DATABASE"])
    assert [tuple(r) for r in rows(con, users)] == before
    con.close()
    create_app(DATABASE=test_site.config["DATABASE"])  # restarting a test site is fine
    monkeypatch.setenv("BASE_URL", "https://salon.example")
    with pytest.raises(SystemExit, match="localhost"):
        create_app(DATABASE=test_site.config["DATABASE"])
    monkeypatch.delenv("TEST_MODE")
    with pytest.raises(SystemExit, match="test site"):
        create_app(DATABASE=test_site.config["DATABASE"])


# --- found while trying the site out ---------------------------------------

def test_moving_a_booking_says_when_it_needs_confirming_again(app, con, capsys):
    settings_service.save_settings(con, {"auto_confirm": False})
    link, stylist = guest_link(app, HAIRCUT, at(6, "10:00")), Browser(app, "hair@salon.example")
    capsys.readouterr()
    stylist.post("/staff/bookings/1/status", status="confirmed")
    assert "use the link in our earlier email" in capsys.readouterr().out
    guest = Browser(app)
    guest.post(f"{link}/reschedule", start=at(7, "10:00"))
    assert rows(con)[0]["status"] == "pending"
    assert "still has to confirm" in capsys.readouterr().out and "still has to confirm" in guest.get(link).text


def test_finished_visits_can_only_be_marked(app, con, now):
    guest_link(app, HAIRCUT, at(6, "10:00"))
    stylist = Browser(app, "hair@salon.example")
    now["now"] = datetime(2027, 1, 6, 10, 30, tzinfo=TZ)
    assert "/bookings/1/cancel" in stylist.get("/staff/schedule").text  # still running
    now["now"] = datetime(2027, 1, 6, 10, 45, tzinfo=TZ)
    page = stylist.get("/staff/schedule").text
    assert "Completed</button>" in page and "/bookings/1/cancel" not in page
    assert stylist.post("/bookings/1/cancel").status_code == 403
    assert stylist.post("/bookings/1/reschedule", start=at(8, "10:00")).status_code == 403
    assert rows(con)[0]["status"] == "confirmed"


def test_staff_booking_for_themselves_uses_their_account(app, con):
    stylist = Browser(app, "hair@salon.example")
    assert stylist.book(MASSAGE, at(6, "12:00"), who="me", name="", email="").status_code == 302
    assert (rows(con)[0]["customer_name"], rows(con)[0]["customer_email"]) == ("Hair stylist", "hair@salon.example")
    assert stylist.book(MASSAGE, at(6, "14:00"), who="client", name="", email="").status_code == 400


def test_holiday_dates_and_zero_cutoff_read_naturally(app, con):
    admin = Browser(app, "admin@salon.example")
    admin.post("/admin/holidays/add", first="2027-01-13", last="2027-01-14")
    admin.post("/admin/holidays/add", first="2027-01-20")
    text = admin.get("/admin/settings").text
    assert "<strong>Wednesday 13 January to Thursday 14 January</strong>" in text
    assert "<strong>Wednesday 20 January</strong>" in text
    settings_service.save_settings(con, {"cancellation_cutoff_hours": 0})
    assert "until the appointment starts." in Browser(app).get(guest_link(app, HAIRCUT, at(6, "10:00"))).text
