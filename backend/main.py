"""
FastAPI entrypoint and HTTP routes for Namma Vazhi (ನಮ್ಮ ಮೆಟ್ರೋ / നമ്മ വഴി).
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
SAMPLE_SIGNS_DIR = FRONTEND_DIR / "sample_signs"

load_dotenv(BASE_DIR / ".env")

from backend.gemini_vision import analyze_signboard_scene, is_gemini_key_configured  # noqa: E402
from backend.transit_service import (  # noqa: E402
    extract_destination_from_answer,
    find_route_context,
    get_or_create_session,
    load_demo_scenarios,
    load_transit_graph,
    update_session_history,
)
from backend.tts_service import synthesize_speech_audio  # noqa: E402

NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
}

app = FastAPI(
    title="Namma Vazhi API",
    description="Photo-First Bengaluru Metro & BMTC Navigator with English, Malayalam & Kannada Guidance",
    version="1.3.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/sample_signs", StaticFiles(directory=str(SAMPLE_SIGNS_DIR)), name="sample_signs")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


class SessionUpdateRequest(BaseModel):
    session_id: str | None = None
    origin: str | None = None
    destination: str | None = None
    preferred_language: str | None = None
    mobility_mode: str | None = None
    reset_history: bool = False


class SpeakRequest(BaseModel):
    text: str
    lang: str = "en-IN"


@app.get("/")
def serve_index_page() -> FileResponse:
    """
    What: Serves frontend/index.html with no-store cache headers so UI updates always load immediately.
    Where: Called by the browser when visiting GET /.
    """
    return FileResponse(FRONTEND_DIR / "index.html", headers=NO_CACHE_HEADERS)


@app.get("/app.js")
def serve_frontend_script() -> FileResponse:
    """
    What: Serves frontend/app.js with no-store cache headers so JavaScript changes are never stale in the browser.
    Where: Called by <script src="/app.js?v=4"> inside frontend/index.html.
    """
    return FileResponse(
        FRONTEND_DIR / "app.js",
        media_type="application/javascript",
        headers=NO_CACHE_HEADERS,
    )


@app.get("/health")
def check_health() -> dict:
    """
    What: Reports backend health status, whether GEMINI_API_KEY is configured, active model name, and Cloud TTS flag.
    Where: Called on startup by checkBackendHealth() in frontend/app.js and by Cloud Run health probes.
    """
    return {
        "status": "ok",
        "gemini_configured": is_gemini_key_configured(),
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
        "cloud_tts_enabled": os.getenv("USE_CLOUD_TTS", "false").strip().lower() == "true",
    }


@app.get("/scenarios")
def get_demo_scenarios() -> dict:
    """
    What: Returns the 5 sample signboard scenarios and grouped Namma Metro stations by line for the destination dropdown.
    Where: Called on startup by loadStationsAndSampleScenarios() in frontend/app.js.
    """
    transit_graph = load_transit_graph()
    stations_by_line: dict[str, list[str]] = {}
    for line_name, line_data in transit_graph.get("metro_lines", {}).items():
        stations_by_line[line_name] = line_data.get("stations", [])

    return {
        "scenarios": load_demo_scenarios(),
        "stations_by_line": stations_by_line,
    }


@app.post("/session")
def save_or_fetch_session(payload: SessionUpdateRequest) -> dict:
    """
    What: Creates, retrieves, updates, or resets a traveler's session in data/sessions.json.
    Where: Called by initFreshBrowserSession() and resetTripSession() in frontend/app.js via POST /session.
    """
    return get_or_create_session(
        session_id=payload.session_id,
        trip_config=payload.model_dump(exclude_none=True),
    )


@app.post("/analyze-scene")
async def analyze_scene_endpoint(
    session_id: str = Form(""),
    scenario_id: str = Form(""),
    simulated_sign_text: str = Form(""),
    destination: str = Form(""),
    mobility_mode: str = Form(""),
    preferred_language: str = Form(""),
    file: UploadFile | None = File(None),
) -> dict:
    """
    What: Reads the uploaded signboard photo + chosen Destination Metro Station, runs Gemini multimodal analysis, computes exact multi-leg platform directions, and returns English + Malayalam + Kannada instructions.
    Where: Called by requestDetailedRouteGuidance() in frontend/app.js via POST /analyze-scene.
    """
    transit_graph = load_transit_graph()
    clean_dest_input = destination.strip()

    trip_updates: dict = {"clear_destination": True}
    if mobility_mode.strip():
        trip_updates["mobility_mode"] = mobility_mode.strip()
    if preferred_language.strip():
        trip_updates["preferred_language"] = preferred_language.strip()
    if clean_dest_input:
        trip_updates["destination"] = extract_destination_from_answer(clean_dest_input, transit_graph)

    session = get_or_create_session(
        session_id=session_id or None,
        trip_config=trip_updates,
    )

    resolved_sign_text = (simulated_sign_text or "").strip()
    selected_scenario = None
    if scenario_id:
        for item in load_demo_scenarios():
            if item.get("id") == scenario_id:
                selected_scenario = item
                if not resolved_sign_text:
                    resolved_sign_text = item.get("simulated_sign_text", "")
                break

    image_bytes: bytes | None = None
    mime_type: str | None = None

    if file is not None and file.filename:
        raw_bytes = await file.read()
        if raw_bytes:
            image_bytes = raw_bytes
            mime_type = file.content_type or "image/jpeg"
    elif selected_scenario and selected_scenario.get("sample_image_url"):
        sample_filename = selected_scenario["sample_image_url"].lstrip("/").split("/")[-1]
        sample_path = SAMPLE_SIGNS_DIR / sample_filename
        if sample_path.exists():
            image_bytes = sample_path.read_bytes()
            mime_type = "image/svg+xml"

    inferred_origin = ""
    if selected_scenario and selected_scenario.get("trip_context"):
        inferred_origin = selected_scenario["trip_context"].get("origin", "")

    route_context = find_route_context(
        origin=inferred_origin,
        destination=session.get("destination", ""),
        transit_graph=transit_graph,
    )

    analysis_result = analyze_signboard_scene(
        image_bytes=image_bytes,
        mime_type=mime_type,
        scenario_fallback_text=resolved_sign_text,
        session_data=session,
        route_context=route_context,
    )

    # If a real photo was uploaded, compute exact_metro_legs using the station Gemini just read on the sign!
    exact_legs = route_context.get("exact_metro_legs", [])
    detected_loc = (analysis_result.get("detected_current_location") or "").strip()
    if not exact_legs and detected_loc and session.get("destination"):
        recomputed = find_route_context(
            origin=detected_loc,
            destination=session["destination"],
            transit_graph=transit_graph,
        )
        exact_legs = recomputed.get("exact_metro_legs", [])

    sign_label = resolved_sign_text or (file.filename if file and file.filename else "Signboard scan")
    updated_result, updated_session = update_session_history(
        session_id=session["session_id"],
        analysis_result=analysis_result,
        sign_label=sign_label,
    )

    return {
        "result": updated_result,
        "session": updated_session,
        "exact_metro_legs": exact_legs,
    }


@app.post("/speak")
def speak_guidance_endpoint(payload: SpeakRequest) -> dict:
    """
    What: Synthesizes punctuation-free MP3 speech in English (en-IN), Malayalam (ml-IN), or Kannada (kn-IN).
    Where: Called by speakGuidanceAudio() in frontend/app.js via POST /speak.
    """
    return synthesize_speech_audio(text=payload.text, language_code=payload.lang)
