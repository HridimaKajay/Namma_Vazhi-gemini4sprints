"""
Multimodal Gemini signboard reading and detailed trilingual (English, Malayalam, Kannada) guidance for Namma Vazhi.
"""

import json
import os

from pydantic import BaseModel

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]


class SignboardAnalysisSchema(BaseModel):
    status: str
    detected_text: str
    detected_current_location: str
    detected_line_or_route: str
    follow_up_question_en: str
    instruction_en: str
    instruction_ml: str
    instruction_kn: str
    accessibility_tip: str
    reasoning_steps: list[str]


VALID_STATUSES = {
    "ASK_TRAVELER",
    "ON_TRACK",
    "WRONG_DIRECTION",
    "INTERCHANGE_REQUIRED",
    "UNCLEAR_INPUT",
}


def is_gemini_key_configured() -> bool:
    """
    What: Checks whether GEMINI_API_KEY is set to a real non-placeholder value in .env.
    Where: Called in get_gemini_client() in backend/gemini_vision.py and GET /health in backend/main.py.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    return bool(api_key and api_key != "your_gemini_api_key_here")


def get_gemini_client():
    """
    What: Initializes and returns a google-genai Client when GEMINI_API_KEY is configured, or None if unset.
    Where: Called in analyze_signboard_scene() in backend/gemini_vision.py.
    """
    if genai is None or not is_gemini_key_configured():
        return None
    return genai.Client(api_key=os.getenv("GEMINI_API_KEY", "").strip())


def build_navigation_prompt(
    session_data: dict,
    route_context: dict,
    scenario_fallback_text: str,
) -> str:
    """
    What: Builds the multimodal prompt instructing Gemini either to read the signboard and prompt for destination (Step 1) or produce detailed platform/towards/interchange instructions in English, Malayalam, and Kannada (Step 2).
    Where: Called in analyze_signboard_scene() in backend/gemini_vision.py.
    """
    destination = (session_data.get("destination") or "").strip()
    mobility_mode = session_data.get("mobility_mode", "lift_priority")

    accessibility_directive = (
        "Prioritize step-free lifts/elevators, low-floor bus ramps, and avoiding stairs."
        if mobility_mode == "lift_priority"
        else "Provide clear station navigation noting lift and escalator access."
    )

    return f"""You are Namma Vazhi, a highly accurate Bengaluru Namma Metro and BMTC Airport Transit navigator.

### CURRENT STEP CONTEXT
- Known Current Location (if already read): {session_data.get("origin") or "Infer directly from the signboard image!"}
- Selected Destination Metro Station: {destination or "NOT SELECTED YET (Step 1: Read Signboard Only)"}
- Mobility Mode: {mobility_mode} ({accessibility_directive})

### PREVIOUSLY DETECTED SIGN CONTEXT (FROM STEP 1 UPLOAD)
{json.dumps(session_data.get("pending_sign_context") or {}, ensure_ascii=False)}

### EXACT COMPUTED METRO LEGS & TRANSIT RULES
{json.dumps(route_context, ensure_ascii=False, indent=2)}

### SIMULATED / FALLBACK SIGN CAPTION (IF PROVIDED)
{scenario_fallback_text or "None — rely on the attached signboard image or previously detected sign context."}

### STRICT INSTRUCTIONS
1. **Check readability first:** If the signboard image is blurry, cut off, or obscured by glare so the platform/direction cannot be verified safely, set `status = "UNCLEAR_INPUT"` immediately and tell the traveler in `instruction_en`, `instruction_ml`, and `instruction_kn` to step aside safely and take a clearer photo.
2. **If `Selected Destination Metro Station` is NOT SELECTED YET:**
   - Read all visible English, Kannada, Hindi, platform numbers, terminal names, and bus bay codes from the signboard.
   - Populate `detected_text`, `detected_current_location` (exact station or airport terminal name), and `detected_line_or_route`.
   - Set `status = "ASK_TRAVELER"`.
   - Set `follow_up_question_en` to a clear sentence telling the traveler which station/platform signboard you see and asking them to select their destination Metro station below.
   - Leave `instruction_en`, `instruction_ml`, and `instruction_kn` as `""`.
3. **If `Selected Destination Metro Station` IS PROVIDED:**
   - Compare the signboard in front of the traveler against `EXACT COMPUTED METRO LEGS & TRANSIT RULES`:
     - `"ON_TRACK"` if the signboard points to the exact platform/bay needed for Leg 1.
     - `"WRONG_DIRECTION"` if the signboard is for the opposite platform/direction or wrong bus bay (explicitly warn NOT to board here, and tell them which platform number and 'Towards <Terminus>' sign to go to instead!).
     - `"INTERCHANGE_REQUIRED"` if the signboard is an interchange transfer board (like RV Road, Majestic, or Jayadeva Hospital) or requires changing lines.
   - **GIVE COMPLETE, SPECIFIC DETAILS** in `instruction_en`, `instruction_ml` (natural Malayalam script), and `instruction_kn` (natural Kannada script):
     - Clearly state whether the sign in front of them is right or wrong.
     - State the **exact Line color** and **exact Platform Number** to take (for example, Purple Line Platform 1, or Green Line Platform 4 at Majestic, or Yellow Line Platform 3 at RV Road).
     - State the **exact train direction** (`Towards Whitefield Kadugodi`, `Towards Challaghatta`, `Towards Madavara`, `Towards Silk Institute`, `Towards Delta Electronics Bommasandra`, etc.) and **how many stops** to ride.
     - If an **interchange** is needed along the journey (see `exact_metro_legs`), clearly explain which interchange station to get down at, that they must stay inside the ticket gates, and which next Line, Platform Number, and `Towards` train to board next!
     - Include lift/step-free guidance where helpful.
4. **CRITICAL FOR TEXT-TO-SPEECH:** Write `instruction_en`, `instruction_ml`, and `instruction_kn` as clean, natural spoken sentences! Do NOT put markdown asterisks (`**`), arrows (`->`, `➔`), vertical bars (`|`), slashes (`/`), or emojis inside those three instruction strings, because a voice synthesizer will read them aloud!
"""


def _infer_location_from_caption(sign_upper: str) -> tuple[str, str]:
    """
    What: Infers the current station name and line/platform summary from a signboard caption when running in offline fallback mode.
    Where: Called internally by _build_fallback_analysis() in backend/gemini_vision.py.
    """
    if "NADAPRABHU KEMPEGOWDA" in sign_upper or "TOWARDS CHALLAGHATTA" in sign_upper:
        return "Nadaprabhu Kempegowda Station (Majestic)", "Purple Line, Platform 2 Towards Challaghatta"
    if "RV ROAD" in sign_upper or "RASHTREEYA VIDYALAYA" in sign_upper:
        return "Rashtreeya Vidyalaya Road (RV Road)", "Green to Yellow Line Interchange, Platform 3"
    if "VAYU VAJRA" in sign_upper or "KIA-4" in sign_upper:
        return "Kempegowda International Airport (BLR)", "BMTC Vayu Vajra Bay 4, Route KIA-4"
    if "WHITEFIELD" in sign_upper or "PLATFORM 1" in sign_upper:
        return "KSR Bengaluru City Railway Station", "Purple Line, Platform 1 Towards Whitefield Kadugodi"
    return "KSR Bengaluru City Railway Station", "Namma Metro Signboard"


def _format_detailed_legs_en(exact_legs: list[dict], lift_priority: bool) -> str:
    """
    What: Formats computed metro legs into detailed, punctuation-clean English sentences naming every platform number, 'Towards' terminus, stop count, and interchange.
    Where: Called internally by _build_fallback_analysis() in backend/gemini_vision.py.
    """
    if not exact_legs:
        return ""

    parts: list[str] = []
    for idx, leg in enumerate(exact_legs):
        lift_phrase = "using the concourse lift " if lift_priority else ""
        if idx == 0:
            parts.append(
                f"At {leg['board_at_station']}, go {lift_phrase}to {leg['line']} {leg['platform_to_take']} "
                f"for trains going Towards {leg['towards_direction']}. "
                f"Ride for {leg['stops_count']} {'stop' if leg['stops_count'] == 1 else 'stops'} and get down at {leg['get_down_at']}."
            )
        else:
            parts.append(
                f"At {leg['board_at_station']}, stay inside the ticket gates, use the transfer lift to reach "
                f"{leg['line']} {leg['platform_to_take']} Towards {leg['towards_direction']}, "
                f"ride {leg['stops_count']} {'stop' if leg['stops_count'] == 1 else 'stops'}, and alight at {leg['get_down_at']}."
            )
    return " ".join(parts)


def _format_detailed_legs_ml(exact_legs: list[dict], status: str) -> str:
    """
    What: Formats computed metro legs into detailed, natural Malayalam instructions naming exact platform numbers, 'Towards' directions, and interchanges without TTS-breaking symbols.
    Where: Called internally by _build_fallback_analysis() in backend/gemini_vision.py.
    """
    line_ml = {
        "Purple Line": "പർപ്പിൾ ലൈൻ",
        "Green Line": "ഗ്രീൻ ലൈൻ",
        "Yellow Line": "യെല്ലോ ലൈൻ",
        "Pink Line": "പിങ്ക് ലൈൻ",
    }
    prefix = (
        "ശ്രദ്ധിക്കുക, നിങ്ങളുടെ മുന്നിലുള്ള ബോർഡ് എതിർദിശയിലേക്കാണ്, അതിനാൽ ആ പ്ലാറ്റ്ഫോമിൽ കയറരുത്. "
        if status == "WRONG_DIRECTION"
        else "നിങ്ങൾ ശരിയായ വഴിയിലാണ്. "
    )
    if not exact_legs:
        return f"{prefix}ദയവായി സ്റ്റേഷനിലെ ലിഫ്റ്റ് ഉപയോഗിച്ച് നിങ്ങളുടെ മെട്രോ പ്ലാറ്റ്ഫോമിലേക്ക് കയറുക."

    sentences = [prefix]
    for idx, leg in enumerate(exact_legs):
        l_name = line_ml.get(leg["line"], leg["line"])
        plat_ml = leg["platform_to_take"].replace("Platform", "പ്ലാറ്റ്ഫോം")
        if idx == 0:
            sentences.append(
                f"{leg['board_at_station']} സ്റ്റേഷനിൽ നിന്നും ലിഫ്റ്റ് വഴി {l_name} {plat_ml}-ലേക്ക് കയറുക. "
                f"{leg['towards_direction']} ദിശയിലേക്കുള്ള ട്രെയിനിൽ കയറി {leg['stops_count']} സ്റ്റോപ്പ് കഴിഞ്ഞ് {leg['get_down_at']} സ്റ്റേഷനിൽ ഇറങ്ങുക."
            )
        else:
            sentences.append(
                f"അവിടെ ടിക്കറ്റ് ഗേറ്റിന് പുറത്തിറങ്ങാതെ, കോൺകോഴ്സ് ലിഫ്റ്റ് വഴി {l_name} {plat_ml}-ലേക്ക് മാറി "
                f"{leg['towards_direction']} ദിശയിലുള്ള ട്രെയിനിൽ കയറി {leg['stops_count']} സ്റ്റോപ്പ് കഴിഞ്ഞ് {leg['get_down_at']} സ്റ്റേഷനിൽ ഇറങ്ങുക."
            )
    return " ".join(sentences)


def _format_detailed_legs_kn(exact_legs: list[dict], status: str) -> str:
    """
    What: Formats computed metro legs into detailed, natural Kannada instructions naming exact platform numbers, 'Towards' directions, and interchanges without TTS-breaking symbols.
    Where: Called internally by _build_fallback_analysis() in backend/gemini_vision.py.
    """
    line_kn = {
        "Purple Line": "ಪರ್ಪಲ್ ಲೈನ್",
        "Green Line": "ಗ್ರೀನ್ ಲೈನ್",
        "Yellow Line": "ಯೆಲ್ಲೋ ಲೈನ್",
        "Pink Line": "ಪಿಂಕ್ ಲೈನ್",
    }
    prefix = (
        "ಗಮನಿಸಿ, ನಿಮ್ಮ ಮುಂದಿರುವ ಫಲಕವು ವಿರುದ್ಧ ದಿಕ್ಕಿನದ್ದಾಗಿದೆ, ಆದ್ದರಿಂದ ಈ ಪ್ಲಾಟ್‌ಫಾರ್ಮ್ ರೈಲು ಹತ್ತಬೇಡಿ. "
        if status == "WRONG_DIRECTION"
        else "ನೀವು ಸರಿಯಾದ ಮಾರ್ಗದಲ್ಲಿದ್ದೀರಿ. "
    )
    if not exact_legs:
        return f"{prefix}ದಯವಿಟ್ಟು ನಿಲ್ದಾಣದ ಲಿಫ್ಟ್ ಬಳಸಿ ಸರಿಯಾದ ಮೆಟ್ರೋ ಪ್ಲಾಟ್‌ಫಾರ್ಮ್‌ಗೆ ತೆರಳಿ."

    sentences = [prefix]
    for idx, leg in enumerate(exact_legs):
        l_name = line_kn.get(leg["line"], leg["line"])
        plat_kn = leg["platform_to_take"].replace("Platform", "ಪ್ಲಾಟ್‌ಫಾರ್ಮ್")
        if idx == 0:
            sentences.append(
                f"{leg['board_at_station']} ನಿಲ್ದಾಣದಲ್ಲಿ ಲಿಫ್ಟ್ ಮೂಲಕ {l_name} {plat_kn} ಕ್ಕೆ ಹೋಗಿ, "
                f"{leg['towards_direction']} ಕಡೆಗೆ ಹೋಗುವ ರೈಲು ಹತ್ತಿ, {leg['stops_count']} ನಿಲ್ದಾಣಗಳ ನಂತರ {leg['get_down_at']} ನಲ್ಲಿ ಇಳಿಯಿರಿ."
            )
        else:
            sentences.append(
                f"ಅಲ್ಲಿ ಟಿಕೆಟ್ ಗೇಟ್‌ನಿಂದ ಹೊರಗೆ ಹೋಗದೆ, ಲಿಫ್ಟ್ ಮೂಲಕ {l_name} {plat_kn} ಕ್ಕೆ ಬದಲಾಯಿಸಿ, "
                f"{leg['towards_direction']} ಕಡೆಗೆ ಹೋಗುವ ರೈಲು ಹತ್ತಿ {leg['get_down_at']} ನಿಲ್ದಾಣದಲ್ಲಿ ಇಳಿಯಿರಿ."
            )
    return " ".join(sentences)


def _build_fallback_analysis(
    scenario_fallback_text: str,
    session_data: dict,
    route_context: dict,
    fallback_reason: str,
    has_image: bool,
) -> dict:
    """
    What: Produces detailed trilingual (English, Malayalam, Kannada) route guidance or destination prompts when running without a live Gemini API response.
    Where: Called in analyze_signboard_scene() in backend/gemini_vision.py.
    """
    pending = session_data.get("pending_sign_context") or {}
    effective_sign_text = scenario_fallback_text or pending.get("detected_text", "")
    sign_upper = (effective_sign_text or "").upper()
    dest = (session_data.get("destination") or "").strip()
    lift_priority = session_data.get("mobility_mode", "lift_priority") == "lift_priority"

    if not sign_upper and has_image:
        return {
            "status": "UNCLEAR_INPUT",
            "detected_text": "Uploaded image received (Gemini API unavailable)",
            "detected_current_location": "",
            "detected_line_or_route": "Live Vision Requires GEMINI_API_KEY",
            "follow_up_question_en": "",
            "instruction_en": (
                f"We received your signboard photo, but Gemini Vision could not run right now: {fallback_reason}. "
                "Please check your GEMINI_API_KEY and GEMINI_MODEL in the env file, or test with one of the sample signboards below."
            ),
            "instruction_ml": "നിങ്ങളുടെ ഫോട്ടോ ലഭിച്ചു, പക്ഷേ Gemini API പ്രവർത്തിച്ചില്ല. ദയവായി .env ഫയലിലെ GEMINI_API_KEY പരിശോധിക്കുക.",
            "instruction_kn": "ನಿಮ್ಮ ಫೋಟೋ ಸ್ವೀಕರಿಸಲಾಗಿದೆ, ಆದರೆ ಜೆಮಿನಿ ಎಪಿಐ ಕಾರ್ಯನಿರ್ವಹಿಸಲಿಲ್ಲ. ದಯವಿಟ್ಟು ಎಪಿಐ ಕೀ ಪರಿಶೀಲಿಸಿ.",
            "accessibility_tip": "Stand safely away from the yellow platform tactile edge while checking your phone.",
            "reasoning_steps": [f"Fallback note: {fallback_reason}"],
        }

    if not sign_upper or "BLURRY" in sign_upper or "CUT-OFF" in sign_upper or "GLARE" in sign_upper:
        return {
            "status": "UNCLEAR_INPUT",
            "detected_text": effective_sign_text or "Unreadable signboard",
            "detected_current_location": "",
            "detected_line_or_route": "Unconfirmed Platform",
            "follow_up_question_en": "",
            "instruction_en": (
                "This signboard photo is blurry and the platform direction is cut off. "
                "Please step aside safely away from the crowd, hold your phone steady, and capture a clear photo showing the platform number and Towards direction."
            ),
            "instruction_ml": (
                "ബോർഡിലെ അക്ഷരങ്ങൾ വ്യക്തമല്ല. ദയവായി തിരക്കിൽ നിന്നും മാറി സുരക്ഷിതമായി നിന്ന ശേഷം പ്ലാറ്റ്ഫോം നമ്പറും ദിശയും വ്യക്തമായി കാണുന്ന ഒരു ഫോട്ടോ കൂടി എടുക്കുക."
            ),
            "instruction_kn": (
                "ಫಲಕದ ಅಕ್ಷರಗಳು ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. ದಯವಿಟ್ಟು ಜನಸಂದಣಿಯಿಂದ ದೂರ ಸುರಕ್ಷಿತವಾಗಿ ನಿಂತು ಪ್ಲಾಟ್‌ಫಾರ್ಮ್ ಸಂಖ್ಯೆ ಮತ್ತು ದಿಕ್ಕು ಕಾಣುವಂತೆ ಸ್ಪಷ್ಟವಾದ ಫೋಟೋ ತೆಗೆಯಿರಿ."
            ),
            "accessibility_tip": "Pause near a concourse pillar or bench before walking toward the platform lift.",
            "reasoning_steps": [
                f"Mode: {fallback_reason}",
                "Signboard text is blurry or cut off — prompting a safe retake immediately.",
            ],
        }

    inferred_loc, inferred_route = _infer_location_from_caption(sign_upper)

    # Step 1: Photo just uploaded -> prompt user to pick Destination Metro Station
    if not dest:
        return {
            "status": "ASK_TRAVELER",
            "detected_text": effective_sign_text,
            "detected_current_location": inferred_loc,
            "detected_line_or_route": inferred_route,
            "follow_up_question_en": (
                f"Signboard read at {inferred_loc} ({inferred_route}). "
                "Select your destination Metro station below to get exact platform and route instructions."
            ),
            "instruction_en": "",
            "instruction_ml": "",
            "instruction_kn": "",
            "accessibility_tip": "Choose your destination station and optional regional language below.",
            "reasoning_steps": [
                f"Mode: {fallback_reason}",
                f"Detected signboard at {inferred_loc}: {inferred_route}.",
                "Waiting for traveler to choose destination Metro station.",
            ],
        }

    # Step 2: Destination selected -> evaluate signboard against exact computed metro legs
    exact_legs = route_context.get("exact_metro_legs") or []
    status = "ON_TRACK"

    if "INTERCHANGE" in sign_upper:
        status = "INTERCHANGE_REQUIRED"
    elif exact_legs:
        first_leg = exact_legs[0]
        needed_toward = first_leg["towards_direction"].split("(")[0].strip().upper()
        if "TOWARDS CHALLAGHATTA" in sign_upper and "WHITEFIELD" in needed_toward:
            status = "WRONG_DIRECTION"
        elif "TOWARDS WHITEFIELD" in sign_upper and "CHALLAGHATTA" in needed_toward:
            status = "WRONG_DIRECTION"
        elif len(exact_legs) > 1 and "INTERCHANGE" in sign_upper:
            status = "INTERCHANGE_REQUIRED"

    if "VAYU VAJRA" in sign_upper or "KIA-4" in sign_upper:
        dest_u = dest.upper()
        if any(k in dest_u for k in ("INDIRANAGAR", "HAL", "MG ROAD")):
            return {
                "status": "ON_TRACK",
                "detected_text": effective_sign_text,
                "detected_current_location": inferred_loc,
                "detected_line_or_route": inferred_route,
                "follow_up_question_en": "",
                "instruction_en": (
                    f"You are at the correct airport bus bay for {dest}. Wait at Bay 4 and board the blue AC BMTC Vayu Vajra bus marked KIA-4. "
                    "Use the step-free low-floor center ramp for your luggage and ask the conductor for a ticket to Indiranagar Metro."
                ),
                "instruction_ml": (
                    f"{dest} സ്റ്റേഷനിലേക്ക് പോകാൻ നിങ്ങൾ ശരിയായ എയർപോർട്ട് ബസ് ബേയിലാണ്. ബേ 4-ൽ നിന്നും KIA-4 നീല എസി വായു വജ്ര ബസ്സിൽ കയറുക."
                ),
                "instruction_kn": (
                    f"{dest} ಕಡೆಗೆ ಹೋಗಲು ನೀವು ಸರಿಯಾದ ಏರ್‌ಪೋರ್ಟ್ ಬಸ್ ಬೇ ನಲ್ಲಿದ್ದೀರಿ. ಬೇ 4 ರಿಂದ KIA-4 ವಾಯು ವಜ್ರ ಎಸಿ ಬಸ್ ಹತ್ತಿ."
                ),
                "accessibility_tip": "Vayu Vajra airport buses kneel at the curb with a step-free ramp and dedicated luggage racks.",
                "reasoning_steps": [
                    f"Mode: {fallback_reason}",
                    f"Bay 4 (KIA-4) directly connects Kempegowda International Airport toward {dest}.",
                ],
            }
        return {
            "status": "WRONG_DIRECTION",
            "detected_text": effective_sign_text,
            "detected_current_location": inferred_loc,
            "detected_line_or_route": inferred_route,
            "follow_up_question_en": "",
            "instruction_en": (
                f"Do not board KIA-4 at Bay 4 for {dest}, because KIA-4 goes to Indiranagar and HAL. "
                "Walk along the flat arrival curb to Bay 5 for KIA-6 towards KR Puram and Whitefield, KIA-8 towards Silk Board and Electronic City, or KIA-9 towards Majestic and KSR Railway Station."
            ),
            "instruction_ml": (
                f"{dest} ഭാഗത്തേക്ക് പോകാൻ ബേ 4-ലെ KIA-4 ബസ്സിൽ കയറരുത്. തൊട്ടടുത്ത ബേകളിലെ KIA-6 വൈറ്റ്ഫീൽഡ്, KIA-8 ഇലക്ട്രോണിക് സിറ്റി, അല്ലെങ്കിൽ KIA-9 മജെസ്റ്റിക് ബസ് തിരഞ്ഞെടുക്കുക."
            ),
            "instruction_kn": (
                f"{dest} ಕಡೆಗೆ ಹೋಗಲು ಬೇ 4 ರ KIA-4 ಬಸ್ ಹತ್ತಬೇಡಿ. ಪಕ್ಕದ ಬೇಗಳಲ್ಲಿ ವೈಟ್‌ಫೀಲ್ಡ್‌ಗೆ KIA-6, ಎಲೆಕ್ಟ್ರಾನಿಕ್ ಸಿಟಿಗೆ KIA-8, ಅಥವಾ ಮೆಜೆಸ್ಟಿಕ್‌ಗೆ KIA-9 ಬಸ್ ಹತ್ತಿ."
            ),
            "accessibility_tip": "All BMTC Vayu Vajra bays are along the same level terminal curb with zero stairs.",
            "reasoning_steps": [
                f"Mode: {fallback_reason}",
                f"Bay 4 serves KIA-4, so guided traveler to the matching KIA route bay for {dest}.",
            ],
        }

    legs_en = _format_detailed_legs_en(exact_legs, lift_priority)
    if status == "WRONG_DIRECTION" and exact_legs:
        first_leg = exact_legs[0]
        lead_en = (
            f"Stop, do not board at this platform! The sign in front of you goes the opposite way. "
            f"To reach {dest}, switch to {first_leg['line']} {first_leg['platform_to_take']} Towards {first_leg['towards_direction']}. "
        )
    elif status == "INTERCHANGE_REQUIRED":
        lead_en = f"Line interchange required here to reach {dest}. Do not exit the AFC ticket gates. "
    else:
        lead_en = f"This signboard matches your route to {dest}. "

    return {
        "status": status,
        "detected_text": effective_sign_text,
        "detected_current_location": inferred_loc,
        "detected_line_or_route": inferred_route,
        "follow_up_question_en": "",
        "instruction_en": f"{lead_en}{legs_en}".strip(),
        "instruction_ml": _format_detailed_legs_ml(exact_legs, status),
        "instruction_kn": _format_detailed_legs_kn(exact_legs, status),
        "accessibility_tip": "Use the central concourse and platform lifts marked with the yellow elevator icon for step-free access.",
        "reasoning_steps": [
            f"Mode: {fallback_reason}",
            f"Current signboard location: {inferred_loc} ({inferred_route}).",
            f"Computed route plan: {route_context.get('recommended_plan')}",
        ],
    }


def analyze_signboard_scene(
    image_bytes: bytes | None,
    mime_type: str | None,
    scenario_fallback_text: str,
    session_data: dict,
    route_context: dict,
) -> dict:
    """
    What: Calls Gemini via google-genai (using default model generation config) to read signboards and generate detailed English, Malayalam, and Kannada instructions.
    Where: Called in POST /analyze-scene inside backend/main.py.
    """
    client = get_gemini_client()
    if client is None:
        return _build_fallback_analysis(
            scenario_fallback_text=scenario_fallback_text,
            session_data=session_data,
            route_context=route_context,
            fallback_reason="Demo Fallback Mode (GEMINI_API_KEY not set)",
            has_image=bool(image_bytes),
        )

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    prompt_text = build_navigation_prompt(
        session_data=session_data,
        route_context=route_context,
        scenario_fallback_text=scenario_fallback_text,
    )

    contents: list = []
    if image_bytes:
        clean_mime = (mime_type or "image/jpeg").lower().strip()
        if clean_mime == "image/svg+xml":
            svg_markup = image_bytes.decode("utf-8", errors="ignore")
            prompt_text += f"\n\n### ATTACHED SVG SIGNBOARD MARKUP\n{svg_markup}"
        else:
            contents.append(types.Part.from_bytes(data=image_bytes, mime_type=clean_mime))

    contents.append(prompt_text)

    try:
        response = client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=SignboardAnalysisSchema,
            ),
        )
        raw_json = (response.text or "").strip()
        parsed = json.loads(raw_json)

        status = str(parsed.get("status", "UNCLEAR_INPUT")).upper().strip()
        if status not in VALID_STATUSES:
            status = "UNCLEAR_INPUT"

        return {
            "status": status,
            "detected_text": str(parsed.get("detected_text") or scenario_fallback_text or "Signboard analyzed"),
            "detected_current_location": str(parsed.get("detected_current_location") or ""),
            "detected_line_or_route": str(parsed.get("detected_line_or_route") or "Bengaluru Transit"),
            "follow_up_question_en": str(parsed.get("follow_up_question_en") or ""),
            "instruction_en": str(parsed.get("instruction_en") or ""),
            "instruction_ml": str(parsed.get("instruction_ml") or ""),
            "instruction_kn": str(parsed.get("instruction_kn") or ""),
            "accessibility_tip": str(parsed.get("accessibility_tip") or "Use station concourse lifts for step-free movement."),
            "reasoning_steps": [
                str(step) for step in (parsed.get("reasoning_steps") or ["Evaluated signboard with Gemini Vision."])
            ],
        }
    except Exception as exc:  # noqa: BLE001
        return _build_fallback_analysis(
            scenario_fallback_text=scenario_fallback_text,
            session_data=session_data,
            route_context=route_context,
            fallback_reason=f"Gemini API fallback ({type(exc).__name__}: {str(exc)[:110]})",
            has_image=bool(image_bytes),
        )
