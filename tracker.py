import html
import json
import os
import re
import time
from datetime import datetime, timedelta

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    import requests as cffi_requests
    HAS_CFFI = False

import requests

# ==========================================
# 1. CREDENTIALS & SETTINGS
# ==========================================
BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "9169744392:AAHAh2p6sMZoLwDrRdbvRAeJhpke8IZ5qpg").strip()
CHAT_ID = os.environ.get("TG_CHAT_ID", "7687471840").strip()

RUN_ONCE_MODE = os.environ.get("GITHUB_ACTIONS") == "true"
CHECK_INTERVAL_SECONDS = 20
STATE_FILE = "all_movies_state.json"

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

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://in.bookmyshow.com/explore/movies-hyderabad",
}


def browser_get(url, extra_headers=None, timeout=15):
    hdrs = HEADERS.copy()
    if extra_headers:
        hdrs.update(extra_headers)
    if HAS_CFFI:
        return cffi_requests.get(url, headers=hdrs, impersonate="chrome124", timeout=timeout)
    return requests.get(url, headers=hdrs, timeout=timeout)


# ==========================================
# 2. TELEGRAM & STATE HELPERS
# ==========================================
def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing BOT_TOKEN or CHAT_ID")
        return False

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=12)
        if r.status_code == 200 and r.json().get("ok"):
            return True
        print(f"Telegram HTML error ({r.status_code}): {r.text}")
    except Exception as e:
        print(f"Telegram request failed: {e}")

    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    try:
        r2 = requests.post(
            url,
            json={"chat_id": CHAT_ID, "text": plain, "disable_web_page_preview": True},
            timeout=12,
        )
        return r2.status_code == 200 and r2.json().get("ok")
    except Exception:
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


def clean_title(raw):
    if not raw:
        return ""
    t = html.unescape(str(raw)).strip()
    t = re.sub(r"^Book\s+Tickets\s+for\s+", "", t, flags=re.IGNORECASE)
    t = re.split(
        r"\s+Movie\s+Showtimes|\s+Tickets|\s*\(\d{4}\)|\s*\|",
        t,
        flags=re.IGNORECASE,
    )[0].strip()
    if t.startswith("ET") or "bookmyshow" in t.lower() or "district" in t.lower():
        return ""
    return t


# ==========================================
# 3. BOOKMYSHOW SCANNER (TLS BYPASS + HTML/JSON)
# ==========================================
def get_bms_movies():
    movies = {}
    try:
        r = browser_get("https://in.bookmyshow.com/explore/movies-hyderabad")
        print(f"[BMS] Explore page HTTP {r.status_code}")
        if r.status_code == 200:
            text = r.text
            for slug, code in re.findall(r"/movies/hyderabad/([a-z0-9-]+)/(ET\d{8})", text, re.IGNORECASE):
                pretty = " ".join(w.capitalize() for w in slug.split("-"))
                movies[code] = pretty
            for m in re.finditer(r'"eventCode"\s*:\s*"(ET\d{8})"[^}]{0,350}?"title"\s*:\s*"([^"]+)"', text):
                c, title = m.group(1), clean_title(m.group(2))
                if title:
                    movies[c] = title
            for code in re.findall(r"ET\d{8}", text):
                movies.setdefault(code, "")
    except Exception as e:
        print(f"[BMS] Explore error: {e}")
    return movies


def format_bms_seat_info(show):
    status_map = {"1": "Available", "2": "Fast Filling", "3": "Almost Full", "0": "Sold Out"}
    raw_st = str(show.get("availabilityStatus") or show.get("status") or "").strip()
    st_label = status_map.get(raw_st, raw_st if raw_st else "Available")

    cats = show.get("categories") or show.get("seatCategories") or []
    parts = []
    total_avail = 0
    for c in cats:
        if not isinstance(c, dict):
            continue
        cname = str(c.get("categoryName") or c.get("name") or "").strip()
        avail = c.get("availableSeats") or c.get("availSeats")
        price = c.get("price") or c.get("currentPrice")
        price_str = f" ₹{int(float(price))}" if price else ""
        if avail is not None:
            try:
                ai = int(avail)
                total_avail += ai
                parts.append(f"{cname}{price_str}: {ai} left" if cname else f"{ai} left")
            except (ValueError, TypeError):
                if price_str:
                    parts.append(f"{cname}{price_str}")
        elif price_str:
            parts.append(f"{cname}{price_str}")

    if parts:
        avail_prefix = f"{total_avail} seats | " if total_avail > 0 else ""
        return f"[{st_label} — {avail_prefix}{', '.join(parts)}]"
    return f"[{st_label}]"


def scan_bms_movie(event_code, initial_title, state):
    title = clean_title(initial_title) or clean_title(state["bms_titles"].get(event_code, "")) or event_code
    new_shows = []
    dates = [(datetime.now() + timedelta(days=i)).strftime("%Y%m%d") for i in range(4)]

    for idx, date_str in enumerate(dates):
        api_url = (
            f"https://in.bookmyshow.com/api/movies-data/showtimes-by-event"
            f"?appCode=WEB&appVersion=1.0&language=en&eventCode={event_code}"
            f"&regionCode=HYD&subRegionCode=HYD&bmsId=1.0&dateCode={date_str}"
        )
        api_hdrs = {
            "Accept": "application/json, text/plain, */*",
            "x-app-code": "WEB",
            "x-platform": "WEB",
            "x-platform-code": "DESKTOP-WEB",
            "x-region-code": "HYD",
            "x-region-slug": "hyderabad",
        }
        try:
            r = browser_get(api_url, extra_headers=api_hdrs, timeout=12)
            if r.status_code != 200:
                if idx == 0:
                    print(f"[BMS] {event_code} showtimes HTTP {r.status_code}")
                break
            data = r.json()
        except Exception:
            break

        if title.startswith("ET"):
            m_title = (
                data.get("pageDetails", {}).get("eventTitle")
                or data.get("data", {}).get("eventTitle")
                or data.get("meta", {}).get("title")
            )
            cleaned = clean_title(m_title)
            if cleaned:
                title = cleaned
                state["bms_titles"][event_code] = title

        try:
            pretty_date = datetime.strptime(date_str, "%Y%m%d").strftime("%d %b")
        except Exception:
            pretty_date = date_str

        show_details = data.get("ShowDetails") or data.get("data", {}).get("ShowDetails") or []
        for block in show_details:
            for venue in block.get("Venues") or []:
                v_name = str(venue.get("VenueName") or venue.get("venueName") or "").strip()
                if not v_name or not matches_target_theatre(v_name):
                    continue
                for show in venue.get("ShowTimes") or venue.get("showtimes") or []:
                    s_time = str(show.get("ShowTimeDisplay") or show.get("showTime") or "").strip()
                    if not s_time:
                        continue
                    seat_txt = format_bms_seat_info(show)
                    if "[Sold Out]" in seat_txt:
                        continue
                    key = f"{event_code}|{v_name}|{date_str}|{s_time}"
                    if key not in state["bms_shows"]:
                        state["bms_shows"][key] = True
                        new_shows.append((v_name, s_time, pretty_date, seat_txt))

    if title.startswith("ET"):
        try:
            page = browser_get(f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{event_code}", timeout=10)
            m = re.search(r"<title>(.*?)</title>", page.text, re.IGNORECASE | re.DOTALL)
            if m:
                cleaned = clean_title(m.group(1))
                if cleaned:
                    title = cleaned
                    state["bms_titles"][event_code] = title
        except Exception:
            pass

    return title, new_shows


# ==========================================
# 4. ZOMATO DISTRICT SCANNER (NEXT_DATA SCRAPER)
# ==========================================
def scan_district(state):
    alerts_by_movie = {}
    try:
        r = browser_get("https://www.district.in/movies/hyderabad", timeout=15)
        print(f"[DISTRICT] Hyderabad page HTTP {r.status_code}")
        if r.status_code != 200:
            return alerts_by_movie

        movie_links = set(re.findall(r'href="(/movies/[^"]+-movie-tickets-in-hyderabad-[A-Z0-9]+)"', r.text))
        print(f"[DISTRICT] Found {len(movie_links)} movie page(s)")

        for path in list(movie_links)[:25]:
            full_url = f"https://www.district.in{path}"
            mr = browser_get(full_url, timeout=12)
            if mr.status_code != 200:
                continue

            nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', mr.text, re.DOTALL)
            if not nd:
                continue
            try:
                ndata = json.loads(nd.group(1))
            except Exception:
                continue

            raw_json = json.dumps(ndata)
            t_match = re.search(r'"movieName"\s*:\s*"([^"]+)"', raw_json) or re.search(
                r"<title>(.*?)</title>", mr.text, re.IGNORECASE
            )
            movie_title = clean_title(t_match.group(1)) if t_match else path.split("/")[-1]

            def walk_district(obj):
                if isinstance(obj, dict):
                    cname = obj.get("cinemaName") or obj.get("name")
                    shows = obj.get("shows") or obj.get("sessions")
                    if isinstance(cname, str) and isinstance(shows, list) and matches_target_theatre(cname):
                        for s in shows:
                            if not isinstance(s, dict):
                                continue
                            stime = str(s.get("showTime") or s.get("time") or s.get("displayTime") or "").strip()
                            sdate = str(s.get("showDate") or s.get("date") or "").strip()
                            avail = s.get("availableSeats") or s.get("availSeats")
                            price = s.get("minPrice") or s.get("price")
                            p_txt = f" | From ₹{price}" if price else ""
                            a_txt = f"{avail} seats left" if avail is not None else "Available"
                            seat_info = f"[{a_txt}{p_txt}]"
                            skey = f"{path}|{cname}|{sdate}|{stime}"
                            if stime and skey not in state["district_shows"]:
                                state["district_shows"][skey] = True
                                alerts_by_movie.setdefault(movie_title, []).append(
                                    (cname, stime, sdate, seat_info, full_url)
                                )
                    for v in obj.values():
                        walk_district(v)
                elif isinstance(obj, list):
                    for item in obj:
                        walk_district(item)

            walk_district(ndata)
    except Exception as e:
        print(f"[DISTRICT] Scan error: {e}")

    return alerts_by_movie


# ==========================================
# 5. MAIN EXECUTION
# ==========================================
def run_scan_cycle(state):
    now_str = datetime.now().strftime("%H:%M:%S")
    bms_movies = get_bms_movies()
    print(f"[{now_str}] Scanning {len(bms_movies)} BMS movie(s) + District across Hyderabad...")

    for code, disc_title in bms_movies.items():
        movie_title, new_shows = scan_bms_movie(code, disc_title, state)
        if new_shows:
            booking_url = f"https://in.bookmyshow.com/movies/hyderabad/buytickets/{code}"
            lines = [
                f"🎬 <b>Movie:</b> {html.escape(movie_title)}",
                "📍 <b>Platform:</b> BookMyShow (Hyderabad)",
                "",
            ]
            for v_name, s_time, d_label, seat_txt in new_shows[:15]:
                lines.append(
                    f"🏛 <b>{html.escape(v_name)}</b>\n"
                    f"   🕒 {html.escape(s_time)} ({html.escape(d_label)}) — {html.escape(seat_txt)}"
                )
            if len(new_shows) > 15:
                lines.append(f"...and {len(new_shows) - 15} more show(s).")
            lines.append(f"\n👉 <a href=\"{booking_url}\">Book on BookMyShow</a>")

            if send_telegram("\n".join(lines)):
                print(f"🚨 [BMS] Alert sent for {movie_title} ({len(new_shows)} shows)")

    district_alerts = scan_district(state)
    for movie_title, new_shows in district_alerts.items():
        book_link = new_shows[0][4]
        lines = [
            f"🎬 <b>Movie:</b> {html.escape(movie_title)}",
            "📍 <b>Platform:</b> Zomato District (Hyderabad)",
            "",
        ]
        for v_name, s_time, d_label, seat_txt, _ in new_shows[:15]:
            lines.append(
                f"🏛 <b>{html.escape(v_name)}</b>\n"
                f"   🕒 {html.escape(s_time)} ({html.escape(d_label)}) — {html.escape(seat_txt)}"
            )
        lines.append(f"\n👉 <a href=\"{book_link}\">Book on District</a>")
        if send_telegram("\n".join(lines)):
            print(f"🚨 [DISTRICT] Alert sent for {movie_title} ({len(new_shows)} shows)")

    save_state(state)


def main():
    state = load_state()
    if RUN_ONCE_MODE:
        print(f"☁️ Running GitHub Actions cloud scan (curl_cffi={HAS_CFFI})...")
        run_scan_cycle(state)
        print("✅ Cloud scan complete.")
        return

    print(f"🚀 Running locally (curl_cffi={HAS_CFFI})...")
    while True:
        try:
            run_scan_cycle(state)
        except Exception as e:
            print(f"Loop error: {e}")
        time.sleep(CHECK_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
