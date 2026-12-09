import html
import json
import os
import re
import time
from datetime import datetime, timedelta
import requests

# ==========================================
# 1. CREDENTIALS & RUN MODE
# ==========================================
BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "9169744392:AAHAh2p6sMZoLwDrRdbvRAeJhpke8IZ5qpg").strip()
CHAT_ID = os.environ.get("TG_CHAT_ID", "7687471840").strip()

RUN_ONCE_MODE = os.environ.get("GITHUB_ACTIONS") == "true"
SEND_SAMPLE_ALERT_ON_START = False
CHECK_INTERVAL_SECONDS = 15
STATE_FILE = "all_movies_state.json"

# ==========================================
# 2. YOUR 14 HYDERABAD THEATERS
# ==========================================
TARGET_THEATRES = [
    "Prasads",
    "AAA Cinemas",
    "Allu",
    "AMB",
    "Odeon",
    "Indra Venkataramana",
    "Sattva Necklace",
    "Kavadiguda",
    "Kachiguda",
    "Sudarshan",
    "Devi",
    "Sandhya",
    "Tarakarama",
]

BMS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://in.bookmyshow.com",
    "Referer": "https://in.bookmyshow.com/explore/movies-hyderabad",
    "x-app-code": "WEB",
    "x-platform": "WEB",
    "x-platform-code": "DESKTOP-WEB",
    "x-region-code": "HYD",
    "x-region-slug": "hyderabad",
}

DISTRICT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.district.in",
    "Referer": "https://www.district.in/movies/hyderabad",
}


# ==========================================
# 3. TELEGRAM & STATE HELPERS
# ==========================================
def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing BOT_TOKEN or CHAT_ID")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload_html = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload_html, timeout=12)
        if r.status_code == 200 and r.json().get("ok"):
            return True
        print(f"Telegram HTML error ({r.status_code}): {r.text}")
    except Exception as e:
        print(f"Telegram HTML request failed: {e}")

    plain_text = re.sub(r"<[^>]+>", "", text)
    payload_plain = {
        "chat_id": CHAT_ID,
        "text": html.unescape(plain_text),
        "disable_web_page_preview": True,
    }
    try:
        r2 = requests.post(url, json=payload_plain, timeout=12)
        if r2.status_code == 200 and r2.json().get("ok"):
            return True
        print(f"Telegram plain error ({r2.status_code}): {r2.text}")
    except Exception as e:
        print(f"Telegram plain request failed: {e}")
    return False


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("bms_titles", {})
                    data.setdefault("bms_shows", {})
                    data.setdefault("district_shows", {})
                    return data
        except Exception:
            pass
    return {"bms_titles": {}, "bms_shows": {}, "district_shows": {}}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def matches_target_theatre(venue_name):
    v = venue_name.lower()
    return any(t.lower() in v for t in TARGET_THEATRES)


# ==========================================
# 4. BOOKMYSHOW TITLE, SEAT & SHOW SCANNER
# ==========================================
def clean_movie_title(raw_title):
    if not raw_title:
        return ""
    cleaned = re.split(
        r"\s+Movie\s+Showtimes|\s+Tickets|\s*\(\d{4}\)|\s*\|",
        str(raw_title),
        flags=re.IGNORECASE,
    )[0].strip()
    cleaned = re.sub(r"^Book\s+Tickets\s+for\s+", "", cleaned, flags=re.IGNORECASE).strip()
    if cleaned.startswith("ET") or "bookmyshow" in cleaned.lower():
        return ""
    return cleaned


def extract_bms_title(data, fallback_code, discovered_title="", cached_title=""):
    for candidate in (discovered_title, cached_title):
        clean = clean_movie_title(candidate)
        if clean:
            return clean

    def find_title_in_json(obj):
        if isinstance(obj, dict):
            for k in ("eventTitle", "movieName", "filmName", "title"):
                v = obj.get(k)
                if isinstance(v, str) and v.strip():
                    low = v.strip().lower()
                    if low not in ("book tickets", "showtimes", "hyderabad", "movies", "select seats"):
                        clean = clean_movie_title(v)
                        if clean:
                            return clean
            for v in obj.values():
                res = find_title_in_json(v)
                if res:
                    return res
        elif isinstance(obj, list):
            for item in obj:
                res = find_title_in_json(item)
                if res:
                    return res
        return ""

    json_title = find_title_in_json(data)
    if json_title:
        return json_title

    for url in (
        f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{fallback_code}",
        f"https://in.bookmyshow.com/hyderabad/movies/-/{fallback_code}",
    ):
        try:
            html_headers = BMS_HEADERS.copy()
            html_headers["Accept"] = "text/html,application/xhtml+xml"
            r = requests.get(url, headers=html_headers, timeout=8)
            for pattern in (
                r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\'](.*?)["\']',
                r"<title>(.*?)</title>",
            ):
                m = re.search(pattern, r.text, re.IGNORECASE | re.DOTALL)
                if m:
                    clean = clean_movie_title(html.unescape(m.group(1)))
                    if clean:
                        return clean
        except Exception:
            pass

    return fallback_code


def format_bms_seat_info(show):
    status_map = {
        "1": "Available",
        "2": "Fast Filling",
        "3": "Almost Full",
        "0": "Sold Out",
    }
    raw_status = str(show.get("availabilityStatus") or show.get("status") or "").strip()
    status_label = status_map.get(raw_status, raw_status if raw_status else "Available")

    categories = show.get("categories") or show.get("seatCategories") or []
    tier_parts = []
    total_avail = 0
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        cat_name = str(cat.get("categoryName") or cat.get("name") or "").strip()
        avail = cat.get("availableSeats") or cat.get("availSeats")
        price = cat.get("price") or cat.get("currentPrice")
        if avail is not None:
            try:
                avail_int = int(avail)
                total_avail += avail_int
                price_txt = f" ₹{int(float(price))}" if price else ""
                label = f"{cat_name}{price_txt}: {avail_int}" if cat_name else f"{avail_int} seats"
                tier_parts.append(label)
            except (ValueError, TypeError):
                pass

    if tier_parts:
        return f"[{status_label} — {total_avail} seats left ({', '.join(tier_parts)})]"
    return f"[{status_label}]"


def get_bms_hyderabad_movies():
    movies = {}
    discover_url = "https://in.bookmyshow.com/api/explore/v1/discover/movies-hyderabad"
    try:
        r = requests.get(discover_url, headers=BMS_HEADERS, timeout=10)
        if r.status_code == 200:
            raw = r.text
            for m in re.finditer(r'"eventCode"\s*:\s*"(ET\d+)"[^}]{0,400}?"title"\s*:\s*"([^"]+)"', raw):
                code, title = m.group(1), clean_movie_title(m.group(2))
                if title:
                    movies[code] = title
            for m in re.finditer(r'"title"\s*:\s*"([^"]+)"[^}]{0,400}?"eventCode"\s*:\s*"(ET\d+)"', raw):
                title, code = clean_movie_title(m.group(1)), m.group(2)
                if title and code not in movies:
                    movies[code] = title
            for code in re.findall(r"ET\d{8}", raw):
                movies.setdefault(code, "")
        else:
            print(f"[BMS] Discover API HTTP {r.status_code}")
    except Exception as e:
        print(f"[BMS] Discover API error: {e}")

    if not movies:
        try:
            html_headers = BMS_HEADERS.copy()
            html_headers["Accept"] = "text/html,application/xhtml+xml"
            r = requests.get("https://in.bookmyshow.com/explore/movies-hyderabad", headers=html_headers, timeout=10)
            for slug, code in re.findall(r"/movies/hyderabad/([a-z0-9-]+)/(ET\d{8})", r.text, re.IGNORECASE):
                pretty = " ".join(w.capitalize() for w in slug.split("-"))
                movies[code] = pretty
            for code in re.findall(r"ET\d{8}", r.text):
                movies.setdefault(code, "")
        except Exception as e:
            print(f"[BMS] HTML fallback error: {e}")

    return movies


def scan_bms_movie(event_code, discovered_title, state):
    cached_title = state["bms_titles"].get(event_code, "")
    new_alerts = []
    resolved_title = clean_movie_title(discovered_title) or clean_movie_title(cached_title) or event_code

    dates_to_check = [(datetime.now() + timedelta(days=i)).strftime("%Y%m%d") for i in range(5)]

    for date_str in dates_to_check:
        url = (
            f"https://in.bookmyshow.com/api/movies-data/showtimes-by-event"
            f"?appCode=WEB&appVersion=1.0&language=en&eventCode={event_code}"
            f"&regionCode=HYD&subRegionCode=HYD&bmsId=1.0&dateCode={date_str}"
        )
        try:
            r = requests.get(url, headers=BMS_HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            data = r.json()
        except Exception:
            continue

        if resolved_title.startswith("ET"):
            resolved_title = extract_bms_title(data, event_code, discovered_title, cached_title)
            if not resolved_title.startswith("ET"):
                state["bms_titles"][event_code] = resolved_title

        try:
            pretty_date = datetime.strptime(date_str, "%Y%m%d").strftime("%d %b")
        except Exception:
            pretty_date = date_str

        show_details = data.get("ShowDetails") or data.get("data", {}).get("ShowDetails") or []
        for block in show_details:
            venues = block.get("Venues") or []
            for venue in venues:
                venue_name = str(venue.get("VenueName") or venue.get("venueName") or "").strip()
                if not venue_name or not matches_target_theatre(venue_name):
                    continue

                showtimes = venue.get("ShowTimes") or venue.get("showtimes") or []
                for show in showtimes:
                    show_time = str(show.get("ShowTimeDisplay") or show.get("showTime") or "").strip()
                    if not show_time:
                        continue
                    seat_info = format_bms_seat_info(show)
                    if "[Sold Out]" in seat_info:
                        continue

                    show_key = f"{event_code}|{venue_name}|{date_str}|{show_time}"
                    if show_key not in state["bms_shows"]:
                        state["bms_shows"][show_key] = True
                        new_alerts.append((venue_name, show_time, pretty_date, seat_info))

    if resolved_title.startswith("ET"):
        resolved_title = extract_bms_title({}, event_code, discovered_title, cached_title)
        if not resolved_title.startswith("ET"):
            state["bms_titles"][event_code] = resolved_title

    return resolved_title, new_alerts


# ==========================================
# 5. ZOMATO DISTRICT SCANNER
# ==========================================
def scan_district(state):
    alerts_by_movie = {}
    url = "https://www.district.in/gw/consumer/movies/v1/movies?city=hyderabad"
    try:
        r = requests.get(url, headers=DISTRICT_HEADERS, timeout=10)
        if r.status_code != 200:
            print(f"[DISTRICT] Discovery HTTP {r.status_code}")
            return alerts_by_movie
        payload = r.json()
    except Exception as e:
        print(f"[DISTRICT] Discovery error: {e}")
        return alerts_by_movie

    movies = payload.get("movies") or payload.get("data", {}).get("movies") or []
    print(f"[DISTRICT] Found {len(movies)} movie(s)...")
    for m in movies:
        title = str(m.get("name") or m.get("title") or "").strip()
        slug = str(m.get("slug") or m.get("id") or "").strip()
        if not title or not slug:
            continue

        show_url = f"https://www.district.in/gw/consumer/movies/v1/showtimes?city=hyderabad&movie={slug}"
        try:
            sr = requests.get(show_url, headers=DISTRICT_HEADERS, timeout=10)
            if sr.status_code != 200:
                continue
            sdata = sr.json()
        except Exception:
            continue

        cinemas = sdata.get("cinemas") or sdata.get("data", {}).get("cinemas") or []
        for cinema in cinemas:
            cname = str(cinema.get("name") or "").strip()
            if not cname or not matches_target_theatre(cname):
                continue
            for show in cinema.get("shows") or []:
                stime = str(show.get("time") or show.get("showTime") or "").strip()
                sdate = str(show.get("date") or "").strip()
                avail = show.get("availableSeats")
                seat_txt = f"[Available — {avail} seats left]" if avail is not None else "[Available]"
                key = f"{slug}|{cname}|{sdate}|{stime}"
                if stime and key not in state["district_shows"]:
                    state["district_shows"][key] = True
                    alerts_by_movie.setdefault(title, []).append((cname, stime, sdate, seat_txt))

    return alerts_by_movie


# ==========================================
# 6. MAIN LOOP
# ==========================================
def run_scan_cycle(state):
    bms_movies = get_bms_hyderabad_movies()
    now_str = datetime.now().strftime("%H:%M:%S")
    print(f"[{now_str}] Scanning {len(bms_movies)} BMS movie(s) + District across Hyderabad...")

    for code, disc_title in bms_movies.items():
        movie_title, new_shows = scan_bms_movie(code, disc_title, state)
        if new_shows:
            booking_url = f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{code}"
            msg_lines = [
                f"🎬 <b>Movie:</b> {html.escape(movie_title)}",
                "📍 <b>Platform:</b> BookMyShow (Hyderabad)",
                "",
            ]
            for v_name, s_time, d_label, seat_txt in new_shows[:15]:
                msg_lines.append(
                    f"🏛 <b>{html.escape(v_name)}</b>\n"
                    f"   🕒 {html.escape(s_time)} ({html.escape(d_label)}) — {html.escape(seat_txt)}"
                )
            if len(new_shows) > 15:
                msg_lines.append(f"...and {len(new_shows) - 15} more show(s).")
            msg_lines.append(f"\n👉 <a href=\"{booking_url}\">Book on BookMyShow</a>")

            if send_telegram("\n".join(msg_lines)):
                print(f"🚨 [BMS] Alert sent for {movie_title} ({len(new_shows)} new shows)")

    district_alerts = scan_district(state)
    for movie_title, new_shows in district_alerts.items():
        msg_lines = [
            f"🎬 <b>Movie:</b> {html.escape(movie_title)}",
            "📍 <b>Platform:</b> Zomato District (Hyderabad)",
            "",
        ]
        for v_name, s_time, d_label, seat_txt in new_shows[:15]:
            msg_lines.append(
                f"🏛 <b>{html.escape(v_name)}</b>\n"
                f"   🕒 {html.escape(s_time)} ({html.escape(d_label)}) — {html.escape(seat_txt)}"
            )
        msg_lines.append("\n👉 <a href=\"https://www.district.in/movies/hyderabad\">Book on District</a>")
        if send_telegram("\n".join(msg_lines)):
            print(f"🚨 [DISTRICT] Alert sent for {movie_title} ({len(new_shows)} new shows)")

    save_state(state)


def main():
    state = load_state()
    if RUN_ONCE_MODE:
        print("☁️ Running single multi-date cloud scan (GitHub Actions mode)...")
        run_scan_cycle(state)
        print("✅ Cloud scan complete.")
        return

    print("🚀 Dual Hyderabad Tracker started locally...")
    if SEND_SAMPLE_ALERT_ON_START:
        send_telegram("✅ Dual Hyderabad Tracker is LIVE!")
    while True:
        try:
            run_scan_cycle(state)
        except Exception as e:
            print(f"Scan loop error: {e}")
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
