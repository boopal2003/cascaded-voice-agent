const $ = (id) => document.getElementById(id);
const welcome = $("welcome"), messages = $("messages"), chat = $("chat");
const input = $("textInput"), micBtn = $("micBtn"), sendBtn = $("sendBtn"), liveBtn = $("liveBtn");
const normalBar = $("normalBar"), liveBar = $("liveBar"), orb = $("orb");
const muteBtn = $("muteBtn"), endBtn = $("endBtn"), moreBtn = $("moreBtn");

const ICON = {
  copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16v4z"/></svg>',
  up: '<svg viewBox="0 0 24 24"><path d="M7 10v10H4V10h3zm0 0l4-7a2 2 0 0 1 3 2l-1 4h6a2 2 0 0 1 2 2l-2 7a2 2 0 0 1-2 2H7"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="M7 14V4H4v10h3zm0 0l4 7a2 2 0 0 0 3-2l-1-4h6a2 2 0 0 0 2-2l-2-7a2 2 0 0 0-2-2H7"/></svg>',
  dots: '<svg viewBox="0 0 24 24" class="fill"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>',
  speaker: '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/></svg>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  micOff: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M3 3l18 18"/>',
};

const history = []; // normal chat: [{role, text}]

// ---------- helpers ----------
function escapeHtml(s) {
  return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function renderMd(text) {
  const lines = escapeHtml(text).split("\n");
  let html = "", inList = false;
  for (let line of lines) {
    line = line.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\s][^*]*?)\*/g, "$1<i>$2</i>");
    const li = line.match(/^\s*[*-]\s+(.*)/);
    if (li) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${li[1]}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    html += line ? `<p>${line}</p>` : "<br>";
  }
  return html + (inList ? "</ul>" : "");
}

function startChat() {
  welcome.classList.add("hidden");
  moreBtn.classList.remove("hidden");
}

function scrollDown() { chat.scrollTop = chat.scrollHeight; }

function addUser(text, { interim = false, actions = true } = {}) {
  startChat();
  const div = document.createElement("div");
  div.className = "msg-user" + (interim ? " interim" : "");
  div.textContent = text;
  messages.appendChild(div);
  if (actions) {
    const a = document.createElement("div");
    a.className = "user-actions";
    a.innerHTML = `<button class="mini">${ICON.copy}</button><button class="mini">${ICON.edit}</button>`;
    a.children[0].onclick = () => navigator.clipboard.writeText(div.textContent);
    a.children[1].onclick = () => { input.value = div.textContent; updateButtons(); input.focus(); };
    messages.appendChild(a);
  }
  scrollDown();
  return div;
}

function addBot({ actions = true } = {}) {
  startChat();
  const div = document.createElement("div");
  div.className = "msg-bot";
  div.dataset.raw = "";
  messages.appendChild(div);
  if (actions) {
    const a = document.createElement("div");
    a.className = "bot-actions";
    a.innerHTML = `<button class="mini">${ICON.up}</button><button class="mini">${ICON.down}</button>
      <button class="mini">${ICON.copy}</button><button class="mini">${ICON.dots}</button>
      <span class="spacer"></span><button class="mini">${ICON.speaker}</button>`;
    a.children[2].onclick = () => navigator.clipboard.writeText(div.dataset.raw);
    const spk = a.children[5];
    spk.onclick = () => speak(div.dataset.raw, spk);
    messages.appendChild(a);
  }
  scrollDown();
  return div;
}

function appendBot(div, delta) {
  div.dataset.raw += delta;
  div.innerHTML = renderMd(div.dataset.raw);
  scrollDown();
}

// ---------- normal chat ----------
function updateButtons() {
  const has = input.value.trim().length > 0;
  sendBtn.classList.toggle("hidden", !has);
  micBtn.classList.toggle("hidden", has);
}
input.addEventListener("input", updateButtons);
input.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
sendBtn.onclick = send;

async function send() {
  const text = input.value.trim();
  if (!text) return;
  input.value = ""; updateButtons();
  addUser(text);
  history.push({ role: "user", text });
  const bot = addBot();
  bot.innerHTML = '<span class="typing">…</span>';
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: history, llm: window.getStack?.().llm }),
    });
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const events = buf.split("\n\n"); buf = events.pop();
      for (const ev of events) {
        const data = ev.replace(/^data: /, "");
        if (data === "[DONE]") continue;
        const obj = JSON.parse(data);
        if (obj.error) appendBot(bot, `\n[error] ${obj.error}`);
        else appendBot(bot, obj.text);
      }
    }
  } catch (e) {
    appendBot(bot, `[error] ${e.message}`);
  }
  history.push({ role: "bot", text: bot.dataset.raw });
}

let currentAudio = null;
async function speak(text, btn) {
  if (currentAudio) { currentAudio.pause(); currentAudio = null; document.querySelectorAll(".mini.playing").forEach((b) => b.classList.remove("playing")); return; }
  btn.classList.add("playing");
  const st = window.getStack?.() || {};
  const res = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, tts: st.tts, voice: st.voice }) });
  currentAudio = new Audio(URL.createObjectURL(await res.blob()));
  currentAudio.onended = () => { btn.classList.remove("playing"); currentAudio = null; };
  currentAudio.play();
}

// ---------- mic button (record -> REST transcribe) ----------
let recorder = null;
micBtn.onclick = async () => {
  if (recorder) { recorder.stop(); return; }
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const chunks = [];
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => chunks.push(e.data);
  recorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    micBtn.classList.remove("recording"); micBtn.classList.add("busy");
    const blob = new Blob(chunks, { type: recorder.mimeType });
    recorder = null;
    const form = new FormData();
    form.append("audio", blob, "clip.webm");
    try {
      const res = await fetch("/api/transcribe", { method: "POST", body: form });
      const { text } = await res.json();
      input.value = (input.value + " " + (text || "")).trim();
    } finally {
      micBtn.classList.remove("busy");
      updateButtons(); input.focus();
    }
  };
  recorder.start();
  micBtn.classList.add("recording");
};

// ---------- live mode ----------
let ws = null, micCtx = null, micStream = null, playCtx = null;
let playTime = 0, sources = [], leftover = null, muted = false;
let liveUser = null, tFinal = 0;

// ---------- live bot text: typing dots until the voice starts, then words fade in ----------
const REVEAL_MS_PER_WORD = 55; // a bit faster than speech, like Gemini / ChatGPT voice
let reveal = null; // current bot turn: { el, buf, queue, started, ended, timer, startTimer }

function revealNew() {
  const el = addBot({ actions: false });
  el.innerHTML = '<span class="dots"><i></i><i></i><i></i></span>';
  return { el, buf: "", queue: [], started: false, ended: false, timer: null, startTimer: null };
}

function revealPush(r, text, final = false) {
  r.buf += text;
  const words = r.buf.match(/\S+\s*/g) || [];
  // keep a trailing partial word until more text (or the end) arrives
  r.buf = !final && words.length && !/\s$/.test(r.buf) ? words.pop() : "";
  r.queue.push(...words);
  revealRun(r);
}

function revealStart(r) {
  if (r.started) return;
  r.started = true;
  r.el.innerHTML = ""; r.el.dataset.raw = "";
  revealRun(r);
}

function revealRun(r) {
  if (!r.started || r.timer) return;
  r.timer = setInterval(() => {
    // catch up faster if a lot of text is waiting
    const n = r.queue.length > 25 ? 3 : r.queue.length > 10 ? 2 : 1;
    for (let i = 0; i < n && r.queue.length; i++) {
      const w = r.queue.shift();
      const span = document.createElement("span");
      span.className = "w"; span.textContent = w;
      r.el.appendChild(span);
      r.el.dataset.raw += w;
    }
    scrollDown();
    if (!r.queue.length) { clearInterval(r.timer); r.timer = null; }
  }, REVEAL_MS_PER_WORD);
}

function revealStop(r) {
  // interrupted: stop where we are; drop an empty bubble
  clearInterval(r.timer); clearTimeout(r.startTimer);
  const unfinished = !r.ended || r.queue.length || r.buf;
  r.queue = []; r.buf = ""; r.timer = null;
  if (!r.started || !r.el.dataset.raw) r.el.remove();
  else if (unfinished) r.el.classList.add("cut");
}

// which pipeline is audible (comparison page can switch to a native Live column)
let listen = "ours";

function stopAudio() {
  sources.forEach((s) => { try { s.stop(); } catch {} });
  sources = []; leftover = null;
  if (playCtx) playTime = playCtx.currentTime;
  setOrb();
}

function stopPlayback() {
  stopAudio();
  if (reveal) { revealStop(reveal); reveal = null; }
}

// comparison page: hear only `p`; the server stops sending the others' audio
window.setListen = (p) => {
  listen = p;
  stopAudio();
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "listen", pipeline: p }));
};
window.stopAudio = stopAudio;

function playPcm(buf) {
  let bytes = new Uint8Array(buf);
  if (leftover) { const m = new Uint8Array(leftover.length + bytes.length); m.set(leftover); m.set(bytes, leftover.length); bytes = m; leftover = null; }
  if (bytes.length % 2) { leftover = bytes.slice(-1); bytes = bytes.slice(0, -1); }
  if (!bytes.length) return;
  if (tFinal) { console.log(`[timing] first sound ${Math.round(performance.now() - tFinal)} ms after final transcript`); tFinal = 0; }
  const pcm = new Int16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2);
  const audio = playCtx.createBuffer(1, pcm.length, 24000);
  const ch = audio.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
  const src = playCtx.createBufferSource();
  src.buffer = audio; src.connect(playCtx.destination);
  playTime = Math.max(playTime, playCtx.currentTime + 0.02);
  src.start(playTime);
  if (listen === "ours" && reveal && !reveal.started && !reveal.startTimer) {
    // start showing the text exactly when the first word is heard
    const r = reveal;
    r.startTimer = setTimeout(() => revealStart(r), Math.max(0, (playTime - playCtx.currentTime) * 1000));
  }
  playTime += audio.duration;
  sources.push(src);
  src.onended = () => { sources = sources.filter((s) => s !== src); setOrb(); };
  setOrb();
}

function setOrb() {
  const hearing = !!(vad && vad.speaking); // mic audio is being streamed to STT
  orb.classList.toggle("speaking", sources.length > 0);
  orb.classList.toggle("hearing", hearing);
  orb.classList.toggle("listening", sources.length === 0 && !muted && !hearing);
}

function onLiveMessage(msg) {
  switch (msg.type) {
    case "interim":
      stopPlayback(); // barge-in on the client side too
      if (!liveUser) liveUser = addUser(msg.text, { interim: true, actions: false });
      else { liveUser.textContent = msg.text; scrollDown(); }
      break;
    case "final":
      stopPlayback();
      tFinal = performance.now();
      if (!liveUser) liveUser = addUser(msg.text, { actions: false });
      liveUser.textContent = msg.text;
      liveUser.classList.remove("interim");
      liveUser = null;
      break;
    case "bot_start":
      if (reveal) revealStop(reveal);
      reveal = revealNew();
      break;
    case "llm_delta":
      if (reveal) {
        revealPush(reveal, msg.text);
        if (listen !== "ours") revealStart(reveal); // our voice is muted: don't wait for audio
      }
      break;
    case "interrupted":
      stopPlayback();
      break;
    case "bot_end":
      if (reveal) {
        reveal.ended = true;
        revealPush(reveal, "", true);
        if (!reveal.startTimer) revealStart(reveal); // no audio arrived (e.g. TTS error): show anyway
      }
      break;
    case "error":
      console.error(msg.message);
      appendBot(addBot({ actions: false }), `[error] ${msg.message}`);
      break;
    default:
      // compare_info / cmp / turn_stats: handled by compare.js on the comparison page
      if (window.onCompareMessage) window.onCompareMessage(msg);
  }
}

liveBtn.onclick = async () => {
  window.liveStartedAt = performance.now(); // comparison page clock (cost per minute)
  window.setStackLocked?.(true); // model stack is fixed for the session (stack.js)
  normalBar.classList.add("hidden");
  liveBar.classList.remove("hidden");
  muted = false; setMuteIcon();

  playCtx = new AudioContext({ sampleRate: 24000 });
  playTime = 0;
  micStream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  micCtx = new AudioContext();
  await micCtx.audioWorklet.addModule("audio-worklet.js");
  const node = new AudioWorkletNode(micCtx, "mic-processor");
  micCtx.createMediaStreamSource(micStream).connect(node);

  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/live${window.stackQuery?.() || ""}`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {
    if (!COMPARE) return;
    ws.send(JSON.stringify({ type: "compare" }));
    if (listen !== "ours") ws.send(JSON.stringify({ type: "listen", pipeline: listen }));
  };
  ws.onmessage = (e) => (typeof e.data === "string" ? onLiveMessage(JSON.parse(e.data)) : playPcm(e.data));
  ws.onclose = () => endLive();
  await loadSilero(); // ~2 MB model, loaded once (cached by the browser afterwards)
  resetVad();
  node.port.onmessage = (e) => onMicChunk(e.data);
  setOrb();
};

// ---------- client VAD gate: only stream mic audio to STT while the user speaks ----------
// Speech detection: Silero VAD (neural, ignores room noise) per 32 ms frame; falls back to the
// loudness check if Silero can't load. The gate itself (pre-roll, hangover, speech_start/end) is
// the same either way. Decisions are made per 100 ms mic chunk. Tune here.
const VAD = {
  // Silero (speech probability 0..1, max over the chunk's frames)
  startProb: 0.6,      // chunk counts as speech above this
  bargeProb: 0.85,     // stricter while the bot is talking (its echo is also "speech")
  keepProb: 0.35,      // below this a chunk counts as silence while speaking (hysteresis)
  // loudness fallback (dB above an adaptive noise floor)
  startDb: 12, bargeDb: 22, keepDb: 7, peakDropDb: 20, minFloorDb: 20,
  // gate timing
  startChunks: 2,      // speech chunks in a row needed to start (200 ms)
  bargeChunks: 3,      // ... while the bot is talking (300 ms)
  hangoverMs: 900,     // silence before speech_end (600 split sentences on short pauses)
  maxSegmentMs: 30000, // safety: force speech_end after this long
  preRollChunks: 5,    // audio kept before the start trigger (500 ms incl. trigger chunks)
};
let vad, silero = null, sileroTried = false, vadChain = Promise.resolve();

function resetVad() {
  vad = { floor: null, speaking: false, loud: 0, silentMs: 0, preRoll: [], peak: 0, segMs: 0 };
  silero?.reset();
}

async function loadSilero() {
  if (sileroTried) return;
  sileroTried = true;
  try {
    silero = await SileroVAD.load();
    console.log("[vad] Silero VAD loaded");
  } catch (e) {
    silero = null;
    console.warn("[vad] Silero unavailable, using loudness VAD:", e);
  }
}

function chunkDb(buf) {
  const pcm = new Int16Array(buf);
  let sum = 0;
  for (let i = 0; i < pcm.length; i++) sum += pcm[i] * pcm[i];
  return 20 * Math.log10(Math.sqrt(sum / pcm.length) + 1e-9);
}

// comparison page (/comparision): ALL audio goes to the server (native Live "full" needs it);
// the gate is applied server-side from speech_start/speech_end, with the same pre-roll
const COMPARE = !!window.COMPARE || !!window.COMPARE_LIVE_FULL;

function onMicChunk(buf) {
  if (!ws || ws.readyState !== 1 || muted) return;
  if (COMPARE) ws.send(buf);
  // Silero inference is async: keep chunks strictly in order
  vadChain = vadChain.then(() => gateChunk(buf)).catch((e) => console.error("[vad]", e));
}

// -> { speechStart, speechKeep, info } for this chunk
async function classify(buf) {
  const botTalking = sources.length > 0;
  if (silero) {
    let probs;
    try {
      probs = await silero.probs(buf);
    } catch (e) {
      console.warn("[vad] Silero failed, switching to loudness VAD:", e);
      silero = null;
      return classify(buf);
    }
    const p = probs.length ? Math.max(...probs) : 0;
    return {
      speechStart: p >= (botTalking ? VAD.bargeProb : VAD.startProb),
      speechKeep: p >= VAD.keepProb,
      info: `p=${p.toFixed(2)}`,
    };
  }
  const db = chunkDb(buf);
  if (!vad.speaking) {
    // noise floor: falls fast, rises slowly
    vad.floor = vad.floor == null ? db : db < vad.floor ? (db + vad.floor) / 2 : vad.floor * 0.98 + db * 0.02;
    vad.floor = Math.max(vad.floor, VAD.minFloorDb);
  } else {
    vad.peak = Math.max(vad.peak, db);
  }
  const keepThr = Math.max(vad.floor + (botTalking ? VAD.bargeDb : VAD.keepDb), vad.peak - VAD.peakDropDb);
  return {
    speechStart: db > vad.floor + (botTalking ? VAD.bargeDb : VAD.startDb),
    speechKeep: db > keepThr,
    info: `db=${db.toFixed(1)} floor=${vad.floor.toFixed(1)}`,
  };
}

async function gateChunk(buf) {
  if (!ws || ws.readyState !== 1 || muted) return;
  const c = await classify(buf);

  if (!vad.speaking) {
    vad.preRoll.push(buf);
    if (vad.preRoll.length > VAD.preRollChunks) vad.preRoll.shift();
    vad.loud = c.speechStart ? vad.loud + 1 : 0;
    if (vad.loud >= (sources.length ? VAD.bargeChunks : VAD.startChunks)) {
      vad.speaking = true; vad.silentMs = 0; vad.segMs = 0; vad.peak = 0;
      console.log(`[vad] start  ${c.info}${silero ? " (silero)" : " (loudness)"}`);
      ws.send(JSON.stringify({ type: "speech_start" }));
      if (!COMPARE) vad.preRoll.forEach((b) => ws.send(b)); // includes ~300 ms before the trigger
      vad.preRoll = [];
      setOrb();
    }
    return;
  }

  if (!COMPARE) ws.send(buf);
  vad.segMs += 100;
  vad.silentMs = c.speechKeep ? 0 : vad.silentMs + 100;
  if (vad.silentMs >= VAD.hangoverMs || vad.segMs >= VAD.maxSegmentMs) {
    console.log(`[vad] end    ${c.info} seg=${vad.segMs}ms${vad.segMs >= VAD.maxSegmentMs ? " (max)" : ""}`);
    vad.speaking = false; vad.loud = 0;
    // silent_ms lets the server know when the voice actually stopped (for first-sound timing)
    ws.send(JSON.stringify({ type: "speech_end", silent_ms: vad.silentMs }));
    setOrb();
  }
}

function setMuteIcon() {
  $("micIcon").innerHTML = muted ? ICON.micOff : ICON.mic;
  muteBtn.classList.toggle("off", muted);
}

muteBtn.onclick = () => {
  muted = !muted;
  if (muted) resetVad(); // server ends the open stream on "mute"
  setMuteIcon(); setOrb();
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: muted ? "mute" : "unmute" }));
};

endBtn.onclick = () => endLive();

function endLive() {
  if (window.liveStartedAt) window.liveElapsedS = (performance.now() - window.liveStartedAt) / 1000;
  window.liveStartedAt = null; // clock stops, last value stays visible
  window.setStackLocked?.(false);
  if (ws) { const w = ws; ws = null; w.onclose = null; w.close(); }
  stopPlayback();
  micStream?.getTracks().forEach((t) => t.stop());
  micCtx?.close(); playCtx?.close();
  micCtx = playCtx = micStream = null;
  liveUser = null;
  liveBar.classList.add("hidden");
  normalBar.classList.remove("hidden");
}
