"""
Transit graph lookup, multi-line exact platform/direction calculator, and session store for Namma Vazhi.
"""

from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock
import uuid

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
TRANSIT_GRAPH_PATH = DATA_DIR / "bangalore_transit_graph.json"
DEMO_SCENARIOS_PATH = DATA_DIR / "demo_scenarios.json"
SESSIONS_PATH = DATA_DIR / "sessions.json"

_TRANSIT_GRAPH_CACHE: dict | None = None
_SESSIONS_CACHE: dict[str, dict] | None = None
_SESSION_LOCK = Lock()

# Default language is English ('en'). Destination always starts empty until chosen after photo upload.
DEFAULT_TRIP_CONFIG = {
    "origin": "",
    "destination": "",
    "preferred_language": "en",
    "mobility_mode": "lift_priority",
}


def load_transit_graph() -> dict:
    """
    What: Loads and caches the Bengaluru Namma Metro & BMTC transit graph from data/bangalore_transit_graph.json.
    Where: Called in backend/main.py and internally in backend/transit_service.py.
    """
    global _TRANSIT_GRAPH_CACHE
    if _TRANSIT_GRAPH_CACHE is None:
        with TRANSIT_GRAPH_PATH.open("r", encoding="utf-8") as file_handle:
            _TRANSIT_GRAPH_CACHE = json.load(file_handle)
    return _TRANSIT_GRAPH_CACHE


def load_demo_scenarios() -> list[dict]:
    """
    What: Reads the 5 sample Bengaluru transit signboard scenarios from data/demo_scenarios.json.
    Where: Called in GET /scenarios and POST /analyze-scene inside backend/main.py.
    """
    with DEMO_SCENARIOS_PATH.open("r", encoding="utf-8") as file_handle:
        return json.load(file_handle)


def load_sessions_from_disk() -> dict[str, dict]:
    """
    What: Loads persisted traveler sessions from data/sessions.json into memory (returning {} if missing).
    Where: Called in get_or_create_session(), save_pending_sign_context(), and update_session_history() in backend/transit_service.py.
    """
    global _SESSIONS_CACHE
    if _SESSIONS_CACHE is not None:
        return _SESSIONS_CACHE

    if not SESSIONS_PATH.exists():
        _SESSIONS_CACHE = {}
        return _SESSIONS_CACHE

    try:
        with SESSIONS_PATH.open("r", encoding="utf-8") as file_handle:
            loaded = json.load(file_handle)
            _SESSIONS_CACHE = loaded if isinstance(loaded, dict) else {}
    except (json.JSONDecodeError, OSError):
        _SESSIONS_CACHE = {}

    return _SESSIONS_CACHE


def save_sessions_to_disk(sessions: dict[str, dict]) -> None:
    """
    What: Safely writes the in-memory sessions dictionary to data/sessions.json via a temporary file swap.
    Where: Called in get_or_create_session(), save_pending_sign_context(), and update_session_history() in backend/transit_service.py.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = SESSIONS_PATH.with_suffix(".json.tmp")
    with temp_path.open("w", encoding="utf-8") as file_handle:
        json.dump(sessions, file_handle, ensure_ascii=False, indent=2)
    temp_path.replace(SESSIONS_PATH)


def get_or_create_session(
    session_id: str | None = None,
    trip_config: dict | None = None,
) -> dict:
    """
    What: Retrieves an existing session or initializes a fresh session (defaulting language to 'en' and destination to empty).
    Where: Called in POST /session and POST /analyze-scene inside backend/main.py.
    """
    with _SESSION_LOCK:
        sessions = load_sessions_from_disk()
        clean_id = (session_id or "").strip() or f"nv-{uuid.uuid4().hex[:10]}"

        if clean_id not in sessions:
            sessions[clean_id] = {
                "session_id": clean_id,
                "origin": DEFAULT_TRIP_CONFIG["origin"],
                "destination": DEFAULT_TRIP_CONFIG["destination"],
                "preferred_language": DEFAULT_TRIP_CONFIG["preferred_language"],
                "mobility_mode": DEFAULT_TRIP_CONFIG["mobility_mode"],
                "pending_sign_context": {},
                "history": [],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

        session = sessions[clean_id]
        session.setdefault("pending_sign_context", {})

        if trip_config:
            if trip_config.get("reset_history"):
                session["origin"] = ""
                session["destination"] = ""
                session["pending_sign_context"] = {}
                session["history"] = []

            if trip_config.get("clear_destination"):
                session["destination"] = ""
                session["origin"] = ""

            for field in ("origin", "destination", "preferred_language", "mobility_mode"):
                value = trip_config.get(field)
                if isinstance(value, str) and value.strip():
                    session[field] = value.strip()

            session["updated_at"] = datetime.now(timezone.utc).isoformat()

        save_sessions_to_disk(sessions)
        return session


def save_pending_sign_context(session_id: str, pending_context: dict) -> dict:
    """
    What: Stores the signboard text and detected current station after a photo upload so the user can choose their destination next without re-uploading.
    Where: Called in POST /analyze-scene in backend/main.py when status == 'ASK_TRAVELER'.
    """
    with _SESSION_LOCK:
        sessions = load_sessions_from_disk()
        session = sessions.get(session_id)
        if session is not None:
            session["pending_sign_context"] = pending_context
            if pending_context.get("detected_current_location"):
                session["origin"] = pending_context["detected_current_location"]
            session["destination"] = ""
            session["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_sessions_to_disk(sessions)
        return session or {}


def extract_destination_from_answer(traveler_answer: str, transit_graph: dict) -> str:
    """
    What: Resolves a selected or typed destination station name against the Bengaluru transit graph.
    Where: Called in POST /analyze-scene inside backend/main.py when the user submits their destination choice.
    """
    raw = (traveler_answer or "").strip()
    if not raw:
        return ""

    lowered = raw.lower()
    metro_lines = transit_graph.get("metro_lines", {})

    all_stations: list[str] = []
    for line_data in metro_lines.values():
        all_stations.extend(line_data.get("stations", []))

    for station in sorted(set(all_stations), key=len, reverse=True):
        short_name = station.split("(")[0].strip().lower()
        if station.lower() in lowered or (len(short_name) >= 4 and short_name in lowered):
            return station

    common_aliases = {
        "majestic": "Nadaprabhu Kempegowda Station (Majestic)",
        "rv road": "Rashtreeya Vidyalaya Road (RV Road)",
        "kr puram": "Krishnarajapura (KR Puram)",
        "silk board": "Central Silk Board",
        "bommasandra": "Delta Electronics Bommasandra",
        "sg palya": "Suddagunte Palya (SG Palya)",
        "ksr": "KSR Bengaluru City Railway Station",
    }
    for alias, canonical in common_aliases.items():
        if alias in lowered:
            return canonical

    return raw


def _normalize_place_name(name: str) -> str:
    """
    What: Normalizes station or arrival hub strings to lowercase keywords for reliable matching.
    Where: Called internally by _match_lines_for_place() and find_route_context() in backend/transit_service.py.
    """
    cleaned = (name or "").lower().replace("metro station", "").replace("station", "").replace("junction", "").strip()
    return " ".join(cleaned.split())


def _match_lines_for_place(place_name: str, metro_lines: dict) -> list[dict]:
    """
    What: Returns all Namma Metro lines and station indices matching a given station or hub string.
    Where: Called internally by find_route_context() in backend/transit_service.py.
    """
    target = _normalize_place_name(place_name)
    if not target:
        return []

    matches: list[dict] = []
    alias_keywords = {
        "ksr": "ksr bengaluru city railway",
        "majestic": "nadaprabhu kempegowda",
        "kr puram": "krishnarajapura",
        "krishnarajapuram": "krishnarajapura",
        "rv road": "rashtreeya vidyalaya road",
        "bommasandra": "delta electronics bommasandra",
        "sg palya": "suddagunte palya",
        "madiwala": "central silk board",
        "silk board": "central silk board",
    }

    expanded_target = target
    for short_key, canonical in alias_keywords.items():
        if short_key in target:
            expanded_target = f"{target} {canonical}"

    for line_name, line_info in metro_lines.items():
        for idx, station in enumerate(line_info.get("stations", [])):
            station_norm = _normalize_place_name(station)
            if (
                station_norm in expanded_target
                or target in station_norm
                or any(alias in target and alias in station_norm for alias in alias_keywords)
            ):
                matches.append({"line": line_name, "station": station, "index": idx})
                break

    return matches


def _resolve_platform_and_terminus(
    line_name: str,
    from_station: str,
    from_idx: int,
    to_idx: int,
    stations: list[str],
) -> tuple[str, str]:
    """
    What: Computes the exact Namma Metro platform number and 'Towards <Terminal Station>' direction for any movement along Purple, Green, Yellow, or Pink lines.
    Where: Called internally by _compute_multi_leg_metro_route() in backend/transit_service.py.
    """
    moving_toward_zero = to_idx < from_idx
    terminus = stations[0] if moving_toward_zero else stations[-1]
    is_majestic = "Majestic" in from_station
    is_rv_road = "RV Road" in from_station

    if line_name == "Purple":
        platform = "Platform 1" if moving_toward_zero else "Platform 2"
    elif line_name == "Green":
        if is_majestic:
            platform = "Platform 3" if moving_toward_zero else "Platform 4"
        else:
            platform = "Platform 1" if moving_toward_zero else "Platform 2"
    elif line_name == "Yellow":
        if moving_toward_zero:
            platform = "Platform 2"
        else:
            platform = "Platform 3" if is_rv_road else "Platform 1"
    elif line_name == "Pink":
        platform = "Platform 2" if moving_toward_zero else "Platform 1"
    else:
        platform = "Platform 1"

    return platform, terminus


def _compute_multi_leg_metro_route(
    origin_matches: list[dict],
    dest_matches: list[dict],
    metro_lines: dict,
    interchanges: dict,
) -> list[dict]:
    """
    What: Finds the shortest Namma Metro path across Purple, Green, Yellow, and Pink lines and returns detailed step-by-step legs with exact platform numbers, 'Towards' directions, stop counts, and transfer stations.
    Where: Called internally by find_route_context() in backend/transit_service.py.
    """
    if not origin_matches or not dest_matches:
        return []

    start_station = origin_matches[0]["station"]
    goal_station = dest_matches[0]["station"]
    if start_station == goal_station:
        return []

    # Build station adjacency list labeled by line
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for line_name, line_data in metro_lines.items():
        stns = line_data.get("stations", [])
        for i, stn in enumerate(stns):
            adjacency.setdefault(stn, [])
            if i > 0:
                adjacency[stn].append((stns[i - 1], line_name))
            if i < len(stns) - 1:
                adjacency[stn].append((stns[i + 1], line_name))

    # BFS for shortest station path
    queue = deque([(start_station, [])])
    visited = {start_station}
    found_edges: list[tuple[str, str, str]] = []

    while queue:
        curr, path = queue.popleft()
        if curr == goal_station:
            found_edges = path
            break
        for nxt, line_name in adjacency.get(curr, []):
            if nxt not in visited:
                visited.add(nxt)
                queue.append((nxt, path + [(curr, nxt, line_name)]))

    if not found_edges:
        return []

    # Group consecutive edges on the same line into clear legs
    raw_legs: list[dict] = []
    for frm, to, line_name in found_edges:
        if raw_legs and raw_legs[-1]["line"] == line_name:
            raw_legs[-1]["to_station"] = to
            raw_legs[-1]["intermediate_stations"].append(to)
        else:
            raw_legs.append(
                {
                    "line": line_name,
                    "from_station": frm,
                    "to_station": to,
                    "intermediate_stations": [to],
                }
            )

    detailed_legs: list[dict] = []
    for idx, leg in enumerate(raw_legs):
        line_name = leg["line"]
        stns = metro_lines[line_name]["stations"]
        f_idx = stns.index(leg["from_station"])
        t_idx = stns.index(leg["to_station"])
        platform, terminus = _resolve_platform_and_terminus(
            line_name=line_name,
            from_station=leg["from_station"],
            from_idx=f_idx,
            to_idx=t_idx,
            stations=stns,
        )
        transfer_note = ""
        if idx < len(raw_legs) - 1:
            ic_data = interchanges.get(leg["to_station"], {})
            transfer_note = ic_data.get(
                "lift_and_concourse_guidance",
                "Use the paid concourse lift to switch lines without exiting the ticket gates.",
            )

        detailed_legs.append(
            {
                "leg_number": idx + 1,
                "line": f"{line_name} Line",
                "board_at_station": leg["from_station"],
                "platform_to_take": platform,
                "towards_direction": terminus,
                "stops_count": abs(t_idx - f_idx),
                "stations_passed": leg["intermediate_stations"],
                "get_down_at": leg["to_station"],
                "interchange_transfer_tip": transfer_note,
            }
        )

    return detailed_legs


def find_route_context(origin: str, destination: str, transit_graph: dict) -> dict:
    """
    What: Computes exact step-by-step platform numbers, 'Towards' directions, interchanges, and airport bus bays from bangalore_transit_graph.json.
    Where: Called in POST /analyze-scene in backend/main.py before calling analyze_signboard_scene().
    """
    metro_lines = transit_graph.get("metro_lines", {})
    interchanges = transit_graph.get("interchanges", {})
    arrival_hubs = transit_graph.get("kerala_arrival_hubs", {})
    direction_rules = transit_graph.get("platform_direction_rules", [])

    origin_norm = _normalize_place_name(origin)
    matched_hub = None
    if origin_norm:
        for hub_key, hub_data in arrival_hubs.items():
            hub_name_norm = _normalize_place_name(hub_data.get("name", ""))
            if (
                hub_key.replace("_", " ") in origin_norm
                or hub_name_norm in origin_norm
                or origin_norm in hub_name_norm
                or ("airport" in origin_norm and hub_key == "kempegowda_airport")
                or ("ksr" in origin_norm and hub_key == "ksr_bengaluru")
                or ("yeshwanthpur" in origin_norm and hub_key == "yeshwanthpur")
                or ("kr puram" in origin_norm and hub_key == "kr_puram")
                or ("madiwala" in origin_norm and hub_key == "madiwala_bus")
            ):
                matched_hub = hub_data
                break

    origin_matches = _match_lines_for_place(origin, metro_lines)
    dest_matches = _match_lines_for_place(destination, metro_lines)

    if not destination.strip():
        return {
            "origin": origin or "Infer from signboard image",
            "destination": "",
            "matched_arrival_hub": matched_hub,
            "metro_lines": metro_lines,
            "exact_metro_legs": [],
            "recommended_plan": "Destination not yet chosen.",
            "relevant_interchanges": interchanges,
            "relevant_direction_rules": direction_rules,
        }

    if "airport" in origin_norm or "blr" in origin_norm:
        return {
            "origin": origin,
            "destination": destination,
            "matched_arrival_hub": matched_hub,
            "exact_metro_legs": [],
            "recommended_plan": (
                f"From Kempegowda International Airport BMTC Vayu Vajra terminal toward {destination}: "
                "Take KIA-4 (Bay 4) for Halasuru, Indiranagar Metro, and HAL; "
                "take KIA-6 (Bay 5) for KR Puram and Whitefield; "
                "take KIA-8 for Central Silk Board and Electronic City; "
                "or take KIA-9 for Majestic and KSR Bengaluru City Railway Station."
            ),
            "relevant_interchanges": interchanges,
            "relevant_direction_rules": direction_rules,
        }

    exact_legs = _compute_multi_leg_metro_route(origin_matches, dest_matches, metro_lines, interchanges)
    if exact_legs:
        leg_summaries = []
        for leg in exact_legs:
            leg_summaries.append(
                f"Step {leg['leg_number']}: At {leg['board_at_station']}, go to {leg['line']} {leg['platform_to_take']} "
                f"(Towards {leg['towards_direction']}), ride {leg['stops_count']} stop(s), and get down at {leg['get_down_at']}."
            )
        recommended_plan = " ".join(leg_summaries)
    else:
        recommended_plan = f"Navigate Bengaluru Metro toward {destination} using the platform direction rules below."

    return {
        "origin": origin or "Infer directly from the uploaded signboard image",
        "destination": destination,
        "matched_arrival_hub": matched_hub,
        "metro_lines": metro_lines,
        "exact_metro_legs": exact_legs,
        "recommended_plan": recommended_plan,
        "relevant_interchanges": interchanges,
        "relevant_direction_rules": direction_rules,
    }


def update_session_history(
    session_id: str,
    analysis_result: dict,
    sign_label: str,
) -> tuple[dict, dict]:
    """
    What: Appends the completed navigation check to session history (adding a gentle note if scanning the exact same sign + destination twice in a row) and persists to disk.
    Where: Called in POST /analyze-scene inside backend/main.py when final instructions are generated.
    """
    with _SESSION_LOCK:
        sessions = load_sessions_from_disk()
        session = sessions.get(session_id)
        if session is None:
            session = {
                "session_id": session_id,
                **DEFAULT_TRIP_CONFIG,
                "pending_sign_context": {},
                "history": [],
            }
            sessions[session_id] = session

        history: list[dict] = session.setdefault("history", [])
        current_status = (analysis_result.get("status") or "UNCLEAR_INPUT").strip()
        raw_detected_text = (analysis_result.get("detected_text") or sign_label or "").strip()
        current_dest = session.get("destination", "")

        repeated_scan = False
        if history and raw_detected_text:
            last_entry = history[-1]
            if (
                last_entry.get("status") == current_status
                and last_entry.get("detected_text") == raw_detected_text
                and last_entry.get("destination") == current_dest
            ):
                repeated_scan = True

        if repeated_scan:
            en_prefix = "Same sign as last check: "
            ml_prefix = "കഴിഞ്ഞ തവണ പരിശോധിച്ച അതേ ബോർഡ്: "
            kn_prefix = "ಕಳೆದ ಬಾರಿ ಪರಿಶೀಲಿಸಿದ ಅದೇ ಫಲಕ: "

            if analysis_result.get("instruction_en") and not analysis_result["instruction_en"].startswith(en_prefix):
                analysis_result["instruction_en"] = f"{en_prefix}{analysis_result['instruction_en']}"
            if analysis_result.get("instruction_ml") and not analysis_result["instruction_ml"].startswith(ml_prefix):
                analysis_result["instruction_ml"] = f"{ml_prefix}{analysis_result['instruction_ml']}"
            if analysis_result.get("instruction_kn") and not analysis_result["instruction_kn"].startswith(kn_prefix):
                analysis_result["instruction_kn"] = f"{kn_prefix}{analysis_result['instruction_kn']}"

        history_entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "destination": current_dest,
            "status": current_status,
            "detected_text": raw_detected_text,
            "instruction_en": analysis_result.get("instruction_en", ""),
            "instruction_ml": analysis_result.get("instruction_ml", ""),
            "instruction_kn": analysis_result.get("instruction_kn", ""),
            "accessibility_tip": analysis_result.get("accessibility_tip", ""),
            "repeated_scan": repeated_scan,
        }

        history.append(history_entry)
        session["history"] = history[-15:]
        session["updated_at"] = history_entry["timestamp"]
        save_sessions_to_disk(sessions)

        return analysis_result, session
