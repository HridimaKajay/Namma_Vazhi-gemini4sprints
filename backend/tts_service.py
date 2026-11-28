"""
Trilingual (English, Malayalam, Kannada) speech synthesis service for Namma Vazhi.
Works out-of-the-box with zero extra installs using:
  1. Google Cloud Text-to-Speech (when USE_CLOUD_TTS=true)
  2. gTTS (if installed) or built-in Python urllib TTS (instant Malayalam, Kannada & Indian English MP3s!)
  3. Gemini Native Audio TTS via google-genai (audio/wav fallback)
  4. Browser speechSynthesis fallback
"""

import base64
from io import BytesIO
import os
import re
import urllib.parse
import urllib.request
import wave


def clean_text_for_speech(raw_text: str) -> str:
    """
    What: Removes markdown, emojis, arrows, slashes, pipes, and parentheses so TTS engines read smooth natural sentences instead of punctuation names.
    Where: Called in synthesize_speech_audio() in backend/tts_service.py before generating audio.
    """
    if not raw_text:
        return ""

    text = raw_text

    # Remove markdown formatting markers
    text = re.sub(r"[*_`#~]+", "", text)

    # Convert directional arrows and slashes into natural spoken words
    text = text.replace("<->", " between ").replace("↔", " between ")
    text = text.replace("->", " towards ").replace("➔", " towards ").replace("→", " towards ").replace("⬅", " ")
    text = re.sub(r"\s*/\s*", " or ", text)

    # Replace pipes, bullets, and long dashes with comma pauses
    text = re.sub(r"[|•—–]+", ", ", text)
    text = re.sub(r"\s+-\s+", ", ", text)

    # Unwrap parentheses cleanly so TTS never says "left parenthesis"
    text = text.replace("(", ", ").replace(")", ", ")
    text = re.sub(r"[\[\]{}<>\"]+", " ", text)

    # Keep Latin, Malayalam (\u0D00-\u0D7F), Kannada (\u0C80-\u0CFF), and ZWJ/ZWNJ (\u200C-\u200D)
    text = re.sub(
        r"[^\w\s.,?!:;'\u0C80-\u0CFF\u0D00-\u0D7F\u200C\u200D-]",
        " ",
        text,
        flags=re.UNICODE,
    )

    # Collapse repeated punctuation and extra whitespace
    text = re.sub(r"\s*,\s*", ", ", text)
    text = re.sub(r"(,\s*){2,}", ", ", text)
    text = re.sub(r"\.\s*\.+", ". ", text)
    text = re.sub(r"\s*,\s*\.", ".", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;-")
    return text


def _resolve_language_codes(language_code: str) -> tuple[str, str]:
    """
    What: Maps 'en', 'ml', or 'kn' inputs to a BCP-47 code (en-IN, ml-IN, kn-IN) and a short code (en, ml, kn).
    Where: Called internally by synthesize_speech_audio() in backend/tts_service.py.
    """
    norm = (language_code or "en").strip().lower()
    if norm.startswith("ml"):
        return os.getenv("TTS_LANGUAGE_CODE_ML", "ml-IN"), "ml"
    if norm.startswith("kn"):
        return os.getenv("TTS_LANGUAGE_CODE_KN", "kn-IN"), "kn"
    return os.getenv("TTS_LANGUAGE_CODE_EN", "en-IN"), "en"


def _split_text_into_tts_chunks(text: str, max_chars: int = 170) -> list[str]:
    """
    What: Splits long English, Malayalam, or Kannada paragraphs into sentence/word chunks under 170 characters for HTTP MP3 synthesis.
    Where: Called internally by _synthesize_via_stdlib_http() in backend/tts_service.py.
    """
    sentences = re.split(r"(?<=[.?!])\s+", text.strip())
    chunks: list[str] = []

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= max_chars:
            chunks.append(sentence)
            continue

        # Split long sentences on commas or spaces
        words = sentence.split(" ")
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip() if current else word
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = word[:max_chars]
        if current:
            chunks.append(current)

    return chunks


def _synthesize_via_stdlib_http(cleaned_text: str, short_lang: str) -> bytes | None:
    """
    What: Synthesizes fluent MP3 audio for Malayalam ('ml'), Kannada ('kn'), or Indian English ('en-IN') using only Python's standard library urllib (zero extra pip packages needed).
    Where: Called inside synthesize_speech_audio() in backend/tts_service.py when Cloud TTS / gTTS are not active.
    """
    tl_param = "en-IN" if short_lang == "en" else short_lang
    chunks = _split_text_into_tts_chunks(cleaned_text, max_chars=170)
    if not chunks:
        return None

    mp3_parts: list[bytes] = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"
    }

    for chunk in chunks:
        params = urllib.parse.urlencode(
            {
                "ie": "UTF-8",
                "client": "tw-ob",
                "tl": tl_param,
                "q": chunk,
            }
        )
        url = f"https://translate.google.com/translate_tts?{params}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read()
            if not data:
                return None
            mp3_parts.append(data)

    return b"".join(mp3_parts) if mp3_parts else None


def _synthesize_via_gemini_tts(cleaned_text: str) -> bytes | None:
    """
    What: Fallback synthesizer using google-genai's native audio TTS model to produce a 24kHz WAV buffer when GEMINI_API_KEY is configured.
    Where: Called inside synthesize_speech_audio() in backend/tts_service.py if direct MP3 HTTP synthesis fails.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        return None

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-2.5-flash-preview-tts",
        contents=f"Read this transit guidance clearly and calmly: {cleaned_text}",
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
        ),
    )
    inline_data = response.candidates[0].content.parts[0].inline_data
    pcm_bytes = inline_data.data
    if not pcm_bytes:
        return None

    wav_buffer = BytesIO()
    with wave.open(wav_buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(24000)
        wav_file.writeframes(pcm_bytes)
    return wav_buffer.getvalue()


def synthesize_speech_audio(text: str, language_code: str) -> dict:
    """
    What: Cleans text for speech and returns base64 audio in English (en-IN), Malayalam (ml-IN), or Kannada (kn-IN) without requiring any manual voice-pack setup.
    Where: Called in POST /speak inside backend/main.py.
    """
    cleaned_text = clean_text_for_speech(text)
    bcp47_lang, short_lang = _resolve_language_codes(language_code)

    if not cleaned_text:
        return {
            "use_cloud_audio": False,
            "audio_base64": None,
            "mime_type": None,
            "engine": "none",
            "text": "",
            "lang": bcp47_lang,
        }

    # 1. Official Google Cloud Text-to-Speech API (when USE_CLOUD_TTS=true)
    if os.getenv("USE_CLOUD_TTS", "false").strip().lower() == "true":
        try:
            from google.cloud import texttospeech

            tts_client = texttospeech.TextToSpeechClient()
            response = tts_client.synthesize_speech(
                input=texttospeech.SynthesisInput(text=cleaned_text),
                voice=texttospeech.VoiceSelectionParams(
                    language_code=bcp47_lang,
                    ssml_gender=texttospeech.SsmlVoiceGender.NEUTRAL,
                ),
                audio_config=texttospeech.AudioConfig(
                    audio_encoding=texttospeech.AudioEncoding.MP3,
                    speaking_rate=0.94,
                ),
            )
            return {
                "use_cloud_audio": True,
                "audio_base64": base64.b64encode(response.audio_content).decode("ascii"),
                "mime_type": "audio/mpeg",
                "engine": "google_cloud_tts",
                "text": cleaned_text,
                "lang": bcp47_lang,
            }
        except Exception:  # noqa: BLE001
            pass

    # 2. gTTS library (if installed in environment)
    try:
        from gtts import gTTS

        mp3_buffer = BytesIO()
        tts = (
            gTTS(text=cleaned_text, lang="en", tld="co.in", slow=False)
            if short_lang == "en"
            else gTTS(text=cleaned_text, lang=short_lang, slow=False)
        )
        tts.write_to_fp(mp3_buffer)
        return {
            "use_cloud_audio": True,
            "audio_base64": base64.b64encode(mp3_buffer.getvalue()).decode("ascii"),
            "mime_type": "audio/mpeg",
            "engine": "gtts",
            "text": cleaned_text,
            "lang": bcp47_lang,
        }
    except Exception:  # noqa: BLE001
        pass

    # 3. Built-in Python standard-library HTTP TTS (zero pip install required!)
    try:
        mp3_bytes = _synthesize_via_stdlib_http(cleaned_text, short_lang)
        if mp3_bytes:
            return {
                "use_cloud_audio": True,
                "audio_base64": base64.b64encode(mp3_bytes).decode("ascii"),
                "mime_type": "audio/mpeg",
                "engine": "stdlib_http_tts",
                "text": cleaned_text,
                "lang": bcp47_lang,
            }
    except Exception:  # noqa: BLE001
        pass

    # 4. Gemini Native TTS fallback (via google-genai already installed!)
    try:
        wav_bytes = _synthesize_via_gemini_tts(cleaned_text)
        if wav_bytes:
            return {
                "use_cloud_audio": True,
                "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
                "mime_type": "audio/wav",
                "engine": "gemini_tts",
                "text": cleaned_text,
                "lang": bcp47_lang,
            }
    except Exception:  # noqa: BLE001
        pass

    # 5. Offline Browser speechSynthesis fallback
    return {
        "use_cloud_audio": False,
        "audio_base64": None,
        "mime_type": None,
        "engine": "browser_speech_synthesis",
        "text": cleaned_text,
        "lang": bcp47_lang,
    }
