# Namma Vazhi (നമ്മ വഴി)

**Namma Vazhi** is a multimodal transit navigation assistant built for **Gemini 4 Sprints**. It helps visitors arriving in Bengaluru (especially Malayalam-speaking travelers and seniors from Kerala) navigate **Namma Metro**, multi-level interchanges, and **BMTC Vayu Vajra** airport buses using signboard photos, step-free/lift priority tips, and bilingual **Malayalam + English** spoken instructions.

---

## Project Structure

```text
namma-vazhi/
├── .env
├── .env.example
├── requirements.txt
├── Dockerfile
├── README.md
├── data/
│   ├── bangalore_transit_graph.json
│   ├── demo_scenarios.json
│   └── sessions.json              # Auto-created at runtime for trip memory
├── backend/
│   ├── main.py                    # FastAPI routes & static asset serving
│   ├── transit_service.py         # Transit graph lookup & persistent session store
│   ├── gemini_vision.py           # Multimodal Gemini signboard reader + safe fallback
│   └── tts_service.py             # Optional Google Cloud TTS + browser TTS fallback
└── frontend/
    ├── index.html                 # Senior-friendly responsive Tailwind UI
    ├── app.js                     # Interactive trip setup, camera/upload, TTS & inspector
    └── sample_signs/              # Built-in SVG signboard visuals for the 5 demo cards
```

---

## 1. Local Setup & Run

1. **Enter the project folder:**
   ```bash
   cd namma-vazhi
   ```

2. **Configure environment variables:**
   Open `.env` and replace `your_gemini_api_key_here` with your Gemini API key:
   ```env
   GEMINI_API_KEY=AIzaSy...
   GEMINI_MODEL=gemini-3.8-flash
   ```
   *(Note: If `GEMINI_API_KEY` is left as placeholder or blank, the app will still boot cleanly in offline/demo fallback mode so you can test the UI and scenarios immediately.)*

3. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Start the local development server:**
   ```bash
   uvicorn backend.main:app --reload --port 8080
   ```

5. **Open in browser:**
   Visit [http://localhost:8080](http://localhost:8080)

---

## 2. Optional Google Cloud Text-to-Speech

By default (`USE_CLOUD_TTS=false`), Namma Vazhi uses your browser's built-in `window.speechSynthesis` engine with `ml-IN` and `en-IN` voices for zero-setup audio.

To enable Google Cloud Text-to-Speech MP3 generation:
1. Authenticate with `gcloud auth application-default login` (or set `GOOGLE_APPLICATION_CREDENTIALS`).
2. Set `USE_CLOUD_TTS=true` and `GOOGLE_CLOUD_PROJECT=your_project_id` in `.env`.

---

## 3. Deploying to Google Cloud Run

From inside the `namma-vazhi/` directory:

```bash
gcloud run deploy namma-vazhi \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --set-env-vars="GEMINI_API_KEY=YOUR_API_KEY,GEMINI_MODEL=gemini-3.8-flash,USE_CLOUD_TTS=false"
```

Cloud Run automatically injects `PORT=8080`, which `Dockerfile` binds via `uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080}`.
