import csv
import io
import importlib
import json
import os
import re
import secrets
import asyncio
import random
import math
from collections import defaultdict
from difflib import SequenceMatcher
import subprocess
import tempfile
import textwrap
import threading
import uuid
import wave
from urllib.parse import urlparse, urlsplit
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    send_from_directory,
    url_for,
    Response,
)
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import logic
try:
    OAuth = importlib.import_module("authlib.integrations.flask_client").OAuth
except Exception:
    OAuth = None

try:
    imageio = importlib.import_module("imageio.v2")
except Exception:
    imageio = None
try:
    imageio_ffmpeg = importlib.import_module("imageio_ffmpeg")
except Exception:
    imageio_ffmpeg = None
try:
    np = importlib.import_module("numpy")
except Exception:
    np = None
try:
    Image = importlib.import_module("PIL.Image")
    ImageDraw = importlib.import_module("PIL.ImageDraw")
    ImageFont = importlib.import_module("PIL.ImageFont")
    ImageFilter = importlib.import_module("PIL.ImageFilter")
except Exception:
    Image = None
    ImageDraw = None
    ImageFont = None
    ImageFilter = None

try:
    pyttsx3 = importlib.import_module("pyttsx3")
except Exception:
    pyttsx3 = None

try:
    edge_tts = importlib.import_module("edge_tts")
except Exception:
    edge_tts = None

try:
    gtts_mod = importlib.import_module("gtts")
except Exception:
    gtts_mod = None

try:
    obsws_mod = importlib.import_module("obsws_python")
except Exception:
    obsws_mod = None
try:
    cv2 = importlib.import_module("cv2")
except Exception:
    cv2 = None
try:
    pytesseract = importlib.import_module("pytesseract")
except Exception:
    pytesseract = None

if pytesseract is not None:
    try:
        tesseract_candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Tesseract-OCR" / "tesseract.exe"),
        ]
        for _tpath in tesseract_candidates:
            if _tpath and Path(_tpath).exists():
                pytesseract.pytesseract.tesseract_cmd = _tpath
                break
    except Exception:
        pass


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
EXPORTS_DIR = BASE_DIR / "exports"
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
PUBLIC_LINKS_PATH = DATA_DIR / "public_links.json"
VOICE_STUDIO_PATH = DATA_DIR / "voice_studio.json"
SPONSOR_PATH = DATA_DIR / "sponsors.json"
METRICS_PATH = DATA_DIR / "metrics.json"
BROADCAST_PATH = DATA_DIR / "broadcast.json"
FAN_HUB_PATH = DATA_DIR / "fan_hub.json"
PUBLIC_PAGE_PATH = DATA_DIR / "public_pages.json"
ORGANIZER_PASSPORT_PATH = DATA_DIR / "organizer_passport.json"
ORGANIZER_LEAGUE_PATH = DATA_DIR / "organizer_league.json"
TEAM_CLUBS_PATH = DATA_DIR / "team_clubs.json"
TEAM_PANELS_PATH = DATA_DIR / "team_panels.json"
TEAM_PANEL_LINKS_PATH = DATA_DIR / "team_panel_links.json"
NOTIFICATIONS_PATH = DATA_DIR / "notifications.json"
RECRUITMENT_BOARD_PATH = DATA_DIR / "recruitment_board.json"
SOCIAL_FEED_PATH = DATA_DIR / "social_feed.json"
DISCOVER_PROFILES_PATH = DATA_DIR / "discover_profiles.json"
USERS_PATH = DATA_DIR / "users.json"
TEMPLATE_MAP_PATH = DATA_DIR / "template_maps.json"
TOURNAMENT_OPS_PATH = DATA_DIR / "tournament_ops.json"
LOBBY_PLAYER_MAP_PATH = DATA_DIR / "lobby_player_map.json"
TOURNAMENT_OWNERS_PATH = DATA_DIR / "tournament_owners.json"
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_GOOGLE_CLIENT_ID = ""
DEFAULT_GOOGLE_CLIENT_SECRET = ""
GOOGLE_CLIENT_ID = (os.environ.get("GOOGLE_CLIENT_ID", DEFAULT_GOOGLE_CLIENT_ID) or "").strip()
GOOGLE_CLIENT_SECRET = (os.environ.get("GOOGLE_CLIENT_SECRET", DEFAULT_GOOGLE_CLIENT_SECRET) or "").strip()
ORGANIZER_EMAILS = {
    e.strip().lower()
    for e in (os.environ.get("FLOWPILOT_ORGANIZER_EMAILS", "") or "").split(",")
    if e.strip()
}

DATA_DIR.mkdir(exist_ok=True)
EXPORTS_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
logic.set_base_dir(str(DATA_DIR))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY", secrets.token_hex(24))
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

oauth = OAuth(app) if OAuth is not None else None
if oauth and GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        client_kwargs={"scope": "openid email profile"},
    )

EXPORT_JOB_LOCK = threading.Lock()
EXPORT_JOBS = {}
EXPORT_TIMINGS = {}


@app.errorhandler(RequestEntityTooLarge)
def handle_file_too_large(_exc):
    flash("Upload failed: file too large (max 25MB).", "error")
    return redirect(request.referrer or url_for("discover"))


@app.context_processor
def inject_auth_state():
    user = _session_user()
    unread = 0
    if user:
        unread = sum(1 for x in _notifications_for_user(user.get("username", "")) if not bool(x.get("read", False)))
    return {
        "auth_user": user,
        "auth_logged_in": bool(user),
        "auth_is_organizer": bool(user and user.get("role") == "organizer"),
        "auth_unread_notifications": unread,
    }


@app.before_request
def require_auth_for_admin_routes():
    path = request.path or ""
    if path.startswith("/static/"):
        return None

    if request.method == "POST":
        auth_post_allowed = (
            path.startswith("/auth/signin")
            or path.startswith("/auth/signup")
            or path.startswith("/auth/google/")
        )
        if not auth_post_allowed and not _is_logged_in():
            flash("Please login first.", "error")
            return redirect(url_for("auth_page", next=_next_from_referrer(path)))

    admin_route = (
        path == "/panel"
        or path.startswith("/organizer/")
        or path.startswith("/tournaments/")
        or path.startswith("/overlay/")
        or path.startswith("/exports/")
        or path.startswith("/me")
    )
    if admin_route and not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next=_safe_next_url(request.full_path.rstrip("?")) or "/"))

    if path.startswith("/tournaments/") and path != "/tournaments/create":
        tournament = _clean_name((request.view_args or {}).get("tournament", ""))
        if tournament and not _can_access_tournament_admin(tournament):
            flash("You can only access your own tournaments.", "error")
            return redirect(url_for("home"))
    return None

VOICE_PRESETS = {
    "natural_female": {
        "label": "Natural Female",
        "edge_voice": "en-IN-NeerjaNeural",
        "edge_rate": "+0%",
        "edge_pitch": "+0Hz",
        "py_rate": 165,
    },
    "caster_hype": {
        "label": "Caster Hype",
        "edge_voice": "en-US-JennyNeural",
        "edge_rate": "+12%",
        "edge_pitch": "+4Hz",
        "py_rate": 182,
    },
    "calm_recap": {
        "label": "Calm Recap",
        "edge_voice": "en-GB-SoniaNeural",
        "edge_rate": "-8%",
        "edge_pitch": "-2Hz",
        "py_rate": 152,
    },
}


def _clean_name(value: str) -> str:
    return (value or "").strip()


def _safe_next_url(raw: str) -> str:
    nxt = _clean_name(raw)
    if not nxt.startswith("/") or nxt.startswith("//"):
        return ""
    return nxt


def _next_from_referrer(default_path: str = "/discover") -> str:
    ref = _clean_name(request.referrer)
    if ref:
        try:
            parsed = urlsplit(ref)
            candidate = f"{parsed.path or ''}{('?' + parsed.query) if parsed.query else ''}"
            safe = _safe_next_url(candidate)
            if safe:
                return safe
        except Exception:
            pass
    safe_default = _safe_next_url(default_path)
    return safe_default or "/discover"


def _is_mobile_client() -> bool:
    force = _clean_name(request.args.get("view", "")).lower()
    if force == "mobile":
        return True
    if force == "desktop":
        return False
    ua = (request.headers.get("User-Agent", "") or "").lower()
    mobile_tokens = ("iphone", "android", "mobile", "ipad", "ipod", "windows phone")
    return any(tok in ua for tok in mobile_tokens)


def _session_user():
    username = _clean_name(session.get("auth_user", ""))
    role = _clean_name(session.get("auth_role", "")).lower()
    if not username:
        return None
    if role not in ("organizer", "player"):
        role = "player"
    return {"username": username, "role": role}


def _is_logged_in():
    return _session_user() is not None


def _is_organizer():
    user = _session_user()
    return bool(user and user.get("role") == "organizer")


def _load_users_db():
    data = _load_json_file(USERS_PATH, {"users": []})
    if not isinstance(data, dict):
        return {"users": []}
    users = data.get("users", [])
    if not isinstance(users, list):
        users = []
    clean = []
    for u in users:
        if not isinstance(u, dict):
            continue
        username = _clean_name(u.get("username", ""))[:40]
        password_hash = _clean_name(u.get("password_hash", ""))
        role = _clean_name(u.get("role", "player")).lower()
        if not username or not password_hash:
            continue
        if role not in ("organizer", "player"):
            role = "player"
        clean.append(
            {
                "username": username,
                "password_hash": password_hash,
                "role": role,
                "created_at": _clean_name(u.get("created_at", "")),
            }
        )
    return {"users": clean}


def _save_users_db(data: dict):
    _save_json_file(USERS_PATH, data or {"users": []})


def _find_user(username: str):
    key = _clean_name(username).lower()
    if not key:
        return None
    db = _load_users_db()
    for u in db.get("users", []):
        if str(u.get("username", "")).lower() == key:
            return u
    return None


def _google_client():
    if not oauth:
        return None
    try:
        return oauth.create_client("google")
    except Exception:
        return None


def _google_ready():
    return _google_client() is not None


def _parse_team_lines(raw: str):
    teams = []
    seen = set()
    for line in re.split(r"[\n,;]+", raw or ""):
        name = _clean_name(line)
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        teams.append(name)
    return teams


def _parse_match_updates(tournament: str, raw: str):
    teams = logic.load_teams(tournament) or []
    if not teams:
        return None, "Tournament has no teams"

    team_index = {row[0].strip().lower(): i for i, row in enumerate(teams)}
    updates = []
    used = set()

    for line_no, line in enumerate((raw or "").splitlines(), start=1):
        chunk = line.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in re.split(r"[,\t|;]+", chunk) if p.strip()]
        if len(parts) != 3:
            return None, f"Line {line_no}: use Team,Placement,Kills"

        team_name, placement_raw, kills_raw = parts
        idx = team_index.get(team_name.lower())
        if idx is None:
            return None, f"Line {line_no}: unknown team '{team_name}'"
        if idx in used:
            return None, f"Line {line_no}: duplicate team '{team_name}'"

        try:
            placement = int(placement_raw)
            kills = int(kills_raw)
        except ValueError:
            return None, f"Line {line_no}: placement and kills must be integers"
        if placement < 1 or kills < 0:
            return None, f"Line {line_no}: invalid placement or kills"

        updates.append((idx, placement, kills))
        used.add(idx)

    if not updates:
        return None, "No valid rows provided"
    return updates, None


def _ocr_libs_ready():
    return bool(cv2 is not None and pytesseract is not None and np is not None)


def _normalize_text_for_match(value: str):
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _build_team_match_index(tournament: str):
    teams = logic.load_teams(tournament) or []
    out = []
    for row in teams:
        team = _clean_name(str(row[0]))
        if not team:
            continue
        words = [w for w in re.split(r"[^A-Za-z0-9]+", team) if w]
        first = words[0].lower() if words else ""
        acronym = "".join(w[0] for w in words if w)[:6].lower()
        out.append(
            {
                "team": team,
                "norm": _normalize_text_for_match(team),
                "first": first,
                "acronym": acronym,
            }
        )
    return out


def _match_team_from_row_text(row_text: str, team_index: list, used_team_keys: set, alias_map: dict | None = None):
    clean = _normalize_text_for_match(row_text)
    low = (row_text or "").lower()
    alias_scores = {}
    for alias_norm, team_name in (alias_map or {}).items():
        if alias_norm and alias_norm in clean:
            alias_scores[team_name] = max(alias_scores.get(team_name, 0), 10 + min(6, len(alias_norm) // 2))
    best = ("", 0)
    for rec in team_index:
        team = rec["team"]
        key = team.lower()
        if key in used_team_keys:
            continue
        score = 0
        if rec["norm"] and rec["norm"] in clean:
            score += 6
        if rec["first"] and re.search(rf"(^|[^a-z0-9]){re.escape(rec['first'])}([^a-z0-9]|$)", low):
            score += 5
        if rec["acronym"] and rec["acronym"] in clean:
            score += 4
        if team.lower() in low:
            score += 8
        score += int(alias_scores.get(team, 0))
        if score > best[1]:
            best = (team, score)
    return best[0] if best[1] >= 4 else ""


def _extract_match_updates_from_ocr_image(tournament: str, img_bgr, alias_map: dict | None = None):
    team_index = _build_team_match_index(tournament)
    if not team_index:
        return []
    team_count = len(team_index)
    h, w = img_bgr.shape[:2]

    # Two OCR passes improve noisy HUD screenshots.
    def _collect_rows(img_src, x_off=0, y_off=0):
        rows = []
        gray = cv2.cvtColor(img_src, cv2.COLOR_BGR2GRAY)
        proc1 = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 35, 11)
        proc2 = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        for proc in (proc1, proc2):
            try:
                d = pytesseract.image_to_data(proc, config="--oem 3 --psm 6", output_type=pytesseract.Output.DICT)
                n = len(d.get("text", []) or [])
                for i in range(n):
                    txt = _clean_name(str(d["text"][i]))
                    if not txt:
                        continue
                    try:
                        conf = float(d["conf"][i])
                    except Exception:
                        conf = -1.0
                    if conf < 20:
                        continue
                    x = int(d["left"][i]) + x_off
                    y = int(d["top"][i]) + y_off
                    ww = int(d["width"][i])
                    hh = int(d["height"][i])
                    rows.append({"text": txt, "x": x, "y": y, "w": ww, "h": hh, "cx": x + ww // 2, "cy": y + hh // 2})
            except Exception:
                continue
        return rows

    data_rows = _collect_rows(img_bgr, 0, 0)
    # Focus ROI where scoreboard usually appears in battle royale result screens.
    y0 = int(h * 0.12)
    y1 = int(h * 0.92)
    x0 = int(w * 0.08)
    x1 = int(w * 0.92)
    if y1 > y0 and x1 > x0:
        roi = img_bgr[y0:y1, x0:x1]
        data_rows.extend(_collect_rows(roi, x0, y0))

    if not data_rows:
        return []

    # Rank anchors: left-side numeric labels (1..team_count)
    rank_items = []
    for r in data_rows:
        m = re.fullmatch(r"\d{1,2}", r["text"])
        if not m:
            continue
        val = int(r["text"])
        if val < 1 or val > team_count:
            continue
        if r["cx"] > int(w * 0.45):
            continue
        rank_items.append({"rank": val, "cy": r["cy"], "cx": r["cx"]})
    if not rank_items:
        return []

    # Deduplicate same rank by nearest-to-left item.
    rank_map = {}
    for it in sorted(rank_items, key=lambda z: (z["rank"], z["cx"])):
        if it["rank"] not in rank_map:
            rank_map[it["rank"]] = it
    anchors = sorted(rank_map.values(), key=lambda z: z["cy"])
    if not anchors:
        return []

    picks = []
    used = set()
    for i, a in enumerate(anchors):
        y0 = 0 if i == 0 else (anchors[i - 1]["cy"] + a["cy"]) // 2
        y1 = h if i == len(anchors) - 1 else (a["cy"] + anchors[i + 1]["cy"]) // 2
        band = [r for r in data_rows if y0 <= r["cy"] < y1]
        if not band:
            continue

        # Aggregate likely kills around "eliminations" keyword.
        kills = 0
        elim_words = [b for b in band if "elimin" in b["text"].lower()]
        for ew in elim_words:
            left_nums = []
            for b in band:
                if b["cx"] >= ew["x"]:
                    continue
                if abs(b["cy"] - ew["cy"]) > 26:
                    continue
                if re.fullmatch(r"\d{1,2}", b["text"]):
                    left_nums.append((abs(ew["x"] - b["cx"]), int(b["text"])))
            if left_nums:
                left_nums.sort(key=lambda t: t[0])
                kills += left_nums[0][1]
        if kills <= 0:
            # Fallback: use max small number in row as kill estimate.
            nums = [int(b["text"]) for b in band if re.fullmatch(r"\d{1,2}", b["text"])]
            small = [n for n in nums if 0 <= n <= 30]
            kills = max(small) if small else 0

        row_text = " ".join(b["text"] for b in sorted(band, key=lambda z: (z["cy"], z["cx"])))
        team = _match_team_from_row_text(row_text, team_index, used, alias_map=alias_map)
        if not team:
            continue
        used.add(team.lower())
        picks.append((team, int(a["rank"]), int(kills)))

    picks.sort(key=lambda x: x[1])
    return picks


def _extract_match_updates_from_ocr_text(tournament: str, text: str, alias_map: dict | None = None):
    teams = logic.load_teams(tournament) or []
    if not teams:
        return []
    team_index = _build_team_match_index(tournament)
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]

    picks = []
    used = set()
    fallback_place = 1
    team_count = max(1, len(team_index))

    for line in lines:
        matched = _match_team_from_row_text(line, team_index, used, alias_map=alias_map)
        if not matched:
            continue
        team_key = matched.lower()
        if team_key in used:
            continue
        nums = [int(x) for x in re.findall(r"\d+", line)]
        placement = 0
        kills = 0
        if len(nums) >= 2:
            placement = nums[0]
            kills = nums[1]
        elif len(nums) == 1:
            kills = nums[0]
            placement = fallback_place
        else:
            placement = fallback_place
            kills = 0
        if placement < 1 or placement > team_count:
            placement = fallback_place
        if kills < 0 or kills > 99:
            kills = 0
        picks.append((matched, placement, kills))
        used.add(team_key)
        fallback_place += 1
        if len(picks) >= team_count:
            break
    picks.sort(key=lambda x: x[1])
    return picks


def _leaderboard_with_rank(tournament: str):
    board = logic.get_leaderboard(tournament) or []
    rows = []
    for i, row in enumerate(board, start=1):
        rows.append(
            {
                "rank": i,
                "team": row[0],
                "points": row[1],
                "kills": row[2],
                "matches": row[3],
                "top3": row[4],
            }
        )
    return rows


def _match_context_options(tournament: str):
    ops = _ops_for_tournament(tournament)
    round_lobbies = list((ops.get("roadmap", {}) or {}).get("round_lobbies", []) or [])
    out = []
    for ri, rb in enumerate(round_lobbies):
        round_name = _clean_name(str(rb.get("name", ""))) or f"Round {ri+1}"
        for li, lb in enumerate((rb.get("lobbies", []) or [])):
            lobby_name = _clean_name(str(lb.get("name", ""))) or f"Lobby {li+1}"
            teams = [str(t).strip() for t in (lb.get("teams", []) or []) if str(t).strip()]
            if not teams:
                continue
            cid = f"r{ri+1}l{li+1}"
            out.append(
                {
                    "id": cid,
                    "label": f"{round_name} - {lobby_name}",
                    "teams": teams,
                    "team_keys": {t.lower() for t in teams},
                }
            )
    return out


def _resolve_match_context(tournament: str, context_id: str):
    cid = _clean_name(context_id)
    if not cid:
        return None
    for item in _match_context_options(tournament):
        if str(item.get("id", "")) == cid:
            return item
    return None


def _lobby_detected_session_key(tournament: str, context_id: str):
    return f"lobby_detected::{tournament}::{context_id}"


def _extract_player_names_from_lobby_image(img_bgr, expected_count: int = 0, crop_cfg: dict | None = None):
    if not _ocr_libs_ready():
        return []
    h, w = img_bgr.shape[:2]
    # Fixed crop based on provided reference: only the visible slot-grid area.
    fixed_x = 0.35
    fixed_y = 0.13
    fixed_w = 0.61
    fixed_h = 0.60
    x0, x1 = int(w * fixed_x), int(w * (fixed_x + fixed_w))
    y0, y1 = int(h * fixed_y), int(h * (fixed_y + fixed_h))
    # Move full crop box 20px down without changing its size.
    y_shift = 20
    y0 = min(max(0, y0 + y_shift), max(0, h - 1))
    y1 = min(h, max(y0 + 1, y1 + y_shift))
    if x1 <= x0 or y1 <= y0:
        roi = img_bgr
    else:
        roi = img_bgr[y0:y1, x0:x1]

    if roi.shape[1] < 1600:
        scale = max(1.5, 1600.0 / max(1, roi.shape[1]))
        roi = cv2.resize(roi, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 55, 55)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    proc_a = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 35, 9)
    proc_b = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    proc_c = cv2.bitwise_not(proc_b)

    # Visible FF room list shows 4 full slot cards at a time (2x2).
    cols = 2
    visible_rows = 2

    stop_words = {
        "room", "battle", "casual", "mode", "start", "invite", "friends", "spectator",
        "list", "bermuda", "ammo", "limit", "vehicle", "yes", "team", "free", "fire",
        "esports", "id", "tap", "chat", "notinteam",
    }

    def _clean_candidate(txt: str):
        t = _clean_name(txt)
        if not t:
            return ""
        # Keep most printable characters to preserve stylized gamer names/symbols.
        t = re.sub(r"[\x00-\x1F]+", " ", t)
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) < 2:
            return ""
        low = t.lower().replace(" ", "")
        if low in stop_words:
            return ""
        if re.search(r"(battle|start|room|invite|spectator|casual|bermuda|vehicle|ammo)", low):
            return ""
        if len(re.findall(r"[A-Za-z0-9]", t)) < 2:
            return ""
        if not re.search(r"[A-Za-z]", t):
            return ""
        return t

    def _trim_player_tail(text: str):
        t = _clean_name(text)
        if not t:
            return ""
        # Remove trailing status/check glyphs often rendered at line end.
        t = re.sub(r"\s+[✓✔✅☑️vV]\s*$", "", t)
        # Remove trailing standalone numeric stat token (e.g., kills/score like "444").
        t = re.sub(r"\s+\d{1,3}\s*$", "", t)
        # Remove trailing short lowercase noise token (common OCR artifact, e.g. "ita").
        t = re.sub(r"\s+[a-z]{1,3}\s*$", "", t)
        # Remove trailing symbol+digit artifacts (e.g., "$2", "?7", "#1").
        t = re.sub(r"[\$#?&]+\d{1,2}\s*$", "", t)
        # Remove short lowercase prefix noise before strong uppercase ID (e.g., "eSSASG_...").
        t = re.sub(r"^[a-z]{1,3}(?=[A-Z0-9]{2,})", "", t)

        # If line contains noisy text around TAG_NAME, pull strongest core id candidate.
        core_candidates = []
        compact = t.strip()
        for i in range(len(compact)):
            sub = compact[i:]
            m = re.match(r"([A-Z0-9]{2,6}_[A-Za-z0-9]{2,24})", sub)
            if not m:
                continue
            cand = m.group(1)
            tag = cand.split("_", 1)[0]
            score = len(cand)
            if 2 <= len(tag) <= 4:
                score += 6
            if re.search(r"\d", tag):
                score += 2
            core_candidates.append((score, cand))
        if core_candidates:
            core_candidates.sort(key=lambda z: z[0], reverse=True)
            t = core_candidates[0][1]

        # Remove trailing symbol-only tail while preserving internal symbols.
        t = re.sub(r"[\s\W_]+$", "", t)
        return _clean_candidate(t)

    def _extract_slot_players(slot_img):
        line_candidates = []
        for psm in (6, 11):
            try:
                d = pytesseract.image_to_data(
                    slot_img,
                    config=f"--oem 3 --psm {psm}",
                    output_type=pytesseract.Output.DICT,
                )
            except Exception:
                d = None
            if d:
                line_groups = defaultdict(list)
                n = len(d.get("text", []) or [])
                for i in range(n):
                    raw = _clean_candidate(str(d["text"][i]))
                    if not raw:
                        continue
                    try:
                        conf = float(d["conf"][i])
                    except Exception:
                        conf = -1.0
                    if conf < 10:
                        continue
                    x = int(d.get("left", [0])[i])
                    y = int(d.get("top", [0])[i])
                    line_num = int(d.get("line_num", [0])[i]) if d.get("line_num") else 0
                    key = (line_num, max(0, y // 6))
                    line_groups[key].append((x, y, raw, conf))

                for _, items in line_groups.items():
                    items.sort(key=lambda z: z[0])
                    text = _clean_candidate(" ".join(x[2] for x in items))
                    if not text:
                        continue
                    # Skip isolated slot-number line.
                    if re.fullmatch(r"\d{1,2}", text):
                        continue
                    conf_avg = sum(float(x[3]) for x in items) / max(1, len(items))
                    y_avg = sum(float(x[1]) for x in items) / max(1, len(items))
                    score = conf_avg + min(20.0, len(text))
                    if re.search(r"[A-Za-z]", text):
                        score += 10.0
                    line_candidates.append((y_avg, score, text))

            try:
                raw_line = pytesseract.image_to_string(slot_img, config=f"--oem 3 --psm {psm}")
            except Exception:
                raw_line = ""
            for ln in (raw_line or "").splitlines():
                text = _clean_candidate(ln)
                if not text:
                    continue
                if re.fullmatch(r"\d{1,2}", text):
                    continue
                score = 18.0 + min(18.0, len(text))
                if re.search(r"[A-Za-z]", text):
                    score += 8.0
                line_candidates.append((10_000.0, score, text))

        if not line_candidates:
            return ""

        # Deduplicate by normalized line and keep strongest.
        best_by_norm = {}
        for yv, sc, tx in line_candidates:
            nn = _normalize_text_for_match(tx)
            if not nn:
                continue
            prev = best_by_norm.get(nn)
            if prev is None or sc > prev[1]:
                best_by_norm[nn] = (yv, sc, tx)

        rows = list(best_by_norm.values())
        rows.sort(key=lambda z: (z[0], -z[1]))

        def _canon_for_dedupe(val: str):
            # OCR often confuses these pairs in gamer tags.
            s = (val or "").lower()
            s = s.replace("s", "5").replace("o", "0").replace("i", "1").replace("l", "1")
            return re.sub(r"[^a-z0-9]+", "", s)

        # Secondary dedupe for near-identical OCR variants:
        # e.g. BOBY_KING_56 vs BOBY_KING_5S6.
        compact_rows = []
        for yv, sc, tx in rows:
            keep = True
            tx_norm = _normalize_text_for_match(tx)
            tx_can = _canon_for_dedupe(tx)
            for j, (ey, es, et) in enumerate(compact_rows):
                et_norm = _normalize_text_for_match(et)
                et_can = _canon_for_dedupe(et)
                if tx_can and et_can and tx_can == et_can:
                    if sc > es:
                        compact_rows[j] = (yv, sc, tx)
                    keep = False
                    break
                sim = SequenceMatcher(None, tx_norm, et_norm).ratio() if tx_norm and et_norm else 0.0
                if sim >= 0.95:
                    if sc > es:
                        compact_rows[j] = (yv, sc, tx)
                    keep = False
                    break
            if keep:
                compact_rows.append((yv, sc, tx))

        # Merge near-duplicates that appear at almost the same vertical line.
        rows = sorted(compact_rows, key=lambda z: (z[0], -z[1]))
        merged_rows = []
        for yv, sc, tx in rows:
            tx_norm = _normalize_text_for_match(tx)
            merged = False
            for j, (ey, es, et) in enumerate(merged_rows):
                et_norm = _normalize_text_for_match(et)
                if abs(float(yv) - float(ey)) <= 14:
                    sim = SequenceMatcher(None, tx_norm, et_norm).ratio() if tx_norm and et_norm else 0.0
                    # Handles variants like BanKai/BanKar from same OCR line.
                    if sim >= 0.82:
                        if sc > es:
                            merged_rows[j] = (yv, sc, tx)
                        merged = True
                        break
            if not merged:
                merged_rows.append((yv, sc, tx))
        rows = sorted(merged_rows, key=lambda z: (z[0], -z[1]))
        names = []
        for _y, _s, tx in rows:
            # avoid obvious noise rows
            if len(re.findall(r"[A-Za-z]", tx)) < 2:
                continue
            tx = _trim_player_tail(tx)
            if not tx:
                continue
            names.append(tx)
            if len(names) >= 4:
                break
        return "\n".join(names)

    def _extract_slot_number(slot_img):
        try:
            h2, w2 = slot_img.shape[:2]
            num_roi = slot_img[:, : max(8, int(w2 * 0.16))]
            txt = pytesseract.image_to_string(
                num_roi,
                config="--oem 3 --psm 7 -c tessedit_char_whitelist=0123456789",
            )
        except Exception:
            txt = ""
        m = re.search(r"\b([1-9]|1[0-6])\b", (txt or "").strip())
        if m:
            try:
                return int(m.group(1))
            except Exception:
                return 0
        return 0

    slot_rows = []
    slot_tag = uuid.uuid4().hex[:10]
    variants = [proc_a, proc_b, proc_c]
    for col_idx in range(cols):
        for row_idx in range(visible_rows):
            slot_idx = col_idx * visible_rows + row_idx + 1
            base_h, base_w = proc_a.shape[:2]
            c0 = int(base_w * (0.00 if col_idx == 0 else 0.502))
            c1 = int(base_w * (0.498 if col_idx == 0 else 1.00))
            # Ignore top bar and spectator/footer strip before splitting rows.
            grid_top = int(base_h * 0.09)
            grid_bot = int(base_h * 0.96)
            grid_h = max(1, grid_bot - grid_top)
            slot_h = grid_h / float(visible_rows)
            # Full-slot card crop (slot number + all 4 players), ultra-low trim.
            y_top = int(max(0, grid_top + row_idx * slot_h + slot_h * 0.01))
            y_bot = int(min(base_h, grid_top + (row_idx + 1) * slot_h - slot_h * 0.01))
            if row_idx == 1:
                y_top = min(base_h - 1, y_top + 10)
                y_bot = min(base_h, y_bot + 10)
            x_left = int(c0 + max(0, (c1 - c0) * 0.00))
            x_right = int(c0 + max(1, (c1 - c0) * 0.995))

            preview_rel = ""
            try:
                if y_bot > y_top and x_right > x_left:
                    slot_bgr = roi[y_top:y_bot, x_left:x_right]
                    if slot_bgr is not None and slot_bgr.size > 0:
                        fname = f"lobby_slot_{slot_tag}_{slot_idx}.png"
                        out_path = UPLOAD_DIR / fname
                        cv2.imwrite(str(out_path), slot_bgr)
                        preview_rel = f"uploads/{fname}"
            except Exception:
                preview_rel = ""

            names = []
            slot_num_candidates = []
            for proc in variants:
                if c1 <= c0 or y_bot <= y_top:
                    continue
                col = proc[:, c0:c1]
                cw = col.shape[1]
                sxl = int(max(0, (x_left - c0)))
                sxr = int(min(cw, (x_right - c0)))
                slot_img = col[y_top:y_bot, sxl:sxr]
                if slot_img.size <= 0:
                    continue
                sn = _extract_slot_number(slot_img)
                if sn > 0:
                    slot_num_candidates.append(sn)
                best = _extract_slot_players(slot_img)
                if best:
                    names.append(best)

            # consensus by normalized text
            if names:
                score_map = defaultdict(int)
                best_vis = {}
                for nm in names:
                    nn = _normalize_text_for_match(nm)
                    if not nn:
                        continue
                    score_map[nn] += 1
                    if nn not in best_vis or len(nm) > len(best_vis[nn]):
                        best_vis[nn] = nm
                if score_map:
                    picked_norm = sorted(score_map.items(), key=lambda kv: (-kv[1], -len(kv[0])))[0][0]
                    picked = best_vis.get(picked_norm, "")
                else:
                    picked = names[0]
            else:
                picked = ""
            slot_num = slot_idx
            if slot_num_candidates:
                slot_num = sorted(slot_num_candidates)[0]

            slot_rows.append({"slot": slot_num, "alias": picked, "preview_path": preview_rel})

    # Trim random symbol-heavy aliases and hard-dedupe exact repeats only.
    seen = set()
    out = []
    for row in slot_rows:
        alias = _clean_candidate(str(row.get("alias", "")))
        norm = _normalize_text_for_match(alias)
        if norm and norm in seen:
            alias = ""
            norm = ""
        if norm:
            seen.add(norm)
        out.append(
            {
                "slot": int(row.get("slot", 0) or 0),
                "alias": alias,
                "preview_path": str(row.get("preview_path", "") or ""),
            }
        )

    return out


def _logo_url(path: str):
    path = (path or "").strip()
    if not path:
        return ""
    if path.startswith("uploads/"):
        return url_for("static", filename=path)
    if path.startswith("/static/"):
        return path
    return ""


def _next_or_default(default_url: str):
    nxt = (request.form.get("next") or request.args.get("next") or "").strip()
    if nxt.startswith("/") and not nxt.startswith("//"):
        return nxt
    return default_url


def _builder_session_key(tournament: str):
    return f"match_builder::{tournament}"


def _get_builder_entries(tournament: str):
    return list(session.get(_builder_session_key(tournament), []))


def _set_builder_entries(tournament: str, entries: list):
    session[_builder_session_key(tournament)] = entries
    session.modified = True


def _clear_builder_entries(tournament: str):
    session.pop(_builder_session_key(tournament), None)
    session.modified = True


def _load_public_links():
    if not PUBLIC_LINKS_PATH.exists():
        return {}
    try:
        return json.loads(PUBLIC_LINKS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_public_links(data: dict):
    try:
        PUBLIC_LINKS_PATH.parent.mkdir(parents=True, exist_ok=True)
        PUBLIC_LINKS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_tournament_owners():
    data = _load_json_file(TOURNAMENT_OWNERS_PATH, {})
    if not isinstance(data, dict):
        return {}
    out = {}
    for t_name, owner in data.items():
        key = _clean_name(str(t_name))
        val = _clean_name(str(owner))
        if key and val:
            out[key] = val
    return out


def _save_tournament_owners(data: dict):
    _save_json_file(TOURNAMENT_OWNERS_PATH, data or {})


def _current_username():
    return _clean_name(session.get("auth_user", ""))


def _owner_for_tournament(tournament: str):
    owners = _load_tournament_owners()
    return _clean_name(owners.get(tournament, ""))


def _set_tournament_owner(tournament: str, owner: str):
    t_name = _clean_name(tournament)
    t_owner = _clean_name(owner)
    if not t_name or not t_owner:
        return
    owners = _load_tournament_owners()
    owners[t_name] = t_owner
    _save_tournament_owners(owners)


def _claim_unowned_tournaments(owner: str):
    o = _clean_name(owner)
    if not o:
        return
    owners = _load_tournament_owners()
    changed = False
    for t in logic.list_tournaments():
        key = _clean_name(t)
        if key and not _clean_name(owners.get(key, "")):
            owners[key] = o
            changed = True
    if changed:
        _save_tournament_owners(owners)


def _rename_tournament_owner(old_name: str, new_name: str):
    owners = _load_tournament_owners()
    owner = _clean_name(owners.get(old_name, ""))
    if not owner:
        return
    owners[new_name] = owner
    if old_name != new_name:
        owners.pop(old_name, None)
    _save_tournament_owners(owners)


def _remove_tournament_owner(tournament: str):
    owners = _load_tournament_owners()
    if tournament in owners:
        owners.pop(tournament, None)
        _save_tournament_owners(owners)


def _can_access_tournament_admin(tournament: str):
    owner = _owner_for_tournament(tournament)
    user = _current_username()
    return bool(user and owner and owner.lower() == user.lower())


def _load_json_file(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json_file(path: Path, data):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_ops_all():
    return _load_json_file(TOURNAMENT_OPS_PATH, {})


def _save_ops_all(data: dict):
    _save_json_file(TOURNAMENT_OPS_PATH, data)


def _load_lobby_player_maps_all():
    return _load_json_file(LOBBY_PLAYER_MAP_PATH, {})


def _save_lobby_player_maps_all(data: dict):
    _save_json_file(LOBBY_PLAYER_MAP_PATH, data)


def _player_alias_map_for_context(tournament: str, context_id: str):
    all_data = _load_lobby_player_maps_all()
    t_data = all_data.get(tournament, {}) or {}
    c_data = t_data.get(context_id, {}) or {}
    aliases = dict(c_data.get("aliases", {}) or {})
    out = {}
    for k, v in aliases.items():
        nk = _normalize_text_for_match(str(k))
        tv = _clean_name(str(v))
        if nk and tv:
            out[nk] = tv
    return out


def _save_player_alias_map_for_context(tournament: str, context_id: str, aliases: dict):
    all_data = _load_lobby_player_maps_all()
    t_data = dict(all_data.get(tournament, {}) or {})
    normalized = {}
    for k, v in (aliases or {}).items():
        nk = _normalize_text_for_match(str(k))
        tv = _clean_name(str(v))
        if nk and tv:
            normalized[nk] = tv
    t_data[context_id] = {
        "aliases": normalized,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    all_data[tournament] = t_data
    _save_lobby_player_maps_all(all_data)


def _default_ops_state():
    return {
        "engine": {
            "type": "cs",
            "locked": False,
            "updated_at": "",
        },
        "registrations": [],
        "seeding": {
            "mode": "leaderboard",
            "teams": [],
            "updated_at": "",
        },
        "groups": {
            "count": 0,
            "qualifiers_per_group": 0,
            "items": [],
            "updated_at": "",
        },
        "format": {
            "mode": "group_to_single_elim",
            "best_of": 1,
            "group_count": 4,
            "qualifiers_per_group": 2,
            "playoff_size": 8,
            "updated_at": "",
        },
        "bracket": {
            "size": 0,
            "rounds": [],
            "updated_at": "",
        },
        "map_bracket": {
            "teams_per_map": 16,
            "map_count": 6,
            "source": "seeded",
            "maps": [],
            "updated_at": "",
        },
        "roadmap": {
            "lobby_size": 16,
            "qualifiers_per_lobby": 4,
            "stage_names": [],
            "stages": [],
            "updated_at": "",
        },
        "schedule": {
            "start_at": "",
            "interval_minutes": 40,
            "items": [],
            "updated_at": "",
        },
    }


def _ops_for_tournament(tournament: str):
    all_data = _load_ops_all()
    state = _default_ops_state()
    raw = all_data.get(tournament, {}) or {}
    for key, value in raw.items():
        if isinstance(state.get(key), dict) and isinstance(value, dict):
            merged = dict(state[key])
            merged.update(value)
            state[key] = merged
        else:
            state[key] = value
    return state


def _set_ops_for_tournament(tournament: str, payload: dict):
    all_data = _load_ops_all()
    current = _ops_for_tournament(tournament)
    for key, value in (payload or {}).items():
        if isinstance(current.get(key), dict) and isinstance(value, dict):
            merged = dict(current[key])
            merged.update(value)
            current[key] = merged
        else:
            current[key] = value
    all_data[tournament] = current
    _save_ops_all(all_data)


def _parse_registration_csv(text: str):
    raw = (text or "").strip()
    if not raw:
        return []
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return []
    first_cols = [c.strip().lower() for c in lines[0].split(",")]
    known_cols = {"team", "team_name", "name", "captain", "contact", "phone", "email", "seed", "seed_hint"}
    has_header = any(c in known_cols for c in first_cols)
    rows = []
    if has_header and "," in lines[0]:
        reader = csv.DictReader(io.StringIO(raw))
        for row in reader:
            team = _clean_name(row.get("team") or row.get("team_name") or row.get("name"))
            if not team:
                continue
            rows.append(
                {
                    "team": team,
                    "captain": _clean_name(row.get("captain") or row.get("owner")),
                    "contact": _clean_name(row.get("contact") or row.get("phone") or row.get("email")),
                    "seed_hint": _clean_name(row.get("seed") or row.get("seed_hint")),
                }
            )
    else:
        for ln in lines:
            parts = [p.strip() for p in ln.split(",")]
            team = _clean_name(parts[0] if parts else "")
            if not team:
                continue
            rows.append(
                {
                    "team": team,
                    "captain": _clean_name(parts[1] if len(parts) > 1 else ""),
                    "contact": _clean_name(parts[2] if len(parts) > 2 else ""),
                    "seed_hint": _clean_name(parts[3] if len(parts) > 3 else ""),
                }
            )
    dedup = []
    seen = set()
    for r in rows:
        k = r["team"].lower()
        if k in seen:
            continue
        seen.add(k)
        dedup.append(r)
    return dedup


def _sync_registered_teams_into_tournament(tournament: str, registrations: list):
    teams = logic.load_teams(tournament) or []
    existing = {str(r[0]).strip().lower() for r in teams}
    added = 0
    for r in registrations:
        name = _clean_name((r or {}).get("team"))
        if not name:
            continue
        if name.lower() in existing:
            continue
        ok, _ = logic.add_team(tournament, name)
        if ok:
            existing.add(name.lower())
            added += 1
    return added


def _auto_seed_order(tournament: str, mode: str):
    mode = (mode or "leaderboard").strip().lower()
    registrations = _ops_for_tournament(tournament).get("registrations", []) or []
    reg_teams = [_clean_name(r.get("team")) for r in registrations if _clean_name(r.get("team"))]
    teams = logic.load_teams(tournament) or []
    base_teams = [str(t[0]) for t in teams if str(t[0]).strip()]
    if not base_teams and reg_teams:
        base_teams = list(reg_teams)
    if mode == "leaderboard":
        board = logic.get_leaderboard(tournament) or []
        seeded = [str(r[0]) for r in board if str(r[0]).strip()]
    elif mode == "alphabetical":
        seeded = sorted(base_teams, key=lambda v: v.lower())
    elif mode == "random":
        seeded = list(base_teams)
        random.shuffle(seeded)
    elif mode == "registration_seed":
        seeded = []
        scored = []
        for r in registrations:
            team = _clean_name(r.get("team"))
            if not team:
                continue
            raw = _clean_name(r.get("seed_hint"))
            try:
                seed_no = int(raw)
            except Exception:
                seed_no = 10_000
            scored.append((seed_no, len(scored), team))
        scored.sort(key=lambda x: (x[0], x[1]))
        seeded = [x[2] for x in scored]
        for t in base_teams:
            if t.lower() not in {s.lower() for s in seeded}:
                seeded.append(t)
    else:
        seeded = list(base_teams)
    seen = set()
    out = []
    for team in seeded:
        key = team.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(team)
    return out


def _group_name(idx: int):
    return f"Group {chr(ord('A') + idx)}"


def _distribute_snake(seeded_teams: list, group_count: int):
    group_count = max(1, int(group_count or 1))
    groups = [[] for _ in range(group_count)]
    for i, team in enumerate(seeded_teams):
        row = i // group_count
        col = i % group_count
        target = col if row % 2 == 0 else (group_count - 1 - col)
        groups[target].append(team)
    return [{"name": _group_name(i), "teams": g} for i, g in enumerate(groups)]


def _distribute_by_lobby_size(seeded_teams: list, lobby_size: int):
    teams = [str(t).strip() for t in (seeded_teams or []) if str(t).strip()]
    lobby_size = max(2, min(100, int(lobby_size or 16)))
    lobby_count = max(1, math.ceil(len(teams) / lobby_size))
    lobbies = [[] for _ in range(lobby_count)]
    for i, team in enumerate(teams):
        row = i // lobby_count
        col = i % lobby_count
        target = col if row % 2 == 0 else (lobby_count - 1 - col)
        lobbies[target].append(team)
    return [{"name": f"Lobby {i+1}", "teams": lobbies[i]} for i in range(lobby_count)]


def _default_round_template(index: int, engine_type: str = "cs"):
    if str(engine_type).lower() == "br":
        lobby_size = 16
        qualifiers = 8
    else:
        lobby_size = 8
        qualifiers = 4
    return {
        "name": f"Round {index}",
        "lobby_size": lobby_size,
        "qualifiers": qualifiers,
    }


def _simulate_rounds_flow(seed_teams: list, rounds: list):
    current = [str(t).strip() for t in (seed_teams or []) if str(t).strip()]
    stages = []
    round_lobbies = []
    for idx, rd in enumerate(rounds or [], start=1):
        name = _clean_name((rd or {}).get("name")) or f"Round {idx}"
        try:
            lobby_size = max(2, min(100, int((rd or {}).get("lobby_size", 16))))
        except Exception:
            lobby_size = 16
        try:
            qualifiers = max(1, min(lobby_size, int((rd or {}).get("qualifiers", 4))))
        except Exception:
            qualifiers = 4

        lobbies = _distribute_by_lobby_size(current, lobby_size)
        next_teams = []
        seen = set()
        for lb in lobbies:
            for team in (lb.get("teams", []) or [])[:qualifiers]:
                key = str(team).lower()
                if key in seen:
                    continue
                seen.add(key)
                next_teams.append(team)

        stages.append(
            {
                "index": idx,
                "name": name,
                "start_teams": len(current),
                "lobbies": len(lobbies),
                "lobby_size": lobby_size,
                "qualifiers": qualifiers,
                "next_teams": len(next_teams),
            }
        )
        round_lobbies.append({"index": idx, "name": name, "lobbies": lobbies})
        current = next_teams
        if len(current) <= 1:
            break
    return stages, round_lobbies, current


def _next_pow2(n: int):
    n = max(2, int(n or 2))
    return 1 << (n - 1).bit_length()


def _seed_layout(size: int):
    if size <= 1:
        return [1]
    prev = _seed_layout(size // 2)
    out = []
    for seed in prev:
        out.append(seed)
        out.append(size + 1 - seed)
    return out


def _is_bye_team(name: str):
    return str(name or "").startswith("__BYE__")


def _build_single_elim_bracket(seeded_teams: list, requested_size: int = 0):
    teams = [str(t).strip() for t in (seeded_teams or []) if str(t).strip()]
    if len(teams) < 2:
        return None
    if requested_size and requested_size > 1:
        size = _next_pow2(int(requested_size))
        if size < len(teams):
            size = _next_pow2(len(teams))
    else:
        size = _next_pow2(len(teams))
    size = max(2, min(size, 128))

    filled = list(teams[:size])
    while len(filled) < size:
        filled.append(f"__BYE__{len(filled)+1}")

    seeds = _seed_layout(size)
    team_by_seed = {i + 1: filled[i] for i in range(size)}
    r1_slots = [team_by_seed.get(seed, "") for seed in seeds]

    rounds = []
    match_count = 1
    total_rounds = int(math.log2(size))
    for round_no in range(1, total_rounds + 1):
        bucket = []
        count = size // (2 ** round_no)
        for idx in range(count):
            bucket.append(
                {
                    "id": f"M{match_count}",
                    "round": round_no,
                    "index": idx,
                    "team_a": "",
                    "team_b": "",
                    "winner": "",
                    "status": "pending",
                    "source_a": "",
                    "source_b": "",
                    "next_match_id": "",
                    "next_slot": "",
                }
            )
            match_count += 1
        rounds.append(bucket)

    for i in range(0, len(r1_slots), 2):
        m = rounds[0][i // 2]
        m["team_a"] = r1_slots[i]
        m["team_b"] = r1_slots[i + 1]

    for r in range(len(rounds) - 1):
        curr = rounds[r]
        nxt = rounds[r + 1]
        for i, m in enumerate(curr):
            target = nxt[i // 2]
            slot = "a" if i % 2 == 0 else "b"
            m["next_match_id"] = target["id"]
            m["next_slot"] = slot
            target[f"source_{slot}"] = m["id"]

    bracket = {
        "size": size,
        "rounds": rounds,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    for r in bracket["rounds"]:
        for m in r:
            a = m.get("team_a", "")
            b = m.get("team_b", "")
            if _is_bye_team(a) and _is_bye_team(b):
                m["status"] = "complete"
                m["winner"] = ""
            elif _is_bye_team(a) and b and not _is_bye_team(b):
                _set_bracket_winner(bracket, m["id"], b, auto_mode=True)
            elif _is_bye_team(b) and a and not _is_bye_team(a):
                _set_bracket_winner(bracket, m["id"], a, auto_mode=True)

    return bracket


def _find_bracket_match(bracket: dict, match_id: str):
    for round_matches in (bracket or {}).get("rounds", []):
        for match in round_matches:
            if str(match.get("id")) == str(match_id):
                return match
    return None


def _set_bracket_winner(bracket: dict, match_id: str, winner: str, auto_mode: bool = False):
    match = _find_bracket_match(bracket, match_id)
    if not match:
        return False, "Match not found"
    winner = _clean_name(winner)
    contenders = [str(match.get("team_a", "")).strip(), str(match.get("team_b", "")).strip()]
    if winner not in contenders:
        return False, "Winner must be one of the match teams"
    if _is_bye_team(winner):
        return False, "BYE cannot be selected as winner"

    match["winner"] = winner
    match["status"] = "complete"

    next_id = match.get("next_match_id", "")
    if not next_id:
        bracket["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return True, "Winner saved"

    next_match = _find_bracket_match(bracket, next_id)
    if not next_match:
        bracket["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return True, "Winner saved"

    slot = "team_a" if match.get("next_slot") == "a" else "team_b"
    next_match[slot] = winner

    for candidate in (next_match,):
        a = str(candidate.get("team_a", "")).strip()
        b = str(candidate.get("team_b", "")).strip()
        if _is_bye_team(a) and b and not _is_bye_team(b):
            _set_bracket_winner(bracket, candidate["id"], b, auto_mode=True)
        elif _is_bye_team(b) and a and not _is_bye_team(a):
            _set_bracket_winner(bracket, candidate["id"], a, auto_mode=True)

    bracket["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if auto_mode:
        return True, "Auto-advanced"
    return True, "Winner saved"


def _display_bracket_team(name: str):
    if _is_bye_team(name):
        return "BYE"
    return str(name or "")


def _build_full_map_bracket(seeded_teams: list, teams_per_map: int, map_count: int):
    teams = [str(t).strip() for t in (seeded_teams or []) if str(t).strip()]
    if len(teams) < 2:
        return None

    teams_per_map = int(teams_per_map or 16)
    if teams_per_map not in (12, 16):
        teams_per_map = 16
    map_count = max(1, min(20, int(map_count or 6)))

    lobby_count = max(1, math.ceil(len(teams) / teams_per_map))
    lobbies = [[] for _ in range(lobby_count)]
    for i, team in enumerate(teams):
        row = i // lobby_count
        col = i % lobby_count
        target = col if row % 2 == 0 else (lobby_count - 1 - col)
        lobbies[target].append(team)

    base_lobbies = []
    for i, lobby_teams in enumerate(lobbies, start=1):
        base_lobbies.append(
            {
                "name": f"Lobby {i}",
                "teams": lobby_teams,
            }
        )

    maps = []
    for map_no in range(1, map_count + 1):
        maps.append(
            {
                "map_no": map_no,
                "title": f"Map {map_no}",
                "status": "scheduled",
                "lobbies": base_lobbies,
            }
        )

    return {
        "teams_per_map": teams_per_map,
        "map_count": map_count,
        "source": "seeded",
        "maps": maps,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _load_voice_studio_all():
    return _load_json_file(VOICE_STUDIO_PATH, {})


def _save_voice_studio_all(data: dict):
    _save_json_file(VOICE_STUDIO_PATH, data)


def _voice_studio_for_tournament(tournament: str):
    data = _load_voice_studio_all()
    return data.get(
        tournament,
        {
            "voice_style": "natural_female",
            "segment_styles": {
                "intro": "natural_female",
                "match": "caster_hype",
                "outro": "calm_recap",
            },
            "pronunciations": {},
        },
    )


def _set_voice_studio_for_tournament(tournament: str, payload: dict):
    data = _load_voice_studio_all()
    current = _voice_studio_for_tournament(tournament)
    current.update(payload or {})
    data[tournament] = current
    _save_voice_studio_all(data)


def _load_sponsors_all():
    return _load_json_file(SPONSOR_PATH, {})


def _save_sponsors_all(data: dict):
    _save_json_file(SPONSOR_PATH, data)


def _sponsors_for_tournament(tournament: str):
    all_data = _load_sponsors_all()
    return all_data.get(tournament, [])


def _set_sponsors_for_tournament(tournament: str, sponsors: list):
    all_data = _load_sponsors_all()
    all_data[tournament] = sponsors
    _save_sponsors_all(all_data)


def _load_metrics_all():
    return _load_json_file(METRICS_PATH, {})


def _save_metrics_all(data: dict):
    _save_json_file(METRICS_PATH, data)


def _metrics_for_tournament(tournament: str):
    data = _load_metrics_all()
    return data.get(
        tournament,
        {
            "public_views": 0,
            "broadcast_events": 0,
            "export_jobs_done": 0,
        },
    )


def _inc_metric(tournament: str, key: str, amount: int = 1):
    data = _load_metrics_all()
    item = data.get(
        tournament,
        {
            "public_views": 0,
            "broadcast_events": 0,
            "export_jobs_done": 0,
        },
    )
    item[key] = int(item.get(key, 0) or 0) + int(amount)
    data[tournament] = item
    _save_metrics_all(data)


def _load_broadcast_all():
    return _load_json_file(BROADCAST_PATH, {})


def _save_broadcast_all(data: dict):
    _save_json_file(BROADCAST_PATH, data)


def _broadcast_for_tournament(tournament: str):
    data = _load_broadcast_all()
    return data.get(
        tournament,
        {
            "enabled": False,
            "scene": "Standings",
            "message": "",
            "updated_at": "",
            "obs": {
                "host": "localhost",
                "port": 4455,
                "password": "",
                "start_scene": "Standings",
                "end_scene": "FinalResults",
            },
            "rules": {
                "switch_on_match_finish": True,
                "switch_on_leader_change": True,
            },
            "events": [],
        },
    )


def _set_broadcast_for_tournament(tournament: str, state: dict):
    data = _load_broadcast_all()
    data[tournament] = state
    _save_broadcast_all(data)


def _obs_switch_scene(tournament: str, scene_name: str):
    state = _broadcast_for_tournament(tournament)
    obs = state.get("obs", {}) or {}
    host = str(obs.get("host", "localhost") or "localhost")
    port = int(obs.get("port", 4455) or 4455)
    password = str(obs.get("password", "") or "")
    if obsws_mod is None:
        return False, "obsws_python not installed"
    if not scene_name:
        return False, "Scene name empty"
    try:
        client = obsws_mod.ReqClient(host=host, port=port, password=password, timeout=2)
        client.set_current_program_scene(scene_name)
        return True, "OBS scene switched"
    except Exception as exc:
        return False, f"OBS switch failed: {exc}"


def _broadcast_push_event(tournament: str, event_type: str, scene: str, message: str):
    state = _broadcast_for_tournament(tournament)
    state["scene"] = scene or state.get("scene", "Standings")
    state["message"] = message or ""
    state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    events = list(state.get("events", []))
    events.insert(
        0,
        {
            "time": state["updated_at"],
            "type": event_type,
            "scene": state["scene"],
            "message": state["message"],
        },
    )
    state["events"] = events[:60]
    _set_broadcast_for_tournament(tournament, state)
    _inc_metric(tournament, "broadcast_events", 1)


def _apply_broadcast_automation(tournament: str, match_finished: bool = False, leader_changed: bool = False):
    state = _broadcast_for_tournament(tournament)
    if not bool(state.get("enabled", False)):
        return
    rules = state.get("rules", {}) or {}
    if match_finished and bool(rules.get("switch_on_match_finish", True)):
        ok, note = _obs_switch_scene(tournament, "Standings")
        _broadcast_push_event(tournament, "auto_match_finish", "Standings", note)
    if leader_changed and bool(rules.get("switch_on_leader_change", True)):
        ok, note = _obs_switch_scene(tournament, "Standings")
        _broadcast_push_event(tournament, "auto_leader_change", "Standings", note)


def _load_fan_hub_all():
    return _load_json_file(FAN_HUB_PATH, {})


def _save_fan_hub_all(data: dict):
    _save_json_file(FAN_HUB_PATH, data)


def _fan_hub_for_token(token: str):
    all_data = _load_fan_hub_all()
    return all_data.get(
        token,
        {
            "mvp_votes": {},
            "predictions": {},
            "updated_at": "",
        },
    )


def _set_fan_hub_for_token(token: str, payload: dict):
    all_data = _load_fan_hub_all()
    curr = _fan_hub_for_token(token)
    curr.update(payload or {})
    curr["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    all_data[token] = curr
    _save_fan_hub_all(all_data)


def _load_public_pages_all():
    return _load_json_file(PUBLIC_PAGE_PATH, {})


def _save_public_pages_all(data: dict):
    _save_json_file(PUBLIC_PAGE_PATH, data)


def _public_page_for_tournament(tournament: str):
    data = _load_public_pages_all()
    return data.get(
        tournament,
        {
            "headline": "",
            "intro": "",
            "details": "",
            "special_teams": "",
            "featured_caster": "",
            "discord_link": "",
            "register_link": "",
            "stream_link": "",
            "poster_path": "",
            "show_leaderboard": True,
            "show_matches": True,
            "show_voting": True,
            "show_roadmap": False,
            "roadmap_stages": [],
            "roadmap_updated_at": "",
            "show_exports": False,
            "featured_exports": [],
        },
    )


def _set_public_page_for_tournament(tournament: str, payload: dict):
    data = _load_public_pages_all()
    current = _public_page_for_tournament(tournament)
    current.update(payload or {})
    data[tournament] = current
    _save_public_pages_all(data)


def _segment_style_for_index(tournament: str, seg_idx: int, total: int, fallback_style: str):
    studio = _voice_studio_for_tournament(tournament)
    seg_styles = studio.get("segment_styles", {}) or {}
    if total <= 1:
        key = seg_styles.get("intro", fallback_style)
        return key if key in VOICE_PRESETS else fallback_style
    if seg_idx == 0:
        key = seg_styles.get("intro", fallback_style)
    elif seg_idx == total - 1:
        key = seg_styles.get("outro", fallback_style)
    else:
        key = seg_styles.get("match", fallback_style)
    return key if key in VOICE_PRESETS else fallback_style


def _get_public_token_for_tournament(tournament: str):
    links = _load_public_links()
    for token, name in links.items():
        if str(name) == str(tournament):
            return token
    return ""


def _slugify(value: str):
    base = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return (base[:48] if base else "organizer").strip("-") or "organizer"


def _load_organizer_passport():
    default = {
        "display_name": "Flowpilot Organizer",
        "tagline": "Esports tournament operator",
        "bio": "",
        "slug": "organizer",
        "discord_link": "",
        "contact_email": "",
        "show_only_public": True,
    }
    raw = _load_json_file(ORGANIZER_PASSPORT_PATH, default)
    if not isinstance(raw, dict):
        return default
    merged = dict(default)
    merged.update(raw)
    merged["slug"] = _slugify(str(merged.get("slug", "") or merged.get("display_name", "organizer")))
    return merged


def _save_organizer_passport(data: dict):
    curr = _load_organizer_passport()
    curr.update(data or {})
    curr["slug"] = _slugify(str(curr.get("slug", "") or curr.get("display_name", "organizer")))
    _save_json_file(ORGANIZER_PASSPORT_PATH, curr)


def _organizer_portfolio_rows():
    tournaments = sorted(logic.list_tournaments(), key=str.lower)
    links = _load_public_links()
    metrics_all = _load_metrics_all()
    token_by_tournament = {}
    for token, t_name in links.items():
        if str(t_name) not in token_by_tournament:
            token_by_tournament[str(t_name)] = str(token)

    rows = []
    totals = {
        "tournaments": 0,
        "teams": 0,
        "matches": 0,
        "public_views": 0,
        "exports": 0,
        "broadcast_events": 0,
        "public_links": 0,
    }
    for t in tournaments:
        teams = logic.load_teams(t) or []
        matches = logic.load_matches(t) or []
        metrics = metrics_all.get(t, {}) or {}
        public_token = token_by_tournament.get(t, "")
        rows.append(
            {
                "name": t,
                "team_count": len(teams),
                "match_count": len(matches),
                "public_token": public_token,
                "public_views": int(metrics.get("public_views", 0) or 0),
                "exports": int(metrics.get("export_jobs_done", 0) or 0),
            }
        )
        totals["tournaments"] += 1
        totals["teams"] += len(teams)
        totals["matches"] += len(matches)
        totals["public_views"] += int(metrics.get("public_views", 0) or 0)
        totals["exports"] += int(metrics.get("export_jobs_done", 0) or 0)
        totals["broadcast_events"] += int(metrics.get("broadcast_events", 0) or 0)
        if public_token:
            totals["public_links"] += 1
    return rows, totals


def _top_tournament_rows(limit: int = 12):
    tournaments = sorted(logic.list_tournaments(), key=str.lower)
    links = _load_public_links()
    token_by_tournament = {}
    for token, t_name in links.items():
        if str(t_name) not in token_by_tournament:
            token_by_tournament[str(t_name)] = str(token)
    metrics_all = _load_metrics_all()
    rows = []
    for t in tournaments:
        if logic.tournament_mode(t) == "scrim":
            continue
        teams = logic.load_teams(t) or []
        matches = logic.load_matches(t) or []
        metrics = metrics_all.get(t, {}) or {}
        views = int(metrics.get("public_views", 0) or 0)
        exports = int(metrics.get("export_jobs_done", 0) or 0)
        broadcasts = int(metrics.get("broadcast_events", 0) or 0)
        score = int(len(matches) * 6 + views * 0.08 + exports * 2 + broadcasts * 1.5 + len(teams) * 1.2)
        rows.append(
            {
                "name": t,
                "teams": len(teams),
                "matches": len(matches),
                "views": views,
                "score": score,
                "token": token_by_tournament.get(t, ""),
            }
        )
    rows.sort(key=lambda x: int(x.get("score", 0) or 0), reverse=True)
    for i, row in enumerate(rows, start=1):
        row["rank"] = i
    return rows[: max(1, int(limit or 12))]


def _league_score_components(totals: dict):
    matches = int(totals.get("matches", 0) or 0)
    views = int(totals.get("public_views", 0) or 0)
    exports = int(totals.get("exports", 0) or 0)
    public_links = int(totals.get("public_links", 0) or 0)
    tournaments = max(1, int(totals.get("tournaments", 0) or 0))

    execution = min(100, int(matches * 3.2 + exports * 1.4))
    reach = min(100, int(views / 6))
    consistency = min(100, int((public_links / tournaments) * 100))
    trust = min(100, 55 + int(tournaments * 3))
    final = int(execution * 0.4 + reach * 0.3 + consistency * 0.2 + trust * 0.1)
    if final >= 85:
        tier = "Elite"
    elif final >= 65:
        tier = "Pro"
    else:
        tier = "Rising"
    return {
        "execution": execution,
        "reach": reach,
        "consistency": consistency,
        "trust": trust,
        "final": final,
        "tier": tier,
    }


def _load_organizer_league():
    return _load_json_file(ORGANIZER_LEAGUE_PATH, {})


def _save_organizer_league(data: dict):
    _save_json_file(ORGANIZER_LEAGUE_PATH, data)


def _publish_organizer_to_league():
    passport = _load_organizer_passport()
    _, totals = _organizer_portfolio_rows()
    score = _league_score_components(totals)
    league = _load_organizer_league()
    slug = passport.get("slug", "organizer")
    league[slug] = {
        "slug": slug,
        "display_name": passport.get("display_name", slug),
        "tagline": passport.get("tagline", ""),
        "score": score,
        "totals": totals,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_organizer_league(league)
    return league[slug]


def _league_rows():
    league = _load_organizer_league()
    rows = [dict(v) for v in league.values() if isinstance(v, dict)]
    rows.sort(key=lambda x: int((x.get("score", {}) or {}).get("final", 0) or 0), reverse=True)
    for i, row in enumerate(rows, start=1):
        row["rank"] = i
    return rows


def _load_team_clubs_all():
    return _load_json_file(TEAM_CLUBS_PATH, {})


def _save_team_clubs_all(data: dict):
    _save_json_file(TEAM_CLUBS_PATH, data)


def _team_club_for(tournament: str, team: str):
    all_data = _load_team_clubs_all()
    t_data = all_data.get(tournament, {}) or {}
    return t_data.get(
        team,
        {
            "tagline": "",
            "bio": "",
            "join_link": "",
            "social_link": "",
            "followers": 0,
            "updated_at": "",
        },
    )


def _set_team_club_for(tournament: str, team: str, payload: dict):
    all_data = _load_team_clubs_all()
    t_data = all_data.get(tournament, {}) or {}
    current = _team_club_for(tournament, team)
    current.update(payload or {})
    current["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    t_data[team] = current
    all_data[tournament] = t_data
    _save_team_clubs_all(all_data)


def _load_team_panels_all():
    data = _load_json_file(TEAM_PANELS_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_team_panels_all(data: dict):
    _save_json_file(TEAM_PANELS_PATH, data or {})


def _load_team_panel_links_all():
    data = _load_json_file(TEAM_PANEL_LINKS_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_team_panel_links_all(data: dict):
    _save_json_file(TEAM_PANEL_LINKS_PATH, data or {})


def _load_notifications_all():
    data = _load_json_file(NOTIFICATIONS_PATH, {})
    return data if isinstance(data, dict) else {}


def _save_notifications_all(data: dict):
    _save_json_file(NOTIFICATIONS_PATH, data or {})


def _add_notification(username: str, ntype: str, message: str, link: str = ""):
    user = _clean_name(username)
    if not user:
        return
    data = _load_notifications_all()
    rows = list(data.get(user, []) or [])
    rows.append(
        {
            "id": uuid.uuid4().hex[:12],
            "type": _clean_name(ntype)[:30],
            "message": _clean_name(message)[:300],
            "link": _safe_next_url(link) if link else "",
            "read": False,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    data[user] = rows[-200:]
    _save_notifications_all(data)


def _notifications_for_user(username: str):
    data = _load_notifications_all()
    rows = [dict(x) for x in (data.get(_clean_name(username), []) or []) if isinstance(x, dict)]
    rows.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
    return rows


def _mark_notifications_read(username: str):
    user = _clean_name(username)
    if not user:
        return
    data = _load_notifications_all()
    rows = [dict(x) for x in (data.get(user, []) or []) if isinstance(x, dict)]
    for row in rows:
        row["read"] = True
    data[user] = rows
    _save_notifications_all(data)


def _load_recruitment_board():
    data = _load_json_file(RECRUITMENT_BOARD_PATH, {"posts": []})
    if not isinstance(data, dict):
        return {"posts": []}
    rows = data.get("posts", [])
    if not isinstance(rows, list):
        rows = []
    return {"posts": [dict(x) for x in rows if isinstance(x, dict)]}


def _save_recruitment_board(data: dict):
    _save_json_file(RECRUITMENT_BOARD_PATH, data or {"posts": []})


def _generate_team_code():
    while True:
        code = f"FP-{secrets.token_hex(3).upper()}"
        if not _load_team_panels_all().get(code):
            return code


def _default_team_totals():
    return {
        "tournaments": 0,
        "wins": 0,
        "podiums": 0,
        "points": 0,
        "kills": 0,
        "matches": 0,
        "top3": 0,
    }


def _current_roster_snapshot(roster: list[str], label: str = ""):
    return {
        "label": _clean_name(label) or "Current Roster",
        "players": [x for x in (roster or []) if _clean_name(str(x))],
        "effective_from": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _player_slug(name: str):
    return _slugify(name or "player")


def _clean_player_profiles(rows):
    out = []
    for row in list(rows or []):
        if not isinstance(row, dict):
            continue
        name = _clean_name(str(row.get("name", "")))[:60]
        if not name:
            continue
        out.append(
            {
                "name": name,
                "slug": _player_slug(name),
                "role": _clean_name(str(row.get("role", "")))[:40],
                "bio": _clean_name(str(row.get("bio", "")))[:400],
                "social_link": _clean_name(str(row.get("social_link", "")))[:240],
            }
        )
    return out


def _clean_sponsors(rows):
    out = []
    for row in list(rows or []):
        if not isinstance(row, dict):
            continue
        name = _clean_name(str(row.get("name", "")))[:60]
        if not name:
            continue
        out.append(
            {
                "id": _clean_name(str(row.get("id", ""))) or uuid.uuid4().hex[:10],
                "name": name,
                "link": _clean_name(str(row.get("link", "")))[:240],
                "logo_path": _clean_name(str(row.get("logo_path", ""))),
            }
        )
    return out


def _sync_player_profiles(panel: dict):
    roster = [x for x in (panel.get("roster", []) or []) if _clean_name(str(x))]
    profiles = _clean_player_profiles(panel.get("player_profiles", []))
    by_slug = {str(p.get("slug", "")): dict(p) for p in profiles}
    next_rows = []
    for name in roster:
        slug = _player_slug(name)
        curr = dict(by_slug.get(slug, {}))
        curr["name"] = name
        curr["slug"] = slug
        curr["role"] = _clean_name(str(curr.get("role", "")))[:40]
        curr["bio"] = _clean_name(str(curr.get("bio", "")))[:400]
        curr["social_link"] = _clean_name(str(curr.get("social_link", "")))[:240]
        next_rows.append(curr)
    panel["player_profiles"] = next_rows
    return panel


def _normalize_team_panel(raw: dict | None, code: str = ""):
    data = dict(raw or {})
    roster = data.get("roster", [])
    if not isinstance(roster, list):
        roster = []
    clean_roster = []
    for row in roster:
        val = _clean_name(str(row))[:60]
        if val:
            clean_roster.append(val)
    performances = data.get("performances", [])
    if not isinstance(performances, list):
        performances = []
    pending_requests = data.get("pending_requests", [])
    if not isinstance(pending_requests, list):
        pending_requests = []
    roster_history = data.get("roster_history", [])
    if not isinstance(roster_history, list):
        roster_history = []
    followers = data.get("followers", [])
    if not isinstance(followers, list):
        followers = []
    follow_events = data.get("follow_events", [])
    if not isinstance(follow_events, list):
        follow_events = []
    achievements = data.get("achievements", [])
    if not isinstance(achievements, list):
        achievements = []
    player_profiles = data.get("player_profiles", [])
    sponsors = data.get("sponsors", [])
    totals = dict(_default_team_totals())
    totals.update(dict(data.get("totals", {}) or {}))
    panel = {
        "code": _clean_name(data.get("code", "")) or code,
        "owner": _clean_name(data.get("owner", "")),
        "name": _clean_name(data.get("name", "")),
        "tag": _clean_name(data.get("tag", ""))[:20],
        "bio": _clean_name(data.get("bio", ""))[:600],
        "manager": _clean_name(data.get("manager", ""))[:80],
        "region": _clean_name(data.get("region", ""))[:60],
        "status": _clean_name(data.get("status", ""))[:40] or "active",
        "logo_path": _clean_name(data.get("logo_path", "")),
        "social_link": _clean_name(data.get("social_link", ""))[:240],
        "roster": clean_roster,
        "performances": [dict(x) for x in performances if isinstance(x, dict)],
        "pending_requests": [dict(x) for x in pending_requests if isinstance(x, dict)],
        "roster_history": [dict(x) for x in roster_history if isinstance(x, dict)],
        "followers": [_clean_name(str(x)) for x in followers if _clean_name(str(x))],
        "follow_events": [dict(x) for x in follow_events if isinstance(x, dict)],
        "achievements": [dict(x) for x in achievements if isinstance(x, dict)],
        "player_profiles": _clean_player_profiles(player_profiles),
        "sponsors": _clean_sponsors(sponsors),
        "totals": totals,
        "created_at": _clean_name(data.get("created_at", "")),
        "updated_at": _clean_name(data.get("updated_at", "")),
    }
    return _sync_player_profiles(panel)


def _recalc_team_panel_totals(panel: dict):
    totals = _default_team_totals()
    seen_tournaments = set()
    verified_rows = [dict(x) for x in (panel.get("performances", []) or []) if isinstance(x, dict) and str(x.get("status", "verified")) == "verified"]
    for row in verified_rows:
        tournament = _clean_name(str(row.get("tournament", "")))
        if tournament:
            seen_tournaments.add(tournament.lower())
        placement = int(row.get("placement", 0) or 0)
        totals["points"] += int(row.get("points", 0) or 0)
        totals["kills"] += int(row.get("kills", 0) or 0)
        totals["matches"] += int(row.get("matches", 0) or 0)
        totals["top3"] += int(row.get("top3", 0) or 0)
        if placement == 1:
            totals["wins"] += 1
        if placement and placement <= 3:
            totals["podiums"] += 1
    totals["tournaments"] = len(seen_tournaments)
    panel["totals"] = totals
    panel["achievements"] = _generate_team_achievements(panel, verified_rows)
    return panel


def _generate_team_achievements(panel: dict, verified_rows: list[dict] | None = None):
    rows = verified_rows if verified_rows is not None else [dict(x) for x in (panel.get("performances", []) or []) if isinstance(x, dict) and str(x.get("status", "verified")) == "verified"]
    totals = dict(panel.get("totals", {}) or {})
    badges = []

    def add(title: str, reason: str):
        badges.append({"title": title, "reason": reason})

    if int(totals.get("wins", 0) or 0) >= 1:
        add("Champion", "Won at least one verified tournament")
    if int(totals.get("podiums", 0) or 0) >= 3:
        add("Podium Machine", "Reached 3 or more verified podium finishes")
    if int(totals.get("kills", 0) or 0) >= 100:
        add("High Kill Team", "Crossed 100 verified kills")
    if len(rows) >= 4:
        placements = [int(r.get("placement", 0) or 0) for r in rows if int(r.get("placement", 0) or 0) > 0]
        if placements and (sum(placements) / len(placements)) <= 4:
            add("Most Consistent", "Average verified placement is 4 or better")
    if len(rows) >= 2:
        recent = sorted(rows, key=lambda x: str(x.get("approved_at", x.get("pushed_at", ""))), reverse=True)[:2]
        if len(recent) == 2 and all(int(r.get("placement", 0) or 0) == 1 for r in recent):
            add("Back-to-Back Winner", "Won the last 2 verified events")
    return badges[:6]


def _team_panel_timeline(panel: dict):
    rows = [dict(x) for x in (panel.get("performances", []) or []) if isinstance(x, dict) and str(x.get("status", "verified")) == "verified"]
    rows.sort(key=lambda x: str(x.get("approved_at", x.get("pushed_at", ""))))
    out = []
    for idx, row in enumerate(rows, start=1):
        out.append(
            {
                "x": idx,
                "label": _clean_name(str(row.get("tournament", ""))) or f"Event {idx}",
                "points": int(row.get("points", 0) or 0),
                "kills": int(row.get("kills", 0) or 0),
                "placement": int(row.get("placement", 0) or 0),
            }
        )
    return out


def _team_panel_rank_rows():
    rows = []
    for code, raw in _load_team_panels_all().items():
        panel = _normalize_team_panel(raw, code)
        _recalc_team_panel_totals(panel)
        rows.append(panel)
    rows.sort(
        key=lambda x: (
            int((x.get("totals", {}) or {}).get("wins", 0) or 0),
            int((x.get("totals", {}) or {}).get("points", 0) or 0),
            int((x.get("totals", {}) or {}).get("kills", 0) or 0),
        ),
        reverse=True,
    )
    for idx, row in enumerate(rows, start=1):
        row["rank"] = idx
        row["logo_url"] = _logo_url(row.get("logo_path", ""))
        row["followers_count"] = len({str(x).lower() for x in (row.get("followers", []) or []) if str(x).strip()})
    return rows


def _team_fan_growth(panel: dict):
    events = [dict(x) for x in (panel.get("follow_events", []) or []) if isinstance(x, dict)]
    growth = {"last7": 0, "last30": 0}
    now = datetime.now()
    for row in events:
        ts = _clean_name(str(row.get("time", "")))
        action = _clean_name(str(row.get("action", ""))).lower()
        if action != "follow" or not ts:
            continue
        try:
            dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
        days = (now - dt).days
        if days <= 7:
            growth["last7"] += 1
        if days <= 30:
            growth["last30"] += 1
    return growth


def _team_panel_for_code(code: str):
    key = _clean_name(code).upper()
    if not key:
        return None
    raw = _load_team_panels_all().get(key)
    if not isinstance(raw, dict):
        return None
    panel = _normalize_team_panel(raw, key)
    _recalc_team_panel_totals(panel)
    panel["logo_url"] = _logo_url(panel.get("logo_path", ""))
    return panel


def _save_team_panel(panel: dict):
    norm = _normalize_team_panel(panel, _clean_name(panel.get("code", "")).upper())
    norm["code"] = _clean_name(norm.get("code", "")).upper()
    norm["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not norm.get("created_at"):
        norm["created_at"] = norm["updated_at"]
    if not list(norm.get("roster_history", []) or []):
        norm["roster_history"] = [_current_roster_snapshot(norm.get("roster", []))]
    _recalc_team_panel_totals(norm)
    all_data = _load_team_panels_all()
    all_data[norm["code"]] = norm
    _save_team_panels_all(all_data)
    return norm


def _my_team_panels(owner: str):
    username = _clean_name(owner)
    out = []
    for code, raw in _load_team_panels_all().items():
        panel = _normalize_team_panel(raw, code)
        if panel.get("owner", "").lower() != username.lower():
            continue
        _recalc_team_panel_totals(panel)
        panel["logo_url"] = _logo_url(panel.get("logo_path", ""))
        out.append(panel)
    out.sort(key=lambda x: (x.get("name", ""), x.get("updated_at", "")))
    return out


def _can_manage_team_panel(code: str):
    panel = _team_panel_for_code(code)
    user = _current_username()
    return bool(panel and user and panel.get("owner", "").lower() == user.lower())


def _linked_team_code(tournament: str, team_name: str):
    data = _load_team_panel_links_all()
    t_data = data.get(tournament, {}) or {}
    return _clean_name(str(t_data.get(team_name, ""))).upper()


def _set_linked_team_code(tournament: str, team_name: str, code: str):
    data = _load_team_panel_links_all()
    t_data = data.get(tournament, {}) or {}
    key = _clean_name(team_name)
    val = _clean_name(code).upper()
    if key and val:
        t_data[key] = val
        data[_clean_name(tournament)] = t_data
        _save_team_panel_links_all(data)


def _team_panel_linked_from_tournament(tournament: str, team_name: str):
    code = _linked_team_code(tournament, team_name)
    if not code:
        return None
    return _team_panel_for_code(code)


def _team_code_usages(code: str):
    key = _clean_name(code).upper()
    out = []
    if not key:
        return out
    data = _load_team_panel_links_all()
    for tournament, rows in data.items():
        if not isinstance(rows, dict):
            continue
        for team_name, linked_code in rows.items():
            if _clean_name(str(linked_code)).upper() == key:
                out.append(
                    {
                        "tournament": _clean_name(str(tournament)),
                        "team_name": _clean_name(str(team_name)),
                    }
                )
    return out


def _can_link_code_to_team(code: str, team_name: str):
    panel = _team_panel_for_code(code)
    if not panel:
        return False, "Invalid team code"
    target_slug = _slugify(team_name or "")
    panel_slug = _slugify(panel.get("name", "") or "")
    if panel_slug and target_slug and panel_slug == target_slug:
        return True, ""
    usages = _team_code_usages(code)
    for row in usages:
        if _slugify(row.get("team_name", "")) != target_slug:
            return False, f"This code is already linked to {row.get('team_name', 'another team')}"
    if usages:
        return True, ""
    return False, f"This code belongs to {panel.get('name', 'another team')}. Link the correct team code."


def _push_tournament_team_to_panel(tournament: str, team_name: str, code: str):
    panel = _team_panel_for_code(code)
    if not panel:
        return False, "Invalid team code"
    profile = logic.get_team_profile(tournament, team_name)
    if not profile:
        return False, "Tournament team not found"
    leaderboard = logic.get_leaderboard(tournament) or []
    placement = 0
    for idx, row in enumerate(leaderboard, start=1):
        if str(row[0]) == str(team_name):
            placement = idx
            break
    perf_id = f"{_slugify(tournament)}::{_slugify(team_name)}"
    organizer_name = _owner_for_tournament(tournament) or _current_username()
    organizer_score = {"tier": "-", "final": 0}
    for row in _league_rows():
        if _clean_name(str(row.get("display_name", ""))).lower() == _clean_name(organizer_name).lower():
            organizer_score = dict(row.get("score", {}) or {})
            break
    request_payload = {
        "id": perf_id,
        "tournament": tournament,
        "event_team": team_name,
        "organizer": organizer_name,
        "organizer_score": organizer_score,
        "placement": placement,
        "points": int(profile.get("points", 0) or 0),
        "kills": int(profile.get("kills", 0) or 0),
        "matches": int(profile.get("matches", 0) or 0),
        "top3": int(profile.get("top3", 0) or 0),
        "avg_kills": float(profile.get("avg_kills", 0) or 0),
        "avg_placement": float(profile.get("avg_placement", 0) or 0),
        "roster_snapshot": list(panel.get("roster", []) or []),
        "proof_path": "",
        "status": "pending",
        "pushed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    rows = [dict(x) for x in (panel.get("pending_requests", []) or []) if isinstance(x, dict)]
    replaced = False
    for i, row in enumerate(rows):
        if str(row.get("id", "")) == perf_id:
            request_payload["proof_path"] = _clean_name(str(row.get("proof_path", "")))
            request_payload["status"] = _clean_name(str(row.get("status", "pending"))) or "pending"
            rows[i] = request_payload
            replaced = True
            break
    if not replaced:
        rows.append(request_payload)
    rows.sort(key=lambda x: str(x.get("pushed_at", "")), reverse=True)
    panel["pending_requests"] = rows
    _save_team_panel(panel)
    _set_linked_team_code(tournament, team_name, code)
    _add_notification(
        panel.get("owner", ""),
        "team_push",
        f"{organizer_name} pushed {team_name} performance from {tournament} for approval.",
        f"/teams/{panel.get('code', '')}",
    )
    return True, "Performance sent to team profile for approval"


def _load_template_maps_all():
    return _load_json_file(TEMPLATE_MAP_PATH, {})


def _save_template_maps_all(data: dict):
    _save_json_file(TEMPLATE_MAP_PATH, data)


def _default_leaderboard_map():
    return {
        "show_title": True,
        "title_x": 0.041,
        "title_y": 0.028,
        "subtitle_x": 0.041,
        "subtitle_y": 0.062,
        "team_x": 0.14,
        "matches_x": 0.50,
        "kills_x": 0.64,
        "pos_points_x": 0.755,
        "overall_x": 0.875,
        "slot_top": 0.338,
        "slot_h": 0.048,
        "max_rows": 12,
    }


def _template_map_for_tournament(tournament: str):
    data = _load_template_maps_all()
    curr = data.get(tournament, {}) or {}
    lb = dict(_default_leaderboard_map())
    lb.update(curr.get("leaderboard", {}) or {})
    return {"leaderboard": lb}


def _set_template_map_for_tournament(tournament: str, payload: dict):
    data = _load_template_maps_all()
    curr = _template_map_for_tournament(tournament)
    lb = dict(curr.get("leaderboard", {}))
    lb.update((payload or {}).get("leaderboard", {}) or {})
    data[tournament] = {"leaderboard": lb}
    _save_template_maps_all(data)


def _viewer_name():
    auth_name = _clean_name(session.get("auth_user", ""))
    if auth_name:
        return auth_name
    return _clean_name(session.get("discover_user_name", "")) or "Guest"


def _set_viewer_name(name: str):
    clean = _clean_name(name)[:40]
    if _is_logged_in():
        session["auth_user"] = clean or _clean_name(session.get("auth_user", "")) or "Guest"
    else:
        session["discover_user_name"] = clean or "Guest"
    session.modified = True


def _load_social_feed():
    data = _load_json_file(SOCIAL_FEED_PATH, {"posts": [], "follows": {}})
    if not isinstance(data, dict):
        return {"posts": [], "follows": {}}
    data.setdefault("posts", [])
    data.setdefault("follows", {})
    return data


def _save_social_feed(data: dict):
    _save_json_file(SOCIAL_FEED_PATH, data)


def _load_discover_profiles_all():
    data = _load_json_file(DISCOVER_PROFILES_PATH, {})
    if not isinstance(data, dict):
        return {}
    return data


def _save_discover_profiles_all(data: dict):
    _save_json_file(DISCOVER_PROFILES_PATH, data or {})


def _profile_for_name(name: str):
    display = _clean_name(name) or "Guest"
    key = _creator_slug(display)
    all_profiles = _load_discover_profiles_all()
    curr = all_profiles.get(key, {}) or {}
    return {
        "slug": key,
        "name": _clean_name(curr.get("name", "")) or display,
        "bio": _clean_name(curr.get("bio", "")),
        "avatar_path": _clean_name(curr.get("avatar_path", "")),
        "avatar_url": _logo_url(_clean_name(curr.get("avatar_path", ""))),
        "updated_at": _clean_name(curr.get("updated_at", "")),
    }


def _set_profile_for_name(name: str, payload: dict):
    display = _clean_name(name) or "Guest"
    key = _creator_slug(display)
    all_profiles = _load_discover_profiles_all()
    curr = all_profiles.get(key, {}) or {}
    data = payload or {}
    next_name = _clean_name(data.get("name", "")) if "name" in data else _clean_name(curr.get("name", ""))
    curr["name"] = next_name or display
    if "bio" in data:
        curr["bio"] = _clean_name(data.get("bio", ""))[:300]
    else:
        curr["bio"] = _clean_name(curr.get("bio", ""))[:300]
    if "avatar_path" in data:
        curr["avatar_path"] = _clean_name(data.get("avatar_path", ""))
    else:
        curr["avatar_path"] = _clean_name(curr.get("avatar_path", ""))
    curr["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    all_profiles[key] = curr
    _save_discover_profiles_all(all_profiles)
    return curr


def _profile_for_slug(slug: str):
    key = _clean_name(slug)
    all_profiles = _load_discover_profiles_all()
    curr = all_profiles.get(key, {}) or {}
    return {
        "slug": key,
        "name": _clean_name(curr.get("name", "")),
        "bio": _clean_name(curr.get("bio", "")),
        "avatar_path": _clean_name(curr.get("avatar_path", "")),
        "avatar_url": _logo_url(_clean_name(curr.get("avatar_path", ""))),
        "updated_at": _clean_name(curr.get("updated_at", "")),
    }


def _rename_identity_everywhere(old_name: str, new_name: str):
    old_clean = _clean_name(old_name)
    new_clean = _clean_name(new_name)
    if not old_clean or not new_clean:
        return
    old_slug = _creator_slug(old_clean)
    new_slug = _creator_slug(new_clean)
    old_l = old_clean.lower()
    new_l = new_clean.lower()

    social = _load_social_feed()
    posts = list(social.get("posts", []) or [])
    for p in posts:
        if not isinstance(p, dict):
            continue
        if str(p.get("creator_slug", "")) == old_slug:
            p["creator_slug"] = new_slug
            p["creator_name"] = new_clean
    follows = dict(social.get("follows", {}) or {})
    if old_slug in follows:
        merged = list(follows.get(new_slug, []) or [])
        merged_low = {str(x).lower() for x in merged}
        for u in list(follows.get(old_slug, []) or []):
            if str(u).lower() in merged_low:
                continue
            merged.append(u)
            merged_low.add(str(u).lower())
        follows[new_slug] = merged
        follows.pop(old_slug, None)
    for slug, users in list(follows.items()):
        new_users = []
        seen = set()
        for u in list(users or []):
            val = new_clean if str(u).lower() == old_l else str(u)
            lv = val.lower()
            if lv in seen:
                continue
            seen.add(lv)
            new_users.append(val)
        follows[slug] = new_users
    social["posts"] = posts
    social["follows"] = follows
    _save_social_feed(social)

    profiles = _load_discover_profiles_all()
    old_prof = dict(profiles.get(old_slug, {}) or {})
    new_prof = dict(profiles.get(new_slug, {}) or {})
    merged = {}
    merged.update(old_prof)
    merged.update(new_prof)
    merged["name"] = new_clean
    merged["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    profiles[new_slug] = merged
    if old_slug != new_slug:
        profiles.pop(old_slug, None)
    _save_discover_profiles_all(profiles)


def _creator_slug(name: str):
    return _slugify(name or "creator")


def _creator_followers_count(creator_slug: str):
    data = _load_social_feed()
    follows = data.get("follows", {}) or {}
    users = follows.get(creator_slug, []) or []
    return len(set(str(u) for u in users if str(u).strip()))


def _discover_posts(limit: int = 50):
    data = _load_social_feed()
    posts = list(data.get("posts", []) or [])
    follows = data.get("follows", {}) or {}
    profiles = _load_discover_profiles_all()
    out = []
    for p in posts:
        if not isinstance(p, dict):
            continue
        row = dict(p)
        likes = list(row.get("likes", []) or [])
        saves = list(row.get("saves", []) or [])
        comments = list(row.get("comments", []) or [])
        cslug = str(row.get("creator_slug", "") or "")
        row["likes_count"] = len(likes)
        row["saves_count"] = len(saves)
        row["comments_count"] = len(comments)
        row["followers_count"] = len(set(str(u) for u in (follows.get(cslug, []) or [])))
        row["image_url"] = _logo_url(str(row.get("image_path", "") or ""))
        prof = dict(profiles.get(cslug, {}) or {})
        avatar_path = _clean_name(str(prof.get("avatar_path", "")))
        row["creator_avatar_url"] = _logo_url(avatar_path)
        row["creator_bio"] = _clean_name(str(prof.get("bio", "")))
        out.append(row)
    out.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
    return out[: max(1, int(limit or 50))]


def _current_voice_style_key(tournament: str = ""):
    if tournament:
        studio = _voice_studio_for_tournament(tournament)
        key = str(studio.get("voice_style", "natural_female"))
        if key in VOICE_PRESETS:
            return key
    key = str(session.get("voice_style", "natural_female"))
    return key if key in VOICE_PRESETS else "natural_female"


def _voice_profile_from_key(style_key: str):
    return VOICE_PRESETS.get(style_key, VOICE_PRESETS["natural_female"])


def _record_export_timing(export_type: str, duration_seconds: float):
    if duration_seconds <= 0:
        return
    arr = EXPORT_TIMINGS.setdefault(export_type, [])
    arr.append(float(duration_seconds))
    if len(arr) > 12:
        del arr[:-12]


def _avg_export_timing(export_type: str):
    arr = EXPORT_TIMINGS.get(export_type, [])
    if not arr:
        return 0.0
    return sum(arr) / len(arr)


def _format_eta(seconds: float):
    if not seconds or seconds <= 0:
        return "-"
    s = int(round(seconds))
    m, sec = divmod(s, 60)
    if m <= 0:
        return f"{sec}s"
    return f"{m}m {sec:02d}s"


def _jobs_for_tournament(tournament: str, limit: int = 20):
    now = monotonic()
    with EXPORT_JOB_LOCK:
        jobs = [dict(v) for v in EXPORT_JOBS.values() if v.get("tournament") == tournament]
    jobs.sort(key=lambda j: j.get("created_mono", 0.0), reverse=True)
    out = []
    for j in jobs[:limit]:
        status = j.get("status", "queued")
        eta = "-"
        if status == "queued":
            eta = _format_eta(float(j.get("eta_seconds", 0.0)))
        elif status == "running":
            avg = _avg_export_timing(j.get("export_type", ""))
            if avg > 0:
                eta = _format_eta(max(0.0, avg - (now - float(j.get("started_mono", now)))))
        out.append(
            {
                "job_id": j.get("job_id"),
                "export_type": j.get("export_type"),
                "status": status,
                "note": j.get("note", ""),
                "eta": eta,
                "file": j.get("file", ""),
                "created": j.get("created_at", ""),
            }
        )
    return out


def _queue_position_eta(export_type: str):
    with EXPORT_JOB_LOCK:
        ahead = [j for j in EXPORT_JOBS.values() if j.get("status") in {"queued", "running"}]
    est = _avg_export_timing(export_type) or 45.0
    return len(ahead) * est


def _require_media_libs():
    if not all([Image, ImageDraw, ImageFont, imageio, np]):
        flash("Install media dependencies first: pip install -r requirements.txt", "error")
        return False
    return True


def _timestamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _exports_for_tournament(tournament: str, limit: int = 50):
    prefix = f"{tournament}_".lower()
    files = []
    for p in EXPORTS_DIR.glob("*"):
        if not p.is_file():
            continue
        if p.name.lower().startswith(prefix):
            files.append(p)
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.name for p in files[:limit]]


def _font(size: int, bold: bool = False):
    candidates = ["arialbd.ttf", "segoeuib.ttf"] if bold else ["arial.ttf", "segoeui.ttf"]
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _resolve_local_path(raw_path: str):
    path = (raw_path or "").strip()
    if not path:
        return None
    if path.startswith("/static/"):
        path = path[len("/static/") :]
    elif path.startswith("static/"):
        path = path[len("static/") :]
    if path.startswith("/uploads/"):
        path = f"uploads/{path[len('/uploads/'):]}"
    p = Path(path)
    if p.is_file():
        return p
    rel = BASE_DIR / path
    if rel.is_file():
        return rel
    static_rel = BASE_DIR / "static" / path
    if static_rel.is_file():
        return static_rel
    if path.startswith("uploads/"):
        up = BASE_DIR / "static" / path
        if up.is_file():
            return up
    return None


def _load_background(size, asset_path: str, fallback=(242, 247, 248)):
    bg = Image.new("RGB", size, fallback)
    resolved = _resolve_local_path(asset_path)
    if not resolved:
        return bg
    try:
        src = Image.open(resolved).convert("RGB")
        sw, sh = src.size
        tw, th = size
        if sw > 0 and sh > 0:
            # Use "contain" so uploaded templates are never cropped.
            scale = min(tw / sw, th / sh)
            nw = max(1, int(sw * scale))
            nh = max(1, int(sh * scale))
            src = src.resize((nw, nh), Image.Resampling.LANCZOS)
            left = max(0, (tw - nw) // 2)
            top = max(0, (th - nh) // 2)
            bg.paste(src, (left, top))
            return bg
        else:
            src = src.resize(size, Image.Resampling.LANCZOS)
            bg.paste(src, (0, 0))
            return bg
    except Exception:
        return bg


def _load_team_logo(tournament: str, team_name: str, size=36):
    raw = logic.get_team_logo(tournament, team_name)
    p = _resolve_local_path(raw)
    if not p:
        return None
    try:
        img = Image.open(p).convert("RGBA")
        return img.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:
        return None


def _draw_export_header(draw, title, subtitle, width):
    draw.rectangle((28, 24, width - 28, 128), fill=(15, 64, 75, 220))
    draw.text((44, 40), title, font=_font(40, bold=True), fill=(255, 255, 255))
    draw.text((44, 86), subtitle, font=_font(22), fill=(221, 236, 240))


def _draw_text_stroked(draw, xy, text, font, fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2):
    draw.text(xy, text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def _render_leaderboard_image(tournament: str, rows: list, subtitle: str, size=(1080, 1350)):
    assets = logic.load_assets(tournament)
    bg_path = str(assets.get("leaderboard_bg", "") or "")
    img = _load_background(size, bg_path)
    draw = ImageDraw.Draw(img, "RGBA")
    width, height = size
    custom_mode = bool(bg_path)
    if custom_mode:
        mapper = _template_map_for_tournament(tournament).get("leaderboard", {})
        if bool(mapper.get("show_title", True)):
            title_x = int(width * float(mapper.get("title_x", 0.041)))
            title_y = int(height * float(mapper.get("title_y", 0.028)))
            subtitle_x = int(width * float(mapper.get("subtitle_x", 0.041)))
            subtitle_y = int(height * float(mapper.get("subtitle_y", 0.062)))
            _draw_text_stroked(
                draw,
                (title_x, title_y),
                f"{tournament} Leaderboard",
                font=_font(40, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=3,
            )
            _draw_text_stroked(
                draw,
                (subtitle_x, subtitle_y),
                subtitle,
                font=_font(24),
                fill=(245, 250, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
    else:
        _draw_export_header(draw, f"{tournament} Leaderboard", subtitle, width)

    top = 150
    row_h = 56 if width < 1500 else 48
    columns = [("Rank", 32), ("Team", 130), ("Pts", width - 400), ("Kills", width - 290), ("M", width - 190), ("Top3", width - 110)]

    if custom_mode:
        # Template-aligned mode for custom backgrounds:
        # place only details into slots (no app row boxes/panels).
        mapper = _template_map_for_tournament(tournament).get("leaderboard", {})
        max_rows = max(1, min(30, int(mapper.get("max_rows", 12) or 12)))
        slot_top = int(height * float(mapper.get("slot_top", 0.338)))
        slot_h = int(height * float(mapper.get("slot_h", 0.048)))
        team_x = int(width * float(mapper.get("team_x", 0.14)))
        # Icon order mapping:
        # gamepad = matches, skull = kills, pin = position points, trophy = overall points
        matches_x = int(width * float(mapper.get("matches_x", 0.50)))
        kills_x = int(width * float(mapper.get("kills_x", 0.64)))
        pos_points_x = int(width * float(mapper.get("pos_points_x", 0.755)))
        overall_x = int(width * float(mapper.get("overall_x", 0.875)))
        y = slot_top
        for row in rows[:max_rows]:
            points = int(row.get("points", 0) or 0)
            kills = int(row.get("kills", 0) or 0)
            matches = int(row.get("matches", 0) or 0)
            # Tournament points are placement+kills, so position points = overall - kills.
            pos_points = max(0, points - kills)
            _draw_text_stroked(
                draw,
                (team_x, y + 12),
                str(row["team"]),
                font=_font(23, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            _draw_text_stroked(
                draw,
                (matches_x, y + 12),
                str(matches),
                font=_font(23, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            _draw_text_stroked(
                draw,
                (kills_x, y + 12),
                str(kills),
                font=_font(23),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            _draw_text_stroked(
                draw,
                (pos_points_x, y + 12),
                str(pos_points),
                font=_font(23),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            _draw_text_stroked(
                draw,
                (overall_x, y + 12),
                str(points),
                font=_font(23),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            y += slot_h
        return img
    else:
        draw.rounded_rectangle((24, top, width - 24, top + row_h), radius=12, fill=(18, 90, 102, 230))
        for label, x in columns:
            draw.text((x, top + 14), label, font=_font(22, bold=True), fill=(255, 255, 255))

    y = top + row_h + 8
    for idx, row in enumerate(rows[:20], start=1):
        if y + row_h > height - 20:
            break
        if custom_mode:
            draw.line((24, y + row_h + 2, width - 24, y + row_h + 2), fill=(255, 255, 255, 120), width=1)
            _draw_text_stroked(draw, (32, y + 14), str(row["rank"]), font=_font(24, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
        else:
            fill = (255, 255, 255, 236) if idx % 2 else (238, 245, 247, 236)
            draw.rounded_rectangle((24, y, width - 24, y + row_h), radius=10, fill=fill, outline=(208, 224, 228))
            draw.text((32, y + 14), str(row["rank"]), font=_font(22, bold=True), fill=(20, 38, 45))
        logo = _load_team_logo(tournament, row["team"], size=34)
        text_x = 130
        if logo:
            img.paste(logo, (130, y + 10), logo)
            text_x = 172
        if custom_mode:
            _draw_text_stroked(draw, (text_x, y + 14), row["team"], font=_font(24, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
            _draw_text_stroked(draw, (width - 400, y + 14), str(row["points"]), font=_font(24, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
            _draw_text_stroked(draw, (width - 290, y + 14), str(row["kills"]), font=_font(24), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
            _draw_text_stroked(draw, (width - 190, y + 14), str(row["matches"]), font=_font(24), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
            _draw_text_stroked(draw, (width - 110, y + 14), str(row["top3"]), font=_font(24), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
        else:
            draw.text((text_x, y + 14), row["team"], font=_font(22, bold=True), fill=(20, 38, 45))
            draw.text((width - 400, y + 14), str(row["points"]), font=_font(22, bold=True), fill=(20, 38, 45))
            draw.text((width - 290, y + 14), str(row["kills"]), font=_font(22), fill=(20, 38, 45))
            draw.text((width - 190, y + 14), str(row["matches"]), font=_font(22), fill=(20, 38, 45))
            draw.text((width - 110, y + 14), str(row["top3"]), font=_font(22), fill=(20, 38, 45))
        y += row_h + 8

    return img


def _render_slotlist_image(tournament: str, teams: list):
    size = (1080, 1350)
    assets = logic.load_assets(tournament) or {}
    bg_path = str(assets.get("leaderboard_bg", "") or "")
    custom_mode = bool(bg_path)
    img = _load_background(size, bg_path, fallback=(243, 248, 249))
    draw = ImageDraw.Draw(img, "RGBA")
    if custom_mode:
        mapper = _template_map_for_tournament(tournament).get("leaderboard", {})
        team_x = int(size[0] * float(mapper.get("team_x", 0.14)))
        slot_top = int(size[1] * float(mapper.get("slot_top", 0.338)))
        slot_h = int(size[1] * float(mapper.get("slot_h", 0.048)))
        max_rows = max(1, min(30, int(mapper.get("max_rows", 12) or 12)))
        for i, team_row in enumerate(teams[:max_rows], start=1):
            y = slot_top + (i - 1) * slot_h
            _draw_text_stroked(
                draw,
                (team_x, y + 12),
                str(team_row[0]),
                font=_font(23, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
    else:
        _draw_export_header(draw, f"{tournament} Slot List", "Team Slots", size[0])
        y = 154
        row_h = 50
        for i, team_row in enumerate(teams[:24], start=1):
            fill = (255, 255, 255) if i % 2 else (235, 242, 245)
            draw.rounded_rectangle((40, y, size[0] - 40, y + row_h), radius=10, fill=fill, outline=(215, 226, 229))
            draw.text((58, y + 12), f"{i:02d}", font=_font(22, bold=True), fill=(26, 55, 64))
            draw.text((130, y + 12), team_row[0], font=_font(22, bold=True), fill=(26, 55, 64))
            y += row_h + 8
    return img


def _render_stats_image(tournament: str, stats_data: dict):
    size = (1080, 1080)
    assets = logic.load_assets(tournament)
    bg_path = str(assets.get("stats_bg", "") or "")
    img = _load_background(size, bg_path, fallback=(245, 245, 250))
    draw = ImageDraw.Draw(img, "RGBA")
    custom_mode = bool(bg_path)
    if custom_mode:
        _draw_text_stroked(draw, (44, 40), f"{tournament} Stats", font=_font(46, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=3)
        _draw_text_stroked(draw, (44, 94), "Tournament Highlights", font=_font(28), fill=(245, 250, 255), stroke_fill=(0, 0, 0), stroke_width=2)
    else:
        _draw_export_header(draw, f"{tournament} Stats", "Tournament Highlights", size[0])
    y = 180
    lines = [
        f"Total Matches: {stats_data.get('total_matches', 0)}",
        f"Most Kills Team: {stats_data.get('most_kills_team', ('-', 0))[0]} ({stats_data.get('most_kills_team', ('-', 0))[1]})",
        f"Highest Single Match: {stats_data.get('highest_single_match', ('-', 0))[0]} ({stats_data.get('highest_single_match', ('-', 0))[1]})",
        f"Average Kills Per Match: {stats_data.get('average_kills', 0)}",
        f"Most Consistent: {stats_data.get('most_consistent', ('-', 0))[0]} (Top3: {stats_data.get('most_consistent', ('-', 0))[1]})",
    ]
    for line in lines:
        if custom_mode:
            _draw_text_stroked(
                draw,
                (62, y + 18),
                line,
                font=_font(30, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
        else:
            draw.rounded_rectangle((48, y, size[0] - 48, y + 78), radius=12, fill=(255, 255, 255, 220), outline=(210, 224, 232))
            draw.text((68, y + 24), line, font=_font(28, bold=True), fill=(25, 52, 68))
        y += 88 if custom_mode else 94
    return img


def _render_poster_image(tournament: str, leaderboard_rows: list):
    size = (1080, 1350)
    assets = logic.load_assets(tournament)
    bg_path = str(assets.get("poster_bg", "") or "")
    img = _load_background(size, bg_path, fallback=(234, 241, 247))
    draw = ImageDraw.Draw(img, "RGBA")
    custom_mode = bool(bg_path)
    if custom_mode:
        _draw_text_stroked(draw, (60, 70), tournament, font=_font(72, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=4)
        _draw_text_stroked(draw, (60, 150), "TOURNAMENT POSTER", font=_font(30, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
        _draw_text_stroked(draw, (76, 268), "Top 3 Teams", font=_font(40, bold=True), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
    else:
        draw.rectangle((0, 0, size[0], size[1]), fill=(9, 24, 36, 120))
        draw.text((60, 70), tournament, font=_font(72, bold=True), fill=(255, 255, 255))
        draw.text((60, 150), "TOURNAMENT POSTER", font=_font(30, bold=True), fill=(206, 224, 235))
        draw.rounded_rectangle((52, 240, size[0] - 52, 610), radius=18, fill=(255, 255, 255, 230))
        draw.text((76, 268), "Top 3 Teams", font=_font(36, bold=True), fill=(23, 50, 66))
    y = 330
    medals = ["1st", "2nd", "3rd"]
    for i, row in enumerate(leaderboard_rows[:3]):
        if custom_mode:
            _draw_text_stroked(
                draw,
                (78, y),
                f"{medals[i]}  {row['team']}",
                font=_font(34, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
            _draw_text_stroked(
                draw,
                (740, y),
                f"{row['points']} pts",
                font=_font(34, bold=True),
                fill=(255, 255, 255),
                stroke_fill=(0, 0, 0),
                stroke_width=2,
            )
        else:
            draw.text((78, y), f"{medals[i]}  {row['team']}", font=_font(34, bold=True), fill=(19, 44, 60))
            draw.text((740, y), f"{row['points']} pts", font=_font(34, bold=True), fill=(19, 44, 60))
        y += 74 if custom_mode else 84
    if custom_mode:
        _draw_text_stroked(draw, (60, 680), "Generated by Flowpilot", font=_font(30), fill=(255, 255, 255), stroke_fill=(0, 0, 0), stroke_width=2)
    else:
        draw.text((60, 680), "Generated by Tournament Manager", font=_font(26), fill=(229, 240, 247))
    return img


def _render_roadmap_image(tournament: str, stages: list):
    size = (1600, 900)
    img = Image.new("RGB", size, (20, 30, 58))
    draw = ImageDraw.Draw(img, "RGBA")

    # Background atmosphere
    draw.rectangle((0, 0, size[0], size[1]), fill=(20, 30, 58))
    draw.ellipse((-280, -220, 580, 520), fill=(34, 118, 210, 95))
    draw.ellipse((980, -200, 1760, 560), fill=(165, 62, 195, 105))
    draw.ellipse((260, 520, 1340, 1200), fill=(28, 78, 132, 85))
    draw.rounded_rectangle((34, 34, size[0] - 34, size[1] - 34), radius=26, outline=(190, 228, 255, 95), width=2)

    _draw_text_stroked(
        draw,
        (70, 62),
        f"{tournament} Tournament Roadmap",
        font=_font(56, bold=True),
        fill=(244, 250, 255),
        stroke_fill=(8, 18, 34),
        stroke_width=3,
    )
    _draw_text_stroked(
        draw,
        (74, 130),
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        font=_font(24),
        fill=(215, 233, 248),
        stroke_fill=(8, 18, 34),
        stroke_width=2,
    )

    if not stages:
        _draw_text_stroked(
            draw,
            (72, 210),
            "No roadmap stages available.",
            font=_font(30, bold=True),
            fill=(255, 240, 240),
            stroke_fill=(8, 18, 34),
            stroke_width=2,
        )
        return img

    n = len(stages)
    left = 60
    right = size[0] - 60
    avail_w = right - left
    card_w = max(240, min(320, int((avail_w - max(0, (n - 1) * 40)) / max(1, n))))
    gap = 40 if n <= 4 else max(16, int((avail_w - (card_w * n)) / max(1, n - 1)))
    total_w = card_w * n + gap * (n - 1)
    x = left + max(0, (avail_w - total_w) // 2)
    y = 240
    card_h = 500

    for idx, s in enumerate(stages, start=1):
        c1 = (52, 92, 196, 220) if idx % 2 else (140, 62, 182, 220)
        c2 = (42, 170, 162, 220) if idx % 2 else (66, 130, 228, 220)
        draw.rounded_rectangle((x, y, x + card_w, y + card_h), radius=26, fill=(12, 22, 44, 170), outline=(198, 230, 255, 130), width=2)
        draw.rounded_rectangle((x + 10, y + 10, x + card_w - 10, y + 130), radius=20, fill=c1)
        draw.rounded_rectangle((x + 10, y + 96, x + card_w - 10, y + 130), radius=16, fill=c2)

        _draw_text_stroked(draw, (x + 24, y + 22), f"STAGE {idx}", font=_font(24, bold=True), fill=(240, 250, 255), stroke_fill=(8, 18, 34), stroke_width=2)
        _draw_text_stroked(draw, (x + 24, y + 62), str(s.get("name", f"Round {idx}"))[:24], font=_font(30, bold=True), fill=(255, 255, 255), stroke_fill=(8, 18, 34), stroke_width=2)

        lines = [
            f"Start Teams: {int(s.get('start_teams', 0) or 0)}",
            f"Lobbies: {int(s.get('lobbies', 0) or 0)}",
            f"Lobby Size: {int(s.get('lobby_size', 0) or 0)}",
            f"Qualify/Lobby: {int(s.get('qualifiers', 0) or 0)}",
            f"Next Teams: {int(s.get('next_teams', 0) or 0)}",
        ]
        ly = y + 168
        for ln in lines:
            _draw_text_stroked(draw, (x + 24, ly), ln, font=_font(27, bold=True), fill=(236, 246, 255), stroke_fill=(8, 18, 34), stroke_width=2)
            ly += 58

        if idx < n:
            mid_y = y + card_h // 2
            ax = x + card_w + 10
            bx = x + card_w + gap - 10
            draw.line((ax, mid_y, bx, mid_y), fill=(208, 233, 255, 210), width=8)
            draw.polygon([(bx, mid_y), (bx - 20, mid_y - 14), (bx - 20, mid_y + 14)], fill=(208, 233, 255, 210))

        x += card_w + gap
    return img


def _save_export_image(tournament: str, kind: str, image):
    filename = f"{tournament}_{kind}_{_timestamp()}.png"
    out = EXPORTS_DIR / filename
    image.save(out, format="PNG")
    return filename


def _save_export_text(tournament: str, kind: str, text: str):
    filename = f"{tournament}_{kind}_{_timestamp()}.txt"
    out = EXPORTS_DIR / filename
    out.write_text(text, encoding="utf-8")
    return filename


def _build_storyline_highlights(tournament: str):
    matches = logic.load_matches(tournament) or []
    if not matches:
        return ["No matches recorded yet."]

    highlights = []
    prev_board = logic.get_leaderboard_up_to_match(tournament, 0) or []
    prev_leader = prev_board[0][0] if prev_board else None

    for m in matches:
        match_no = int(m.get("match", 0) or 0)
        board = logic.get_leaderboard_up_to_match(tournament, match_no) or []
        if not board:
            continue

        curr_leader = board[0][0]
        if prev_leader and curr_leader != prev_leader:
            highlights.append(f"Match {match_no}: lead change from {prev_leader} to {curr_leader}.")

        prev_ranks = {row[0]: i + 1 for i, row in enumerate(prev_board)}
        curr_ranks = {row[0]: i + 1 for i, row in enumerate(board)}
        biggest_team = None
        biggest_jump = 0
        for team, curr_rank in curr_ranks.items():
            prev_rank = prev_ranks.get(team, curr_rank)
            jump = prev_rank - curr_rank
            if jump > biggest_jump:
                biggest_jump = jump
                biggest_team = team
        if biggest_team and biggest_jump >= 2:
            highlights.append(f"Match {match_no}: {biggest_team} climbed {biggest_jump} places.")

        top_kill_row = max(m.get("results", []), key=lambda r: int(r.get("kills", 0) or 0), default=None)
        if top_kill_row:
            highlights.append(
                f"Match {match_no}: top fragger {top_kill_row.get('team')} with {top_kill_row.get('kills')} kills."
            )

        prev_board = board
        prev_leader = curr_leader

    if not highlights:
        highlights.append("Standings stayed steady without major swings.")
    return highlights


def _build_replay_narration_script(tournament: str):
    board = _leaderboard_with_rank(tournament)
    if not board:
        return "No leaderboard data available yet."

    lines = [
        f"Welcome to the {tournament} progression replay.",
        f"Current leader is {board[0]['team']} with {board[0]['points']} points.",
    ]
    for row in board[:3]:
        lines.append(f"Top contender: rank {row['rank']}, {row['team']}, {row['points']} points.")

    lines.append("Key storyline moments:")
    for h in _build_storyline_highlights(tournament)[:10]:
        lines.append(h)

    lines.append("Replay complete.")
    return "\n".join(lines)


def _build_replay_narration_segments(tournament: str, states: list):
    if not states:
        return []

    segments = []
    start = states[0]["rows"]
    if start:
        segments.append(
            f"Welcome to the {tournament} replay. Starting standings show {start[0]['team']} in first place with {start[0]['points']} points."
        )
    else:
        segments.append(f"Welcome to the {tournament} replay. No initial standings available.")

    prev_rows = states[0]["rows"]
    prev_rank = {r["team"]: r["rank"] for r in prev_rows}
    for s in states[1:]:
        rows = s["rows"]
        if not rows:
            segments.append(f"{s['title']}. No standings data.")
            continue

        leader = rows[0]
        curr_rank = {r["team"]: r["rank"] for r in rows}
        biggest_team = None
        biggest_jump = 0
        for team, rnk in curr_rank.items():
            jump = prev_rank.get(team, rnk) - rnk
            if jump > biggest_jump:
                biggest_jump = jump
                biggest_team = team

        if biggest_team and biggest_jump >= 2:
            line = (
                f"{s['title']}. {leader['team']} leads with {leader['points']} points. "
                f"Big mover: {biggest_team}, up {biggest_jump} places."
            )
        else:
            line = f"{s['title']}. {leader['team']} leads with {leader['points']} points."

        segments.append(line)
        prev_rank = curr_rank

    return segments


def _captioned_frame(base_img, caption: str):
    if not caption:
        return base_img
    img = base_img.copy()
    draw = ImageDraw.Draw(img)
    w, h = img.size
    wrapped = textwrap.wrap(caption, width=max(24, min(64, w // 28)))
    bar_h = 24 + (len(wrapped) * 34)
    y0 = h - bar_h - 24
    draw.rounded_rectangle((24, y0, w - 24, h - 24), radius=12, fill=(0, 0, 0, 165))
    y = y0 + 14
    for line in wrapped:
        draw.text((44, y), line, font=_font(30, bold=True), fill=(255, 255, 255))
        y += 34
    return img


def _split_sentences(text: str):
    parts = re.split(r"(?<=[.!?])\s+", (text or "").replace("\n", " ").strip())
    return [p.strip() for p in parts if p.strip()]


def _expand_tts_acronyms(text: str, tournament: str = ""):
    source = text or ""
    if tournament:
        studio = _voice_studio_for_tournament(tournament)
        pron = studio.get("pronunciations", {}) or {}
        for term, spoken in pron.items():
            t = str(term or "").strip()
            s = str(spoken or "").strip()
            if not t or not s:
                continue
            source = re.sub(rf"\b{re.escape(t)}\b", s, source, flags=re.IGNORECASE)

    # Speak tag-like uppercase tokens as spelled characters: DRX -> D R X.
    # Keep normal words natural (avoid spelling regular dictionary-like words).
    def repl(match):
        token = match.group(0)
        if len(token) < 2 or len(token) > 6:
            return token
        has_alpha = any(ch.isalpha() for ch in token)
        has_digit = any(ch.isdigit() for ch in token)
        if not has_alpha:
            return token

        # If alphanumeric tag (e.g., R8, GG123), spell it.
        if has_digit:
            return " ".join(list(token))

        # For pure letters: spell only when it looks like a tag/acronym
        # (all caps and no vowels), e.g., DRX, TSM, SSG.
        # This avoids spelling normal words such as TEAM, MATCH, WINNER.
        vowels = set("AEIOU")
        if any(ch in vowels for ch in token):
            return token

        return " ".join(list(token))

    return re.sub(r"\b[A-Z0-9]{2,6}\b", repl, source)


def _synthesize_with_edge_tts(text: str, out_audio_path: Path, voice_style: str = "natural_female", tournament: str = ""):
    if edge_tts is None:
        return False, "edge-tts not installed."
    vp = _voice_profile_from_key(voice_style)
    voice = os.environ.get("EDGE_TTS_VOICE", vp.get("edge_voice", "en-IN-NeerjaNeural"))
    rate = os.environ.get("EDGE_TTS_RATE", vp.get("edge_rate", "+0%"))
    pitch = os.environ.get("EDGE_TTS_PITCH", vp.get("edge_pitch", "+0Hz"))

    async def _save(tts_text: str, tts_voice: str, tts_rate: str, tts_pitch: str, out_path: Path):
        speaker = edge_tts.Communicate(
            text=tts_text,
            voice=tts_voice,
            rate=tts_rate,
            pitch=tts_pitch,
        )
        await speaker.save(str(out_path))

    candidate_voices = []
    for v in (voice, "en-US-JennyNeural", "en-GB-SoniaNeural"):
        if v and v not in candidate_voices:
            candidate_voices.append(v)

    last_err = ""
    tts_text = _expand_tts_acronyms(text, tournament=tournament)
    try:
        for v in candidate_voices:
            try:
                if out_audio_path.exists():
                    out_audio_path.unlink()
            except Exception:
                pass
            try:
                asyncio.run(_save(tts_text, v, rate, pitch, out_audio_path))
            except RuntimeError:
                loop = asyncio.new_event_loop()
                try:
                    loop.run_until_complete(_save(tts_text, v, rate, pitch, out_audio_path))
                finally:
                    loop.close()
            if out_audio_path.exists() and out_audio_path.stat().st_size > 0:
                return True, f"edge-tts synthesized audio with {v}."
    except Exception as exc:
        last_err = str(exc)
    if not last_err:
        last_err = "edge-tts produced empty audio."
    return False, f"edge-tts failed: {last_err}"


def _convert_audio_to_wav(in_path: Path, out_wav_path: Path):
    if imageio_ffmpeg is None:
        return False, "FFmpeg unavailable for audio conversion."
    try:
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i",
                str(in_path),
                "-ac",
                "1",
                "-ar",
                "22050",
                str(out_wav_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return False, f"Audio conversion failed: {err[:220]}"
    except Exception as exc:
        return False, f"Audio conversion failed: {exc}"
    if not out_wav_path.exists() or out_wav_path.stat().st_size == 0:
        return False, "Audio conversion produced empty wav."
    return True, "Audio converted to wav."


def _synthesize_with_gtts(text: str, out_audio_path: Path, tournament: str = ""):
    if gtts_mod is None:
        return False, "gTTS not installed."
    tts_text = _expand_tts_acronyms(text, tournament=tournament)
    try:
        lang = os.environ.get("GTTS_LANG", "en")
        tld = os.environ.get("GTTS_TLD", "co.in")
        speaker = gtts_mod.gTTS(text=tts_text, lang=lang, tld=tld, slow=False)
        speaker.save(str(out_audio_path))
    except Exception as exc:
        return False, f"gTTS failed: {exc}"
    if not out_audio_path.exists() or out_audio_path.stat().st_size == 0:
        return False, "gTTS produced empty audio."
    return True, "gTTS synthesized audio."


def _synthesize_narration_wav(text: str, wav_path: Path, voice_style: str = "natural_female", tournament: str = ""):
    # Prefer neural edge-tts for natural voice quality.
    mp3_tmp = wav_path.with_suffix(".edge.mp3")
    ok_edge, note_edge = _synthesize_with_edge_tts(
        text,
        mp3_tmp,
        voice_style=voice_style,
        tournament=tournament,
    )
    if ok_edge:
        ok_conv, note_conv = _convert_audio_to_wav(mp3_tmp, wav_path)
        try:
            if mp3_tmp.exists():
                mp3_tmp.unlink()
        except Exception:
            pass
        if ok_conv:
            return True, "Voiceover audio synthesized with edge-tts."
        return False, f"{note_edge} {note_conv}"

    # Secondary cloud-quality fallback.
    gtts_tmp = wav_path.with_suffix(".gtts.mp3")
    ok_gtts, note_gtts = _synthesize_with_gtts(text, gtts_tmp, tournament=tournament)
    if ok_gtts:
        ok_conv, note_conv = _convert_audio_to_wav(gtts_tmp, wav_path)
        try:
            if gtts_tmp.exists():
                gtts_tmp.unlink()
        except Exception:
            pass
        if ok_conv:
            return True, "Voiceover audio synthesized with gTTS fallback."
        return False, f"{note_gtts} {note_conv}"

    if pyttsx3 is None:
        return False, f"{note_edge} {note_gtts} pyttsx3 not installed; exported captioned voice variant without audio."
    try:
        tts_text = _expand_tts_acronyms(text, tournament=tournament)
        vp = _voice_profile_from_key(voice_style)
        engine = pyttsx3.init()
        engine.setProperty("rate", int(vp.get("py_rate", 170)))
        engine.setProperty("volume", 1.0)
        engine.save_to_file(tts_text, str(wav_path))
        engine.runAndWait()
    except Exception as exc:
        return False, f"TTS failed ({exc}); exported captioned voice variant without audio."
    if not wav_path.exists() or wav_path.stat().st_size == 0:
        return False, "TTS output empty; exported captioned voice variant without audio."
    return True, "Voiceover audio synthesized with pyttsx3 fallback."


def _synthesize_narration_segments(
    segments: list,
    out_dir: Path,
    voice_style: str = "natural_female",
    tournament: str = "",
    segment_voice_styles: list | None = None,
):
    segments = [s for s in (segments or []) if str(s).strip()]
    if not segments:
        return False, [], "No narration segments to synthesize."

    # edge-tts first (natural voice), then pyttsx3 fallback.
    edge_wavs = []
    edge_errors = []
    if edge_tts is not None:
        for idx, seg in enumerate(segments):
            mp3_path = out_dir / f"seg_{idx:03d}.mp3"
            wav_path = out_dir / f"seg_{idx:03d}.wav"
            seg_style = (
                segment_voice_styles[idx]
                if segment_voice_styles and idx < len(segment_voice_styles)
                else voice_style
            )
            ok_edge, note_edge = _synthesize_with_edge_tts(
                seg,
                mp3_path,
                voice_style=seg_style,
                tournament=tournament,
            )
            if not ok_edge:
                edge_errors.append(note_edge)
                break
            ok_conv, note_conv = _convert_audio_to_wav(mp3_path, wav_path)
            try:
                if mp3_path.exists():
                    mp3_path.unlink()
            except Exception:
                pass
            if not ok_conv:
                edge_errors.append(note_conv)
                break
            edge_wavs.append(wav_path)
        if len(edge_wavs) == len(segments):
            return True, edge_wavs, "Voiceover audio synthesized with edge-tts."

    # gTTS second fallback.
    gtts_wavs = []
    gtts_errors = []
    if gtts_mod is not None:
        for idx, seg in enumerate(segments):
            mp3_path = out_dir / f"seg_{idx:03d}.gtts.mp3"
            wav_path = out_dir / f"seg_{idx:03d}.wav"
            ok_gtts, note_gtts = _synthesize_with_gtts(seg, mp3_path, tournament=tournament)
            if not ok_gtts:
                gtts_errors.append(note_gtts)
                break
            ok_conv, note_conv = _convert_audio_to_wav(mp3_path, wav_path)
            try:
                if mp3_path.exists():
                    mp3_path.unlink()
            except Exception:
                pass
            if not ok_conv:
                gtts_errors.append(note_conv)
                break
            gtts_wavs.append(wav_path)
        if len(gtts_wavs) == len(segments):
            return True, gtts_wavs, "Voiceover audio synthesized with gTTS fallback."

    if pyttsx3 is None:
        extra = edge_errors[-1] if edge_errors else "edge-tts unavailable."
        extra2 = gtts_errors[-1] if gtts_errors else "gTTS unavailable."
        return False, [], f"{extra} {extra2} pyttsx3 not installed; exported captioned voice variant without audio."
    try:
        vp = _voice_profile_from_key(voice_style)
        engine = pyttsx3.init()
        engine.setProperty("rate", int(vp.get("py_rate", 170)))
        engine.setProperty("volume", 1.0)
        wav_paths = []
        for idx, seg in enumerate(segments):
            p = out_dir / f"seg_{idx:03d}.wav"
            seg_style = (
                segment_voice_styles[idx]
                if segment_voice_styles and idx < len(segment_voice_styles)
                else voice_style
            )
            vp = _voice_profile_from_key(seg_style)
            engine.setProperty("rate", int(vp.get("py_rate", 170)))
            engine.save_to_file(seg, str(p))
            wav_paths.append(p)
        engine.runAndWait()
        ready = [p for p in wav_paths if p.exists() and p.stat().st_size > 0]
        if len(ready) != len(segments):
            return False, [], "TTS output incomplete; exported captioned voice variant without audio."
        return True, ready, "Voiceover audio synthesized with pyttsx3 fallback."
    except Exception as exc:
        return False, [], f"TTS failed ({exc}); exported captioned voice variant without audio."


def _get_wav_duration_seconds(wav_path: Path):
    try:
        with wave.open(str(wav_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate <= 0:
                return 0.0
            return float(frames) / float(rate)
    except Exception:
        return 0.0


def _concat_wav_files(wav_paths: list, out_path: Path):
    if not wav_paths:
        return False
    try:
        with wave.open(str(wav_paths[0]), "rb") as first:
            params = first.getparams()
            with wave.open(str(out_path), "wb") as out:
                out.setparams(params)
                out.writeframes(first.readframes(first.getnframes()))
                for p in wav_paths[1:]:
                    with wave.open(str(p), "rb") as w:
                        if w.getnchannels() != params.nchannels or w.getsampwidth() != params.sampwidth or w.getframerate() != params.framerate:
                            continue
                        out.writeframes(w.readframes(w.getnframes()))
        return out_path.exists() and out_path.stat().st_size > 0
    except Exception:
        return False


def _mux_audio(video_path: Path, wav_path: Path, out_path: Path):
    if imageio_ffmpeg is None:
        return False, "FFmpeg binding not available; kept captioned video without audio."
    try:
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-i",
                str(video_path),
                "-i",
                str(wav_path),
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-shortest",
                str(out_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception as exc:
        return False, f"Audio mux failed ({exc}); kept captioned video without audio."
    return True, "Voiceover video exported with audio."


def _video_has_audio_stream(video_path: Path):
    if imageio_ffmpeg is None or not video_path.exists():
        return False
    try:
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        proc = subprocess.run(
            [ffmpeg_exe, "-i", str(video_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        probe = (proc.stderr or "") + "\n" + (proc.stdout or "")
        return "Audio:" in probe
    except Exception:
        return False


def _ease_in_out(t: float):
    # Smoothstep easing.
    return t * t * (3.0 - 2.0 * t)


def _rows_from_board(board):
    return [
        {"rank": i, "team": r[0], "points": int(r[1]), "kills": int(r[2]), "matches": int(r[3]), "top3": int(r[4])}
        for i, r in enumerate(board or [], start=1)
    ]


def _build_replay_states(tournament: str):
    matches = logic.load_matches(tournament) or []
    states = []
    base = _rows_from_board(logic.get_leaderboard_up_to_match(tournament, 0) or [])
    states.append({"match_no": 0, "title": "Starting Standings", "rows": base})
    for m in matches:
        m_no = int(m.get("match", 0) or 0)
        states.append(
            {
                "match_no": m_no,
                "title": f"After Match {m_no}",
                "rows": _rows_from_board(logic.get_leaderboard_up_to_match(tournament, m_no) or []),
            }
        )
    return states


def _render_replay_frame(
    tournament: str,
    subtitle: str,
    rendered_rows: list,
    size=(1920, 1080),
    max_rows=14,
):
    assets = logic.load_assets(tournament)
    img = _load_background(size, assets.get("leaderboard_bg", ""), fallback=(238, 246, 249))
    draw = ImageDraw.Draw(img)
    width, height = size

    draw.rectangle((24, 20, width - 24, 118), fill=(10, 53, 66, 220))
    draw.text((46, 34), f"{tournament} Progression Replay", font=_font(44, bold=True), fill=(255, 255, 255))
    draw.text((46, 79), subtitle, font=_font(27), fill=(220, 236, 241))

    table_left = 36
    table_right = width - 36
    row_h = 56
    row_gap = 8
    table_top = 150
    header_h = 54
    track_bottom = table_top + header_h + (row_h + row_gap) * max_rows

    draw.rounded_rectangle((table_left, table_top, table_right, table_top + header_h), radius=12, fill=(16, 89, 103, 230))
    draw.text((table_left + 18, table_top + 14), "Rank", font=_font(24, bold=True), fill=(255, 255, 255))
    draw.text((table_left + 140, table_top + 14), "Team", font=_font(24, bold=True), fill=(255, 255, 255))
    draw.text((table_right - 360, table_top + 14), "Pts", font=_font(24, bold=True), fill=(255, 255, 255))
    draw.text((table_right - 250, table_top + 14), "Kills", font=_font(24, bold=True), fill=(255, 255, 255))
    draw.text((table_right - 140, table_top + 14), "M", font=_font(24, bold=True), fill=(255, 255, 255))

    for slot in range(max_rows):
        y = table_top + header_h + slot * (row_h + row_gap)
        fill = (250, 253, 254, 206) if slot % 2 == 0 else (236, 244, 247, 206)
        draw.rounded_rectangle((table_left, y, table_right, y + row_h), radius=10, fill=fill)

    for r in sorted(rendered_rows, key=lambda row: row["y"]):
        y = int(r["y"])
        if y > track_bottom or y + row_h < table_top + header_h:
            continue
        movement = int(r.get("movement", 0))
        outline = (195, 217, 223)
        if movement > 0:
            outline = (97, 170, 121)
        elif movement < 0:
            outline = (197, 122, 122)
        draw.rounded_rectangle((table_left, y, table_right, y + row_h), radius=10, fill=(255, 255, 255, 235), outline=outline, width=2)
        draw.text((table_left + 18, y + 14), str(r["rank"]), font=_font(24, bold=True), fill=(15, 36, 46))
        logo = _load_team_logo(tournament, r["team"], size=34)
        text_x = table_left + 140
        if logo:
            img.paste(logo, (table_left + 140, y + 11), logo)
            text_x += 44
        draw.text((text_x, y + 14), r["team"], font=_font(24, bold=True), fill=(15, 36, 46))
        draw.text((table_right - 360, y + 14), str(int(r["points"])), font=_font(24, bold=True), fill=(15, 36, 46))
        draw.text((table_right - 250, y + 14), str(int(r["kills"])), font=_font(24), fill=(15, 36, 46))
        draw.text((table_right - 140, y + 14), str(int(r["matches"])), font=_font(24), fill=(15, 36, 46))
        if movement > 0:
            draw.text((table_right - 78, y + 14), f"↑{movement}", font=_font(22, bold=True), fill=(46, 124, 73))
        elif movement < 0:
            draw.text((table_right - 78, y + 14), f"↓{abs(movement)}", font=_font(22, bold=True), fill=(166, 67, 67))

    return img.convert("RGB")


def _build_transition_rows(prev_rows: list, curr_rows: list, t: float, max_rows: int, table_top: int, header_h: int, row_h: int, row_gap: int):
    prev_rank = {r["team"]: int(r["rank"]) for r in prev_rows}
    curr_rank = {r["team"]: int(r["rank"]) for r in curr_rows}
    prev_data = {r["team"]: r for r in prev_rows}
    curr_data = {r["team"]: r for r in curr_rows}

    visible = set()
    for team, rnk in prev_rank.items():
        if rnk <= max_rows:
            visible.add(team)
    for team, rnk in curr_rank.items():
        if rnk <= max_rows:
            visible.add(team)

    out = []
    for team in visible:
        s_rank = min(prev_rank.get(team, max_rows + 1), max_rows + 1)
        e_rank = min(curr_rank.get(team, max_rows + 1), max_rows + 1)
        s = prev_data.get(team, curr_data.get(team))
        e = curr_data.get(team, prev_data.get(team))
        y_start = table_top + header_h + (s_rank - 1) * (row_h + row_gap)
        y_end = table_top + header_h + (e_rank - 1) * (row_h + row_gap)
        y = (1.0 - t) * y_start + t * y_end
        out.append(
            {
                "team": team,
                "rank": int(round((1.0 - t) * s_rank + t * e_rank)),
                "points": int(round((1.0 - t) * int(s["points"]) + t * int(e["points"]))),
                "kills": int(round((1.0 - t) * int(s["kills"]) + t * int(e["kills"]))),
                "matches": int(round((1.0 - t) * int(s["matches"]) + t * int(e["matches"]))),
                "movement": int(s_rank - e_rank),
                "y": y,
            }
        )
    return out


def _export_replay_video(tournament: str, with_voiceover: bool = False, voice_style: str = "natural_female"):
    states = _build_replay_states(tournament)
    if not states:
        raise ValueError("No replay states to export")

    fps = 24
    intro_seconds = 1.2
    hold_seconds = 0.8
    transition_seconds = 1.0
    max_rows = 14
    table_top = 150
    header_h = 54
    row_h = 56
    row_gap = 8

    intro_frames = max(1, int(round(intro_seconds * fps)))
    hold_frames = max(1, int(round(hold_seconds * fps)))
    trans_frames = max(2, int(round(transition_seconds * fps)))

    frames = []
    narration_script = _build_replay_narration_script(tournament) if with_voiceover else ""
    segments = _build_replay_narration_segments(tournament, states) if with_voiceover else []
    captions = segments[:] if segments else []
    segment_durations = []

    first_rows = _build_transition_rows(states[0]["rows"], states[0]["rows"], 1.0, max_rows, table_top, header_h, row_h, row_gap)
    intro_img = _render_replay_frame(tournament, "Match Progression Replay", first_rows, size=(1920, 1080), max_rows=max_rows)
    if with_voiceover and captions:
        intro_img = _captioned_frame(intro_img, captions[0])
    intro_target = intro_frames
    if with_voiceover and segment_durations:
        intro_target = max(intro_frames, int(round(segment_durations[0] * fps)))
    for _ in range(intro_target):
        frames.append(np.asarray(intro_img))

    for s_idx in range(len(states) - 1):
        prev_state = states[s_idx]
        curr_state = states[s_idx + 1]
        caption_idx = min(s_idx + 1, len(captions) - 1) if captions else 0
        curr_seg_target = (trans_frames + hold_frames)
        if with_voiceover and segment_durations and (s_idx + 1) < len(segment_durations):
            curr_seg_target = max(trans_frames + 2, int(round(segment_durations[s_idx + 1] * fps)))
        curr_trans_frames = min(trans_frames, max(2, curr_seg_target - 2))
        curr_hold_frames = max(2, curr_seg_target - curr_trans_frames)

        for f in range(curr_trans_frames):
            t = f / (curr_trans_frames - 1)
            eased = _ease_in_out(t)
            rows = _build_transition_rows(
                prev_state["rows"],
                curr_state["rows"],
                eased,
                max_rows,
                table_top,
                header_h,
                row_h,
                row_gap,
            )
            frame = _render_replay_frame(
                tournament,
                curr_state["title"],
                rows,
                size=(1920, 1080),
                max_rows=max_rows,
            )
            if with_voiceover and captions:
                frame = _captioned_frame(frame, captions[caption_idx])
            frames.append(np.asarray(frame))

        steady_rows = _build_transition_rows(
            curr_state["rows"],
            curr_state["rows"],
            1.0,
            max_rows,
            table_top,
            header_h,
            row_h,
            row_gap,
        )
        steady = _render_replay_frame(tournament, curr_state["title"], steady_rows, size=(1920, 1080), max_rows=max_rows)
        if with_voiceover and captions:
            steady = _captioned_frame(steady, captions[caption_idx])
        for _ in range(curr_hold_frames):
            frames.append(np.asarray(steady))

    if not frames:
        raise ValueError("No frames to export")

    base_kind = "replay_16x9_voice" if with_voiceover else "replay_16x9"
    filename = f"{tournament}_{base_kind}_{_timestamp()}.mp4"
    out = EXPORTS_DIR / filename

    if not with_voiceover:
        writer = imageio.get_writer(out, fps=fps, codec="libx264", macro_block_size=1)
        try:
            for frame in frames:
                writer.append_data(frame)
        finally:
            writer.close()
        return filename, "Replay video exported with smooth transitions."

    with tempfile.TemporaryDirectory(prefix="replay_voice_") as td:
        td_path = Path(td)
        video_only = td_path / "video_only.mp4"
        wav_file = td_path / "narration.wav"

        seg_style_map = [
            _segment_style_for_index(tournament, i, len(segments), voice_style)
            for i in range(len(segments))
        ] if segments else None

        ok_tts, seg_paths, tts_note = _synthesize_narration_segments(
            segments or _split_sentences(narration_script),
            td_path,
            voice_style=voice_style,
            tournament=tournament,
            segment_voice_styles=seg_style_map,
        )
        if ok_tts:
            segment_durations = [_get_wav_duration_seconds(p) for p in seg_paths]

            # Rebuild frames so pacing follows synthesized speech duration.
            frames = []
            intro_target = max(intro_frames, int(round((segment_durations[0] if segment_durations else intro_seconds) * fps)))
            for _ in range(intro_target):
                frames.append(np.asarray(intro_img))

            for s_idx in range(len(states) - 1):
                prev_state = states[s_idx]
                curr_state = states[s_idx + 1]
                caption_idx = min(s_idx + 1, len(captions) - 1) if captions else 0
                seg_dur = segment_durations[s_idx + 1] if (s_idx + 1) < len(segment_durations) else (transition_seconds + hold_seconds)
                seg_target = max(trans_frames + 2, int(round(seg_dur * fps)))
                curr_trans_frames = min(trans_frames, max(2, seg_target - 2))
                curr_hold_frames = max(2, seg_target - curr_trans_frames)

                for f in range(curr_trans_frames):
                    t = f / (curr_trans_frames - 1)
                    eased = _ease_in_out(t)
                    rows = _build_transition_rows(
                        prev_state["rows"],
                        curr_state["rows"],
                        eased,
                        max_rows,
                        table_top,
                        header_h,
                        row_h,
                        row_gap,
                    )
                    frame = _render_replay_frame(
                        tournament,
                        curr_state["title"],
                        rows,
                        size=(1920, 1080),
                        max_rows=max_rows,
                    )
                    if captions:
                        frame = _captioned_frame(frame, captions[caption_idx])
                    frames.append(np.asarray(frame))

                steady_rows = _build_transition_rows(
                    curr_state["rows"],
                    curr_state["rows"],
                    1.0,
                    max_rows,
                    table_top,
                    header_h,
                    row_h,
                    row_gap,
                )
                steady = _render_replay_frame(tournament, curr_state["title"], steady_rows, size=(1920, 1080), max_rows=max_rows)
                if captions:
                    steady = _captioned_frame(steady, captions[caption_idx])
                for _ in range(curr_hold_frames):
                    frames.append(np.asarray(steady))

            if not _concat_wav_files(seg_paths, wav_file):
                ok_tts = False
                tts_note = "Failed to combine TTS segments; exported captioned voice variant without audio."

        writer = imageio.get_writer(video_only, fps=fps, codec="libx264", macro_block_size=1)
        try:
            for frame in frames:
                writer.append_data(frame)
        finally:
            writer.close()

        if not ok_tts:
            # Retry once with single-pass narration synthesis before falling back to silent.
            retry_ok, retry_note = _synthesize_narration_wav(
                narration_script,
                wav_file,
                voice_style=voice_style,
                tournament=tournament,
            )
            if retry_ok:
                ok_mux, mux_note = _mux_audio(video_only, wav_file, out)
                if ok_mux and _video_has_audio_stream(out):
                    return filename, mux_note
                video_only.replace(out)
                return filename, f"{retry_note} {mux_note}"
            video_only.replace(out)
            return filename, f"{tts_note} {retry_note}"

        ok_mux, mux_note = _mux_audio(video_only, wav_file, out)
        if not ok_mux or not _video_has_audio_stream(out):
            video_only.replace(out)
            return filename, f"{mux_note} Audio stream missing after mux; kept captioned video without audio."
        return filename, mux_note


def _run_export_task(tournament: str, export_type: str, voice_style: str):
    if export_type == "leaderboard_image":
        rows = _leaderboard_with_rank(tournament)
        if not rows:
            raise ValueError("No leaderboard data to export")
        img = _render_leaderboard_image(tournament, rows, "Overall")
        return _save_export_image(tournament, "leaderboard", img), "Exported leaderboard image."
    if export_type == "leaderboard_16x9":
        rows = _leaderboard_with_rank(tournament)
        if not rows:
            raise ValueError("No leaderboard data to export")
        img = _render_leaderboard_image(tournament, rows, "Overall 16:9", size=(1920, 1080))
        return _save_export_image(tournament, "leaderboard_16x9", img), "Exported leaderboard 16:9 image."
    if export_type == "slotlist_image":
        teams = logic.load_teams(tournament) or []
        if not teams:
            raise ValueError("No teams to export")
        img = _render_slotlist_image(tournament, teams)
        return _save_export_image(tournament, "slotlist", img), "Exported slot list image."
    if export_type == "stats_image":
        stats_data = logic.get_tournament_stats(tournament)
        if not stats_data:
            raise ValueError("Not enough data for stats export")
        img = _render_stats_image(tournament, stats_data)
        return _save_export_image(tournament, "stats", img), "Exported stats image."
    if export_type == "poster_image":
        rows = _leaderboard_with_rank(tournament)
        if not rows:
            raise ValueError("No leaderboard data for poster export")
        img = _render_poster_image(tournament, rows)
        return _save_export_image(tournament, "poster", img), "Exported poster image."
    if export_type == "replay_video":
        return _export_replay_video(tournament, with_voiceover=False, voice_style=voice_style)
    if export_type == "replay_video_voice":
        return _export_replay_video(tournament, with_voiceover=True, voice_style=voice_style)
    if export_type == "storyline_script":
        highlights = _build_storyline_highlights(tournament)
        body = f"{tournament} storyline highlights\n\n" + "\n".join(f"- {h}" for h in highlights)
        return _save_export_text(tournament, "storyline", body), "Exported storyline script."
    if export_type == "narration_script":
        script = _build_replay_narration_script(tournament)
        return _save_export_text(tournament, "replay_narration", script), "Exported narration script."
    raise ValueError("Unknown export type")


def _run_export_job(job_id: str):
    with EXPORT_JOB_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            return
        job["status"] = "running"
        job["started_mono"] = monotonic()
        tournament = job.get("tournament")
        export_type = job.get("export_type")
        voice_style = job.get("voice_style", "natural_female")
    start = monotonic()
    try:
        fname, note = _run_export_task(tournament, export_type, voice_style)
        dur = monotonic() - start
        _record_export_timing(export_type, dur)
        with EXPORT_JOB_LOCK:
            job = EXPORT_JOBS.get(job_id)
            if job:
                job["status"] = "done"
                job["file"] = fname
                job["note"] = note
                job["duration"] = dur
        _inc_metric(tournament, "export_jobs_done", 1)
    except Exception as exc:
        with EXPORT_JOB_LOCK:
            job = EXPORT_JOBS.get(job_id)
            if job:
                job["status"] = "failed"
                job["note"] = str(exc)


def _discover_page_context():
    _publish_organizer_to_league()
    top_tournaments = _top_tournament_rows(15)
    top_organizers = _league_rows()[:12]
    posts = _discover_posts(80)
    posts = _decorate_discover_posts(posts)
    discover_stats = {
        "posts": len(_load_social_feed().get("posts", []) or []),
        "tournaments": len(top_tournaments),
        "organizers": len(top_organizers),
        "following": len({p.get("creator_slug", "") for p in posts if p.get("is_following", False)}),
    }
    return {
        "top_tournaments": top_tournaments,
        "top_organizers": top_organizers,
        "viewer_name": _viewer_name(),
        "posts": posts,
        "followed_creators": {p.get("creator_slug", "") for p in posts if p.get("is_following", False)},
        "discover_stats": discover_stats,
    }


def _decorate_discover_posts(posts: list[dict]):
    viewer = _viewer_name()
    social = _load_social_feed()
    follows = social.get("follows", {}) or {}
    viewer_l = viewer.lower()
    followed = {slug for slug, users in follows.items() if viewer_l in {str(u).lower() for u in (users or [])}}
    raw_posts = list(social.get("posts", []) or [])
    raw_by_id = {str(p.get("id", "")): p for p in raw_posts if isinstance(p, dict)}
    posts = [dict(p) for p in (posts or []) if isinstance(p, dict)]
    for p in posts:
        raw = raw_by_id.get(str(p.get("id", "")), {})
        likes = {str(x).lower() for x in (raw.get("likes", []) or [])}
        saves = {str(x).lower() for x in (raw.get("saves", []) or [])}
        cslug = str(p.get("creator_slug", "") or "")
        p["is_liked"] = viewer_l in likes
        p["is_saved"] = viewer_l in saves
        p["is_following"] = cslug in followed
    posts.sort(key=lambda p: p.get("created_at", ""), reverse=True)
    posts.sort(key=lambda p: p.get("is_following", False), reverse=True)
    return posts


def _render_discover_page():
    context = _discover_page_context()
    template_name = "discover_mobile.html" if _is_mobile_client() else "discover_desktop.html"
    return render_template(template_name, **context)


def _redirect_back(default_endpoint: str, **values):
    referrer = str(request.referrer or "").strip()
    if referrer:
        try:
            parsed = urlparse(referrer)
            if parsed.netloc == request.host:
                target = parsed.path or "/"
                if parsed.query:
                    target = f"{target}?{parsed.query}"
                return redirect(target)
        except Exception:
            pass
    return redirect(url_for(default_endpoint, **values))


@app.get("/auth")
def auth_page():
    next_url = _safe_next_url(request.args.get("next", ""))
    if _is_logged_in():
        if next_url:
            return redirect(next_url)
        if _is_organizer():
            return redirect(url_for("home"))
        return redirect(url_for("discover"))
    return render_template(
        "auth.html",
        next_url=next_url,
        google_ready=_google_ready(),
    )


@app.get("/auth/google/start")
def auth_google_start():
    next_url = _safe_next_url(request.args.get("next", ""))
    if next_url:
        session["auth_next"] = next_url
        session.modified = True
    client = _google_client()
    if not client:
        flash("Google login is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.", "error")
        return redirect(url_for("auth_page", next=next_url))
    redirect_uri = url_for("auth_google_callback", _external=True)
    try:
        return client.authorize_redirect(redirect_uri)
    except Exception:
        flash(
            "Cannot reach Google sign-in right now. Check firewall/proxy/antivirus and allow HTTPS access to accounts.google.com:443.",
            "error",
        )
        return redirect(url_for("auth_page", next=next_url))


@app.get("/auth/google/callback")
def auth_google_callback():
    client = _google_client()
    if not client:
        flash("Google login is not configured.", "error")
        return redirect(url_for("auth_page"))
    try:
        token = client.authorize_access_token()
        userinfo = token.get("userinfo") if isinstance(token, dict) else None
        if not userinfo:
            userinfo = client.userinfo()
    except Exception:
        flash("Google sign-in failed. Please try again.", "error")
        return redirect(url_for("auth_page"))

    email = _clean_name((userinfo or {}).get("email", "")).lower()
    name = _clean_name((userinfo or {}).get("name", "")) or _clean_name((userinfo or {}).get("given_name", "")) or email
    if not email:
        flash("Google account did not provide email.", "error")
        return redirect(url_for("auth_page"))

    role = "organizer" if (not ORGANIZER_EMAILS or email in ORGANIZER_EMAILS) else "player"
    session["auth_user"] = name or email
    session["auth_email"] = email
    session["auth_role"] = role
    session["auth_provider"] = "google"
    next_url = _safe_next_url(session.pop("auth_next", ""))
    session.modified = True
    flash("Signed in with Google.", "success")
    if role == "organizer":
        return redirect(next_url or url_for("home"))
    return redirect(next_url or url_for("discover"))


@app.post("/auth/signin")
def auth_signin():
    username = _clean_name(request.form.get("username", ""))[:40]
    password = request.form.get("password", "")
    next_url = _safe_next_url(request.form.get("next", ""))
    user = _find_user(username)
    if not user or not check_password_hash(user.get("password_hash", ""), password):
        flash("Invalid username or password.", "error")
        return redirect(url_for("auth_page", next=next_url))
    role = _clean_name(user.get("role", "player")).lower()
    if role not in ("organizer", "player"):
        role = "player"
    session["auth_user"] = _clean_name(user.get("username", username))
    session["auth_role"] = role
    session.modified = True
    flash("Signed in.", "success")
    return redirect(next_url or url_for("discover"))


@app.post("/auth/signup")
def auth_signup():
    username = _clean_name(request.form.get("username", ""))[:40]
    password = request.form.get("password", "")
    role = _clean_name(request.form.get("role", "player")).lower()
    next_url = _safe_next_url(request.form.get("next", ""))
    if role not in ("organizer", "player"):
        role = "player"
    if len(username) < 3:
        flash("Username must be at least 3 characters.", "error")
        return redirect(url_for("auth_page", next=next_url))
    if len(password) < 6:
        flash("Password must be at least 6 characters.", "error")
        return redirect(url_for("auth_page", next=next_url))
    if _find_user(username):
        flash("Username already exists.", "error")
        return redirect(url_for("auth_page", next=next_url))
    db = _load_users_db()
    db["users"].append(
        {
            "username": username,
            "password_hash": generate_password_hash(password),
            "role": role,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    _save_users_db(db)
    session["auth_user"] = username
    session["auth_role"] = role
    session.modified = True
    flash("Account created and signed in.", "success")
    return redirect(next_url or url_for("discover"))


@app.post("/auth/logout")
def auth_logout():
    session.pop("auth_user", None)
    session.pop("auth_email", None)
    session.pop("auth_role", None)
    session.pop("auth_provider", None)
    session.modified = True
    flash("Signed out.", "success")
    return redirect(url_for("discover"))


@app.get("/")
def landing():
    return _render_discover_page()


@app.get("/discover")
def discover():
    return _render_discover_page()


@app.get("/discover/saved")
def discover_saved_posts():
    if not _is_logged_in():
        flash("Sign in to view your saved posts.", "error")
        return redirect(url_for("auth_page", next="/discover/saved"))
    context = _discover_page_context()
    saved_posts = [p for p in context["posts"] if p.get("is_saved", False)]
    return render_template(
        "discover_saved.html",
        posts=saved_posts,
        viewer_name=context["viewer_name"],
    )


@app.get("/discover/mobile/tournaments")
def discover_mobile_tournaments():
    context = _discover_page_context()
    return render_template("discover_mobile_section.html", section="tournaments", **context)


@app.get("/discover/mobile/create")
def discover_mobile_create():
    context = _discover_page_context()
    return render_template("discover_mobile_section.html", section="create", **context)


@app.get("/discover/mobile/organizers")
def discover_mobile_organizers():
    context = _discover_page_context()
    return render_template("discover_mobile_section.html", section="organizers", **context)


@app.get("/public")
def public_discover_redirect():
    return redirect(url_for("discover"))


@app.post("/discover/user")
def discover_set_user():
    name = _clean_name(request.form.get("name"))
    _set_viewer_name(name)
    _set_profile_for_name(_viewer_name(), {"name": _viewer_name()})
    return redirect(url_for("discover"))


@app.get("/me")
def my_identity_page():
    if not _is_logged_in():
        flash("Sign in to open your identity profile.", "error")
        return redirect(url_for("auth_page", next="/me"))
    viewer = _viewer_name()
    profile = _profile_for_name(viewer)
    slug = profile.get("slug", _creator_slug(viewer))
    all_posts = _discover_posts(500)
    my_posts = [p for p in all_posts if str(p.get("creator_slug", "")) == slug]
    social = _load_social_feed()
    follows = dict(social.get("follows", {}) or {})
    followers_count = len({str(x).lower() for x in (follows.get(slug, []) or []) if str(x).strip()})
    viewer_l = viewer.lower()
    following_count = 0
    for users in follows.values():
        low = {str(x).lower() for x in (users or [])}
        if viewer_l in low:
            following_count += 1
    return render_template(
        "my_identity.html",
        profile=profile,
        my_posts=my_posts,
        total_posts=len(my_posts),
        followers_count=followers_count,
        following_count=following_count,
    )


@app.route("/teams/panel", methods=["GET", "POST"])
def team_panel_home():
    if not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next="/teams/panel"))
    if request.method == "POST":
        name = _clean_name(request.form.get("name"))[:60]
        tag = _clean_name(request.form.get("tag"))[:20]
        manager = _clean_name(request.form.get("manager"))[:80] or _current_username()
        region = _clean_name(request.form.get("region"))[:60]
        bio = _clean_name(request.form.get("bio"))[:600]
        roster_text = _clean_name(request.form.get("roster"))
        roster = [x[:60] for x in re.split(r"[\r\n,]+", roster_text) if _clean_name(x)]
        if not name:
            flash("Team name is required.", "error")
            return redirect(url_for("team_panel_home"))
        code = _generate_team_code()
        panel = {
            "code": code,
            "owner": _current_username(),
            "name": name,
            "tag": tag,
            "bio": bio,
            "manager": manager,
            "region": region,
            "social_link": "",
            "roster": roster[:8],
            "performances": [],
        }
        _save_team_panel(panel)
        flash(f"Team panel created. Code: {code}", "success")
        return redirect(url_for("team_panel_detail", code=code))
    return render_template("team_panel_home.html", teams=_my_team_panels(_current_username()))


@app.get("/teams/<code>")
def team_panel_detail(code):
    if not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next=f"/teams/{_clean_name(code).upper()}"))
    panel = _team_panel_for_code(code)
    if not panel or not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    rank = 0
    for row in _team_panel_rank_rows():
        if str(row.get("code", "")) == str(panel.get("code", "")):
            rank = int(row.get("rank", 0) or 0)
            break
    return render_template(
        "team_panel_detail.html",
        panel=panel,
        timeline=_team_panel_timeline(panel),
        rank=rank,
        followers_count=len({str(x).lower() for x in (panel.get("followers", []) or []) if str(x).strip()}),
        growth=_team_fan_growth(panel),
    )


@app.post("/teams/<code>/update")
def team_panel_update(code):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    old_roster = list(panel.get("roster", []) or [])
    panel["name"] = _clean_name(request.form.get("name"))[:60] or panel.get("name", "")
    panel["tag"] = _clean_name(request.form.get("tag"))[:20]
    panel["manager"] = _clean_name(request.form.get("manager"))[:80]
    panel["region"] = _clean_name(request.form.get("region"))[:60]
    panel["status"] = _clean_name(request.form.get("status"))[:40] or "active"
    panel["bio"] = _clean_name(request.form.get("bio"))[:600]
    panel["social_link"] = _clean_name(request.form.get("social_link"))[:240]
    roster_text = _clean_name(request.form.get("roster"))
    panel["roster"] = [x[:60] for x in re.split(r"[\r\n,]+", roster_text) if _clean_name(x)][:8]
    if panel["roster"] != old_roster:
        history = [dict(x) for x in (panel.get("roster_history", []) or []) if isinstance(x, dict)]
        history.append(_current_roster_snapshot(panel["roster"], "Roster Update"))
        panel["roster_history"] = history[-20:]
    _save_team_panel(panel)
    flash("Team panel updated.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.post("/teams/<code>/logo")
def team_panel_logo_upload(code):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    file = request.files.get("logo")
    if not file or not file.filename:
        flash("Pick an image file", "error")
        return redirect(url_for("team_panel_detail", code=code))
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Allowed image types: png, jpg, jpeg, webp", "error")
        return redirect(url_for("team_panel_detail", code=code))
    filename = f"teampanel_{secure_filename(code.lower())}{ext}"
    target = UPLOAD_DIR / filename
    file.save(target)
    panel["logo_path"] = f"uploads/{filename}"
    _save_team_panel(panel)
    flash("Team logo updated.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.get("/teams/public/<code>")
def public_team_panel(code):
    panel = _team_panel_for_code(code)
    if not panel:
        flash("Team panel not found.", "error")
        return redirect(url_for("discover"))
    viewer = _current_username()
    followers = {str(x).lower() for x in (panel.get("followers", []) or []) if str(x).strip()}
    return render_template(
        "public_team_panel.html",
        panel=panel,
        timeline=_team_panel_timeline(panel),
        is_following=bool(viewer and viewer.lower() in followers),
        followers_count=len(followers),
        growth=_team_fan_growth(panel),
    )


@app.get("/teams/directory")
def team_directory():
    query = _clean_name(request.args.get("q", "")).lower()
    rows = _team_panel_rank_rows()
    if query:
        rows = [
            r
            for r in rows
            if query in _clean_name(r.get("name", "")).lower()
            or query in _clean_name(r.get("tag", "")).lower()
            or query in _clean_name(r.get("region", "")).lower()
        ]
    return render_template("team_directory.html", teams=rows, query=query)


@app.get("/notifications")
def notifications_page():
    if not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next="/notifications"))
    user = _current_username()
    rows = _notifications_for_user(user)
    _mark_notifications_read(user)
    return render_template("notifications.html", rows=rows)


@app.get("/recruitment")
def recruitment_board():
    board = _load_recruitment_board()
    rows = [dict(x) for x in (board.get("posts", []) or []) if isinstance(x, dict)]
    rows.sort(key=lambda x: str(x.get("created_at", "")), reverse=True)
    return render_template("recruitment_board.html", posts=rows)


@app.post("/recruitment/create")
def recruitment_create():
    if not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next="/recruitment"))
    mode = _clean_name(request.form.get("mode", "team")).lower()
    if mode not in {"team", "player"}:
        mode = "team"
    title = _clean_name(request.form.get("title"))[:120]
    details = _clean_name(request.form.get("details"))[:600]
    role = _clean_name(request.form.get("role"))[:60]
    region = _clean_name(request.form.get("region"))[:60]
    team_code = _clean_name(request.form.get("team_code", "")).upper()
    if not title:
        flash("Title is required.", "error")
        return redirect(url_for("recruitment_board"))
    board = _load_recruitment_board()
    rows = list(board.get("posts", []) or [])
    rows.append(
        {
            "id": uuid.uuid4().hex[:12],
            "mode": mode,
            "owner": _current_username(),
            "title": title,
            "details": details,
            "role": role,
            "region": region,
            "team_code": team_code,
            "active": True,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    board["posts"] = rows[-200:]
    _save_recruitment_board(board)
    flash("Recruitment post published.", "success")
    return redirect(url_for("recruitment_board"))


@app.post("/recruitment/<post_id>/toggle")
def recruitment_toggle(post_id):
    if not _is_logged_in():
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next="/recruitment"))
    board = _load_recruitment_board()
    rows = list(board.get("posts", []) or [])
    found = False
    for row in rows:
        if str(row.get("id", "")) == str(post_id) and _clean_name(str(row.get("owner", ""))).lower() == _current_username().lower():
            row["active"] = not bool(row.get("active", True))
            found = True
            break
    board["posts"] = rows
    _save_recruitment_board(board)
    flash("Recruitment post updated." if found else "Post not found.", "success" if found else "error")
    return redirect(url_for("recruitment_board"))


@app.post("/teams/<code>/follow")
def follow_team_panel(code):
    panel = _team_panel_for_code(code)
    if not panel:
        flash("Team panel not found.", "error")
        return redirect(url_for("discover"))
    viewer = _current_username()
    if not viewer:
        flash("Please login first.", "error")
        return redirect(url_for("auth_page", next=f"/teams/public/{_clean_name(code).upper()}"))
    followers = list(panel.get("followers", []) or [])
    low = {str(x).lower() for x in followers}
    if viewer.lower() in low:
        followers = [x for x in followers if str(x).lower() != viewer.lower()]
        action = "unfollow"
    else:
        followers.append(viewer)
        action = "follow"
    panel["followers"] = followers
    events = [dict(x) for x in (panel.get("follow_events", []) or []) if isinstance(x, dict)]
    events.append({"user": viewer, "action": action, "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
    panel["follow_events"] = events[-200:]
    _save_team_panel(panel)
    if action == "follow":
        _add_notification(
            panel.get("owner", ""),
            "team_follow",
            f"{viewer} followed {panel.get('name', 'your team')}.",
            f"/teams/{panel.get('code', '')}",
        )
    return _redirect_back("public_team_panel", code=code)


@app.post("/teams/<code>/requests/<request_id>/approve")
def approve_team_panel_request(code, request_id):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    pending = [dict(x) for x in (panel.get("pending_requests", []) or []) if isinstance(x, dict)]
    approved = [dict(x) for x in (panel.get("performances", []) or []) if isinstance(x, dict)]
    kept = []
    moved = None
    for row in pending:
        if str(row.get("id", "")) == str(request_id):
            moved = dict(row)
            moved["status"] = "verified"
            moved["approved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            continue
        kept.append(row)
    if not moved:
        flash("Request not found.", "error")
        return redirect(url_for("team_panel_detail", code=code))
    replaced = False
    for idx, row in enumerate(approved):
        if str(row.get("id", "")) == str(request_id):
            approved[idx] = moved
            replaced = True
            break
    if not replaced:
        approved.append(moved)
    approved.sort(key=lambda x: str(x.get("approved_at", x.get("pushed_at", ""))), reverse=True)
    panel["pending_requests"] = kept
    panel["performances"] = approved
    _save_team_panel(panel)
    _add_notification(
        moved.get("organizer", ""),
        "team_request",
        f"{panel.get('name', 'Team')} approved the pushed result from {moved.get('tournament', 'event')}.",
        f"/tournaments/{moved.get('tournament', '')}/teams/{moved.get('event_team', '')}",
    )
    flash("Performance approved.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.post("/teams/<code>/requests/<request_id>/reject")
def reject_team_panel_request(code, request_id):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    pending = [dict(x) for x in (panel.get("pending_requests", []) or []) if isinstance(x, dict)]
    next_rows = []
    found = False
    for row in pending:
        if str(row.get("id", "")) == str(request_id):
            found = True
            continue
        next_rows.append(row)
    if found:
        for row in pending:
            if str(row.get("id", "")) == str(request_id):
                _add_notification(
                    row.get("organizer", ""),
                    "team_request",
                    f"{panel.get('name', 'Team')} rejected the pushed result from {row.get('tournament', 'event')}.",
                    f"/tournaments/{row.get('tournament', '')}/teams/{row.get('event_team', '')}",
                )
                break
    panel["pending_requests"] = next_rows
    _save_team_panel(panel)
    flash("Performance request rejected." if found else "Request not found.", "success" if found else "error")
    return redirect(url_for("team_panel_detail", code=code))


@app.post("/teams/<code>/players/save")
def save_team_player_profile(code):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    name = _clean_name(request.form.get("name"))[:60]
    if not name:
        flash("Player name is required.", "error")
        return redirect(url_for("team_panel_detail", code=code))
    profiles = _clean_player_profiles(panel.get("player_profiles", []))
    slug = _player_slug(name)
    payload = {
        "name": name,
        "slug": slug,
        "role": _clean_name(request.form.get("role"))[:40],
        "bio": _clean_name(request.form.get("bio"))[:400],
        "social_link": _clean_name(request.form.get("social_link"))[:240],
    }
    replaced = False
    for idx, row in enumerate(profiles):
        if str(row.get("slug", "")) == slug:
            profiles[idx] = payload
            replaced = True
            break
    if not replaced:
        profiles.append(payload)
    panel["player_profiles"] = profiles
    _save_team_panel(panel)
    flash("Player profile saved.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.get("/teams/public/<code>/players/<player_slug>")
def public_team_player_profile(code, player_slug):
    panel = _team_panel_for_code(code)
    if not panel:
        flash("Team panel not found.", "error")
        return redirect(url_for("discover"))
    player = None
    for row in list(panel.get("player_profiles", []) or []):
        if str(row.get("slug", "")) == str(player_slug):
            player = dict(row)
            break
    if not player:
        flash("Player profile not found.", "error")
        return redirect(url_for("public_team_panel", code=code))
    history = []
    for row in list(panel.get("performances", []) or []):
        roster_snapshot = [str(x) for x in (row.get("roster_snapshot", []) or [])]
        if any(_player_slug(x) == str(player_slug) for x in roster_snapshot):
            history.append(dict(row))
    return render_template("public_player_profile.html", panel=panel, player=player, history=history)


@app.post("/teams/<code>/sponsors/add")
def add_team_sponsor(code):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    name = _clean_name(request.form.get("name"))[:60]
    if not name:
        flash("Sponsor name is required.", "error")
        return redirect(url_for("team_panel_detail", code=code))
    link = _clean_name(request.form.get("link"))[:240]
    logo_path = ""
    file = request.files.get("logo")
    if file and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            flash("Allowed image types: png, jpg, jpeg, webp", "error")
            return redirect(url_for("team_panel_detail", code=code))
        filename = f"sponsor_{secure_filename(code.lower())}_{uuid.uuid4().hex[:10]}{ext}"
        target = UPLOAD_DIR / filename
        file.save(target)
        logo_path = f"uploads/{filename}"
    sponsors = _clean_sponsors(panel.get("sponsors", []))
    sponsors.append({"id": uuid.uuid4().hex[:10], "name": name, "link": link, "logo_path": logo_path})
    panel["sponsors"] = sponsors[-12:]
    _save_team_panel(panel)
    flash("Sponsor added.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.post("/teams/<code>/sponsors/<sponsor_id>/delete")
def delete_team_sponsor(code, sponsor_id):
    if not _can_manage_team_panel(code):
        flash("Team panel not found.", "error")
        return redirect(url_for("team_panel_home"))
    panel = _team_panel_for_code(code)
    sponsors = [dict(x) for x in (panel.get("sponsors", []) or []) if isinstance(x, dict)]
    sponsors = [x for x in sponsors if str(x.get("id", "")) != str(sponsor_id)]
    panel["sponsors"] = sponsors
    _save_team_panel(panel)
    flash("Sponsor removed.", "success")
    return redirect(url_for("team_panel_detail", code=code))


@app.post("/me/update")
def my_identity_update():
    if not _is_logged_in():
        flash("Sign in to edit your identity profile.", "error")
        return redirect(url_for("auth_page", next="/me"))
    old_name = _viewer_name()
    new_name = _clean_name(request.form.get("name"))[:40] or old_name
    bio = _clean_name(request.form.get("bio"))[:300]
    profile_photo = request.files.get("profile_photo")
    avatar_rel = ""
    if profile_photo and profile_photo.filename:
        avatar_ext = Path(profile_photo.filename).suffix.lower()
        if avatar_ext not in ALLOWED_EXTENSIONS:
            flash("Profile picture must be png, jpg, jpeg, or webp", "error")
            return redirect(url_for("my_identity_page"))
        avatar_name = f"profile_{uuid.uuid4().hex[:12]}{avatar_ext}"
        avatar_out = UPLOAD_DIR / avatar_name
        profile_photo.save(avatar_out)
        avatar_rel = f"uploads/{avatar_name}"
    _rename_identity_everywhere(old_name, new_name)
    _set_viewer_name(new_name)
    payload = {"name": new_name, "bio": bio}
    if avatar_rel:
        payload["avatar_path"] = avatar_rel
    _set_profile_for_name(new_name, payload)
    flash("Profile updated", "success")
    return redirect(url_for("my_identity_page"))


@app.post("/discover/posts/create")
def discover_create_post():
    creator_name = _clean_name(request.form.get("creator_name"))[:50]
    creator_role = _clean_name(request.form.get("creator_role"))[:20] or "player"
    caption = _clean_name(request.form.get("caption"))[:800]
    creator_bio = _clean_name(request.form.get("creator_bio"))[:300]
    tournament_tag = _clean_name(request.form.get("tournament_tag"))[:60]
    img = request.files.get("image")
    creator_photo = request.files.get("creator_photo")

    if not creator_name:
        flash("Creator name is required", "error")
        return redirect(url_for("discover"))
    if not img or not img.filename:
        flash("Photo is required", "error")
        return redirect(url_for("discover"))
    ext = Path(img.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Only photo uploads are supported (png, jpg, jpeg, webp)", "error")
        return redirect(url_for("discover"))

    filename = f"post_{uuid.uuid4().hex[:12]}{ext}"
    out = UPLOAD_DIR / filename
    img.save(out)
    avatar_rel = ""
    if creator_photo and creator_photo.filename:
        avatar_ext = Path(creator_photo.filename).suffix.lower()
        if avatar_ext not in ALLOWED_EXTENSIONS:
            flash("Creator profile picture must be png, jpg, jpeg, or webp", "error")
            return redirect(url_for("discover"))
        avatar_name = f"creator_{uuid.uuid4().hex[:12]}{avatar_ext}"
        avatar_out = UPLOAD_DIR / avatar_name
        creator_photo.save(avatar_out)
        avatar_rel = f"uploads/{avatar_name}"

    data = _load_social_feed()
    posts = list(data.get("posts", []) or [])
    posts.append(
        {
            "id": uuid.uuid4().hex[:14],
            "creator_name": creator_name,
            "creator_slug": _creator_slug(creator_name),
            "creator_role": creator_role,
            "caption": caption,
            "tournament_tag": tournament_tag,
            "image_path": f"uploads/{filename}",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "likes": [],
            "saves": [],
            "comments": [],
        }
    )
    data["posts"] = posts
    _save_social_feed(data)
    profile_payload = {"name": creator_name}
    if creator_bio:
        profile_payload["bio"] = creator_bio
    if avatar_rel:
        profile_payload["avatar_path"] = avatar_rel
    _set_profile_for_name(creator_name, profile_payload)
    flash("Post published", "success")
    return redirect(url_for("discover"))


@app.post("/discover/posts/<post_id>/like")
def discover_like_post(post_id):
    viewer = _viewer_name()
    data = _load_social_feed()
    posts = list(data.get("posts", []) or [])
    for p in posts:
        if str(p.get("id", "")) != str(post_id):
            continue
        likes = list(p.get("likes", []) or [])
        low = {str(x).lower() for x in likes}
        if viewer.lower() in low:
            likes = [x for x in likes if str(x).lower() != viewer.lower()]
        else:
            likes.append(viewer)
        p["likes"] = likes
        break
    data["posts"] = posts
    _save_social_feed(data)
    return _redirect_back("discover")


@app.post("/discover/posts/<post_id>/save")
def discover_save_post(post_id):
    viewer = _viewer_name()
    data = _load_social_feed()
    posts = list(data.get("posts", []) or [])
    for p in posts:
        if str(p.get("id", "")) != str(post_id):
            continue
        saves = list(p.get("saves", []) or [])
        low = {str(x).lower() for x in saves}
        if viewer.lower() in low:
            saves = [x for x in saves if str(x).lower() != viewer.lower()]
        else:
            saves.append(viewer)
        p["saves"] = saves
        break
    data["posts"] = posts
    _save_social_feed(data)
    return _redirect_back("discover")


@app.post("/discover/posts/<post_id>/comment")
def discover_comment_post(post_id):
    viewer = _viewer_name()
    text = _clean_name(request.form.get("comment"))[:280]
    if not text:
        return _redirect_back("discover")
    data = _load_social_feed()
    posts = list(data.get("posts", []) or [])
    for p in posts:
        if str(p.get("id", "")) != str(post_id):
            continue
        comments = list(p.get("comments", []) or [])
        comments.append(
            {
                "user": viewer,
                "text": text,
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        p["comments"] = comments[-25:]
        break
    data["posts"] = posts
    _save_social_feed(data)
    return _redirect_back("discover")


@app.post("/discover/creator/<creator_slug>/follow")
def discover_follow_creator(creator_slug):
    viewer = _viewer_name()
    data = _load_social_feed()
    follows = data.get("follows", {}) or {}
    users = list(follows.get(creator_slug, []) or [])
    low = {str(x).lower() for x in users}
    if viewer.lower() in low:
        users = [x for x in users if str(x).lower() != viewer.lower()]
    else:
        users.append(viewer)
    follows[creator_slug] = users
    data["follows"] = follows
    _save_social_feed(data)
    return _redirect_back("discover")


@app.get("/discover/creator/<creator_slug>")
def discover_creator_profile(creator_slug):
    posts = _discover_posts(200)
    creator_posts = [p for p in posts if str(p.get("creator_slug", "")) == str(creator_slug)]
    creator_profile = _profile_for_slug(creator_slug)
    creator_name = creator_profile.get("name") or (creator_posts[0]["creator_name"] if creator_posts else creator_slug)
    viewer = _viewer_name()
    follows = _load_social_feed().get("follows", {}) or {}
    is_following = viewer.lower() in {str(u).lower() for u in (follows.get(creator_slug, []) or [])}
    return render_template(
        "discover_creator.html",
        creator_slug=creator_slug,
        creator_name=creator_name,
        creator_profile=creator_profile,
        posts=creator_posts,
        followers_count=_creator_followers_count(creator_slug),
        is_following=is_following,
    )


@app.route("/panel", endpoint="home")
def organizer_panel():
    user = _current_username()
    _claim_unowned_tournaments(user)
    tournaments = sorted(logic.list_tournaments(), key=str.lower)
    owners = _load_tournament_owners()
    my_tournaments = []
    other_tournaments = []
    links = _load_public_links()
    token_by_tournament = {}
    for token, t_name in links.items():
        if str(t_name) not in token_by_tournament:
            token_by_tournament[str(t_name)] = str(token)
    user_l = user.lower()
    for t in tournaments:
        owner = _clean_name(owners.get(t, ""))
        row = {"name": t, "owner": owner, "token": token_by_tournament.get(t, "")}
        if owner.lower() == user_l:
            my_tournaments.append(row)
        else:
            other_tournaments.append(row)
    passport = _load_organizer_passport()
    return render_template(
        "home.html",
        tournaments=[r["name"] for r in my_tournaments],
        my_tournaments=my_tournaments,
        other_tournaments=other_tournaments,
        passport_slug=passport.get("slug", "organizer"),
        my_team_panels=_my_team_panels(user),
    )


@app.get("/organizer/passport")
def organizer_passport_builder():
    passport = _load_organizer_passport()
    rows, totals = _organizer_portfolio_rows()
    share_url = f"{request.url_root.rstrip('/')}/passport/{passport.get('slug', 'organizer')}"
    return render_template(
        "organizer_passport.html",
        passport=passport,
        tournaments=rows,
        totals=totals,
        share_url=share_url,
    )


@app.post("/organizer/passport")
def organizer_passport_save():
    payload = {
        "display_name": _clean_name(request.form.get("display_name")),
        "tagline": _clean_name(request.form.get("tagline")),
        "bio": _clean_name(request.form.get("bio")),
        "slug": _clean_name(request.form.get("slug")),
        "discord_link": _clean_name(request.form.get("discord_link")),
        "contact_email": _clean_name(request.form.get("contact_email")),
        "show_only_public": bool(request.form.get("show_only_public")),
    }
    _save_organizer_passport(payload)
    _publish_organizer_to_league()
    flash("Organizer passport updated", "success")
    return redirect(url_for("organizer_passport_builder"))


@app.get("/passport/<slug>")
def organizer_passport_public(slug):
    passport = _load_organizer_passport()
    if str(slug) != str(passport.get("slug", "")):
        return "Organizer passport not found", 404
    rows, totals = _organizer_portfolio_rows()
    if bool(passport.get("show_only_public", True)):
        rows = [r for r in rows if r.get("public_token")]
    return render_template(
        "organizer_passport_public.html",
        passport=passport,
        tournaments=rows,
        totals=totals,
    )


@app.get("/organizers/league")
def organizers_league():
    # Keep own profile visible in league even before manual publish.
    _publish_organizer_to_league()
    rows = _league_rows()
    return render_template("organizers_league.html", rows=rows)


@app.route("/logo.ico")
def app_logo():
    return send_from_directory(str(BASE_DIR), "logo.ico")


@app.post("/tournaments/create")
def create_tournament():
    name = _clean_name(request.form.get("name"))
    teams = _parse_team_lines(request.form.get("teams", ""))
    mode = _clean_name(request.form.get("mode", "tournament")).lower()
    if mode not in ("tournament", "scrim"):
        mode = "tournament"
    if not name:
        flash("Tournament name is required", "error")
        return redirect(url_for("home"))
    ok, msg = logic.create_tournament(name, teams, mode=mode)
    if ok:
        _set_tournament_owner(name, _current_username())
    flash(msg, "success" if ok else "error")
    return redirect(url_for("tournament", tournament=name) if ok else url_for("home"))


@app.post("/tournaments/<tournament>/delete")
def delete_tournament(tournament):
    logic.delete_tournament(tournament)
    _remove_tournament_owner(tournament)
    flash(f"Deleted tournament '{tournament}'", "success")
    return redirect(url_for("home"))


@app.post("/tournaments/<tournament>/rename")
def rename_tournament(tournament):
    new_name = _clean_name(request.form.get("new_name"))
    ok, msg = logic.rename_tournament(tournament, new_name)
    if ok:
        _rename_tournament_owner(tournament, new_name)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("tournament", tournament=new_name if ok else tournament))


@app.route("/tournaments/<tournament>")
def tournament(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    builder_entries = _get_builder_entries(tournament)
    ocr_prefill = session.get(f"ocr_prefill::{tournament}", "")
    context_options = _match_context_options(tournament)
    selected_context_id = _clean_name(session.get(f"match_context::{tournament}", ""))
    if selected_context_id and not any(c["id"] == selected_context_id for c in context_options):
        selected_context_id = ""
    selected_context = _resolve_match_context(tournament, selected_context_id) if selected_context_id else None
    raw_detected = session.get(_lobby_detected_session_key(tournament, selected_context_id), []) if selected_context_id else []
    detected_players = []
    for i, item in enumerate(raw_detected, start=1):
        if isinstance(item, dict):
            slot = int(item.get("slot", i) or i)
            alias = _clean_name(str(item.get("alias", "")))
            preview_path = _clean_name(str(item.get("preview_path", "")))
        else:
            slot = i
            alias = _clean_name(str(item))
            preview_path = ""
        detected_players.append(
            {
                "slot": slot,
                "alias": alias,
                "preview_path": preview_path,
                "preview_url": _logo_url(preview_path),
            }
        )
    alias_map = _player_alias_map_for_context(tournament, selected_context_id) if selected_context_id else {}
    return render_template(
        "tournament.html",
        tournament=tournament,
        teams=teams,
        leaderboard=_leaderboard_with_rank(tournament),
        builder_entries=builder_entries,
        ocr_prefill=ocr_prefill,
        context_options=context_options,
        selected_context_id=selected_context_id,
        selected_context=selected_context,
        detected_players=detected_players,
        alias_map=alias_map,
    )


@app.post("/tournaments/<tournament>/matches/ocr")
def ocr_match_from_screenshot(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    if not _ocr_libs_ready():
        flash(
            "Install OCR dependencies first: pip install opencv-python pytesseract (and install Tesseract OCR on system).",
            "error",
        )
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    file = request.files.get("screenshot")
    context_id = _clean_name(request.form.get("match_context_id"))
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    alias_map = _player_alias_map_for_context(tournament, context_id) if context_id else {}
    if not file or not file.filename:
        flash("Upload a screenshot image first", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Allowed screenshot types: png, jpg, jpeg, webp", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    try:
        raw = file.read()
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Cannot decode screenshot")
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (3, 3), 0)
        proc = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 35, 11)
        ocr_text = pytesseract.image_to_string(proc, config="--oem 3 --psm 6")
    except Exception:
        flash("OCR failed to read screenshot", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    picks = _extract_match_updates_from_ocr_image(tournament, img, alias_map=alias_map)
    if not picks:
        picks = _extract_match_updates_from_ocr_text(tournament, ocr_text, alias_map=alias_map)
    if not picks:
        flash("Could not detect team rows. Try a clearer screenshot.", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    lines = [f"{team},{placement},{kills}" for team, placement, kills in picks]
    session[f"ocr_prefill::{tournament}"] = "\n".join(lines)
    session.modified = True
    flash(f"OCR parsed {len(lines)} rows. Review and click Record Match.", "success")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/lobby-mapping/read")
def read_lobby_players_from_screenshot(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    if not _ocr_libs_ready():
        flash(
            "Install OCR dependencies first: pip install opencv-python pytesseract (and install Tesseract OCR on system).",
            "error",
        )
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    context_id = _clean_name(request.form.get("match_context_id"))
    selected_context = _resolve_match_context(tournament, context_id)
    if not selected_context:
        flash("Select Round/Lobby first", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    file = request.files.get("lobby_screenshot")
    if not file or not file.filename:
        flash("Upload a lobby screenshot first", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Allowed screenshot types: png, jpg, jpeg, webp", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    try:
        raw = file.read()
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Cannot decode screenshot")
    except Exception:
        flash("Failed to read lobby screenshot", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    expected_count = len(selected_context.get("teams", []) or [])
    players = _extract_player_names_from_lobby_image(img, expected_count=expected_count)
    if not players:
        flash("Could not detect players in lobby screenshot. Try a clearer image.", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    session[_lobby_detected_session_key(tournament, context_id)] = players
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    non_empty = len([p for p in players if _clean_name(str((p or {}).get("alias", "")))])
    flash(f"Detected {non_empty}/{len(players)} slot aliases. Review slot-wise and map to teams below.", "success")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/lobby-mapping/save")
def save_lobby_player_mapping(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    context_id = _clean_name(request.form.get("match_context_id"))
    selected_context = _resolve_match_context(tournament, context_id)
    if not selected_context:
        flash("Select Round/Lobby first", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    aliases_user = request.form.getlist("player_alias_user")
    aliases_ocr = request.form.getlist("player_alias_ocr")
    aliases_legacy = request.form.getlist("player_alias")
    teams = request.form.getlist("player_team")
    alias_map = {}
    total = max(len(teams), len(aliases_user), len(aliases_ocr), len(aliases_legacy))
    for i in range(total):
        user_alias = _clean_name(aliases_user[i]) if i < len(aliases_user) else ""
        ocr_alias = _clean_name(aliases_ocr[i]) if i < len(aliases_ocr) else ""
        legacy_alias = _clean_name(aliases_legacy[i]) if i < len(aliases_legacy) else ""
        alias = user_alias or ocr_alias or legacy_alias
        team = _clean_name(teams[i]) if i < len(teams) else ""
        if not alias or not team:
            continue
        if team.lower() not in set(selected_context.get("team_keys", set()) or set()):
            continue
        # Support multiline aliases: one player name per line maps to same team.
        parts = [p.strip() for p in re.split(r"[\r\n]+", alias) if p.strip()]
        if not parts:
            parts = [alias]
        for part in parts:
            alias_map[part] = team

    # Optional manual lines: alias,team
    manual = request.form.get("manual_alias_lines", "")
    for line in (manual or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        alias, team = _clean_name(parts[0]), _clean_name(parts[1])
        if not alias or not team:
            continue
        if team.lower() not in set(selected_context.get("team_keys", set()) or set()):
            continue
        alias_map[alias] = team

    _save_player_alias_map_for_context(tournament, context_id, alias_map)
    session.pop(_lobby_detected_session_key(tournament, context_id), None)
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    flash(f"Saved {len(alias_map)} player-to-team mappings for {selected_context['label']}", "success")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.get("/tournaments/<tournament>/ops")
def tournament_ops_page(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    ops = _ops_for_tournament(tournament)
    reg = list(ops.get("registrations", []) or [])
    seeds = list((ops.get("seeding", {}) or {}).get("teams", []) or [])
    groups = list((ops.get("groups", {}) or {}).get("items", []) or [])
    bracket = dict(ops.get("bracket", {}) or {})
    schedule = list((ops.get("schedule", {}) or {}).get("items", []) or [])
    engine = dict(ops.get("engine", {}) or {})
    engine_type = str(engine.get("type", "cs") or "cs").lower()
    engine_locked = bool(engine.get("locked", False))
    roadmap = dict(ops.get("roadmap", {}) or {})
    rounds = list(roadmap.get("rounds", []) or [])
    if not rounds:
        rounds = [_default_round_template(1, engine_type=engine_type)]
    round_lobbies = list(roadmap.get("round_lobbies", []) or [])
    if not seeds:
        seeds = _auto_seed_order(tournament, "leaderboard")
    public_token = _get_public_token_for_tournament(tournament)
    return render_template(
        "tournament_ops.html",
        tournament=tournament,
        teams=teams,
        ops=ops,
        registrations=reg,
        seeds=seeds,
        groups=groups,
        bracket=bracket,
        schedule=schedule,
        public_token=public_token,
        display_team=_display_bracket_team,
        engine_type=engine_type,
        engine_locked=engine_locked,
        rounds=rounds,
        round_lobbies=round_lobbies,
    )


@app.post("/tournaments/<tournament>/ops/engine")
def ops_set_engine(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    choice = _clean_name(request.form.get("engine_type")).lower()
    if choice not in {"cs", "br"}:
        flash("Invalid engine selected", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops = _ops_for_tournament(tournament)
    current = dict(ops.get("engine", {}) or {})
    if bool(current.get("locked", False)):
        flash("Engine is locked for this tournament", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops["engine"] = {
        "type": choice,
        "locked": True,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _set_ops_for_tournament(tournament, ops)
    flash(f"Engine locked: {'CS' if choice == 'cs' else 'BR'}", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/import-csv")
def ops_import_csv(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    raw_text = request.form.get("csv_text", "")
    file = request.files.get("csv_file")
    if file and file.filename:
        try:
            raw_text = file.read().decode("utf-8", errors="ignore")
        except Exception:
            raw_text = ""
    rows = _parse_registration_csv(raw_text)
    if not rows:
        flash("No valid registrations found in CSV", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops = _ops_for_tournament(tournament)
    ops["registrations"] = rows
    ops["seeding"] = {
        "mode": "registration_seed",
        "teams": _auto_seed_order(tournament, "registration_seed"),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if bool(request.form.get("sync_teams")):
        added = _sync_registered_teams_into_tournament(tournament, rows)
        flash(f"Imported {len(rows)} registrations. Added {added} new teams to tournament.", "success")
    else:
        flash(f"Imported {len(rows)} registrations.", "success")
    _set_ops_for_tournament(tournament, ops)
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/flow")
def ops_flow_setup(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))

    ops = _ops_for_tournament(tournament)
    engine = dict(ops.get("engine", {}) or {})
    engine_type = str(engine.get("type", "cs")).lower()
    roadmap_prev = dict(ops.get("roadmap", {}) or {})

    names = request.form.getlist("round_name")
    lobby_sizes = request.form.getlist("round_lobby_size")
    qualifiers = request.form.getlist("round_qualifiers")
    item_count = max(len(names), len(lobby_sizes), len(qualifiers))
    round_templates = []
    for i in range(item_count):
        name = _clean_name(names[i] if i < len(names) else "")
        raw_lobby = _clean_name(lobby_sizes[i] if i < len(lobby_sizes) else "")
        raw_qual = _clean_name(qualifiers[i] if i < len(qualifiers) else "")
        try:
            lobby_size = max(2, min(100, int(raw_lobby or "16")))
        except ValueError:
            lobby_size = 16
        try:
            qual = max(1, min(lobby_size, int(raw_qual or "4")))
        except ValueError:
            qual = 4
        round_templates.append(
            {
                "name": name or f"Round {i+1}",
                "lobby_size": lobby_size,
                "qualifiers": qual,
            }
        )
    if not round_templates:
        round_templates = list(roadmap_prev.get("rounds", []) or [])
    if not round_templates:
        round_templates = [_default_round_template(1, engine_type=engine_type)]

    seeded = _auto_seed_order(tournament, "leaderboard")
    if not seeded:
        seeded = [str(t[0]) for t in teams if str(t[0]).strip()]
    if not seeded:
        flash("Add teams first", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))

    stage_rows, round_lobbies, qualified_teams = _simulate_rounds_flow(seeded, round_templates)
    if not qualified_teams:
        qualified_teams = list(seeded)

    ops["seeding"] = {
        "mode": "leaderboard",
        "teams": list(seeded),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    ops["groups"] = {
        "count": len((round_lobbies[0] if round_lobbies else {}).get("lobbies", []) or []),
        "qualifiers_per_group": int((round_templates[0] if round_templates else {}).get("qualifiers", 1) or 1),
        "items": (round_lobbies[0] if round_lobbies else {}).get("lobbies", []) or [],
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    ops["roadmap"] = {
        "lobby_size": int((round_templates[0] if round_templates else {}).get("lobby_size", 16) or 16),
        "qualifiers_per_lobby": int((round_templates[0] if round_templates else {}).get("qualifiers", 4) or 4),
        "stage_names": [str(r.get("name", "")) for r in round_templates],
        "rounds": round_templates,
        "stages": stage_rows,
        "round_lobbies": round_lobbies,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    if engine_type == "cs":
        ops["bracket"] = _build_single_elim_bracket(qualified_teams, requested_size=0) or {"size": 0, "rounds": []}
    else:
        maps = []
        for idx, rb in enumerate(round_lobbies, start=1):
            maps.append(
                {
                    "map_no": idx,
                    "title": rb.get("name", f"Round {idx}"),
                    "status": "scheduled",
                    "lobbies": rb.get("lobbies", []) or [],
                    "winner": "",
                }
            )
        ops["map_bracket"] = {
            "teams_per_map": int((round_templates[0] if round_templates else {}).get("lobby_size", 16) or 16),
            "map_count": len(maps),
            "source": "flow",
            "maps": maps,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    _set_ops_for_tournament(tournament, ops)
    flash("Tournament flow updated with round-wise lobby size and qualifiers", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/round/add")
def ops_round_add(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    ops = _ops_for_tournament(tournament)
    engine_type = str((ops.get("engine", {}) or {}).get("type", "cs") or "cs").lower()
    roadmap = dict(ops.get("roadmap", {}) or {})
    rounds = list(roadmap.get("rounds", []) or [])
    rounds.append(_default_round_template(len(rounds) + 1, engine_type=engine_type))
    roadmap["rounds"] = rounds
    roadmap["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ops["roadmap"] = roadmap
    _set_ops_for_tournament(tournament, ops)
    flash(f"Added round template {len(rounds)}", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/round/delete")
def ops_round_delete(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    idx_raw = _clean_name(request.form.get("delete_index"))
    try:
        idx = int(idx_raw)
    except ValueError:
        idx = -1
    ops = _ops_for_tournament(tournament)
    roadmap = dict(ops.get("roadmap", {}) or {})
    rounds = list(roadmap.get("rounds", []) or [])
    if len(rounds) <= 1:
        flash("At least one round is required", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    if idx < 0 or idx >= len(rounds):
        flash("Invalid round index", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    removed = rounds.pop(idx)
    roadmap["rounds"] = rounds
    roadmap["stage_names"] = [str(r.get("name", "")) for r in rounds]
    roadmap["stages"] = []
    roadmap["round_lobbies"] = []
    roadmap["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ops["roadmap"] = roadmap
    _set_ops_for_tournament(tournament, ops)
    flash(f"Deleted {removed.get('name', f'Round {idx+1}')}. Click Apply Flow to regenerate roadmap.", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/auto-seed")
def ops_auto_seed(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    mode = _clean_name(request.form.get("mode")) or "leaderboard"
    seeded = _auto_seed_order(tournament, mode)
    if not seeded:
        flash("No teams available for seeding", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    _set_ops_for_tournament(
        tournament,
        {
            "seeding": {
                "mode": mode,
                "teams": seeded,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        },
    )
    flash(f"Auto seeding generated for {len(seeded)} teams", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/groups")
def ops_create_groups(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    group_count_raw = _clean_name(request.form.get("group_count")) or "4"
    q_raw = _clean_name(request.form.get("qualifiers_per_group")) or "2"
    try:
        group_count = max(1, min(16, int(group_count_raw)))
    except ValueError:
        group_count = 4
    try:
        qualifiers = max(1, min(8, int(q_raw)))
    except ValueError:
        qualifiers = 2
    ops = _ops_for_tournament(tournament)
    seeded = list((ops.get("seeding", {}) or {}).get("teams", []) or [])
    if not seeded:
        seeded = _auto_seed_order(tournament, "leaderboard")
    items = _distribute_snake(seeded, group_count)
    ops["groups"] = {
        "count": group_count,
        "qualifiers_per_group": qualifiers,
        "items": items,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _set_ops_for_tournament(tournament, ops)
    flash(f"Created {group_count} groups and distributed {len(seeded)} teams", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/format")
def ops_save_format(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    mode = _clean_name(request.form.get("mode")) or "group_to_single_elim"
    best_of_raw = _clean_name(request.form.get("best_of")) or "1"
    group_count_raw = _clean_name(request.form.get("group_count")) or "4"
    qual_raw = _clean_name(request.form.get("qualifiers_per_group")) or "2"
    playoff_raw = _clean_name(request.form.get("playoff_size")) or "8"
    try:
        best_of = max(1, min(9, int(best_of_raw)))
    except ValueError:
        best_of = 1
    try:
        group_count = max(1, min(16, int(group_count_raw)))
    except ValueError:
        group_count = 4
    try:
        qualifiers = max(1, min(8, int(qual_raw)))
    except ValueError:
        qualifiers = 2
    try:
        playoff_size = max(2, min(128, _next_pow2(int(playoff_raw))))
    except ValueError:
        playoff_size = 8
    _set_ops_for_tournament(
        tournament,
        {
            "format": {
                "mode": mode,
                "best_of": best_of,
                "group_count": group_count,
                "qualifiers_per_group": qualifiers,
                "playoff_size": playoff_size,
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        },
    )
    flash("Tournament format saved", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/bracket")
def ops_generate_bracket(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    source = _clean_name(request.form.get("source")) or "seeded"
    size_raw = _clean_name(request.form.get("bracket_size")) or "0"
    qualifier_raw = _clean_name(request.form.get("qualifiers_per_group")) or "2"
    try:
        requested_size = int(size_raw)
    except ValueError:
        requested_size = 0
    try:
        qualifiers = max(1, min(8, int(qualifier_raw)))
    except ValueError:
        qualifiers = 2
    ops = _ops_for_tournament(tournament)
    engine = dict(ops.get("engine", {}) or {})
    if bool(engine.get("locked", False)) and str(engine.get("type", "cs")).lower() != "cs":
        flash("This tournament is locked to BR engine", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    seeded = list((ops.get("seeding", {}) or {}).get("teams", []) or [])
    if not seeded:
        seeded = _auto_seed_order(tournament, "leaderboard")
    teams_for_bracket = list(seeded)
    if source == "groups":
        teams_for_bracket = []
        for group in (ops.get("groups", {}) or {}).get("items", []):
            pool = [str(x).strip() for x in (group.get("teams", []) or []) if str(x).strip()]
            teams_for_bracket.extend(pool[:qualifiers])
    bracket = _build_single_elim_bracket(teams_for_bracket, requested_size=requested_size)
    if not bracket:
        flash("Need at least 2 teams to generate bracket", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops["bracket"] = bracket
    _set_ops_for_tournament(tournament, ops)
    flash(f"Bracket generated ({bracket.get('size', 0)} slots)", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/map-bracket")
def ops_generate_map_bracket(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    source = _clean_name(request.form.get("source")) or "seeded"
    teams_per_map_raw = _clean_name(request.form.get("teams_per_map")) or "16"
    map_count_raw = _clean_name(request.form.get("map_count")) or "6"
    try:
        teams_per_map = int(teams_per_map_raw)
    except ValueError:
        teams_per_map = 16
    try:
        map_count = int(map_count_raw)
    except ValueError:
        map_count = 6

    ops = _ops_for_tournament(tournament)
    engine = dict(ops.get("engine", {}) or {})
    if bool(engine.get("locked", False)) and str(engine.get("type", "cs")).lower() != "br":
        flash("This tournament is locked to CS engine", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    seeded = list((ops.get("seeding", {}) or {}).get("teams", []) or [])
    if not seeded:
        seeded = _auto_seed_order(tournament, "leaderboard")
    teams_for_maps = list(seeded)
    if source == "groups":
        groups = (ops.get("groups", {}) or {}).get("items", []) or []
        teams_for_maps = []
        for g in groups:
            teams_for_maps.extend([str(t).strip() for t in (g.get("teams", []) or []) if str(t).strip()])
    map_bracket = _build_full_map_bracket(teams_for_maps, teams_per_map=teams_per_map, map_count=map_count)
    if not map_bracket:
        flash("Need at least 2 teams to generate full-map bracket", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    map_bracket["source"] = source
    ops["map_bracket"] = map_bracket
    _set_ops_for_tournament(tournament, ops)
    flash(
        f"Full-map bracket generated: {len(map_bracket.get('maps', []))} maps, {map_bracket.get('teams_per_map', 16)} teams per map",
        "success",
    )
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/bracket/winner")
def ops_set_bracket_winner(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    match_id = _clean_name(request.form.get("match_id"))
    winner = _clean_name(request.form.get("winner"))
    ops = _ops_for_tournament(tournament)
    bracket = dict(ops.get("bracket", {}) or {})
    if not bracket:
        flash("Bracket not found", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ok, msg = _set_bracket_winner(bracket, match_id, winner)
    if ok:
        ops["bracket"] = bracket
        _set_ops_for_tournament(tournament, ops)
        flash(msg, "success")
    else:
        flash(msg, "error")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/map/winner")
def ops_set_map_winner(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    map_no_raw = _clean_name(request.form.get("map_no"))
    winner = _clean_name(request.form.get("winner"))
    try:
        target_no = int(map_no_raw)
    except ValueError:
        target_no = 0
    if target_no <= 0 or not winner:
        flash("Invalid map winner input", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops = _ops_for_tournament(tournament)
    map_bracket = dict(ops.get("map_bracket", {}) or {})
    maps = list(map_bracket.get("maps", []) or [])
    target = None
    for mp in maps:
        if int(mp.get("map_no", 0) or 0) == target_no:
            target = mp
            break
    if not target:
        flash("Map not found", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    target["winner"] = winner
    target["status"] = "complete"
    map_bracket["maps"] = maps
    map_bracket["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ops["map_bracket"] = map_bracket
    _set_ops_for_tournament(tournament, ops)
    flash(f"Winner saved for Map {target_no}", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/export-roadmap-image")
def ops_export_roadmap_image(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    if not all([Image, ImageDraw, ImageFont]):
        flash("Install media dependencies first: pip install -r requirements.txt", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops = _ops_for_tournament(tournament)
    roadmap = dict(ops.get("roadmap", {}) or {})
    stages = list(roadmap.get("stages", []) or [])
    if not stages:
        flash("Create and apply roadmap first", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    img = _render_roadmap_image(tournament, stages)
    filename = _save_export_image(tournament, "roadmap", img)
    return redirect(url_for("download_export", filename=filename))


@app.post("/tournaments/<tournament>/ops/push-roadmap-public")
def ops_push_roadmap_public(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    ops = _ops_for_tournament(tournament)
    roadmap = dict(ops.get("roadmap", {}) or {})
    stages = list(roadmap.get("stages", []) or [])
    if not stages:
        flash("Create and apply roadmap first", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    _set_public_page_for_tournament(
        tournament,
        {
            "show_roadmap": True,
            "roadmap_stages": stages,
            "roadmap_updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    flash("Roadmap pushed to public page", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/ops/schedule")
def ops_generate_schedule(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    start_raw = _clean_name(request.form.get("start_at"))
    interval_raw = _clean_name(request.form.get("interval_minutes")) or "40"
    try:
        interval = max(5, min(240, int(interval_raw)))
    except ValueError:
        interval = 40
    try:
        cursor = datetime.strptime(start_raw, "%Y-%m-%dT%H:%M") if start_raw else datetime.now()
    except ValueError:
        cursor = datetime.now()
    ops = _ops_for_tournament(tournament)
    items = []
    seq = 1
    for rnd in (ops.get("bracket", {}) or {}).get("rounds", []):
        if not rnd:
            continue
        round_no = int((rnd[0] or {}).get("round", 0) or 0)
        for m in rnd:
            items.append(
                {
                    "id": f"S{seq}",
                    "title": f"Round {round_no} - {m.get('id', '')}",
                    "start": cursor.strftime("%Y-%m-%d %H:%M"),
                    "stage": "playoffs",
                    "status": "scheduled",
                    "match_id": m.get("id", ""),
                }
            )
            cursor = cursor + timedelta(minutes=interval)
            seq += 1
    if not items:
        maps = list((ops.get("map_bracket", {}) or {}).get("maps", []) or [])
        for mp in maps:
            lobby_names = [str(lb.get("name", "")) for lb in (mp.get("lobbies", []) or []) if str(lb.get("name", ""))]
            lobby_info = ", ".join(lobby_names) if lobby_names else "Main Lobby"
            items.append(
                {
                    "id": f"S{seq}",
                    "title": f"{mp.get('title', 'Map')} ({lobby_info})",
                    "start": cursor.strftime("%Y-%m-%d %H:%M"),
                    "stage": "maps",
                    "status": "scheduled",
                    "match_id": "",
                }
            )
            cursor = cursor + timedelta(minutes=interval)
            seq += 1
    if not items:
        flash("Generate knockout bracket or full-map bracket first to create schedule", "error")
        return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))
    ops["schedule"] = {
        "start_at": start_raw or datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "interval_minutes": interval,
        "items": items,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _set_ops_for_tournament(tournament, ops)
    flash(f"Schedule generated with {len(items)} match blocks", "success")
    return redirect(_next_or_default(url_for("tournament_ops_page", tournament=tournament)))


@app.route("/tournaments/<tournament>/exports")
def exports_page(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    assets = logic.load_assets(tournament) or {}
    asset_status = {}
    for key in ("leaderboard_bg", "poster_bg", "stats_bg"):
        raw = str(assets.get(key, "") or "")
        resolved = _resolve_local_path(raw)
        asset_status[key] = {
            "path": raw,
            "exists": bool(resolved),
            "url": _logo_url(raw) if raw else "",
        }
    return render_template(
        "exports.html",
        tournament=tournament,
        assets=assets,
        asset_status=asset_status,
        exports=_exports_for_tournament(tournament),
        export_jobs=_jobs_for_tournament(tournament),
        voice_presets=VOICE_PRESETS,
        voice_style=_current_voice_style_key(tournament),
        public_token=_get_public_token_for_tournament(tournament),
    )


@app.get("/tournaments/<tournament>/template-mapper")
def template_mapper_page(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    assets = logic.load_assets(tournament) or {}
    mapper = _template_map_for_tournament(tournament)
    return render_template(
        "template_mapper.html",
        tournament=tournament,
        mapper=mapper.get("leaderboard", _default_leaderboard_map()),
        background_url=_logo_url(str(assets.get("leaderboard_bg", "") or "")),
    )


@app.post("/tournaments/<tournament>/template-mapper/leaderboard")
def save_template_mapper_leaderboard(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))

    keys = [
        "title_x",
        "title_y",
        "subtitle_x",
        "subtitle_y",
        "team_x",
        "matches_x",
        "kills_x",
        "pos_points_x",
        "overall_x",
        "slot_top",
        "slot_h",
    ]
    curr = _template_map_for_tournament(tournament).get("leaderboard", _default_leaderboard_map())
    out = {}
    out["show_title"] = bool(request.form.get("show_title"))
    for k in keys:
        raw = _clean_name(request.form.get(k))
        try:
            v = float(raw)
        except Exception:
            v = float(curr.get(k, _default_leaderboard_map().get(k, 0.0)))
        out[k] = max(0.0, min(1.0, v))
    raw_rows = _clean_name(request.form.get("max_rows"))
    try:
        max_rows = int(raw_rows)
    except Exception:
        max_rows = int(curr.get("max_rows", 12) or 12)
    out["max_rows"] = max(1, min(30, max_rows))

    _set_template_map_for_tournament(tournament, {"leaderboard": out})
    flash("Template anchors saved", "success")
    return redirect(_next_or_default(url_for("template_mapper_page", tournament=tournament)))


@app.post("/settings/voice-style")
def set_voice_style():
    key = _clean_name(request.form.get("voice_style"))
    if key in VOICE_PRESETS:
        session["voice_style"] = key
        flash(f"Voice style set to {VOICE_PRESETS[key]['label']}", "success")
    else:
        flash("Invalid voice style", "error")
    return redirect(_next_or_default(url_for("home")))


@app.post("/tournaments/<tournament>/exports/queue")
def queue_export_job(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))

    export_type = _clean_name(request.form.get("export_type"))
    allowed = {
        "leaderboard_image",
        "leaderboard_16x9",
        "slotlist_image",
        "stats_image",
        "poster_image",
        "replay_video",
        "replay_video_voice",
        "storyline_script",
        "narration_script",
    }
    if export_type not in allowed:
        flash("Invalid export type", "error")
        return redirect(_next_or_default(url_for("exports_page", tournament=tournament)))

    media_required = export_type in {
        "leaderboard_image",
        "leaderboard_16x9",
        "slotlist_image",
        "stats_image",
        "poster_image",
        "replay_video",
        "replay_video_voice",
    }
    if media_required and not _require_media_libs():
        return redirect(_next_or_default(url_for("exports_page", tournament=tournament)))

    job_id = uuid.uuid4().hex[:10]
    created_mono = monotonic()
    eta_seconds = _queue_position_eta(export_type)
    with EXPORT_JOB_LOCK:
        EXPORT_JOBS[job_id] = {
            "job_id": job_id,
            "tournament": tournament,
            "export_type": export_type,
            "status": "queued",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "created_mono": created_mono,
            "eta_seconds": eta_seconds,
            "voice_style": _current_voice_style_key(tournament),
            "note": "",
            "file": "",
        }

    th = threading.Thread(target=_run_export_job, args=(job_id,), daemon=True)
    th.start()
    flash(f"Queued export job {job_id}", "success")
    return redirect(_next_or_default(url_for("exports_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/public-link/generate")
def generate_public_link(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    links = _load_public_links()
    existing = None
    for token, name in links.items():
        if name == tournament:
            existing = token
            break
    token = existing or secrets.token_urlsafe(9)
    links[token] = tournament
    _save_public_links(links)
    flash("Public share link ready", "success")
    return redirect(_next_or_default(url_for("exports_page", tournament=tournament)))


@app.get("/tournaments/<tournament>/fan-hub")
def fan_hub_preview(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    links = _load_public_links()
    token = None
    for tk, name in links.items():
        if name == tournament:
            token = tk
            break
    if not token:
        token = secrets.token_urlsafe(9)
        links[token] = tournament
        _save_public_links(links)
    return redirect(url_for("public_tournament", token=token))


@app.get("/tournaments/<tournament>/public-page")
def public_page_builder(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    token = _get_public_token_for_tournament(tournament)
    config = _public_page_for_tournament(tournament)
    return render_template(
        "public_page_builder.html",
        tournament=tournament,
        config=config,
        public_token=token,
        poster_url=_logo_url(config.get("poster_path", "")),
        available_exports=_exports_for_tournament(tournament, limit=200),
    )


@app.post("/tournaments/<tournament>/public-page")
def public_page_builder_save(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))

    payload = {
        "headline": _clean_name(request.form.get("headline")),
        "intro": _clean_name(request.form.get("intro")),
        "details": _clean_name(request.form.get("details")),
        "special_teams": _clean_name(request.form.get("special_teams")),
        "featured_caster": _clean_name(request.form.get("featured_caster")),
        "discord_link": _clean_name(request.form.get("discord_link")),
        "register_link": _clean_name(request.form.get("register_link")),
        "stream_link": _clean_name(request.form.get("stream_link")),
        "show_leaderboard": bool(request.form.get("show_leaderboard")),
        "show_matches": bool(request.form.get("show_matches")),
        "show_voting": bool(request.form.get("show_voting")),
        "show_exports": bool(request.form.get("show_exports")),
    }
    available_exports = set(_exports_for_tournament(tournament, limit=300))
    selected_exports = [str(x) for x in request.form.getlist("featured_exports") if str(x)]
    payload["featured_exports"] = [f for f in selected_exports if f in available_exports]

    existing = _public_page_for_tournament(tournament)
    payload["poster_path"] = str(existing.get("poster_path", "") or "")
    poster = request.files.get("poster")
    if poster and poster.filename:
        ext = Path(poster.filename).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            flash("Allowed poster types: png, jpg, jpeg, webp", "error")
            return redirect(url_for("public_page_builder", tournament=tournament))
        safe_tourney = secure_filename(tournament) or "tournament"
        filename = f"{safe_tourney}_public_poster{ext}"
        out = UPLOAD_DIR / filename
        poster.save(out)
        payload["poster_path"] = f"uploads/{filename}"

    _set_public_page_for_tournament(tournament, payload)
    flash("Public page updated", "success")
    return redirect(url_for("public_page_builder", tournament=tournament))


@app.post("/tournaments/<tournament>/public-page/push-all-exports")
def public_page_push_all_exports(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    exports = _exports_for_tournament(tournament, limit=300)
    _set_public_page_for_tournament(
        tournament,
        {
            "show_exports": True,
            "featured_exports": exports,
        },
    )
    flash(f"Pushed {len(exports)} exports to public page", "success")
    return redirect(_next_or_default(url_for("public_page_builder", tournament=tournament)))


@app.route("/public/<token>")
def public_tournament(token):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return redirect(url_for("discover"))
    _inc_metric(tournament, "public_views", 1)
    leaderboard = _leaderboard_with_rank(tournament)
    matches = logic.load_matches(tournament) or []
    selected_no = request.args.get("match", "").strip()
    selected_match = None
    if matches:
        valid_nos = [int(m.get("match", 0) or 0) for m in matches]
        valid_nos = [n for n in valid_nos if n > 0]
        if selected_no.isdigit() and int(selected_no) in valid_nos:
            target = int(selected_no)
        else:
            target = max(valid_nos)
        selected_match = next((m for m in matches if int(m.get("match", 0) or 0) == target), None)
    else:
        target = None
    fan = _fan_hub_for_token(token)
    mvp_votes = dict(fan.get("mvp_votes", {}) or {})
    raw_predictions = dict(fan.get("predictions", {}) or {})
    prediction_options = [str(r.get("team", "")) for r in leaderboard if str(r.get("team", ""))]
    predictions = {team: int(raw_predictions.get(team, 0) or 0) for team in prediction_options}
    prediction_total = sum(int(v or 0) for v in predictions.values())
    public_page = _public_page_for_tournament(tournament)
    available_exports = set(_exports_for_tournament(tournament, limit=300))
    selected_exports = [str(x) for x in (public_page.get("featured_exports", []) or []) if str(x)]
    public_exports = [f for f in selected_exports if f in available_exports]
    page_size = 8
    leaderboard_pages = [leaderboard[i : i + page_size] for i in range(0, len(leaderboard), page_size)] or [[]]
    return render_template(
        "public_tournament.html",
        tournament=tournament,
        leaderboard=leaderboard,
        leaderboard_pages=leaderboard_pages,
        leaderboard_page_size=page_size,
        matches=sorted(matches, key=lambda m: int(m.get("match", 0) or 0), reverse=True),
        selected_match=selected_match,
        selected_no=target,
        token=token,
        mvp_votes=mvp_votes,
        predictions=predictions,
        prediction_options=prediction_options,
        prediction_total=prediction_total,
        public_page=public_page,
        poster_url=_logo_url(public_page.get("poster_path", "")),
        public_exports=public_exports,
    )


@app.get("/public/<token>/timeline")
def public_timeline(token):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return redirect(url_for("discover"))
    ops = _ops_for_tournament(tournament)
    schedule_items = list((ops.get("schedule", {}) or {}).get("items", []) or [])
    bracket = dict(ops.get("bracket", {}) or {})
    results = []
    for rnd in bracket.get("rounds", []):
        for m in rnd:
            winner = _clean_name(m.get("winner"))
            if not winner:
                continue
            results.append(
                {
                    "title": f"{m.get('id', '')} Winner",
                    "detail": winner,
                    "when": "",
                }
            )
    return render_template(
        "public_timeline.html",
        tournament=tournament,
        token=token,
        schedule_items=schedule_items,
        results=results,
    )


@app.route("/public/<token>/team/<team_name>")
def public_team_profile(token, team_name):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return redirect(url_for("discover"))
    profile = logic.get_team_profile(tournament, team_name)
    if not profile:
        return "Team not found", 404
    return render_template(
        "public_team_profile.html",
        tournament=tournament,
        token=token,
        profile=profile,
    )


@app.get("/public/<token>/team/<team_name>/club")
def public_team_club(token, team_name):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return redirect(url_for("discover"))
    profile = logic.get_team_profile(tournament, team_name)
    if not profile:
        return "Team not found", 404
    club = _team_club_for(tournament, team_name)
    logo_path = logic.get_team_logo(tournament, team_name)
    return render_template(
        "public_team_club.html",
        tournament=tournament,
        token=token,
        profile=profile,
        club=club,
        logo_url=_logo_url(logo_path),
    )


@app.post("/public/<token>/team/<team_name>/club/follow")
def public_team_club_follow(token, team_name):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return redirect(url_for("discover"))
    profile = logic.get_team_profile(tournament, team_name)
    if not profile:
        return "Team not found", 404
    club = _team_club_for(tournament, team_name)
    followers = int(club.get("followers", 0) or 0) + 1
    _set_team_club_for(tournament, team_name, {"followers": followers})
    return redirect(url_for("public_team_club", token=token, team_name=team_name))


@app.route("/tournaments/<tournament>/voice-studio")
def voice_studio_page(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    studio = _voice_studio_for_tournament(tournament)
    return render_template(
        "voice_studio.html",
        tournament=tournament,
        studio=studio,
        voice_presets=VOICE_PRESETS,
    )


@app.post("/tournaments/<tournament>/voice-studio/style")
def voice_studio_set_style(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    key = _clean_name(request.form.get("voice_style"))
    if key not in VOICE_PRESETS:
        flash("Invalid voice style", "error")
    else:
        _set_voice_studio_for_tournament(tournament, {"voice_style": key})
        session["voice_style"] = key
        flash(f"Voice style saved: {VOICE_PRESETS[key]['label']}", "success")
    return redirect(_next_or_default(url_for("voice_studio_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/voice-studio/pronunciation/add")
def voice_studio_add_pronunciation(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    term = _clean_name(request.form.get("term"))
    spoken = _clean_name(request.form.get("spoken"))
    if not term or not spoken:
        flash("Term and spoken form are required", "error")
        return redirect(_next_or_default(url_for("voice_studio_page", tournament=tournament)))
    studio = _voice_studio_for_tournament(tournament)
    pron = dict(studio.get("pronunciations", {}) or {})
    pron[term] = spoken
    _set_voice_studio_for_tournament(tournament, {"pronunciations": pron})
    flash(f"Added pronunciation: {term} -> {spoken}", "success")
    return redirect(_next_or_default(url_for("voice_studio_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/voice-studio/pronunciation/delete")
def voice_studio_delete_pronunciation(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    term = _clean_name(request.form.get("term"))
    studio = _voice_studio_for_tournament(tournament)
    pron = dict(studio.get("pronunciations", {}) or {})
    if term in pron:
        pron.pop(term, None)
        _set_voice_studio_for_tournament(tournament, {"pronunciations": pron})
        flash(f"Removed pronunciation for {term}", "success")
    else:
        flash("Pronunciation term not found", "error")
    return redirect(_next_or_default(url_for("voice_studio_page", tournament=tournament)))


@app.route("/tournaments/<tournament>/broadcast")
def broadcast_page(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    state = _broadcast_for_tournament(tournament)
    studio = _voice_studio_for_tournament(tournament)
    sponsors = _sponsors_for_tournament(tournament)
    metrics = _metrics_for_tournament(tournament)
    total_impressions = (
        int(metrics.get("export_jobs_done", 0) or 0) * 250
        + int(metrics.get("broadcast_events", 0) or 0) * 40
        + int(metrics.get("public_views", 0) or 0) * 3
    )
    per = int(total_impressions / max(1, len(sponsors))) if sponsors else 0
    for s in sponsors:
        s["impressions_est"] = per
        cpm = float(s.get("cpm", 0) or 0)
        s["value_est"] = round((per / 1000.0) * cpm, 2)
    return render_template(
        "broadcast.html",
        tournament=tournament,
        state=state,
        studio=studio,
        voice_presets=VOICE_PRESETS,
        sponsors=sponsors,
        metrics=metrics,
        total_impressions=total_impressions,
    )


@app.post("/tournaments/<tournament>/broadcast/toggle")
def broadcast_toggle(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    state = _broadcast_for_tournament(tournament)
    state["enabled"] = not bool(state.get("enabled", False))
    state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _set_broadcast_for_tournament(tournament, state)
    flash("Broadcast mode enabled" if state["enabled"] else "Broadcast mode disabled", "success")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/broadcast/event")
def broadcast_event(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    event_type = _clean_name(request.form.get("event_type"))
    message = _clean_name(request.form.get("message"))
    scene = _clean_name(request.form.get("scene"))
    if not event_type:
        flash("Event type required", "error")
        return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))
    state = _broadcast_for_tournament(tournament)
    state["scene"] = scene or state.get("scene", "Standings")
    state["message"] = message
    state["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    events = list(state.get("events", []))
    events.insert(
        0,
        {
            "time": state["updated_at"],
            "type": event_type,
            "scene": state["scene"],
            "message": message,
        },
    )
    state["events"] = events[:40]
    _set_broadcast_for_tournament(tournament, state)
    _inc_metric(tournament, "broadcast_events", 1)
    flash(f"Broadcast event sent: {event_type}", "success")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/broadcast/obs-config")
def broadcast_obs_config(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    state = _broadcast_for_tournament(tournament)
    obs = dict(state.get("obs", {}) or {})
    obs["host"] = _clean_name(request.form.get("host")) or "localhost"
    port_raw = _clean_name(request.form.get("port")) or "4455"
    try:
        obs["port"] = int(port_raw)
    except ValueError:
        obs["port"] = 4455
    obs["password"] = request.form.get("password", "")
    obs["start_scene"] = _clean_name(request.form.get("start_scene")) or "Standings"
    obs["end_scene"] = _clean_name(request.form.get("end_scene")) or "FinalResults"
    state["obs"] = obs
    state["rules"] = {
        "switch_on_match_finish": bool(request.form.get("rule_match_finish")),
        "switch_on_leader_change": bool(request.form.get("rule_leader_change")),
    }
    _set_broadcast_for_tournament(tournament, state)
    flash("OBS config saved", "success")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/broadcast/start-show")
def broadcast_start_show(tournament):
    state = _broadcast_for_tournament(tournament)
    scene = (state.get("obs", {}) or {}).get("start_scene", "Standings")
    ok, note = _obs_switch_scene(tournament, scene)
    _broadcast_push_event(tournament, "show_start", scene, note)
    flash(note if ok else f"Start show issue: {note}", "success" if ok else "error")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/broadcast/end-show")
def broadcast_end_show(tournament):
    state = _broadcast_for_tournament(tournament)
    scene = (state.get("obs", {}) or {}).get("end_scene", "FinalResults")
    ok, note = _obs_switch_scene(tournament, scene)
    _broadcast_push_event(tournament, "show_end", scene, note)
    flash(note if ok else f"End show issue: {note}", "success" if ok else "error")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/broadcast/replay-event")
def broadcast_replay_event(tournament):
    idx_raw = _clean_name(request.form.get("index"))
    try:
        idx = int(idx_raw)
    except ValueError:
        idx = -1
    state = _broadcast_for_tournament(tournament)
    events = list(state.get("events", []))
    if idx < 0 or idx >= len(events):
        flash("Invalid event index", "error")
        return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))
    event = events[idx]
    scene = event.get("scene", "Standings")
    msg = event.get("message", "")
    ok, note = _obs_switch_scene(tournament, scene)
    _broadcast_push_event(tournament, "replay_event", scene, f"{msg} | {note}")
    flash("Event replayed" if ok else f"Replay issue: {note}", "success" if ok else "error")
    return redirect(_next_or_default(url_for("broadcast_page", tournament=tournament)))


@app.route("/overlay/<tournament>.json")
def broadcast_overlay_payload(tournament):
    if logic.load_teams(tournament) is None:
        return {"error": "not found"}, 404
    leaderboard = _leaderboard_with_rank(tournament)[:10]
    state = _broadcast_for_tournament(tournament)
    payload = {
        "tournament": tournament,
        "enabled": bool(state.get("enabled", False)),
        "scene": state.get("scene", "Standings"),
        "message": state.get("message", ""),
        "updated_at": state.get("updated_at", ""),
        "leaderboard": leaderboard,
    }
    return payload


@app.get("/public/<token>/live.json")
def public_live_payload(token):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return {"error": "not found"}, 404
    leaderboard = _leaderboard_with_rank(tournament)
    matches = logic.load_matches(tournament) or []
    selected_no = request.args.get("match", "").strip()
    selected_match = None
    if matches:
        valid_nos = [int(m.get("match", 0) or 0) for m in matches]
        valid_nos = [n for n in valid_nos if n > 0]
        if selected_no.isdigit() and int(selected_no) in valid_nos:
            target = int(selected_no)
        else:
            target = max(valid_nos)
        selected_match = next((m for m in matches if int(m.get("match", 0) or 0) == target), None)
    else:
        target = None
    fan = _fan_hub_for_token(token)
    return {
        "tournament": tournament,
        "leaderboard": leaderboard,
        "selected_no": target,
        "selected_match": selected_match,
        "fan": fan,
    }


@app.post("/public/<token>/vote-mvp")
def public_vote_mvp(token):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return "Public page not found", 404
    team = _clean_name(request.form.get("team"))
    board = _leaderboard_with_rank(tournament)
    valid = {r["team"].lower() for r in board}
    if team.lower() not in valid:
        return redirect(url_for("public_tournament", token=token))
    fan = _fan_hub_for_token(token)
    votes = dict(fan.get("mvp_votes", {}) or {})
    votes[team] = int(votes.get(team, 0) or 0) + 1
    _set_fan_hub_for_token(token, {"mvp_votes": votes})
    return redirect(url_for("public_tournament", token=token))


@app.post("/public/<token>/predict")
def public_predict(token):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return "Public page not found", 404
    option = _clean_name(request.form.get("option"))
    board = _leaderboard_with_rank(tournament)
    valid = {str(r["team"]).lower(): str(r["team"]) for r in board if str(r.get("team", ""))}
    fan = _fan_hub_for_token(token)
    pred = dict(fan.get("predictions", {}) or {})
    canon = valid.get(option.lower())
    if canon:
        pred[canon] = int(pred.get(canon, 0) or 0) + 1
        _set_fan_hub_for_token(token, {"predictions": pred})
    return redirect(url_for("public_tournament", token=token))


@app.get("/public/<token>/share/match/<int:match_no>.png")
def public_share_match_card(token, match_no):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return "Public page not found", 404
    if not all([Image, ImageDraw, ImageFont]):
        return "Pillow required", 500
    matches = logic.load_matches(tournament) or []
    m = next((x for x in matches if int(x.get("match", 0) or 0) == int(match_no)), None)
    if not m:
        return "Match not found", 404
    img = Image.new("RGB", (1080, 1080), (34, 48, 118))
    d = ImageDraw.Draw(img)
    d.text((48, 42), f"{tournament} - Match {match_no}", font=_font(44, bold=True), fill=(240, 245, 255))
    y = 140
    for row in m.get("results", [])[:16]:
        d.text((64, y), f"{row.get('team')} | P{row.get('placement')} | K{row.get('kills')}", font=_font(28), fill=(235, 238, 255))
        y += 48
    b = io.BytesIO()
    img.save(b, format="PNG")
    b.seek(0)
    return Response(b.getvalue(), mimetype="image/png")


@app.get("/public/<token>/share/team/<team_name>.png")
def public_share_team_card(token, team_name):
    links = _load_public_links()
    tournament = links.get(token)
    if not tournament:
        return "Public page not found", 404
    if not all([Image, ImageDraw, ImageFont]):
        return "Pillow required", 500
    profile = logic.get_team_profile(tournament, team_name)
    if not profile:
        return "Team not found", 404
    img = Image.new("RGB", (1080, 1080), (52, 39, 132))
    d = ImageDraw.Draw(img)
    d.text((48, 42), f"{tournament} - Team Card", font=_font(42, bold=True), fill=(243, 245, 255))
    d.text((48, 120), profile["name"], font=_font(62, bold=True), fill=(255, 255, 255))
    lines = [
        f"Points: {profile['points']}",
        f"Kills: {profile['kills']}",
        f"Matches: {profile['matches']}",
        f"Top 3: {profile['top3']}",
        f"Momentum: {profile['momentum']['trend']}",
    ]
    y = 250
    for line in lines:
        d.text((56, y), line, font=_font(34), fill=(234, 240, 255))
        y += 64
    b = io.BytesIO()
    img.save(b, format="PNG")
    b.seek(0)
    return Response(b.getvalue(), mimetype="image/png")


@app.route("/tournaments/<tournament>/sponsors")
def sponsors_page(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    sponsors = _sponsors_for_tournament(tournament)
    metrics = _metrics_for_tournament(tournament)
    total_impressions = (
        int(metrics.get("export_jobs_done", 0) or 0) * 250
        + int(metrics.get("broadcast_events", 0) or 0) * 40
        + int(metrics.get("public_views", 0) or 0) * 3
    )
    per = int(total_impressions / max(1, len(sponsors))) if sponsors else 0
    for s in sponsors:
        s["impressions_est"] = per
        cpm = float(s.get("cpm", 0) or 0)
        s["value_est"] = round((per / 1000.0) * cpm, 2)
    return render_template(
        "sponsors.html",
        tournament=tournament,
        sponsors=sponsors,
        metrics=metrics,
        total_impressions=total_impressions,
    )


@app.post("/tournaments/<tournament>/sponsors/add")
def add_sponsor(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    name = _clean_name(request.form.get("name"))
    slot = _clean_name(request.form.get("slot")) or "overlay"
    cpm_raw = _clean_name(request.form.get("cpm")) or "0"
    try:
        cpm = float(cpm_raw)
    except ValueError:
        cpm = 0.0
    if not name:
        flash("Sponsor name required", "error")
        return redirect(_next_or_default(url_for("sponsors_page", tournament=tournament)))
    sponsors = _sponsors_for_tournament(tournament)
    sponsors.append(
        {
            "id": uuid.uuid4().hex[:8],
            "name": name,
            "slot": slot,
            "cpm": cpm,
        }
    )
    _set_sponsors_for_tournament(tournament, sponsors)
    flash("Sponsor added", "success")
    return redirect(_next_or_default(url_for("sponsors_page", tournament=tournament)))


@app.post("/tournaments/<tournament>/sponsors/delete")
def delete_sponsor(tournament):
    if logic.load_teams(tournament) is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    sid = _clean_name(request.form.get("id"))
    sponsors = _sponsors_for_tournament(tournament)
    filtered = [s for s in sponsors if str(s.get("id")) != sid]
    _set_sponsors_for_tournament(tournament, filtered)
    flash("Sponsor removed", "success")
    return redirect(_next_or_default(url_for("sponsors_page", tournament=tournament)))


@app.route("/tournaments/<tournament>/matches")
def matches_page(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))

    matches = logic.load_matches(tournament) or []
    selected_no = request.args.get("match", "").strip()
    selected_match = None

    if matches:
        valid_nos = [int(m.get("match", 0) or 0) for m in matches]
        valid_nos = [n for n in valid_nos if n > 0]
        if selected_no.isdigit() and int(selected_no) in valid_nos:
            target = int(selected_no)
        else:
            target = max(valid_nos)
        selected_match = next((m for m in matches if int(m.get("match", 0) or 0) == target), None)
    else:
        target = None

    return render_template(
        "matches.html",
        tournament=tournament,
        matches=sorted(matches, key=lambda m: int(m.get("match", 0) or 0), reverse=True),
        selected_match=selected_match,
        selected_no=target,
    )


@app.route("/tournaments/<tournament>/edit")
def edit_tournament_page(tournament):
    teams = logic.load_teams(tournament)
    if teams is None:
        flash("Tournament not found", "error")
        return redirect(url_for("home"))
    meta = logic.load_meta(tournament)
    return render_template(
        "edit_tournament.html",
        tournament=tournament,
        teams=teams,
        tournament_mode=meta.get("mode", "tournament"),
        tournament_max_teams=int(meta.get("max_teams", 0) or 0),
    )


@app.post("/tournaments/<tournament>/teams/add")
def add_team(tournament):
    team_name = _clean_name(request.form.get("team_name"))
    ok, msg = logic.add_team(tournament, team_name)
    flash(msg, "success" if ok else "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/teams/<int:index>/delete")
def delete_team(tournament, index):
    ok, msg = logic.delete_team(tournament, index)
    flash(msg, "success" if ok else "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/teams/rename")
def rename_team(tournament):
    old_name = _clean_name(request.form.get("old_name"))
    new_name = _clean_name(request.form.get("new_name"))
    ok, msg = logic.rename_team(tournament, old_name, new_name)
    flash(msg, "success" if ok else "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/match/add")
def add_match(tournament):
    before_board = _leaderboard_with_rank(tournament)
    before_leader = before_board[0]["team"] if before_board else ""
    context_id = _clean_name(request.form.get("match_context_id"))
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    selected_context = _resolve_match_context(tournament, context_id)
    updates, err = _parse_match_updates(tournament, request.form.get("rows", ""))
    if err:
        flash(err, "error")
        return redirect(url_for("tournament", tournament=tournament))
    if selected_context:
        teams = logic.load_teams(tournament) or []
        allowed = set(selected_context.get("team_keys", set()) or set())
        bad = []
        for idx, _placement, _kills in updates:
            tname = str((teams[idx] or [""])[0]).strip().lower()
            if tname not in allowed:
                bad.append((teams[idx] or [""])[0])
        if bad:
            flash(
                f"Selected lobby is {selected_context['label']}. These teams are not in that lobby: {', '.join(bad)}",
                "error",
            )
            return redirect(url_for("tournament", tournament=tournament))
    match_context_meta = (
        {"context_id": selected_context["id"], "context_label": selected_context["label"]}
        if selected_context
        else None
    )
    ok, msg = logic.update_points(tournament, updates, context=match_context_meta)
    flash(msg, "success" if ok else "error")
    if ok:
        _clear_builder_entries(tournament)
        session.pop(f"ocr_prefill::{tournament}", None)
        session.modified = True
        after_board = _leaderboard_with_rank(tournament)
        after_leader = after_board[0]["team"] if after_board else ""
        _apply_broadcast_automation(
            tournament,
            match_finished=True,
            leader_changed=(before_leader and after_leader and before_leader != after_leader),
        )
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/match-builder/add")
def add_match_builder_entry(tournament):
    teams = logic.load_teams(tournament) or []
    if not teams:
        flash("Tournament has no teams", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    team_name = _clean_name(request.form.get("team_name"))
    placement_raw = _clean_name(request.form.get("placement"))
    kills_raw = _clean_name(request.form.get("kills"))

    if not team_name:
        flash("Team name is required", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    by_name = {t[0].strip().lower(): (idx, t[0]) for idx, t in enumerate(teams)}
    picked = by_name.get(team_name.lower())
    if picked is None:
        flash("Unknown team name", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    team_idx, canonical_name = picked
    context_id = _clean_name(request.form.get("match_context_id"))
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    selected_context = _resolve_match_context(tournament, context_id)
    if selected_context and canonical_name.lower() not in set(selected_context.get("team_keys", set()) or set()):
        flash(f"{canonical_name} is not in selected lobby ({selected_context['label']})", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    try:
        placement = int(placement_raw)
        kills = int(kills_raw)
    except ValueError:
        flash("Placement and kills must be integers", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    if placement < 1 or kills < 0:
        flash("Invalid placement or kills", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    entries = _get_builder_entries(tournament)
    if any(int(e.get("index", -1)) == team_idx for e in entries):
        flash(f"{canonical_name} already added in current match", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    entries.append(
        {
            "index": team_idx,
            "team": canonical_name,
            "placement": placement,
            "kills": kills,
        }
    )
    _set_builder_entries(tournament, entries)
    flash(f"Added {canonical_name} to current match", "success")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/match-builder/undo")
def undo_match_builder_entry(tournament):
    entries = _get_builder_entries(tournament)
    if entries:
        removed = entries.pop()
        _set_builder_entries(tournament, entries)
        flash(f"Removed {removed.get('team', 'entry')}", "success")
    else:
        flash("No team entry to undo", "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/match-builder/finish")
def finish_match_builder(tournament):
    before_board = _leaderboard_with_rank(tournament)
    before_leader = before_board[0]["team"] if before_board else ""
    entries = _get_builder_entries(tournament)
    if not entries:
        flash("No team entries in current match", "error")
        return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    updates = []
    teams = logic.load_teams(tournament) or []
    context_id = _clean_name(request.form.get("match_context_id"))
    session[f"match_context::{tournament}"] = context_id
    session.modified = True
    selected_context = _resolve_match_context(tournament, context_id)
    for e in entries:
        try:
            updates.append((int(e["index"]), int(e["placement"]), int(e["kills"])))
        except Exception:
            flash("Corrupted match entry list; cleared", "error")
            _clear_builder_entries(tournament)
            return redirect(_next_or_default(url_for("tournament", tournament=tournament)))
    if selected_context:
        allowed = set(selected_context.get("team_keys", set()) or set())
        bad = []
        for idx, _p, _k in updates:
            tname = str((teams[idx] or [""])[0]).strip().lower()
            if tname not in allowed:
                bad.append((teams[idx] or [""])[0])
        if bad:
            flash(
                f"Selected lobby is {selected_context['label']}. These teams are not in that lobby: {', '.join(bad)}",
                "error",
            )
            return redirect(_next_or_default(url_for("tournament", tournament=tournament)))

    match_context_meta = (
        {"context_id": selected_context["id"], "context_label": selected_context["label"]}
        if selected_context
        else None
    )
    ok, msg = logic.update_points(tournament, updates, context=match_context_meta)
    flash(msg, "success" if ok else "error")
    if ok:
        _clear_builder_entries(tournament)
        after_board = _leaderboard_with_rank(tournament)
        after_leader = after_board[0]["team"] if after_board else ""
        _apply_broadcast_automation(
            tournament,
            match_finished=True,
            leader_changed=(before_leader and after_leader and before_leader != after_leader),
        )
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/matches/<int:match_no>/delete")
def delete_match(tournament, match_no):
    ok = logic.delete_match(tournament, match_no)
    flash("Match deleted" if ok else "Failed to delete match", "success" if ok else "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.post("/tournaments/<tournament>/matches/delete-last")
def delete_last_match(tournament):
    ok = logic.delete_last_match(tournament)
    flash("Last match deleted" if ok else "No match to delete", "success" if ok else "error")
    return redirect(_next_or_default(url_for("tournament", tournament=tournament)))


@app.route("/tournaments/<tournament>/stats")
def stats(tournament):
    stats_data = logic.get_tournament_stats(tournament)
    match_stats = logic.get_match_stats(tournament)
    return render_template(
        "stats.html",
        tournament=tournament,
        stats_data=stats_data,
        match_stats=match_stats,
    )


@app.route("/tournaments/<tournament>/head-to-head", methods=["GET", "POST"])
def head_to_head(tournament):
    teams = logic.load_teams(tournament) or []
    team_names = [t[0] for t in teams]
    result = None
    selected_a = ""
    selected_b = ""

    if request.method == "POST":
        selected_a = _clean_name(request.form.get("team_a"))
        selected_b = _clean_name(request.form.get("team_b"))
        result = logic.get_head_to_head(tournament, selected_a, selected_b)
        if result is None:
            flash("Invalid team selection", "error")

    return render_template(
        "head_to_head.html",
        tournament=tournament,
        team_names=team_names,
        result=result,
        selected_a=selected_a,
        selected_b=selected_b,
    )


@app.route("/tournaments/<tournament>/teams/<team_name>")
def team_profile(tournament, team_name):
    profile = logic.get_team_profile(tournament, team_name)
    if profile is None:
        flash("Team not found", "error")
        return redirect(url_for("tournament", tournament=tournament))
    logo_path = logic.get_team_logo(tournament, team_name)
    linked_panel = _team_panel_linked_from_tournament(tournament, team_name)
    display_logo_url = ""
    if linked_panel and linked_panel.get("logo_url"):
        display_logo_url = linked_panel.get("logo_url", "")
    else:
        display_logo_url = _logo_url(logo_path)
    return render_template(
        "team_profile.html",
        tournament=tournament,
        profile=profile,
        logo_url=display_logo_url,
        linked_team_panel=linked_panel,
    )


@app.post("/tournaments/<tournament>/teams/<team_name>/club")
def save_team_club(tournament, team_name):
    profile = logic.get_team_profile(tournament, team_name)
    if profile is None:
        flash("Team not found", "error")
        return redirect(url_for("tournament", tournament=tournament))

    payload = {
        "tagline": _clean_name(request.form.get("tagline")),
        "bio": _clean_name(request.form.get("bio")),
        "join_link": _clean_name(request.form.get("join_link")),
        "social_link": _clean_name(request.form.get("social_link")),
    }
    _set_team_club_for(tournament, team_name, payload)
    flash("Team fan club updated", "success")
    return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))


@app.post("/tournaments/<tournament>/teams/<team_name>/logo")
def upload_logo(tournament, team_name):
    file = request.files.get("logo")
    if not file or not file.filename:
        flash("Pick an image file", "error")
        return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Allowed image types: png, jpg, jpeg, webp", "error")
        return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))

    safe_team = secure_filename(team_name) or "team"
    safe_tourney = secure_filename(tournament) or "tournament"
    filename = f"{safe_tourney}_{safe_team}{ext}"
    target = UPLOAD_DIR / filename
    file.save(target)

    logic.set_team_logo(tournament, team_name, f"uploads/{filename}")
    flash("Logo updated", "success")
    return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))


@app.post("/tournaments/<tournament>/teams/<team_name>/link-universal")
def link_team_panel(tournament, team_name):
    code = _clean_name(request.form.get("team_code", "")).upper()
    panel = _team_panel_for_code(code)
    if not panel:
        flash("Invalid team code.", "error")
        return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))
    ok, msg = _can_link_code_to_team(code, team_name)
    if not ok:
        flash(msg, "error")
        return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))
    _set_linked_team_code(tournament, team_name, code)
    flash(f"Linked to team panel {panel.get('name', code)}.", "success")
    return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))


@app.post("/tournaments/<tournament>/teams/<team_name>/push-universal")
def push_team_panel_performance(tournament, team_name):
    code = _clean_name(request.form.get("team_code", "")).upper() or _linked_team_code(tournament, team_name)
    ok, msg = _push_tournament_team_to_panel(tournament, team_name, code)
    if ok:
        panel = _team_panel_for_code(code)
        proof = request.files.get("proof")
        if panel and proof and proof.filename:
            ext = Path(proof.filename).suffix.lower()
            if ext in ALLOWED_EXTENSIONS or ext in {".pdf"}:
                filename = f"proof_{secure_filename(code.lower())}_{uuid.uuid4().hex[:10]}{ext}"
                target = UPLOAD_DIR / filename
                proof.save(target)
                pending = [dict(x) for x in (panel.get("pending_requests", []) or []) if isinstance(x, dict)]
                for row in pending:
                    if str(row.get("id", "")) == f"{_slugify(tournament)}::{_slugify(team_name)}":
                        row["proof_path"] = f"uploads/{filename}"
                        roster_text = request.form.get("roster_snapshot", "")
                        if roster_text:
                            row["roster_snapshot"] = [x[:60] for x in re.split(r"[\r\n,]+", str(roster_text)) if _clean_name(x)][:8]
                        break
                panel["pending_requests"] = pending
                _save_team_panel(panel)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("team_profile", tournament=tournament, team_name=team_name))


@app.post("/tournaments/<tournament>/assets/upload")
def upload_asset_background(tournament):
    back_to = _next_or_default(url_for("exports_page", tournament=tournament))
    key = _clean_name(request.form.get("key"))
    if key not in {"leaderboard_bg", "poster_bg", "stats_bg"}:
        flash("Invalid asset key", "error")
        return redirect(back_to)

    file = request.files.get("asset")
    if not file or not file.filename:
        flash("Pick an image file", "error")
        return redirect(back_to)

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        flash("Allowed image types: png, jpg, jpeg, webp", "error")
        return redirect(back_to)

    safe_tourney = secure_filename(tournament) or "tournament"
    filename = f"{safe_tourney}_{key}{ext}"
    out = UPLOAD_DIR / filename
    file.save(out)
    stored_path = f"uploads/{filename}"
    logic.set_asset(tournament, key, stored_path)
    saved = logic.get_asset(tournament, key)

    # If logic-layer write fails (e.g., transient file lock), force-write asset JSON.
    if str(saved) != str(stored_path):
        assets_file = DATA_DIR / "tournaments" / f"{tournament}_assets.json"
        assets = _load_json_file(assets_file, {"leaderboard_bg": "", "poster_bg": "", "stats_bg": ""})
        assets[key] = stored_path
        _save_json_file(assets_file, assets)
        try:
            logic._assets_cache.pop(tournament, None)  # type: ignore[attr-defined]
        except Exception:
            pass
        saved = logic.get_asset(tournament, key)

    if str(saved) == str(stored_path):
        flash(f"{key} updated: {stored_path}", "success")
    else:
        flash(f"Failed to save {key}. Please retry.", "error")
    return redirect(back_to)


@app.post("/tournaments/<tournament>/assets/clear")
def clear_asset_background(tournament):
    back_to = _next_or_default(url_for("exports_page", tournament=tournament))
    key = _clean_name(request.form.get("key"))
    if key not in {"leaderboard_bg", "poster_bg", "stats_bg"}:
        flash("Invalid asset key", "error")
    else:
        logic.set_asset(tournament, key, "")
        saved = logic.get_asset(tournament, key)
        if str(saved) != "":
            assets_file = DATA_DIR / "tournaments" / f"{tournament}_assets.json"
            assets = _load_json_file(assets_file, {"leaderboard_bg": "", "poster_bg": "", "stats_bg": ""})
            assets[key] = ""
            _save_json_file(assets_file, assets)
            try:
                logic._assets_cache.pop(tournament, None)  # type: ignore[attr-defined]
            except Exception:
                pass
            saved = logic.get_asset(tournament, key)
        if str(saved) == "":
            flash(f"{key} cleared", "success")
        else:
            flash(f"Failed to clear {key}", "error")
    return redirect(back_to)


@app.route("/exports/<path:filename>")
def download_export(filename):
    return send_from_directory(str(EXPORTS_DIR), filename, as_attachment=True)


@app.get("/tournaments/<tournament>/leaderboard.csv")
def export_leaderboard_csv(tournament):
    rows = _leaderboard_with_rank(tournament)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Rank", "Team", "Points", "Kills", "Matches", "Top3"])
    for row in rows:
        writer.writerow(
            [row["rank"], row["team"], row["points"], row["kills"], row["matches"], row["top3"]]
        )
    content = output.getvalue()
    return Response(
        content,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={secure_filename(tournament)}_leaderboard.csv"},
    )


@app.get("/tournaments/<tournament>/matches.csv")
def export_matches_csv(tournament):
    matches = logic.load_matches(tournament) or []
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Match", "Team", "Placement", "Kills"])
    for match in matches:
        for row in match.get("results", []):
            writer.writerow(
                [match.get("match"), row.get("team"), row.get("placement"), row.get("kills")]
            )
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={secure_filename(tournament)}_matches.csv"},
    )


@app.post("/tournaments/<tournament>/export/leaderboard-image")
def export_leaderboard_image(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    rows = _leaderboard_with_rank(tournament)
    if not rows:
        flash("No leaderboard data to export", "error")
        return redirect(url_for("tournament", tournament=tournament))
    img = _render_leaderboard_image(tournament, rows, "Overall")
    fname = _save_export_image(tournament, "leaderboard", img)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/leaderboard-16x9")
def export_leaderboard_16x9_image(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    rows = _leaderboard_with_rank(tournament)
    if not rows:
        flash("No leaderboard data to export", "error")
        return redirect(url_for("tournament", tournament=tournament))
    img = _render_leaderboard_image(tournament, rows, "Overall 16:9", size=(1920, 1080))
    fname = _save_export_image(tournament, "leaderboard_16x9", img)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/slotlist-image")
def export_slotlist_image(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    teams = logic.load_teams(tournament) or []
    if not teams:
        flash("No teams to export", "error")
        return redirect(url_for("tournament", tournament=tournament))
    img = _render_slotlist_image(tournament, teams)
    fname = _save_export_image(tournament, "slotlist", img)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/stats-image")
def export_stats_image(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    stats_data = logic.get_tournament_stats(tournament)
    if not stats_data:
        flash("Not enough data for stats export", "error")
        return redirect(url_for("tournament", tournament=tournament))
    img = _render_stats_image(tournament, stats_data)
    fname = _save_export_image(tournament, "stats", img)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/poster-image")
def export_poster_image(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    rows = _leaderboard_with_rank(tournament)
    if not rows:
        flash("No leaderboard data for poster export", "error")
        return redirect(url_for("tournament", tournament=tournament))
    img = _render_poster_image(tournament, rows)
    fname = _save_export_image(tournament, "poster", img)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/replay-video")
def export_replay_video(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    try:
        fname, note = _export_replay_video(tournament, with_voiceover=False)
        flash(f"Exported {fname}. {note}", "success")
    except Exception as exc:
        flash(f"Replay export failed: {exc}", "error")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/replay-video-voice")
def export_replay_video_voice(tournament):
    if not _require_media_libs():
        return redirect(url_for("tournament", tournament=tournament))
    try:
        states = _build_replay_states(tournament)
        segs = _build_replay_narration_segments(tournament, states)
        script = "\n".join(segs) if segs else _build_replay_narration_script(tournament)
        script_name = _save_export_text(tournament, "replay_narration", script)
        style_key = _current_voice_style_key(tournament)
        fname, note = _export_replay_video(tournament, with_voiceover=True, voice_style=style_key)
        msg = f"Exported {fname}. {note} Narration saved as {script_name}."
        level = "success"
        low = note.lower()
        if "without audio" in low or "audio stream missing" in low:
            level = "error"
        flash(msg, level)
    except Exception as exc:
        flash(f"Voice replay export failed: {exc}", "error")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/storyline-script")
def export_storyline_script(tournament):
    highlights = _build_storyline_highlights(tournament)
    body = f"{tournament} storyline highlights\n\n" + "\n".join(f"- {h}" for h in highlights)
    fname = _save_export_text(tournament, "storyline", body)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


@app.post("/tournaments/<tournament>/export/narration-script")
def export_narration_script(tournament):
    script = _build_replay_narration_script(tournament)
    fname = _save_export_text(tournament, "replay_narration", script)
    flash(f"Exported {fname}", "success")
    return redirect(url_for("tournament", tournament=tournament))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
