import html
import json
import os
import random
import re
import time
import requests

# ==========================================
# 1. TELEGRAM CREDENTIALS
# ==========================================
BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "9169744392:AAHAh2p6sMZoLwDrRdbvRAeJhpke8IZ5qpg")
CHAT_ID = os.environ.get("TG_CHAT_ID", "7687475840")

# Set to True ONLY in GitHub Actions; False when running on your laptop
RUN_ONCE_MODE = os.environ.get("GITHUB_ACTIONS") == "true"

# Sends 1 sample alert on startup so you can immediately verify Movie Name + Theater + Seats
SEND_SAMPLE_ALERT_ON_START = False

# ==========================================
# 2. YOUR 14 HYDERABAD THEATERS
# ==========================================
TARGET_THEATRES = [
    "Prasads",              # Prasads Multiplex / PCX
    "AAA Cinemas",          # Allu Cinemas Ameerpet
    "Allu",                 # Allu Cinemas Kokapet & any future Allu screens
    "AMB",                  # AMB Cinemas Gachibowli & AMB Classic RTC X Roads
    "Odeon",                # INOX: Odeon Mall, RTC X Roads
    "Indra Venkataramana",  # Indra Venkataramana Padmavathi, Kachiguda
    "Sattva Necklace",      # INOX: Sattva Necklace Mall, Kavadiguda
    "Kavadiguda",           # Fallback match for INOX Kavadiguda
    "Kachiguda",            # INOX: GMS Mall, Kachiguda
    "Sudarshan",            # Sudarshan 35MM, RTC X Roads
    "Devi",                 # Devi 70MM, RTC X Roads
    "Sandhya",              # Sandhya 35MM & Sandhya 70MM, RTC X Roads
    "Tarakarama",           # Tarakarama Cineplex, Kachiguda
]

TARGET_DATES = []
STATE_FILE = "all_movies_state.json"

BMS_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://in.bookmyshow.com/explore/movies-hyderabad",
    "x-app-code": "WEB",
    "x-region-code": "HYD",
    "x-region-slug": "hyderabad",
    "x-geohash": "tep",
    "x-latitude": "17.385",
    "x-longitude": "78.487",
}

DISTRICT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
    "Referer": "https://www.district.in/movies/hyderabad-movie-tickets",
}

MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def format_readable_date(raw_date):
    raw_date = str(raw_date).strip()
    if len(raw_date) == 8 and raw_date.isdigit():
        m_idx = int(raw_date[4:6])
        if 1 <= m_idx <= 12:
            return f"{int(raw_date[6:8])} {MONTHS[m_idx]}"
    return raw_date


def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN.strip()}/sendMessage"
    payload = {
        "chat_id": str(CHAT_ID).strip(),
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        if r.status_code != 200:
            print(f"Telegram HTML error ({r.status_code}): {r.text}")
            plain_text = re.sub(r"<[^>]+>", "", message)
            fallback_payload = {
                "chat_id": str(CHAT_ID).strip(),
                "text": plain_text,
                "disable_web_page_preview": True,
            }
            r2 = requests.post(url, json=fallback_payload, timeout=15)
            if r2.status_code == 200:
                print("✅ Sent via plain-text fallback.")
            else:
                print(f"Telegram plain error ({r2.status_code}): {r2.text}")
    except Exception as e:
        print(f"Telegram error: {e}")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            data = json.load(f)
            data.setdefault("movies", {})
            data.setdefault("shows", {})
            data.setdefault("baselined", {"BMS": False, "DISTRICT": False})
            return data
    return {"movies": {}, "shows": {}, "baselined": {"BMS": False, "DISTRICT": False}}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def matches_target_theatre(venue_name):
    if not TARGET_THEATRES:
        return True
    v_low = venue_name.lower()
    return any(t.lower() in v_low for t in TARGET_THEATRES)


# ==========================================
# BOOKMYSHOW SCANNER
# ==========================================
def walk_bms_discover(obj, found):
    if isinstance(obj, dict):
        code = str(obj.get("eventCode") or obj.get("code") or obj.get("id") or "").strip()
        title = str(obj.get("eventTitle") or obj.get("title") or obj.get("name") or "").strip()
        slug = str(obj.get("slug") or obj.get("ctaUrl") or "").strip()

        if re.fullmatch(r"ET\d{8,}", code):
            clean_title = title if (title and not title.startswith("ET")) else ""
            if not clean_title and slug:
                parts = [
                    p for p in slug.split("/")
                    if p and not p.startswith("ET") and p not in ("hyderabad", "movies", "buytickets")
                ]
                if parts:
                    clean_title = parts[-1].replace("-", " ").title()
            url = f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{code}"
            if code not in found or (clean_title and not found[code]["title"]):
                found[code] = {"title": clean_title, "url": url}

        for val in obj.values():
            walk_bms_discover(val, found)
    elif isinstance(obj, list):
        for item in obj:
            walk_bms_discover(item, found)


def get_bms_hyderabad_movies():
    found = {}
    api_url = "https://in.bookmyshow.com/api/explore/v1/discover/movies-hyderabad"
    try:
        r = requests.get(api_url, headers=BMS_HEADERS, timeout=12)
        if r.status_code == 200:
            try:
                walk_bms_discover(r.json(), found)
            except Exception:
                pass
            for c in set(re.findall(r"ET\d{8,}", r.text)):
                found.setdefault(
                    c,
                    {"title": "", "url": f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{c}"},
                )
        else:
            print(f"[BMS] Discover API HTTP {r.status_code}")
    except Exception as e:
        print(f"[BMS] Discover API warning: {e}")

    if not found:
        try:
            html_headers = BMS_HEADERS.copy()
            html_headers["Accept"] = "text/html,application/xhtml+xml"
            r = requests.get(
                "https://in.bookmyshow.com/explore/movies-hyderabad",
                headers=html_headers,
                timeout=12,
            )
            if r.status_code == 200:
                for c in set(re.findall(r"ET\d{8,}", r.text)):
                    found.setdefault(
                        c,
                        {"title": "", "url": f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{c}"},
                    )
        except Exception as e:
            print(f"[BMS] HTML fallback warning: {e}")

    return found


def check_bms_showtimes(event_code, date_code=""):
    api_url = "https://in.bookmyshow.com/api/movies-data/v4/showtimes-by-event/primary-dynamic"
    params = {
        "eventCode": event_code,
        "dateCode": date_code,
        "isDesktop": "true",
        "regionCode": "HYD",
        "lat": "17.385",
        "lon": "78.487",
    }
    try:
        r = requests.get(api_url, headers=BMS_HEADERS, params=params, timeout=12)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def extract_bms_title(data, fallback_code, discovered_title="", cached_title=""):
    for candidate in (discovered_title, cached_title):
        if candidate and not candidate.startswith("ET"):
            return candidate

    meta_title = (
        data.get("pageDetails", {}).get("eventTitle", "")
        or data.get("data", {}).get("eventTitle", "")
        or data.get("meta", {}).get("title", "")
        or data.get("data", {}).get("meta", {}).get("title", "")
    )
    if meta_title:
        clean = re.split(
            r"\s+Movie\s+Showtimes|\s+Tickets|\s*\(\d{4}\)|\s*\|",
            meta_title,
            flags=re.IGNORECASE,
        )[0].strip()
        if clean and not clean.startswith("ET"):
            return clean

    for w in data.get("data", {}).get("topStickyWidgets", []):
        if w.get("type") == "horizontal-text-list":
            for item in w.get("data", []):
                for row in item.get("leftText", {}).get("data", []):
                    for c in row.get("components", []):
                        txt = c.get("text", "").strip()
                        if txt and "•" not in txt and not txt.startswith("ET") and len(txt) > 1:
                            return txt

    return fallback_code


def format_bms_seat_info(st):
    status_map = {"1": "Available", "2": "Fast Filling", "0": "Sold Out", "3": "Almost Full"}
    sa = st.get("additionalData", {})
    raw_status = str(sa.get("availStatus") or st.get("availStatus") or "").strip()
    overall = status_map.get(raw_status, "")

    cats = st.get("categories") or sa.get("categories") or []
    open_cats = []
    for c in cats:
        if not isinstance(c, dict):
            continue
        c_status = str(c.get("availStatus") or c.get("status") or "")
        c_name = str(c.get("categoryName") or c.get("name") or "").strip()
        c_price = str(c.get("curPrice") or c.get("price") or "").strip()
        avail_cnt = c.get("availableSeats") or c.get("availSeats")
        if c_status in ("1", "2", "3") and c_name:
            price_str = f" ₹{c_price.replace('.00', '')}" if c_price else ""
            cnt_str = f" ({avail_cnt} seats)" if avail_cnt is not None else ""
            open_cats.append(f"{html.escape(c_name)}{price_str}{cnt_str}")

    if open_cats:
        prefix = f"{overall}: " if overall else ""
        return f" [{prefix}{', '.join(open_cats)}]"
    if overall:
        return f" [{overall}]"
    return " [Seats Open]"


def process_bms_movie(data, event_code, info, state, silent_baseline, new_movie_batch, sample_alerts):
    booking_url = info["url"]
    movie_key = f"BMS|{event_code}"
    cached = state["movies"].get(movie_key, "")
    title = extract_bms_title(data, event_code, info.get("title", ""), cached)
    safe_title = html.escape(title)

    if movie_key not in state["movies"]:
        state["movies"][movie_key] = title
        if not silent_baseline:
            new_movie_batch.append(f"• <b>{safe_title}</b> — <a href='{booking_url}'>BMS Link</a>")
    elif title != cached and not title.startswith("ET"):
        state["movies"][movie_key] = title

    new_shows = []

    for w in data.get("data", {}).get("showtimeWidgets", []):
        if w.get("type") != "groupList":
            continue
        for g in w.get("data", []):
            if g.get("type") != "venueGroup":
                continue
            for card in g.get("data", []):
                if card.get("type") != "venue-card":
                    continue
                venue_name = card.get("additionalData", {}).get("venueName", "Unknown").strip()
                if not matches_target_theatre(venue_name):
                    continue

                safe_venue = html.escape(venue_name)
                for st in card.get("showtimes", []):
                    sa = st.get("additionalData", {})
                    show_time = st.get("title", "").strip()
                    raw_date = str(sa.get("showDateCode", "") or sa.get("dateCode", "")).strip()

                    if TARGET_DATES and raw_date not in TARGET_DATES:
                        continue

                    nice_date = format_readable_date(raw_date)
                    seat_tag = format_bms_seat_info(st)

                    key = f"BMS|{event_code}|{venue_name.lower()}|{show_time.lower()}|{raw_date}"
                    if key not in state["shows"]:
                        state["shows"][key] = True
                        date_part = f" ({nice_date})" if nice_date else ""
                        new_shows.append(
                            f"• <b>{safe_venue}</b> — {html.escape(show_time)}{date_part}{seat_tag}"
                        )

    if new_shows:
        msg = (
            f"🎬 <b>[BMS] {safe_title}</b>\n\n"
            + "\n".join(new_shows[:15])
            + f"\n\n👉 <a href='{booking_url}'>Book on BookMyShow</a>"
        )
        if silent_baseline:
            sample_alerts.append(msg)
        else:
            send_telegram(msg)
            print(f"🚨 [BMS] Alert sent for {title} ({len(new_shows)} new shows)")


# ==========================================
# ZOMATO DISTRICT SCANNER
# ==========================================
def get_district_hyderabad_movies():
    found = {}
    url = "https://www.district.in/movies/hyderabad-movie-tickets"
    try:
        r = requests.get(url, headers=DISTRICT_HEADERS, timeout=15)
        if r.status_code == 200:
            full_paths = set(
                re.findall(
                    r'(/movies/[a-z0-9-]+-movie-tickets(?:-in-hyderabad)?-MV\d+)',
                    r.text,
                    re.IGNORECASE,
                )
            )
            for path in full_paths:
                mv_match = re.search(r"(MV\d+)$", path, re.IGNORECASE)
                if mv_match:
                    mv_code = mv_match.group(1).upper()
                    slug_part = re.sub(r"^/movies/|-movie-tickets.*", "", path, flags=re.IGNORECASE)
                    clean_title = slug_part.replace("-", " ").title()
                    if "-in-hyderabad-" not in path.lower():
                        path = path.replace("-movie-tickets-", "-movie-tickets-in-hyderabad-")
                    found[mv_code] = {"title": clean_title, "url": f"https://www.district.in{path}"}
        else:
            print(f"[DISTRICT] Discovery HTTP {r.status_code}")
    except Exception as e:
        print(f"[DISTRICT] Discovery warning: {e}")
    return found


def walk_district_json(obj, collected):
    if isinstance(obj, dict):
        cinema_name = (
            obj.get("cinemaName")
            or obj.get("venueName")
            or obj.get("theatreName")
            or (obj.get("cinema", {}).get("name") if isinstance(obj.get("cinema"), dict) else None)
        )
        sessions = obj.get("sessions") or obj.get("shows") or obj.get("showtimes")

        if cinema_name and isinstance(sessions, list) and matches_target_theatre(str(cinema_name)):
            for s in sessions:
                if not isinstance(s, dict):
                    continue
                stime = str(
                    s.get("showTime") or s.get("time") or s.get("displayTime") or s.get("startTime") or ""
                ).strip()
                sdate = str(s.get("showDate") or s.get("date") or s.get("dateCode") or "").strip()
                avail_seats = s.get("availableSeats") or s.get("availSeats")
                total_seats = s.get("totalSeats")
                status_raw = str(s.get("availabilityStatus") or s.get("status") or "").strip()

                if avail_seats is not None and total_seats is not None:
                    seat_info = f"{avail_seats}/{total_seats} seats"
                elif avail_seats is not None:
                    seat_info = f"{avail_seats} seats"
                elif status_raw:
                    seat_info = status_raw
                else:
                    seat_info = "Seats Open"

                if stime:
                    collected.append((str(cinema_name).strip(), stime, sdate, seat_info))

        for val in obj.values():
            walk_district_json(val, collected)

    elif isinstance(obj, list):
        for item in obj:
            walk_district_json(item, collected)


def process_district_movie(mv_code, info, state, silent_baseline, new_movie_batch, sample_alerts):
    movie_url = info["url"]
    try:
        r = requests.get(movie_url, headers=DISTRICT_HEADERS, timeout=15)
        if r.status_code != 200:
            return
    except Exception:
        return

    title_match = re.search(r"<title>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
    if title_match:
        raw_title = re.sub(r"\s*\(\d{4}\).*|\s*Movie.*|\s*-\s*District.*", "", title_match.group(1)).strip()
        title = raw_title if raw_title else info.get("title") or mv_code
    else:
        title = info.get("title") or mv_code

    safe_title = html.escape(title)
    movie_key = f"DISTRICT|{mv_code}"
    if movie_key not in state["movies"]:
        state["movies"][movie_key] = title
        if not silent_baseline:
            new_movie_batch.append(f"• <b>{safe_title}</b> — <a href='{movie_url}'>District Link</a>")

    next_match = re.search(
        r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        r.text,
        re.DOTALL,
    )
    if not next_match:
        return

    try:
        next_data = json.loads(next_match.group(1))
    except Exception:
        return

    collected = []
    walk_district_json(next_data, collected)

    new_shows = []
    for venue_name, show_time, show_date, seat_info in collected:
        if TARGET_DATES and show_date and show_date not in TARGET_DATES:
            continue
        key = f"DISTRICT|{mv_code}|{venue_name.lower()}|{show_time.lower()}|{show_date}"
        if key not in state["shows"]:
            state["shows"][key] = True
            nice_date = format_readable_date(show_date)
            date_label = f" ({nice_date})" if nice_date else ""
            status_tag = f" [{html.escape(seat_info)}]" if seat_info else ""
            new_shows.append(
                f"• <b>{html.escape(venue_name)}</b> — {html.escape(show_time)}{date_label}{status_tag}"
            )

    if new_shows:
        msg = (
            f"🎟️ <b>[DISTRICT] {safe_title}</b>\n\n"
            + "\n".join(new_shows[:15])
            + f"\n\n👉 <a href='{movie_url}'>Book on District</a>"
        )
        if silent_baseline:
            sample_alerts.append(msg)
        else:
            send_telegram(msg)
            print(f"🚨 [DISTRICT] Alert sent for {title} ({len(new_shows)} new shows)")


# ==========================================
# MAIN LOOP
# ==========================================
def run_scan(state):
    bms_movies = get_bms_hyderabad_movies()
    district_movies = get_district_hyderabad_movies()
    print(
        f"[{time.strftime('%H:%M:%S')}] Scanning {len(bms_movies)} BMS + "
        f"{len(district_movies)} District movie(s)..."
    )

    bms_silent = not state["baselined"].get("BMS", False)
    dist_silent = not state["baselined"].get("DISTRICT", False)

    new_bms_movies = []
    new_dist_movies = []
    sample_alerts = []

    for event_code, info in bms_movies.items():
        dates_to_check = TARGET_DATES if TARGET_DATES else [""]
        for d in dates_to_check:
            data = check_bms_showtimes(event_code, d)
            if data:
                process_bms_movie(data, event_code, info, state, bms_silent, new_bms_movies, sample_alerts)
        time.sleep(0.25)

    if bms_movies and bms_silent:
        state["baselined"]["BMS"] = True
        print("✅ BMS baseline saved quietly.")

    if new_bms_movies:
        send_telegram("🆕 <b>[BMS] NEW MOVIE(S) LISTED:</b>\n\n" + "\n".join(new_bms_movies[:15]))

    for mv_code, info in district_movies.items():
        process_district_movie(mv_code, info, state, dist_silent, new_dist_movies, sample_alerts)
        time.sleep(0.25)

    if district_movies and dist_silent:
        state["baselined"]["DISTRICT"] = True
        print("✅ District baseline saved quietly.")

    if new_dist_movies:
        send_telegram("🆕 <b>[DISTRICT] NEW MOVIE(S) LISTED:</b>\n\n" + "\n".join(new_dist_movies[:15]))

    if SEND_SAMPLE_ALERT_ON_START and sample_alerts:
        send_telegram("🧪 <b>SAMPLE LIVE CHECK:</b>\n\n" + sample_alerts[0])
        print("🧪 Sample movie alert sent to Telegram!")

    save_state(state)


def main():
    state = load_state()
    if "baselined" not in state:
        state = {"movies": {}, "shows": {}, "baselined": {"BMS": False, "DISTRICT": False}}

    if RUN_ONCE_MODE:
        print("☁️ Running single cloud scan (GitHub Actions mode)...")
        run_scan(state)
        print("Cloud scan complete.")
        return

    print("🚀 Dual Hyderabad Tracker started...")
    send_telegram(
        "✅ <b>Dual Hyderabad Tracker is LIVE!</b>\n"
        "Movie titles, readable dates & seat availability enabled across your 14 theaters."
    )

    while True:
        run_scan(state)
        time.sleep(random.uniform(10, 15))


if __name__ == "__main__":
    main()
