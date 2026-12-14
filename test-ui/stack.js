// Model stack picker: approach presets + STT / LLM / TTS / voice dropdowns (options from /api/options).
// The choice is sent when live mode starts (WS /live?stt=..&llm=..&tts=..&voice=..) and with normal chat
// and speaker requests. Locked while a live session runs. Providers without an API key are disabled.
const STACK_KEY = "voicebot.stack";
const stackState = { opts: null, sel: null, locked: false };

function stackSaved() {
  try { return JSON.parse(localStorage.getItem(STACK_KEY)); } catch { return null; }
}
function stackSave() {
  try { localStorage.setItem(STACK_KEY, JSON.stringify(stackState.sel)); } catch {}
}

window.getStack = () => stackState.sel || {};
window.stackQuery = () => (stackState.sel ? "?" + new URLSearchParams(stackState.sel).toString() : "");
window.setStackLocked = (locked) => {
  stackState.locked = locked;
  document.querySelectorAll("#stackBar select").forEach((s) => (s.disabled = locked));
};

const stackProvider = (id) => id.split(":")[0];
const stackOk = (list, id) => list.some((o) => o.id === id && o.enabled);

function stackVoiceFor(tts, voice) {
  const voices = stackState.opts.voices[stackProvider(tts)] || [];
  if (voices.includes(voice)) return voice;
  const d = stackState.opts.default;
  return stackProvider(d.tts) === stackProvider(tts) ? d.voice : voices[0];
}

function stackOptions(list, cur) {
  return list.map((o) =>
    `<option value="${o.id}"${o.id === cur ? " selected" : ""}${o.enabled ? "" : " disabled"}>` +
    `${o.label}${o.enabled ? "" : " (no API key)"}</option>`).join("");
}

function renderStack() {
  const box = document.getElementById("stackBar");
  if (!box || !stackState.opts) return;
  const o = stackState.opts, s = stackState.sel;
  const preset = o.presets.find((p) => p.stt === s.stt && p.llm === s.llm && p.tts === s.tts);
  const voices = o.voices[stackProvider(s.tts)] || [];
  box.innerHTML =
    `<label class="wide"><span>Approach</span><select id="stkPreset"><option value="">Custom mix</option>` +
    o.presets.map((p) => `<option value="${p.id}"${preset && preset.id === p.id ? " selected" : ""}>${p.label}</option>`).join("") +
    `</select></label>` +
    `<label><span>STT</span><select id="stkStt">${stackOptions(o.stt, s.stt)}</select></label>` +
    `<label><span>LLM</span><select id="stkLlm">${stackOptions(o.llm, s.llm)}</select></label>` +
    `<label><span>TTS</span><select id="stkTts">${stackOptions(o.tts, s.tts)}</select></label>` +
    `<label><span>Voice</span><select id="stkVoice">` +
    voices.map((v) => `<option${v === s.voice ? " selected" : ""}>${v}</option>`).join("") + `</select></label>`;

  const pick = (changes) => {
    Object.assign(stackState.sel, changes);
    stackState.sel.voice = stackVoiceFor(stackState.sel.tts, stackState.sel.voice);
    stackSave();
    renderStack();
  };
  box.querySelector("#stkPreset").onchange = (e) => {
    const p = o.presets.find((x) => x.id === e.target.value);
    if (!p) return;
    const ch = {};
    for (const k of ["stt", "llm", "tts"]) if (stackOk(o[k], p[k])) ch[k] = p[k];
    pick(ch);
  };
  box.querySelector("#stkStt").onchange = (e) => pick({ stt: e.target.value });
  box.querySelector("#stkLlm").onchange = (e) => pick({ llm: e.target.value });
  box.querySelector("#stkTts").onchange = (e) => pick({ tts: e.target.value });
  box.querySelector("#stkVoice").onchange = (e) => pick({ voice: e.target.value });
  window.setStackLocked(stackState.locked);
}

(async function loadStack() {
  try {
    const o = await (await fetch("/api/options")).json();
    stackState.opts = o;
    const saved = stackSaved() || {};
    const sel = { ...o.default };
    for (const k of ["stt", "llm", "tts"]) if (stackOk(o[k], saved[k])) sel[k] = saved[k];
    sel.voice = saved.voice || sel.voice;
    stackState.sel = sel;
    sel.voice = stackVoiceFor(sel.tts, sel.voice);
    renderStack();
  } catch (e) {
    const box = document.getElementById("stackBar");
    if (box) box.textContent = "Could not load model options; using the .env defaults.";
  }
})();
