import os
import json
import shutil
import tempfile

# -------------------------------------------------
# FILE HELPERS
# -------------------------------------------------

BASE_DIR = os.getcwd()
TOURNAMENTS_DIRNAME = "tournaments"

_teams_cache = {}
_matches_cache = {}
_logos_cache = {}
_assets_cache = {}
_meta_cache = {}


def set_base_dir(path):
    global BASE_DIR
    old_base = BASE_DIR
    BASE_DIR = path or os.getcwd()
    _ensure_dir(_tournaments_dir())
    _migrate_legacy_files(old_base, _tournaments_dir())
    _migrate_appdata_if_present(_tournaments_dir())


def _appdata_tournaments_dir():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return os.path.join(appdata, "tournamentgui", "tournaments")


def _migrate_appdata_if_present(dest_dir):
    src_dir = _appdata_tournaments_dir()
    if not src_dir or not os.path.isdir(src_dir):
        return
    # Only migrate if destination is empty (avoid overwriting)
    try:
        existing = [f for f in os.listdir(dest_dir) if f.endswith(".txt")]
        if existing:
            return
    except Exception:
        return
    _migrate_legacy_files(src_dir, dest_dir)


def _tournaments_dir():
    return os.path.join(BASE_DIR, TOURNAMENTS_DIRNAME)


def _ensure_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        pass


def _safe_backup(path):
    try:
        if os.path.exists(path):
            shutil.copy2(path, f"{path}.bak")
    except Exception:
        pass


def _atomic_write(path, write_fn):
    _ensure_dir(os.path.dirname(path))
    _safe_backup(path)
    fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(path), dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            write_fn(f)
        os.replace(tmp_path, path)
        return True
    except Exception:
        try:
            os.remove(tmp_path)
        except Exception:
            pass
        return False


def _load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        backup = f"{path}.bak"
        if os.path.exists(backup):
            try:
                with open(backup, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return default


def _looks_like_tournament(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            line = f.readline().strip()
        return ". " in line and "|" in line
    except Exception:
        return False


def _migrate_legacy_files(src_dir, dest_dir):
    if not src_dir or src_dir == dest_dir:
        return
    try:
        for fname in os.listdir(src_dir):
            if fname.endswith(".txt"):
                src = os.path.join(src_dir, fname)
                if not os.path.isfile(src) or not _looks_like_tournament(src):
                    continue
                dest = os.path.join(dest_dir, fname)
                try:
                    shutil.move(src, dest)
                except Exception:
                    pass

                base = fname[:-4]
                for suffix in ("_matches.json", "_logos.json", "_assets.json"):
                    extra = os.path.join(src_dir, f"{base}{suffix}")
                    if os.path.exists(extra):
                        try:
                            shutil.move(extra, os.path.join(dest_dir, f"{base}{suffix}"))
                        except Exception:
                            pass
    except Exception:
        pass


def tournament_file(name):
    return os.path.join(_tournaments_dir(), f"{name}.txt")

def match_file(name):
    return os.path.join(_tournaments_dir(), f"{name}_matches.json")
def logos_file(name):
    return os.path.join(_tournaments_dir(), f"{name}_logos.json")
def assets_file(name):
    return os.path.join(_tournaments_dir(), f"{name}_assets.json")
def meta_file(name):
    return os.path.join(_tournaments_dir(), f"{name}_meta.json")


def _default_meta():
    return {"mode": "tournament", "max_teams": 0}


def load_meta(name):
    if name in _meta_cache:
        return _meta_cache[name]
    raw = _load_json(meta_file(name), _default_meta())
    meta = _default_meta()
    if isinstance(raw, dict):
        mode = str(raw.get("mode", "tournament")).strip().lower()
        meta["mode"] = "scrim" if mode == "scrim" else "tournament"
        try:
            max_teams = int(raw.get("max_teams", 0) or 0)
        except Exception:
            max_teams = 0
        meta["max_teams"] = max(0, max_teams)
    _meta_cache[name] = meta
    return meta


def tournament_mode(name):
    return load_meta(name).get("mode", "tournament")


# -------------------------------------------------
# TOURNAMENT MANAGEMENT
# -------------------------------------------------

def list_tournaments():
    _ensure_dir(_tournaments_dir())
    try:
        return [f[:-4] for f in os.listdir(_tournaments_dir()) if f.endswith(".txt")]
    except Exception:
        return []


def _normalize_team_name(name):
    return (name or "").strip()

def create_tournament(name, teams, mode="tournament"):
    _ensure_dir(_tournaments_dir())
    if os.path.exists(tournament_file(name)):
        return False, "Tournament already exists"
    mode_key = str(mode or "tournament").strip().lower()
    if mode_key not in ("tournament", "scrim"):
        mode_key = "tournament"

    clean_teams = []
    seen = set()
    for t in teams or []:
        cleaned = _normalize_team_name(t)
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        clean_teams.append(cleaned)

    if len(clean_teams) < 1:
        return False, "Add at least one team"
    if mode_key == "scrim" and len(clean_teams) > 20:
        return False, "Scrim mode allows maximum 20 teams"

    def write_teams_file(f):
        for i, team in enumerate(clean_teams, start=1):
            f.write(f"{i}. {team} | 0 | 0 | 0 | 0\n")

    if not _atomic_write(tournament_file(name), write_teams_file):
        return False, "Failed to save tournament"

    _atomic_write(match_file(name), lambda f: json.dump([], f))
    _atomic_write(logos_file(name), lambda f: json.dump({}, f))
    _atomic_write(
        assets_file(name),
        lambda f: json.dump({"leaderboard_bg": "", "poster_bg": "", "stats_bg": ""}, f),
    )
    _atomic_write(
        meta_file(name),
        lambda f: json.dump(
            {
                "mode": mode_key,
                "max_teams": 20 if mode_key == "scrim" else 0,
            },
            f,
        ),
    )

    _teams_cache.pop(name, None)
    _matches_cache.pop(name, None)
    _logos_cache.pop(name, None)
    _assets_cache.pop(name, None)
    _meta_cache.pop(name, None)

    return True, "Tournament created successfully"

def delete_tournament(name):
    for path in (
        tournament_file(name),
        match_file(name),
        logos_file(name),
        assets_file(name),
        meta_file(name),
    ):
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
    _teams_cache.pop(name, None)
    _matches_cache.pop(name, None)
    _logos_cache.pop(name, None)
    _assets_cache.pop(name, None)
    _meta_cache.pop(name, None)


def rename_tournament(old_name, new_name):
    if not new_name:
        return False, "New name cannot be empty"

    if os.path.exists(tournament_file(new_name)):
        return False, "Tournament already exists"

    if not os.path.exists(tournament_file(old_name)):
        return False, "Tournament not found"

    try:
        os.rename(tournament_file(old_name), tournament_file(new_name))
    except Exception:
        return False, "Failed to rename tournament"

    if os.path.exists(match_file(old_name)):
        try:
            os.rename(match_file(old_name), match_file(new_name))
        except Exception:
            return False, "Failed to rename match file"
    if os.path.exists(logos_file(old_name)):
        try:
            os.rename(logos_file(old_name), logos_file(new_name))
        except Exception:
            return False, "Failed to rename logos file"
    if os.path.exists(assets_file(old_name)):
        try:
            os.rename(assets_file(old_name), assets_file(new_name))
        except Exception:
            return False, "Failed to rename assets file"
    if os.path.exists(meta_file(old_name)):
        try:
            os.rename(meta_file(old_name), meta_file(new_name))
        except Exception:
            return False, "Failed to rename metadata file"

    _teams_cache.pop(old_name, None)
    _matches_cache.pop(old_name, None)
    _logos_cache.pop(old_name, None)
    _assets_cache.pop(old_name, None)
    _meta_cache.pop(old_name, None)

    return True, "Tournament renamed successfully"


# -------------------------------------------------
# TEAM DATA
# -------------------------------------------------

def load_teams(name):
    if name in _teams_cache:
        return _teams_cache[name]
    if not os.path.exists(tournament_file(name)):
        return None

    def _read_teams(path):
        teams = []
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    if "|" not in line:
                        continue

                    left, right = line.strip().split("|", 1)
                    if ". " not in left:
                        continue
                    team_name = left.split(". ", 1)[1].strip()
                    try:
                        data = [int(x.strip()) for x in right.split("|")]
                    except Exception:
                        data = []

                    while len(data) < 4:
                        data.append(0)

                    points, kills, matches, top3 = data
                    teams.append([team_name, points, kills, matches, top3])
        except Exception:
            return None
        return teams

    teams = _read_teams(tournament_file(name))
    if teams is None:
        backup = f"{tournament_file(name)}.bak"
        if os.path.exists(backup):
            teams = _read_teams(backup)
    if teams is None:
        return None

    _teams_cache[name] = teams
    return teams

def save_teams(name, teams):
    def write_teams(f):
        for i, t in enumerate(teams, start=1):
            f.write(f"{i}. {t[0]} | {t[1]} | {t[2]} | {t[3]} | {t[4]}\n")

    ok = _atomic_write(tournament_file(name), write_teams)
    if ok:
        _teams_cache[name] = teams
    return ok

def add_team(name, team_name):
    teams = load_teams(name)
    if teams is None:
        return False, "Tournament not found"
    meta = load_meta(name)
    max_teams = int(meta.get("max_teams", 0) or 0)
    if max_teams > 0 and len(teams) >= max_teams:
        return False, f"Max {max_teams} teams allowed for this {meta.get('mode', 'tournament')}"

    cleaned = _normalize_team_name(team_name)
    if not cleaned:
        return False, "Team name cannot be empty"

    if any(t[0].strip().lower() == cleaned.lower() for t in teams):
        return False, "Team already exists"

    teams.append([cleaned, 0, 0, 0, 0])
    if not save_teams(name, teams):
        return False, "Failed to save team"
    return True, "Team added"

def rename_team(name, old_team_name, new_team_name):
    teams = load_teams(name)
    if teams is None:
        return False, "Tournament not found"

    old_clean = _normalize_team_name(old_team_name)
    new_clean = _normalize_team_name(new_team_name)
    if not old_clean:
        return False, "Current team name cannot be empty"
    if not new_clean:
        return False, "New team name cannot be empty"

    old_key = old_clean.lower()
    target_index = None
    for i, team_row in enumerate(teams):
        if team_row[0].strip().lower() == old_key:
            target_index = i
            break
    if target_index is None:
        return False, "Team not found"

    if teams[target_index][0].strip().lower() != new_clean.lower():
        for i, team_row in enumerate(teams):
            if i != target_index and team_row[0].strip().lower() == new_clean.lower():
                return False, "Team already exists"

    original_team_name = teams[target_index][0]
    updated_teams = [list(t) for t in teams]
    updated_teams[target_index][0] = new_clean

    matches = load_matches(name) or []
    updated_matches = []
    for m in matches:
        new_match = dict(m)
        new_results = []
        for r in m.get("results", []):
            new_row = dict(r)
            team_name = str(new_row.get("team", "")).strip().lower()
            if team_name == old_key:
                new_row["team"] = new_clean
            new_results.append(new_row)
        new_match["results"] = new_results
        updated_matches.append(new_match)

    logos = load_logos(name) or {}
    updated_logos = dict(logos)
    rename_logo_key = None
    for key in updated_logos.keys():
        if str(key).strip().lower() == old_key:
            rename_logo_key = key
            break
    if rename_logo_key is not None:
        logo_path = updated_logos.pop(rename_logo_key)
        updated_logos[new_clean] = logo_path

    if not save_teams(name, updated_teams):
        return False, "Failed to save teams"

    if not _atomic_write(match_file(name), lambda f: json.dump(updated_matches, f, indent=2)):
        save_teams(name, teams)
        return False, "Failed to update match history"
    _matches_cache[name] = updated_matches

    if not _atomic_write(logos_file(name), lambda f: json.dump(updated_logos, f, indent=2)):
        save_teams(name, teams)
        _atomic_write(match_file(name), lambda f: json.dump(matches, f, indent=2))
        _matches_cache[name] = matches
        return False, "Failed to update team logos"
    _logos_cache[name] = updated_logos

    if original_team_name == new_clean:
        return True, "Team name unchanged"
    return True, "Team renamed"

def delete_team(name, index):
    teams = load_teams(name)
    if teams is None:
        return False, "Tournament not found"

    if index < 0 or index >= len(teams):
        return False, "Invalid team index"

    teams.pop(index)
    save_teams(name, teams)
    return True, "Team deleted"


# -------------------------------------------------
# POINT SYSTEM
# -------------------------------------------------

def placement_points(pos):
    table = {
        1: 12, 2: 9, 3: 8, 4: 7, 5: 6,
        6: 5, 7: 4, 8: 3, 9: 2, 10: 1
    }
    return table.get(pos, 0)


# -------------------------------------------------
# MATCH HANDLING
# -------------------------------------------------

def load_matches(name):
    if name in _matches_cache:
        return _matches_cache[name]
    data = _load_json(match_file(name), [])
    _matches_cache[name] = data
    return data

def save_match(name, match_results, context=None):
    matches = load_matches(name)
    match_number = len(matches) + 1

    row = {
        "match": match_number,
        "results": match_results
    }
    if isinstance(context, dict):
        cid = str(context.get("context_id", "") or "").strip()
        clabel = str(context.get("context_label", "") or "").strip()
        if cid:
            row["context_id"] = cid
        if clabel:
            row["context_label"] = clabel

    matches.append(row)

    ok = _atomic_write(match_file(name), lambda f: json.dump(matches, f, indent=2))
    if not ok:
        return None
    _matches_cache[name] = matches

    return match_number


# -------------------------------------------------
# UPDATE POINTS
# -------------------------------------------------

def update_points(name, updates, context=None):
    teams = load_teams(name)
    if teams is None:
        return False, "Tournament not found"

    used = set()
    match_results = []

    for index, placement, kills in updates:
        if (
            not isinstance(index, int)
            or not isinstance(placement, int)
            or not isinstance(kills, int)
        ):
            return False, "Invalid team entry"
        if index in used or index < 0 or index >= len(teams):
            return False, "Invalid team entry"
        if placement < 1 or kills < 0:
            return False, "Invalid placement or kills"

        team = teams[index]

        team[1] += placement_points(placement) + kills
        team[2] += kills
        team[3] += 1
        if placement <= 3:
            team[4] += 1

        match_results.append({
            "team": team[0],
            "placement": placement,
            "kills": kills
        })

        used.add(index)

    if save_match(name, match_results, context=context) is None:
        return False, "Failed to save match"

    if not save_teams(name, teams):
        return False, "Failed to save teams"

    return True, "Match recorded and stats updated"


# -------------------------------------------------
# LEADERBOARD
# -------------------------------------------------

def get_leaderboard(name):
    teams = load_teams(name)
    if not teams:
        return None

    return sorted(teams, key=lambda x: (x[1], x[2]), reverse=True)


def get_leaderboard_for_match(name, match_no):
    teams = load_teams(name)
    matches = load_matches(name)
    if not teams or not matches:
        return None

    match = next((m for m in matches if m.get("match") == match_no), None)
    if not match:
        return None

    # Build a points map for this single match
    by_team = {t[0]: [t[0], 0, 0, 0, 0] for t in teams}
    for r in match.get("results", []):
        team_name = r.get("team")
        placement = r.get("placement", 0)
        kills = r.get("kills", 0)
        if team_name not in by_team:
            by_team[team_name] = [team_name, 0, 0, 0, 0]
        points = placement_points(placement) + kills
        by_team[team_name][1] = points
        by_team[team_name][2] = kills
        by_team[team_name][3] = 1
        if placement and placement <= 3:
            by_team[team_name][4] = 1

    return sorted(by_team.values(), key=lambda x: (x[1], x[2]), reverse=True)


def get_leaderboard_up_to_match(name, match_no):
    teams = load_teams(name)
    matches = load_matches(name)
    if not teams:
        return None

    if not matches:
        return sorted([list(t) for t in teams], key=lambda x: (x[1], x[2]), reverse=True)

    # Start from zero and apply matches in order up to match_no.
    by_team = {t[0]: [t[0], 0, 0, 0, 0] for t in teams}
    target = max(0, int(match_no or 0))
    for m in matches:
        m_no = int(m.get("match", 0) or 0)
        if m_no <= 0 or m_no > target:
            continue
        for r in m.get("results", []):
            team_name = r.get("team")
            placement = int(r.get("placement", 0) or 0)
            kills = int(r.get("kills", 0) or 0)
            if team_name not in by_team:
                by_team[team_name] = [team_name, 0, 0, 0, 0]
            by_team[team_name][1] += placement_points(placement) + kills
            by_team[team_name][2] += kills
            by_team[team_name][3] += 1
            if placement and placement <= 3:
                by_team[team_name][4] += 1

    return sorted(by_team.values(), key=lambda x: (x[1], x[2]), reverse=True)


# -------------------------------------------------
# STATS & INSIGHTS
# -------------------------------------------------

def get_tournament_stats(name):
    teams = load_teams(name)
    matches = load_matches(name)

    if not teams or not matches:
        return None

    # Total kills across all teams
    total_kills = sum(t[2] for t in teams)

    most_kills_team = max(teams, key=lambda t: t[2])
    most_consistent = max(teams, key=lambda t: t[4])

    highest_single = max(
        (r for m in matches for r in m["results"]),
        key=lambda x: x["kills"]
    )

    total_matches = len(matches)
    if total_matches <= 0:
        return None
    avg_kills = round(total_kills / total_matches, 2)

    return {
        "total_matches": total_matches,
        "most_kills_team": (most_kills_team[0], most_kills_team[2]),
        "highest_single_match": (highest_single["team"], highest_single["kills"]),
        "average_kills": avg_kills,
        "most_consistent": (most_consistent[0], most_consistent[4]),
    }


def get_match_stats(name):
    matches = load_matches(name)
    stats = []

    for m in matches:
        winner = min(m["results"], key=lambda x: x["placement"])
        killer = max(m["results"], key=lambda x: x["kills"])

        stats.append({
            "match": m["match"],
            "winner": winner["team"],
            "top_killer": killer["team"],
            "kills": killer["kills"]
        })

    return stats

def get_team_profile(tournament, team_name):
    teams = load_teams(tournament)
    matches = load_matches(tournament)

    if not teams:
        return None

    team_map = {t[0]: t for t in teams}
    team = team_map.get(team_name)
    if not team:
        return None

    _, points, kills, matches_played, top3 = team

    history = []
    total_placement = 0
    best_kills = 0

    for m in matches:
        for r in m["results"]:
            if r["team"] == team_name:
                history.append({
                    "match": m["match"],
                    "placement": r["placement"],
                    "kills": r["kills"],
                })
                total_placement += r["placement"]
                best_kills = max(best_kills, r["kills"])

    avg_placement = round(total_placement / len(history), 2) if history else 0
    avg_kills = round(kills / matches_played, 2) if matches_played else 0

    momentum = get_team_momentum(tournament, team_name, window=3)

    return {
        "name": team_name,
        "points": points,
        "kills": kills,
        "matches": matches_played,
        "top3": top3,
        "avg_kills": avg_kills,
        "avg_placement": avg_placement,
        "best_kills": best_kills,
        "history": history,
        "momentum": momentum,
    }


def get_team_momentum(tournament, team_name, window=3):
    teams = load_teams(tournament)
    matches = load_matches(tournament)
    if not teams or not matches:
        return {
            "trend": "No data",
            "recent_avg": 0.0,
            "previous_avg": 0.0,
            "delta": 0.0,
            "window": int(max(1, window)),
        }

    w = int(max(1, window))
    total_matches = len(matches)
    per_match_points = [0 for _ in range(total_matches)]

    for m in matches:
        m_no = int(m.get("match", 0) or 0)
        if m_no <= 0 or m_no > total_matches:
            continue
        for r in m.get("results", []):
            if r.get("team") != team_name:
                continue
            placement = int(r.get("placement", 0) or 0)
            kills = int(r.get("kills", 0) or 0)
            per_match_points[m_no - 1] = placement_points(placement) + kills
            break

    recent = per_match_points[-w:]
    prev_start = max(0, total_matches - (2 * w))
    previous = per_match_points[prev_start:max(prev_start, total_matches - w)]

    recent_avg = round(sum(recent) / max(1, len(recent)), 2)
    previous_avg = round(sum(previous) / max(1, len(previous)), 2) if previous else 0.0
    delta = round(recent_avg - previous_avg, 2)

    if delta >= 4:
        trend = "Hot"
    elif delta >= 1:
        trend = "Rising"
    elif delta <= -4:
        trend = "Cooling"
    elif delta <= -1:
        trend = "Dip"
    else:
        trend = "Stable"

    return {
        "trend": trend,
        "recent_avg": recent_avg,
        "previous_avg": previous_avg,
        "delta": delta,
        "window": w,
    }


def get_head_to_head(tournament, team_a, team_b):
    teams = load_teams(tournament)
    matches = load_matches(tournament)
    if not teams:
        return None

    if not team_a or not team_b:
        return None
    if team_a.strip().lower() == team_b.strip().lower():
        return None

    name_map = {t[0].strip().lower(): t[0] for t in teams}
    a_key = team_a.strip().lower()
    b_key = team_b.strip().lower()
    if a_key not in name_map or b_key not in name_map:
        return None

    a_name = name_map[a_key]
    b_name = name_map[b_key]

    team_stats = {t[0]: t for t in teams}
    a_row = team_stats.get(a_name, [a_name, 0, 0, 0, 0])
    b_row = team_stats.get(b_name, [b_name, 0, 0, 0, 0])

    direct_matches = 0
    a_direct_wins = 0
    b_direct_wins = 0
    a_direct_place_total = 0
    b_direct_place_total = 0

    for m in matches or []:
        a_res = None
        b_res = None
        for r in m.get("results", []):
            tname = str(r.get("team", "")).strip().lower()
            if tname == a_key:
                a_res = r
            elif tname == b_key:
                b_res = r
        if not a_res or not b_res:
            continue

        direct_matches += 1
        a_place = int(a_res.get("placement", 0) or 0)
        b_place = int(b_res.get("placement", 0) or 0)
        a_direct_place_total += a_place
        b_direct_place_total += b_place
        if a_place and b_place:
            if a_place < b_place:
                a_direct_wins += 1
            elif b_place < a_place:
                b_direct_wins += 1

    a_momentum = get_team_momentum(tournament, a_name, window=3)
    b_momentum = get_team_momentum(tournament, b_name, window=3)

    return {
        "team_a": {
            "name": a_name,
            "points": int(a_row[1]),
            "kills": int(a_row[2]),
            "matches": int(a_row[3]),
            "top3": int(a_row[4]),
            "momentum": a_momentum.get("trend", "No data"),
            "recent_avg": a_momentum.get("recent_avg", 0.0),
        },
        "team_b": {
            "name": b_name,
            "points": int(b_row[1]),
            "kills": int(b_row[2]),
            "matches": int(b_row[3]),
            "top3": int(b_row[4]),
            "momentum": b_momentum.get("trend", "No data"),
            "recent_avg": b_momentum.get("recent_avg", 0.0),
        },
        "direct": {
            "matches": direct_matches,
            "a_wins": a_direct_wins,
            "b_wins": b_direct_wins,
            "a_avg_place": round(a_direct_place_total / direct_matches, 2)
            if direct_matches else 0.0,
            "b_avg_place": round(b_direct_place_total / direct_matches, 2)
            if direct_matches else 0.0,
        },
    }


# -------------------------------------------------
# TEAM LOGOS
# -------------------------------------------------

def load_logos(name):
    if name in _logos_cache:
        return _logos_cache[name]
    data = _load_json(logos_file(name), {})
    _logos_cache[name] = data
    return data

def set_team_logo(tournament, team_name, path):
    logos = load_logos(tournament)
    logos[team_name] = path
    ok = _atomic_write(logos_file(tournament), lambda f: json.dump(logos, f, indent=2))
    if ok:
        _logos_cache[tournament] = logos

def get_team_logo(tournament, team_name):
    logos = load_logos(tournament)
    return logos.get(team_name, "")


def load_assets(name):
    if name in _assets_cache:
        return _assets_cache[name]
    data = _load_json(
        assets_file(name),
        {"leaderboard_bg": "", "poster_bg": "", "stats_bg": ""},
    )
    _assets_cache[name] = data
    return data

def save_assets(name, assets):
    ok = _atomic_write(assets_file(name), lambda f: json.dump(assets, f, indent=2))
    if ok:
        _assets_cache[name] = assets

def set_asset(name, key, value):
    assets = load_assets(name)
    assets[key] = value
    save_assets(name, assets)

def get_asset(name, key):
    assets = load_assets(name)
    return assets.get(key, "")


def _rebuild_team_totals_from_matches(tournament, matches):
    teams = load_teams(tournament)
    if teams is None:
        return False

    team_index = {t[0]: i for i, t in enumerate(teams)}

    for t in teams:
        t[1] = 0  # points
        t[2] = 0  # kills
        t[3] = 0  # matches
        t[4] = 0  # top3

    for match in matches:
        for r in match["results"]:
            idx = team_index.get(r["team"])
            if idx is None:
                continue
            placement = r["placement"]
            kills = r["kills"]

            teams[idx][1] += placement_points(placement) + kills
            teams[idx][2] += kills
            teams[idx][3] += 1
            if placement <= 3:
                teams[idx][4] += 1

    if not save_teams(tournament, teams):
        return False
    return True


def delete_match(tournament, match_no):
    matches = load_matches(tournament)
    if not matches:
        return False

    filtered = [m for m in matches if m.get("match") != match_no]
    if len(filtered) == len(matches):
        return False

    # Keep numbering continuous after deletion.
    for i, m in enumerate(filtered, start=1):
        m["match"] = i

    if not _atomic_write(match_file(tournament), lambda f: json.dump(filtered, f, indent=2)):
        return False
    _matches_cache[tournament] = filtered

    return _rebuild_team_totals_from_matches(tournament, filtered)


def delete_last_match(tournament):
    matches = load_matches(tournament)
    if not matches:
        return False

    matches = matches[:-1]
    if not _atomic_write(match_file(tournament), lambda f: json.dump(matches, f, indent=2)):
        return False
    _matches_cache[tournament] = matches

    return _rebuild_team_totals_from_matches(tournament, matches)


