// Comparison page: native Live columns (muted, text only) + per-turn / total stats for every pipeline.
const CMP_NAMES = {
  live_full: ["Gemini 3.8 Live · full", "gets all mic audio (normal Live usage)"],
  live_gated: ["Gemini 3.8 Live · gated", "gets only gated audio, same as ours"],
};
const cmp = {}; // pipeline -> { col, msgs, user, bot, turns: [], stats }
const cmpCols = document.getElementById("cmpCols");

function cmpStats(name) {
  const box = document.querySelector(`[data-stats="${name}"]`);
  return box || null;
}

// live session clock (set by app.js when live mode starts / ends) -> cost per minute
function liveSeconds() {
  const s = window.liveStartedAt;
  if (!s) return window.liveElapsedS || 0;
  return (performance.now() - s) / 1000;
}

function fmtTime(sec) {
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

const lastStats = {}; // name -> [turns, extraInr], re-rendered every second for the clock

function renderStats(name, turns, extraInr = 0) {
  lastStats[name] = [turns, extraInr];
  const box = cmpStats(name);
  if (!box) return;
  const total = turns.reduce((a, t) => a + (t.inr || 0), 0) + extraInr;
  const last = turns[turns.length - 1];
  const sec = liveSeconds();
  const perMin = sec >= 5 ? `₹${(total / (sec / 60)).toFixed(2)}/min` : "";
  box.innerHTML =
    `<div><span>turns</span><b>${turns.length}</b></div>` +
    `<div><span>last first sound</span><b>${last && last.first_audio_ms != null ? (last.first_audio_ms / 1000).toFixed(2) + " s" : "–"}</b></div>` +
    `<div><span>live time</span><b>${fmtTime(sec)}</b></div>` +
    `<div><span>total</span><b>₹${total.toFixed(3)}</b><small>${perMin}</small></div>`;
}

setInterval(() => { for (const [n, [t, x]] of Object.entries(lastStats)) renderStats(n, t, x); }, 1000);

function cmpColumn(name) {
  if (cmp[name]) return cmp[name];
  document.getElementById("cmpHint")?.remove();
  const [title, sub] = CMP_NAMES[name] || [name, ""];
  const col = document.createElement("section");
  col.className = "col";
  col.innerHTML =
    `<div class="col-head"><button class="listen-btn" data-listen="${name}" title="Hear this one (mutes the others)"></button>` +
    `<b>${title}</b> <span>${sub}</span></div>` +
    `<div class="panel"><div class="pmsgs"></div></div>` +
    `<div class="stats" data-stats="${name}"></div>`;
  cmpCols.appendChild(col);
  cmp[name] = { col, msgs: col.querySelector(".pmsgs"), user: null, bot: null, turns: [] };
  col.querySelector(".listen-btn").onclick = () => selectListen(name);
  paintListen();
  renderStats(name, []);
  return cmp[name];
}

function cmpLine(c, cls) {
  const div = document.createElement("div");
  div.className = cls;
  c.msgs.appendChild(div);
  return div;
}

function cmpScroll(c) { c.msgs.scrollTop = c.msgs.scrollHeight; }

// "ours" stats (sent by the server after each of our turns)
const ours = { turns: [], stt: 0 };

window.onCompareMessage = (msg) => {
  if (msg.type === "compare_info") {
    msg.pipelines.forEach(cmpColumn);
    if (!msg.pipelines.length) {
      const h = document.getElementById("cmpHint");
      if (h) h.innerHTML = "No native Live pipeline enabled.<br/>Set <code>COMPARE_LIVE_FULL=true</code> and/or <code>COMPARE_LIVE_GATED=true</code> in <code>.env</code>, restart the server.";
    }
    return;
  }
  if (msg.type === "turn_stats" && msg.pipeline === "ours") {
    ours.turns.push(msg);
    ours.stt = msg.stt_inr_so_far || ours.stt;
    renderStats("ours", ours.turns, ours.stt);
    return;
  }
  if (msg.type !== "cmp") return;

  const c = cmpColumn(msg.pipeline);
  switch (msg.event) {
    case "user":
      if (!c.user) { c.user = cmpLine(c, "msg-user"); c.bot = null; }
      c.user.textContent += msg.text;
      break;
    case "bot":
      if (!c.bot) { c.bot = cmpLine(c, "msg-bot"); c.user = null; }
      c.bot.textContent += msg.text;
      break;
    case "turn": {
      const t = msg;
      c.turns.push(t);
      const meta = cmpLine(c, "turn-meta");
      const tok = t.tokens || {};
      meta.textContent =
        `${t.status === "interrupted" ? "interrupted · " : ""}` +
        `${t.first_audio_ms != null ? (t.first_audio_ms / 1000).toFixed(2) + " s" : "– s"} · ₹${(t.inr || 0).toFixed(3)} · ` +
        `in ${tok.in || 0} (audio ${tok.in_audio || 0}) · out ${tok.out || 0} · think ${tok.thought || 0}`;
      c.user = c.bot = null;
      renderStats(msg.pipeline, c.turns);
      break;
    }
    case "interrupted":
      // the Live session we're listening to was interrupted by the user's voice
      if (listening === msg.pipeline) window.stopAudio();
      break;
    case "error":
      cmpLine(c, "turn-meta err").textContent = `[error] ${msg.message}`;
      break;
  }
  cmpScroll(c);
};

// ---------- listen switch: exactly one pipeline audible (default: ours) ----------
let listening = "ours";
const SPEAKER_ON = '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/></svg>';
const SPEAKER_OFF = '<svg viewBox="0 0 24 24"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9l5 6M21 9l-5 6"/></svg>';

function paintListen() {
  document.querySelectorAll(".listen-btn").forEach((b) => {
    const on = b.dataset.listen === listening;
    b.classList.toggle("on", on);
    b.innerHTML = (on ? SPEAKER_ON : SPEAKER_OFF) + `<span>${on ? "hearing" : "muted"}</span>`;
  });
}

function selectListen(name) {
  listening = name;
  window.setListen(name);
  paintListen();
}

document.querySelector('.listen-btn[data-listen="ours"]').onclick = () => selectListen("ours");
paintListen();
renderStats("ours", []);
