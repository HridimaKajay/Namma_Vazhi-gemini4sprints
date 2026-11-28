/**
 * Namma Vazhi Frontend Controller v4 (frontend/app.js)
 * Zero-wait upload flow:
 *  1. Upload photo (or capture webcam / pick sample board) -> Step 2 (Destination Metro Station + Optional Language) appears IMMEDIATELY!
 *  2. Select Destination Metro Station + Language (Default English, Malayalam, or Kannada) -> Click 'Get Platform & Route Instructions'.
 *  3. Step 3 shows exact Platform Number, 'Towards' direction, interchanges, English (+ Malayalam or Kannada text), and clean audio in the chosen language.
 */

const appState = {
  sessionId: "",
  scenarios: [],
  activeScenarioId: "",
  simulatedSignText: "",
  uploadedFile: null,
  webcamStream: null,
  mobilityMode: "lift_priority",
  selectedLanguage: "en", // 'en' (Default English), 'ml' (Malayalam), 'kn' (Kannada)
  latestResult: null,
  latestMetroLegs: [],
  currentAudioElement: null,
};

/**
 * What: Safely attaches a DOM event listener if the element exists so cached HTML/JS mismatches can never crash startup.
 * Where: Called inside bindUiEventListeners() in frontend/app.js.
 */
function addListenerById(elementId, eventName, handler) {
  const el = document.getElementById(elementId);
  if (el) {
    el.addEventListener(eventName, handler);
  }
}

/**
 * What: Bootstraps Namma Vazhi on page load by wiring listeners immediately, checking backend health, loading sample boards, and initializing a fresh session.
 * Where: Registered on window DOMContentLoaded at the bottom of frontend/app.js.
 */
async function initializeApp() {
  bindUiEventListeners();
  updateSpeakButtonLabel();
  await checkBackendHealth();
  await loadStationsAndSampleScenarios();
  await initFreshBrowserSession();
}

/**
 * What: Wires all UI controls for photo upload, webcam, destination selection, language switching, mobility toggle, and speech playback.
 * Where: Called once inside initializeApp() in frontend/app.js.
 */
function bindUiEventListeners() {
  addListenerById("photoUploadInput", "change", handlePhotoFileSelected);
  addListenerById("toggleCameraBtn", "click", toggleWebcamStream);
  addListenerById("captureFrameBtn", "click", captureWebcamFrame);

  addListenerById("destinationSetupForm", "submit", handleDestinationFormSubmit);
  addListenerById("languageSelect", "change", handleLanguageSelectionChange);
  addListenerById("liftPriorityBtn", "click", selectLiftPriorityMode);
  addListenerById("standardMobilityBtn", "click", selectStandardMobilityMode);

  addListenerById("speakGuidanceBtn", "click", speakGuidanceAudio);
  addListenerById("stopSpeechBtn", "click", stopActiveSpeech);
  addListenerById("resetTripBtn", "click", resetTripSession);
}

/**
 * What: Queries GET /health and updates the Gemini API status indicator in the top header.
 * Where: Called during startup in initializeApp() in frontend/app.js.
 */
async function checkBackendHealth() {
  const dot = document.getElementById("geminiStatusDot");
  const text = document.getElementById("geminiStatusText");
  if (!dot || !text) return;

  try {
    const response = await fetch("/health");
    const data = await response.json();
    if (data.gemini_configured) {
      dot.className = "w-2.5 h-2.5 rounded-full bg-emerald-400";
      text.textContent = `Gemini Live (${data.gemini_model || "gemini-3.8-flash"})`;
    } else {
      dot.className = "w-2.5 h-2.5 rounded-full bg-amber-400";
      text.textContent = "Offline Demo Mode";
    }
  } catch (error) {
    dot.className = "w-2.5 h-2.5 rounded-full bg-rose-500";
    text.textContent = "Server Offline";
  }
}

/**
 * What: Loads the 5 sample Bengaluru signboards and syncs the grouped Namma Metro station list from GET /scenarios.
 * Where: Called during startup in initializeApp() in frontend/app.js.
 */
async function loadStationsAndSampleScenarios() {
  const sampleContainer = document.getElementById("sampleSignButtonsContainer");
  if (!sampleContainer) return;

  try {
    const response = await fetch("/scenarios");
    const data = await response.json();
    appState.scenarios = data.scenarios || [];

    sampleContainer.innerHTML = "";
    appState.scenarios.forEach((scenario) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "text-left rounded-xl border border-slate-200 hover:border-purple-400 hover:bg-purple-50/50 p-2.5 transition cursor-pointer flex items-center gap-2.5";
      btn.innerHTML = `
        <img src="${escapeHtml(scenario.sample_image_url)}" alt="" class="w-14 h-9 object-cover rounded-lg border border-slate-300 shrink-0" />
        <span class="text-xs font-semibold text-slate-800 leading-snug">${escapeHtml(scenario.title)}</span>
      `;
      btn.addEventListener("click", () => handleSampleSignboardSelected(scenario));
      sampleContainer.appendChild(btn);
    });
  } catch (error) {
    sampleContainer.innerHTML = `<span class="text-xs text-rose-600">Could not load sample signboards.</span>`;
  }
}

/**
 * What: Starts a clean backend session on page open so no old destination is ever auto-selected from previous runs.
 * Where: Called in initializeApp() and resetTripSession() in frontend/app.js.
 */
async function initFreshBrowserSession() {
  try {
    const response = await fetch("/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: null,
        preferred_language: appState.selectedLanguage,
        mobility_mode: appState.mobilityMode,
        reset_history: true,
      }),
    });
    const session = await response.json();
    appState.sessionId = session.session_id;
    renderSessionHistory(session.history || []);
  } catch (error) {
    // Session will be created automatically on first POST /analyze-scene if needed
  }
}

/**
 * What: Displays a newly uploaded signboard photo and IMMEDIATELY reveals Step 2 (Destination Metro Station picker) with zero network delay!
 * Where: Bound to #photoUploadInput change event in bindUiEventListeners() in frontend/app.js.
 */
function handlePhotoFileSelected(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;

  stopWebcamStreamIfActive();
  stopActiveSpeech();

  appState.uploadedFile = file;
  appState.activeScenarioId = "";
  appState.simulatedSignText = "";

  showPreviewAndOpenDestinationPicker(URL.createObjectURL(file), `Photo ready: ${file.name}`);
}

/**
 * What: Displays one of the 5 sample signboards and immediately opens Step 2 so the user can pick any Destination Metro Station.
 * Where: Called when clicking a sample board inside loadStationsAndSampleScenarios() in frontend/app.js.
 */
function handleSampleSignboardSelected(scenario) {
  stopWebcamStreamIfActive();
  stopActiveSpeech();

  appState.uploadedFile = null;
  appState.activeScenarioId = scenario.id;
  appState.simulatedSignText = scenario.simulated_sign_text || "";
  document.getElementById("photoUploadInput").value = "";

  showPreviewAndOpenDestinationPicker(scenario.sample_image_url, `Sample ready: ${scenario.title}`);
}

/**
 * What: Shows the signboard image preview, resets the Destination dropdown so no previous run's station is reused, and reveals Step 2 immediately.
 * Where: Called in handlePhotoFileSelected(), handleSampleSignboardSelected(), and captureWebcamFrame() in frontend/app.js.
 */
function showPreviewAndOpenDestinationPicker(imageSrc, badgeLabel) {
  document.getElementById("emptyUploadDropzone").classList.add("hidden");

  const wrapper = document.getElementById("previewFrameWrapper");
  wrapper.classList.remove("hidden");
  wrapper.classList.add("flex");

  const img = document.getElementById("signPreviewImage");
  img.src = imageSrc;
  img.classList.remove("hidden");

  const fileBadge = document.getElementById("uploadedFileBadge");
  fileBadge.textContent = `${badgeLabel} ✓`;
  fileBadge.classList.remove("hidden");

  // Hide previous guidance card and open Step 2 fresh every time a photo is uploaded!
  document.getElementById("guidanceCard").classList.add("hidden");
  const destSelect = document.getElementById("destinationStationSelect");
  destSelect.value = "";

  const step2Card = document.getElementById("destinationStepCard");
  step2Card.classList.remove("hidden");
  step2Card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  destSelect.focus();
}

/**
 * What: Starts or stops the live camera stream with a safe fallback message if no camera exists.
 * Where: Bound to #toggleCameraBtn click event in bindUiEventListeners() in frontend/app.js.
 */
async function toggleWebcamStream() {
  const notice = document.getElementById("cameraFallbackNotice");
  notice.classList.add("hidden");

  if (appState.webcamStream) {
    stopWebcamStreamIfActive();
    return;
  }

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    notice.textContent = "Camera is unavailable in this browser. Please click 'Upload Sign Photo' instead.";
    notice.classList.remove("hidden");
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" },
      audio: false,
    });
    appState.webcamStream = stream;

    document.getElementById("emptyUploadDropzone").classList.add("hidden");
    const wrapper = document.getElementById("previewFrameWrapper");
    wrapper.classList.remove("hidden");
    wrapper.classList.add("flex");

    const video = document.getElementById("webcamVideo");
    video.srcObject = stream;
    video.classList.remove("hidden");
    document.getElementById("signPreviewImage").classList.add("hidden");

    document.getElementById("toggleCameraBtnText").textContent = "Close Camera";
    const captureBtn = document.getElementById("captureFrameBtn");
    captureBtn.classList.remove("hidden");
    captureBtn.classList.add("inline-flex");
  } catch (error) {
    notice.textContent = "Could not access camera — please use 'Upload Sign Photo' instead.";
    notice.classList.remove("hidden");
  }
}

/**
 * What: Stops active webcam tracks and resets camera buttons.
 * Where: Called in toggleWebcamStream(), captureWebcamFrame(), handlePhotoFileSelected(), and resetTripSession() in frontend/app.js.
 */
function stopWebcamStreamIfActive() {
  if (appState.webcamStream) {
    appState.webcamStream.getTracks().forEach((track) => track.stop());
    appState.webcamStream = null;
  }
  const video = document.getElementById("webcamVideo");
  video.srcObject = null;
  video.classList.add("hidden");

  document.getElementById("toggleCameraBtnText").textContent = "Use Camera";
  const captureBtn = document.getElementById("captureFrameBtn");
  captureBtn.classList.add("hidden");
  captureBtn.classList.remove("inline-flex");
}

/**
 * What: Captures a JPEG frame from the live webcam and immediately opens Step 2 (Destination Metro Station picker).
 * Where: Bound to #captureFrameBtn click event in bindUiEventListeners() in frontend/app.js.
 */
function captureWebcamFrame() {
  const video = document.getElementById("webcamVideo");
  const canvas = document.getElementById("webcamCanvas");
  if (!video.videoWidth || !video.videoHeight) return;

  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);

  canvas.toBlob(
    (blob) => {
      if (!blob) return;
      const capturedFile = new File([blob], "webcam-signboard.jpg", { type: "image/jpeg" });
      appState.uploadedFile = capturedFile;
      appState.activeScenarioId = "";
      appState.simulatedSignText = "";

      stopWebcamStreamIfActive();
      showPreviewAndOpenDestinationPicker(URL.createObjectURL(capturedFile), "Camera frame captured");
    },
    "image/jpeg",
    0.9
  );
}

/**
 * What: Validates that a Destination Metro Station is selected in Step 2 and triggers Gemini signboard + route analysis.
 * Where: Bound to #destinationSetupForm submit event in bindUiEventListeners() in frontend/app.js.
 */
async function handleDestinationFormSubmit(event) {
  event.preventDefault();
  const chosenDestination = document.getElementById("destinationStationSelect").value;
  if (!chosenDestination) {
    document.getElementById("destinationStationSelect").focus();
    return;
  }
  await requestDetailedRouteGuidance(chosenDestination);
}

/**
 * What: Sends the uploaded signboard photo + chosen Destination Metro Station to POST /analyze-scene and renders Step 3 with full platform & trilingual instructions.
 * Where: Called inside handleDestinationFormSubmit() in frontend/app.js.
 */
async function requestDetailedRouteGuidance(destinationStation) {
  stopActiveSpeech();
  setScanningOverlay(true, `Reading signboard & computing platform route to ${destinationStation}...`);

  const btn = document.getElementById("getDirectionsBtn");
  btn.disabled = true;
  btn.textContent = "Reading Signboard & Calculating Platform...";

  try {
    const formData = new FormData();
    formData.append("session_id", appState.sessionId || "");
    formData.append("scenario_id", appState.activeScenarioId || "");
    formData.append("simulated_sign_text", appState.simulatedSignText || "");
    formData.append("destination", destinationStation);
    formData.append("mobility_mode", appState.mobilityMode);
    formData.append("preferred_language", appState.selectedLanguage);

    if (appState.uploadedFile) {
      formData.append("file", appState.uploadedFile);
    }

    const response = await fetch("/analyze-scene", {
      method: "POST",
      body: formData,
    });
    const data = await response.json();

    if (data.session) {
      appState.sessionId = data.session.session_id;
      renderSessionHistory(data.session.history || []);
    }

    if (data.result) {
      appState.latestResult = data.result;
      appState.latestMetroLegs = data.exact_metro_legs || [];
      renderReasoningInspector(data.result);
      renderGuidanceCard(data.result, appState.latestMetroLegs);
    }
  } catch (error) {
    renderGuidanceCard(
      {
        status: "UNCLEAR_INPUT",
        detected_current_location: "",
        detected_line_or_route: "",
        instruction_en: "Could not reach the backend server. Please verify uvicorn is running on port 8080.",
        instruction_ml: "സെർവറുമായി ബന്ധപ്പെടാൻ കഴിഞ്ഞില്ല.",
        instruction_kn: "ಸರ್ವರ್ ಸಂಪರ್ಕಿಸಲು ಸಾಧ್ಯವಾಗಲಿಲ್ಲ.",
        accessibility_tip: "Ask station staff near the concourse customer care desk if needed.",
      },
      []
    );
  } finally {
    setScanningOverlay(false, "");
    btn.disabled = false;
    btn.textContent = "Get Platform & Route Instructions ➔";
  }
}

/**
 * What: Shows or hides the loading spinner overlay over the signboard preview box.
 * Where: Called inside requestDetailedRouteGuidance() in frontend/app.js.
 */
function setScanningOverlay(visible, message) {
  const overlay = document.getElementById("scanningOverlay");
  if (message) {
    document.getElementById("scanningOverlayText").textContent = message;
  }
  overlay.classList.toggle("hidden", !visible);
  overlay.classList.toggle("flex", visible);
}

/**
 * What: Updates the selected language ('en', 'ml', or 'kn'), updates the Speak button label, and immediately toggles the Malayalam/Kannada text box if guidance is visible.
 * Where: Bound to #languageSelect change event in bindUiEventListeners() in frontend/app.js.
 */
function handleLanguageSelectionChange(event) {
  stopActiveSpeech();
  appState.selectedLanguage = event.target.value || "en";
  updateSpeakButtonLabel();

  if (appState.latestResult) {
    updateRegionalTextDisplay(appState.latestResult);
  }
}

/**
 * What: Updates the Speak button label so it explicitly names English, Malayalam, or Kannada.
 * Where: Called in initializeApp(), handleLanguageSelectionChange(), and stopActiveSpeech() in frontend/app.js.
 */
function updateSpeakButtonLabel() {
  const label = document.getElementById("speakBtnLabel");
  if (!label) return;
  if (appState.selectedLanguage === "ml") {
    label.textContent = "Speak in Malayalam (മലയാളം)";
  } else if (appState.selectedLanguage === "kn") {
    label.textContent = "Speak in Kannada (ಕನ್ನಡ)";
  } else {
    label.textContent = "Speak in English";
  }
}

/**
 * What: Switches mobility mode to step-free lift priority.
 * Where: Bound to #liftPriorityBtn click event in bindUiEventListeners() in frontend/app.js.
 */
function selectLiftPriorityMode() {
  appState.mobilityMode = "lift_priority";
  updateMobilityButtonsUi();
}

/**
 * What: Switches mobility mode to standard stairs/escalator navigation.
 * Where: Bound to #standardMobilityBtn click event in bindUiEventListeners() in frontend/app.js.
 */
function selectStandardMobilityMode() {
  appState.mobilityMode = "standard";
  updateMobilityButtonsUi();
}

/**
 * What: Updates the active button highlight on the Lift Priority vs Stairs/Escalator toggle.
 * Where: Called in selectLiftPriorityMode() and selectStandardMobilityMode() in frontend/app.js.
 */
function updateMobilityButtonsUi() {
  const liftBtn = document.getElementById("liftPriorityBtn");
  const stdBtn = document.getElementById("standardMobilityBtn");

  if (appState.mobilityMode === "lift_priority") {
    liftBtn.className =
      "flex-1 py-2 px-3 rounded-lg text-xs font-bold bg-emerald-600 text-white shadow-xs transition cursor-pointer";
    stdBtn.className =
      "flex-1 py-2 px-3 rounded-lg text-xs font-semibold text-slate-700 hover:bg-white transition cursor-pointer";
  } else {
    stdBtn.className =
      "flex-1 py-2 px-3 rounded-lg text-xs font-bold bg-slate-800 text-white shadow-xs transition cursor-pointer";
    liftBtn.className =
      "flex-1 py-2 px-3 rounded-lg text-xs font-semibold text-slate-700 hover:bg-white transition cursor-pointer";
  }
}

/**
 * What: Returns Tailwind color classes for each navigation verdict badge.
 * Where: Called in renderGuidanceCard() and renderSessionHistory() in frontend/app.js.
 */
function getBadgeColorClasses(status) {
  switch ((status || "").toUpperCase()) {
    case "ON_TRACK":
      return "bg-emerald-100 text-emerald-900 border-emerald-400";
    case "WRONG_DIRECTION":
      return "bg-red-100 text-red-900 border-red-400";
    case "INTERCHANGE_REQUIRED":
      return "bg-sky-100 text-sky-900 border-sky-400";
    case "UNCLEAR_INPUT":
    default:
      return "bg-slate-200 text-slate-800 border-slate-400";
  }
}

/**
 * What: Converts a status enum string into a clear banner headline.
 * Where: Called inside renderGuidanceCard() in frontend/app.js.
 */
function formatStatusBannerText(status) {
  switch ((status || "").toUpperCase()) {
    case "ON_TRACK":
      return "✅ ON TRACK — CORRECT PLATFORM / DIRECTION";
    case "WRONG_DIRECTION":
      return "⚠️ WRONG PLATFORM — SWITCH PLATFORM";
    case "INTERCHANGE_REQUIRED":
      return "🔄 LINE INTERCHANGE REQUIRED";
    case "UNCLEAR_INPUT":
    default:
      return "🔎 UNCLEAR SIGN — RETAKE PHOTO SAFELY";
  }
}

/**
 * What: Renders Step 3 (#guidanceCard) with detected signboard summary, visual platform leg cards, default English instructions, and optional Malayalam/Kannada instructions.
 * Where: Called in requestDetailedRouteGuidance() in frontend/app.js.
 */
function renderGuidanceCard(result, metroLegs) {
  const card = document.getElementById("guidanceCard");
  card.classList.remove("hidden");
  document.getElementById("ttsVoiceNotice").classList.add("hidden");

  const badge = document.getElementById("statusBadge");
  badge.className = `inline-flex items-center gap-2 px-4 py-1.5 rounded-full text-sm sm:text-base font-extrabold border ${getBadgeColorClasses(result.status)}`;
  badge.textContent = formatStatusBannerText(result.status);

  const spottedSummary = [result.detected_current_location, result.detected_line_or_route]
    .filter(Boolean)
    .join(" — ");
  document.getElementById("spottedLocationText").textContent =
    spottedSummary || result.detected_text || "Signboard analyzed";

  renderMetroLegsBreakdown(metroLegs || []);

  // English text is ALWAYS shown
  document.getElementById("instructionEnText").textContent =
    String(result.instruction_en || "—").replace(/\*\*/g, "");

  // Regional text (Malayalam or Kannada) is shown alongside English ONLY when selected
  updateRegionalTextDisplay(result);

  document.getElementById("accessibilityTipText").textContent = result.accessibility_tip || "—";
  updateSpeakButtonLabel();

  card.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/**
 * What: Displays or hides the Malayalam or Kannada instruction box alongside English based on the current language dropdown selection.
 * Where: Called in renderGuidanceCard() and handleLanguageSelectionChange() in frontend/app.js.
 */
function updateRegionalTextDisplay(result) {
  const regionalBox = document.getElementById("regionalInstructionBox");
  const regionalHeader = document.getElementById("regionalInstructionHeader");
  const regionalText = document.getElementById("instructionRegionalText");

  if (appState.selectedLanguage === "ml") {
    regionalHeader.textContent = "മലയാളം നിർദ്ദേശം (Malayalam Instructions)";
    regionalText.textContent = String(result.instruction_ml || "—").replace(/\*\*/g, "");
    regionalBox.classList.remove("hidden");
  } else if (appState.selectedLanguage === "kn") {
    regionalHeader.textContent = "ಕನ್ನಡ ಸೂಚನೆಗಳು (Kannada Instructions)";
    regionalText.textContent = String(result.instruction_kn || "—").replace(/\*\*/g, "");
    regionalBox.classList.remove("hidden");
  } else {
    regionalBox.classList.add("hidden");
  }
}

/**
 * What: Renders visual Step-by-Step Platform & 'Towards' cards for each metro leg (including multi-line interchanges).
 * Where: Called inside renderGuidanceCard() in frontend/app.js.
 */
function renderMetroLegsBreakdown(legs) {
  const container = document.getElementById("metroLegsContainer");
  if (!legs || legs.length === 0) {
    container.classList.add("hidden");
    container.innerHTML = "";
    return;
  }

  container.innerHTML = "";
  legs.forEach((leg) => {
    const legCard = document.createElement("div");
    legCard.className = "rounded-xl border border-indigo-200 bg-indigo-50/60 px-4 py-3 text-sm";
    legCard.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
        <span class="font-extrabold text-indigo-950">
          Leg ${escapeHtml(leg.leg_number)}: ${escapeHtml(leg.line)} — ${escapeHtml(leg.platform_to_take)}
        </span>
        <span class="text-xs font-bold px-2.5 py-0.5 rounded-full bg-white border border-indigo-200 text-indigo-900">
          Towards ${escapeHtml(leg.towards_direction)}
        </span>
      </div>
      <p class="text-slate-700 text-xs sm:text-sm">
        Board at <strong>${escapeHtml(leg.board_at_station)}</strong> • Ride <strong>${escapeHtml(leg.stops_count)} ${leg.stops_count === 1 ? "stop" : "stops"}</strong> • Get down at <strong>${escapeHtml(leg.get_down_at)}</strong>
      </p>
    `;
    container.appendChild(legCard);
  });

  container.classList.remove("hidden");
}

/**
 * What: Strips markdown, arrows, slashes, pipes, parentheses, and emojis on the client before speech synthesis.
 * Where: Called inside speakGuidanceAudio() in frontend/app.js.
 */
function cleanTextForSpeech(rawText) {
  return String(rawText || "")
    .replace(/[*_`#~]+/g, "")
    .replace(/<->|↔/g, " between ")
    .replace(/->|➔|→/g, " towards ")
    .replace(/\s*\/\s*/g, " or ")
    .replace(/[|•—–]+/g, ", ")
    .replace(/[()[\]{}<>"]+/g, ", ")
    .replace(/\s*,\s*/g, ", ")
    .replace(/(,\s*){2,}/g, ", ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * What: Plays spoken audio ONLY in the selected language (Malayalam if 'ml', Kannada if 'kn', or English if default 'en').
 * Where: Bound to #speakGuidanceBtn click event in bindUiEventListeners() in frontend/app.js.
 */
async function speakGuidanceAudio() {
  if (!appState.latestResult) return;
  stopActiveSpeech();

  const notice = document.getElementById("ttsVoiceNotice");
  notice.classList.add("hidden");

  let textToSpeak = appState.latestResult.instruction_en || "";
  let langCode = "en-IN";

  if (appState.selectedLanguage === "ml") {
    textToSpeak = appState.latestResult.instruction_ml || appState.latestResult.instruction_en || "";
    langCode = "ml-IN";
  } else if (appState.selectedLanguage === "kn") {
    textToSpeak = appState.latestResult.instruction_kn || appState.latestResult.instruction_en || "";
    langCode = "kn-IN";
  }

  const cleanedText = cleanTextForSpeech(textToSpeak);
  if (!cleanedText) return;

  const stopBtn = document.getElementById("stopSpeechBtn");
  stopBtn.classList.remove("hidden");
  stopBtn.classList.add("inline-flex");
  document.getElementById("speakBtnLabel").textContent = "Speaking...";

  try {
    const response = await fetch("/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: cleanedText, lang: langCode }),
    });
    const payload = await response.json();

    if (payload.use_cloud_audio && payload.audio_base64) {
      await playBase64Audio(payload.audio_base64, payload.mime_type || "audio/mpeg");
    } else {
      await playBrowserSpeechSynthesis(payload.text || cleanedText, langCode);
    }
  } catch (error) {
    await playBrowserSpeechSynthesis(cleanedText, langCode);
  } finally {
    stopBtn.classList.add("hidden");
    stopBtn.classList.remove("inline-flex");
    updateSpeakButtonLabel();
  }
}

/**
 * What: Plays base64-encoded MP3 audio synthesized by the Python backend.
 * Where: Called inside speakGuidanceAudio() in frontend/app.js.
 */
function playBase64Audio(base64Data, mimeType) {
  return new Promise((resolve) => {
    const audio = new Audio(`data:${mimeType};base64,${base64Data}`);
    appState.currentAudioElement = audio;
    audio.onended = () => {
      appState.currentAudioElement = null;
      resolve();
    };
    audio.onerror = () => {
      appState.currentAudioElement = null;
      resolve();
    };
    audio.play().catch(() => resolve());
  });
}

/**
 * What: Offline speech fallback via window.speechSynthesis, alerting clearly if Windows lacks a local Malayalam/Kannada voice and gtts is not installed yet.
 * Where: Called inside speakGuidanceAudio() in frontend/app.js.
 */
function playBrowserSpeechSynthesis(text, langCode) {
  return new Promise((resolve) => {
    if (!("speechSynthesis" in window)) {
      resolve();
      return;
    }

    const voices = window.speechSynthesis.getVoices() || [];
    const shortLang = langCode.slice(0, 2).toLowerCase();
    const matchingVoice =
      voices.find((v) => v.lang.toLowerCase() === langCode.toLowerCase()) ||
      voices.find((v) => v.lang.toLowerCase().startsWith(shortLang));

    if (!matchingVoice && (shortLang === "ml" || shortLang === "kn")) {
      const notice = document.getElementById("ttsVoiceNotice");
      notice.textContent =
        "Run 'python -m pip install gtts' in your terminal and restart uvicorn to enable Malayalam & Kannada voice audio!";
      notice.classList.remove("hidden");
      resolve();
      return;
    }

    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = langCode;
    utterance.rate = 0.94;
    if (matchingVoice) {
      utterance.voice = matchingVoice;
    }
    utterance.onend = () => resolve();
    utterance.onerror = () => resolve();
    window.speechSynthesis.speak(utterance);
  });
}

/**
 * What: Stops any active MP3 or browser speechSynthesis playback immediately.
 * Where: Bound to #stopSpeechBtn click event and called before starting a new scan or utterance in frontend/app.js.
 */
function stopActiveSpeech() {
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
  if (appState.currentAudioElement) {
    appState.currentAudioElement.pause();
    appState.currentAudioElement = null;
  }
  const stopBtn = document.getElementById("stopSpeechBtn");
  if (stopBtn) {
    stopBtn.classList.add("hidden");
    stopBtn.classList.remove("inline-flex");
  }
  updateSpeakButtonLabel();
}

/**
 * What: Populates the Agent Reasoning Inspector drawer with detected signboard text, line/route, and reasoning steps.
 * Where: Called inside requestDetailedRouteGuidance() in frontend/app.js.
 */
function renderReasoningInspector(result) {
  document.getElementById("detectedTextOutput").textContent = result.detected_text || "—";
  document.getElementById("detectedLineOutput").textContent = result.detected_line_or_route || "—";

  const listEl = document.getElementById("reasoningStepsList");
  listEl.innerHTML = "";
  (result.reasoning_steps || []).forEach((step) => {
    const li = document.createElement("li");
    li.textContent = step;
    listEl.appendChild(li);
  });
}

/**
 * What: Updates the Session Scan History list inside the collapsible bottom drawer.
 * Where: Called in initFreshBrowserSession() and requestDetailedRouteGuidance() in frontend/app.js.
 */
function renderSessionHistory(historyItems) {
  const container = document.getElementById("sessionHistoryContainer");
  const countBadge = document.getElementById("historyCountBadge");
  countBadge.textContent = `${historyItems.length} ${historyItems.length === 1 ? "scan" : "scans"}`;

  if (!historyItems.length) {
    container.innerHTML = `<div class="text-sm text-slate-400 italic py-1">No signboards checked in this session yet.</div>`;
    return;
  }

  container.innerHTML = "";
  [...historyItems].reverse().forEach((entry, idx) => {
    const stepNumber = historyItems.length - idx;
    const row = document.createElement("div");
    row.className = "rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs";
    row.innerHTML = `
      <div class="flex items-center justify-between gap-2 mb-1">
        <span class="font-extrabold px-2 py-0.5 rounded-full border ${getBadgeColorClasses(entry.status)}">
          #${stepNumber} ${escapeHtml(entry.status)} → ${escapeHtml(entry.destination || "")}
        </span>
      </div>
      <p class="text-slate-800">${escapeHtml(entry.instruction_en || "")}</p>
    `;
    container.appendChild(row);
  });
}

/**
 * What: Resets the photo preview, destination picker, guidance card, and backend session so you can start over cleanly.
 * Where: Bound to #resetTripBtn click event in bindUiEventListeners() in frontend/app.js.
 */
async function resetTripSession() {
  stopActiveSpeech();
  stopWebcamStreamIfActive();

  appState.uploadedFile = null;
  appState.activeScenarioId = "";
  appState.simulatedSignText = "";
  appState.latestResult = null;
  appState.latestMetroLegs = [];

  document.getElementById("photoUploadInput").value = "";
  document.getElementById("destinationStationSelect").value = "";
  document.getElementById("uploadedFileBadge").classList.add("hidden");

  document.getElementById("previewFrameWrapper").classList.add("hidden");
  document.getElementById("previewFrameWrapper").classList.remove("flex");
  document.getElementById("emptyUploadDropzone").classList.remove("hidden");
  document.getElementById("destinationStepCard").classList.add("hidden");
  document.getElementById("guidanceCard").classList.add("hidden");

  await initFreshBrowserSession();
}

/**
 * What: Escapes special HTML characters before injecting text into innerHTML templates.
 * Where: Called in loadStationsAndSampleScenarios(), renderMetroLegsBreakdown(), and renderSessionHistory() in frontend/app.js.
 */
function escapeHtml(rawText) {
  return String(rawText || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

window.addEventListener("DOMContentLoaded", initializeApp);
