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
CHAT_ID = os.environ.get("TG_CHAT_ID", "7607475840")

# Automatically runs once & exits on GitHub Actions; loops continuously on your laptop
RUN_ONCE_MODE = os.environ.get("GITHUB_ACTIONS") == "true"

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

# Empty list [] = tracks ALL dates (today, tomorrow, weekend, next week, advance bookings)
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
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        if r.status_code != 200:
            print(f"Telegram API error ({r.status_code}): {r.text}")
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
# BOOKMYSHOW MULTI-DATE SCANNER
# ==========================================
def get_bms_hyderabad_movies():
    found = {}
    api_url = "https://in.bookmyshow.com/api/explore/v1/discover/movies-hyderabad"
    try:
        r = requests.get(api_url, headers=BMS_HEADERS, timeout=12)
        if r.status_code == 200:
            for c in set(re.findall(r"ET\d{8,}", r.text)):
                found[c] = f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{c}"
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
                    found[c] = f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{c}"
            else:
                print(f"[BMS] HTML fallback HTTP {r.status_code}")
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


def extract_available_bms_dates(data):
    """Finds all open advance-booking date tabs (e.g., 20261210, 20261211, 20261218) for a movie."""
    raw_str = json.dumps(data)
    dates = sorted(set(re.findall(r'"(?:dateCode|showDateCode)"\s*:\s*"(202\d{5})"', raw_str)))
    return dates


def extract_bms_title(data, fallback_code, cached_title=""):
    if cached_title and not cached_title.startswith("ET"):
        return cached_title

    meta_title = (
        data.get("meta", {}).get("title", "")
        or data.get("data", {}).get("meta", {}).get("title", "")
        or data.get("data", {}).get("eventTitle", "")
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

    try:
        html_headers = BMS_HEADERS.copy()
        html_headers["Accept"] = "text/html,application/xhtml+xml"
        r = requests.get(
            f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{fallback_code}",
            headers=html_headers,
            timeout=8,
        )
        m = re.search(r"<title>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
        if m:
            clean = re.split(
                r"\s+Movie\s+Showtimes|\s+Tickets|\s*\(\d{4}\)|\s*\|",
                m.group(1),
                flags=re.IGNORECASE,
            )[0].strip()
            if clean and not clean.startswith("ET"):
                return clean
    except Exception:
        pass

    return fallback_code


def collect_bms_shows_from_payload(data, event_code, state, collected_shows):
    status_map = {"1": "Available", "2": "Fast Filling", "0": "Sold Out"}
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

                for st in card.get("showtimes", []):
                    sa = st.get("additionalData", {})
                    show_time = st.get("title", "").strip()
                    raw_date = str(sa.get("showDateCode", "") or sa.get("dateCode", "")).strip()

                    if TARGET_DATES and raw_date not in TARGET_DATES:
                        continue

                    nice_date = format_readable_date(raw_date)
                    raw_status = str(sa.get("availStatus") or st.get("subtitle") or "").strip()
                    avail_text = status_map.get(raw_status, raw_status)
                    status_tag = f" [{avail_text}]" if avail_text else ""

                    key = f"BMS|{event_code}|{venue_name.lower()}|{show_time.lower()}|{raw_date}"
                    if key not in state["shows"]:
                        state["shows"][key] = True
                        date_part = f" ({nice_date})" if nice_date else ""
                        collected_shows.append(f"• <b>{venue_name}</b> — {show_time}{date_part}{status_tag}")


def process_bms_movie_all_dates(event_code, booking_url, state, silent_baseline, new_movie_batch):
    first_data = check_bms_showtimes(event_code, "")
    if not first_data:
        return

    movie_key = f"BMS|{event_code}"
    cached = state["movies"].get(movie_key, "")
    title = extract_bms_title(first_data, event_code, cached)

    if movie_key not in state["movies"]:
        state["movies"][movie_key] = title
        if not silent_baseline:
            new_movie_batch.append(f"• <b>{title}</b> — <a href='{booking_url}'>BMS Link</a>")
    elif title != cached and not title.startswith("ET"):
        state["movies"][movie_key] = title

    new_shows = []
    collect_bms_shows_from_payload(first_data, event_code, state, new_shows)

    # Discover all other open future dates for this movie and scan each one
    all_dates = extract_available_bms_dates(first_data)
    if TARGET_DATES:
        all_dates = [d for d in all_dates if d in TARGET_DATES]

    # Skip the first date already fetched above
    extra_dates = all_dates[1:] if len(all_dates) > 1 else []
    for d in extra_dates:
        time.sleep(0.15)
        date_data = check_bms_showtimes(event_code, d)
        if date_data:
            collect_bms_shows_from_payload(date_data, event_code, state, new_shows)

    if new_shows and not silent_baseline:
        msg = (
            f"🎬 <b>[BMS] TICKETS OPEN: {title}</b>\n\n"
            + "\n".join(new_shows[:20])
            + f"\n\n👉 <a href='{booking_url}'>Book on BookMyShow</a>"
        )
        send_telegram(msg)
        print(f"🚨 [BMS] Alert sent for {title} ({len(new_shows)} new shows across all dates)")


# ==========================================
# ZOMATO DISTRICT MULTI-DATE SCANNER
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
                    if "-in-hyderabad-" not in path.lower():
                        path = path.replace("-movie-tickets-", "-movie-tickets-in-hyderabad-")
                    found[mv_code] = f"https://www.district.in{path}"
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
                stime = str(s.get("showTime") or s.get("time") or s.get("displayTime") or s.get("startTime") or "").strip()
                sdate = str(s.get("showDate") or s.get("date") or s.get("dateCode") or "").strip()
                avail = str(s.get("availabilityStatus") or s.get("status") or "").strip()
                if stime:
                    collected.append((str(cinema_name).strip(), stime, sdate, avail))

        for val in obj.values():
            walk_district_json(val, collected)

    elif isinstance(obj, list):
        for item in obj:
            walk_district_json(item, collected)


def process_district_movie(mv_code, movie_url, state, silent_baseline, new_movie_batch):
    try:
        r = requests.get(movie_url, headers=DISTRICT_HEADERS, timeout=15)
        if r.status_code != 200:
            return
    except Exception:
        return

    title_match = re.search(r"<title>(.*?)</title>", r.text, re.IGNORECASE | re.DOTALL)
    if title_match:
        raw_title = re.sub(r"\s*\(\d{4}\).*|\s*Movie.*|\s*-\s*District.*", "", title_match.group(1)).strip()
        title = raw_title if raw_title else mv_code
    else:
        title = mv_code

    movie_key = f"DISTRICT|{mv_code}"
    if movie_key not in state["movies"]:
        state["movies"][movie_key] = title
        if not silent_baseline:
            new_movie_batch.append(f"• <b>{title}</b> — <a href='{movie_url}'>District Link</a>")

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
    for venue_name, show_time, show_date, avail in collected:
        if TARGET_DATES and show_date and show_date not in TARGET_DATES:
            continue
        key = f"DISTRICT|{mv_code}|{venue_name.lower()}|{show_time.lower()}|{show_date}"
        if key not in state["shows"]:
            state["shows"][key] = True
            nice_date = format_readable_date(show_date)
            date_label = f" ({nice_date})" if nice_date else ""
            status_tag = f" [{avail}]" if avail else ""
            new_shows.append(f"• <b>{venue_name}</b> — {show_time}{date_label}{status_tag}")

    if new_shows and not silent_baseline:
        msg = (
            f"🎟️ <b>[DISTRICT] TICKETS OPEN: {title}</b>\n\n"
            + "\n".join(new_shows[:20])
            + f"\n\n👉 <a href='{movie_url}'>Book on District</a>"
        )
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
        f"{len(district_movies)} District movie(s) across ALL open dates..."
    )

    bms_silent = not state["baselined"].get("BMS", False)
    dist_silent = not state["baselined"].get("DISTRICT", False)

    new_bms_movies = []
    new_dist_movies = []

    for event_code, booking_url in bms_movies.items():
        process_bms_movie_all_dates(event_code, booking_url, state, bms_silent, new_bms_movies)
        time.sleep(0.2)

    if bms_movies and bms_silent:
        state["baselined"]["BMS"] = True
        print("✅ BMS multi-date baseline saved quietly.")

    if new_bms_movies:
        send_telegram("🆕 <b>[BMS] NEW MOVIE(S) LISTED:</b>\n\n" + "\n".join(new_bms_movies[:15]))

    for mv_code, movie_url in district_movies.items():
        process_district_movie(mv_code, movie_url, state, dist_silent, new_dist_movies)
        time.sleep(0.2)

    if district_movies and dist_silent:
        state["baselined"]["DISTRICT"] = True
        print("✅ District multi-date baseline saved quietly.")

    if new_dist_movies:
        send_telegram("🆕 <b>[DISTRICT] NEW MOVIE(S) LISTED:</b>\n\n" + "\n".join(new_dist_movies[:15]))

    save_state(state)


def main():
    state = load_state()
    if "baselined" not in state:
        state = {"movies": {}, "shows": {}, "baselined": {"BMS": False, "DISTRICT": False}}

    if RUN_ONCE_MODE:
        print("☁️ Running single multi-date cloud scan (GitHub Actions mode)...")
        run_scan(state)
        print("Cloud scan complete.")
        return

    print("🚀 Dual Hyderabad Tracker (All Dates) started...")
    send_telegram(
        "✅ <b>Dual Hyderabad Tracker is LIVE!</b>\n"
        "Scanning ALL upcoming dates across your 14 theaters."
    )

    while True:
        run_scan(state)
        time.sleep(random.uniform(10, 15))


if __name__ == "__main__":
    main()
