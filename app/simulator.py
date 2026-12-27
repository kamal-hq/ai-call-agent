"""Built-in zero-cost Browser Mic & Speaker Live Call Simulator (/simulator)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from .security import require_admin_auth

simulator_router = APIRouter()

_SIMULATOR_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
  <title>AI Call Agent — Live Browser Voice Simulator</title>
  <style>
    :root {
      --bg: #0b0f17;
      --panel: #131a26;
      --border: #233044;
      --text: #e6edf7;
      --muted: #8ea0bc;
      --accent: #38bdf8;
      --green: #22c55e;
      --red: #ef4444;
      --amber: #f59e0b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      padding: 24px;
    }
    .layout {
      max-width: 1120px;
      margin: 0 auto;
      display: grid;
      grid-template-columns: 1.45fr 1fr;
      gap: 20px;
    }
    @media (max-width: 900px) { .layout { grid-template-columns: 1fr; } }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    h1 { font-size: 1.2rem; margin: 0; }
    h2 { font-size: 0.95rem; margin: 0; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
    .badge {
      font-size: 0.78rem;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.14);
      color: var(--accent);
      border: 1px solid rgba(56, 189, 248, 0.35);
    }
    .controls { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
    button {
      cursor: pointer;
      border: 1px solid var(--border);
      background: #1c2638;
      color: var(--text);
      padding: 9px 15px;
      border-radius: 9px;
      font-weight: 600;
      font-size: 0.88rem;
    }
    button:hover:not(:disabled) { filter: brightness(1.12); }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .btn-call { background: var(--green); color: #04130a; border-color: var(--green); }
    .btn-hangup { background: var(--red); color: #fff; border-color: var(--red); }
    .btn-mic.listening { background: var(--amber); color: #1a1002; border-color: var(--amber); }
    .transcript {
      height: 360px;
      overflow-y: auto;
      background: #0d131d;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .msg {
      max-width: 85%;
      padding: 10px 13px;
      border-radius: 10px;
      font-size: 0.9rem;
      line-height: 1.45;
    }
    .msg.assistant { background: #19253a; align-self: flex-start; border: 1px solid #293c5c; }
    .msg.user { background: #0f3a2d; align-self: flex-end; border: 1px solid #1d6b52; }
    .msg.tool {
      align-self: stretch;
      max-width: 100%;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.78rem;
      background: rgba(245, 158, 11, 0.1);
      border: 1px dashed rgba(245, 158, 11, 0.4);
      color: #fcd34d;
    }
    .input-row { display: flex; gap: 8px; }
    input[type="text"] {
      flex: 1;
      background: #0d131d;
      border: 1px solid var(--border);
      color: var(--text);
      padding: 10px 12px;
      border-radius: 9px;
      font-size: 0.9rem;
    }
    .chips { display: flex; gap: 6px; flex-wrap: wrap; }
    .chip {
      font-size: 0.76rem;
      padding: 5px 9px;
      border-radius: 7px;
      background: #162030;
      color: var(--muted);
    }
    .list-box {
      background: #0d131d;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
      font-size: 0.83rem;
      max-height: 220px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .item-row {
      padding: 8px 10px;
      border-radius: 7px;
      background: #141d2b;
      border: 1px solid #1f2d42;
    }
    .small { font-size: 0.78rem; color: var(--muted); }
  </style>
</head>
<body>
  <div class="layout">
    <div class="card">
      <div class="header">
        <div>
          <h1>AI Receptionist — Live Browser Phone Simulator ($0 Free Test)</h1>
          <div class="small" id="subStatus">Click "Start Call" to speak through your microphone or type below.</div>
        </div>
        <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
          <a href="/" style="color:var(--accent); font-size:0.8rem; text-decoration:none; font-weight:600;">Open Full VoxDesk Console →</a>
          <span class="badge" id="providerBadge">Connecting...</span>
        </div>
      </div>

      <div class="controls">
        <button id="btnStart" class="btn-call">Start Voice Call</button>
        <button id="btnHangup" class="btn-hangup" disabled>End Call</button>
        <button id="btnMic" class="btn-mic" disabled>Hold / Toggle Mic</button>
        <button id="btnStopTts" disabled>Barge-In (Interrupt TTS)</button>
      </div>

      <div class="transcript" id="transcript"></div>

      <form class="input-row" id="textForm">
        <input type="text" id="textInput" placeholder="Speak with mic or type what the caller says..." disabled />
        <button type="submit" id="btnSend" disabled>Send</button>
      </form>

      <div class="chips">
        <button type="button" class="chip" data-prompt="What are your hours and pricing?">Hours & Pricing</button>
        <button type="button" class="chip" data-prompt="What Yoga times are available on Monday?">Check Monday Yoga</button>
        <button type="button" class="chip" data-prompt="Book Yoga on Monday at 11:00 for Sarah Connor, 555-0199">Book Appointment</button>
        <button type="button" class="chip" data-prompt="Look up confirmation APT-1001">Lookup APT-1001</button>
        <button type="button" class="chip" data-prompt="Please leave a callback message for Alex at 555-0177 about private sessions">Leave Callback</button>
      </div>
    </div>

    <div style="display:flex; flex-direction:column; gap:20px;">
      <div class="card">
        <div class="header">
          <h2>Live Appointments</h2>
          <button type="button" id="btnRefresh" style="padding:4px 10px; font-size:0.76rem;">Refresh</button>
        </div>
        <div class="list-box" id="appointmentsBox">Loading...</div>
      </div>

      <div class="card">
        <h2>Recent Call Logs & Callbacks</h2>
        <div class="list-box" id="callsBox">Loading...</div>
      </div>
    </div>
  </div>

  <script>
    let ws = null;
    let recognition = null;
    let listening = false;

    const btnStart = document.getElementById('btnStart');
    const btnHangup = document.getElementById('btnHangup');
    const btnMic = document.getElementById('btnMic');
    const btnStopTts = document.getElementById('btnStopTts');
    const textInput = document.getElementById('textInput');
    const btnSend = document.getElementById('btnSend');
    const transcriptEl = document.getElementById('transcript');
    const subStatus = document.getElementById('subStatus');
    const providerBadge = document.getElementById('providerBadge');

    function addMsg(role, text) {
      const div = document.createElement('div');
      div.className = 'msg ' + role;
      div.textContent = text;
      transcriptEl.appendChild(div);
      transcriptEl.scrollTop = transcriptEl.scrollHeight;
    }

    let activeSpeechToken = 0;
    let activeAudio = null;
    let activeBlobUrl = null;
    let agentSpeaking = false;
    let resumeMicAfterSpeak = false;
    let postSpeakTimer = null;

    function stopAudio() {
      activeSpeechToken += 1;
      if (postSpeakTimer) {
        clearTimeout(postSpeakTimer);
        postSpeakTimer = null;
      }
      if (activeAudio) {
        activeAudio.onended = null;
        activeAudio.onerror = null;
        try { activeAudio.pause(); } catch (_) {}
        activeAudio = null;
      }
      if (activeBlobUrl) {
        URL.revokeObjectURL(activeBlobUrl);
        activeBlobUrl = null;
      }
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();
      agentSpeaking = false;
    }

    function pauseMicForSpeech() {
      agentSpeaking = true;
      pendingText = '';
      if (silenceTimer) { clearTimeout(silenceTimer); silenceTimer = null; }
      if (postSpeakTimer) { clearTimeout(postSpeakTimer); postSpeakTimer = null; }
      if (listening && recognition) {
        resumeMicAfterSpeak = true;
        try {
          if (recognition.abort) recognition.abort();
          else recognition.stop();
        } catch (_) {}
      }
    }

    function finishAgentSpeech(token) {
      if (token !== activeSpeechToken) return;
      if (activeAudio) {
        activeAudio.onended = null;
        activeAudio.onerror = null;
        try { activeAudio.pause(); } catch (_) {}
        activeAudio = null;
      }
      if (activeBlobUrl) {
        URL.revokeObjectURL(activeBlobUrl);
        activeBlobUrl = null;
      }
      if (postSpeakTimer) clearTimeout(postSpeakTimer);
      postSpeakTimer = setTimeout(() => {
        postSpeakTimer = null;
        if (token !== activeSpeechToken) return;
        agentSpeaking = false;
        const shouldResume = resumeMicAfterSpeak;
        resumeMicAfterSpeak = false;
        if (shouldResume && !btnHangup.disabled && recognition) {
          try { recognition.start(); } catch (_) {}
        }
      }, 380);
    }

    async function speakText(text, lang) {
      stopAudio();
      pauseMicForSpeech();
      const myToken = activeSpeechToken;
      try {
        const res = await fetch('/api/v1/tts', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, language: lang || 'en-US' }),
        });
        if (res.ok && (res.headers.get('content-type') || '').includes('audio')) {
          const blob = await res.blob();
          if (myToken !== activeSpeechToken) return;
          activeBlobUrl = URL.createObjectURL(blob);
          const audio = new Audio(activeBlobUrl);
          activeAudio = audio;
          audio.onended = () => finishAgentSpeech(myToken);
          audio.onerror = () => finishAgentSpeech(myToken);
          await audio.play();
          return;
        }
      } catch (_) {}
      if (myToken !== activeSpeechToken) return;
      if (!('speechSynthesis' in window)) {
        finishAgentSpeech(myToken);
        return;
      }
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = lang || 'en-US';
      utter.rate = 1.03;
      utter.onend = () => finishAgentSpeech(myToken);
      utter.onerror = () => finishAgentSpeech(myToken);
      window.speechSynthesis.speak(utter);
    }

    let pendingText = '';
    let silenceTimer = null;

    function mergeResults(results) {
      let combinedWords = [];
      for (let i = 0; i < results.length; i++) {
        const chunk = (results[i][0]?.transcript || '').trim();
        if (!chunk) continue;
        const words = chunk.split(/\\s+/);
        if (!combinedWords.length) {
          combinedWords = words;
          continue;
        }
        const lowA = combinedWords.map(w => w.toLowerCase());
        const lowB = words.map(w => w.toLowerCase());
        if (lowB.length >= lowA.length && lowA.every((w, idx) => lowB[idx] === w)) {
          combinedWords = words;
          continue;
        }
        let overlap = 0;
        const maxOv = Math.min(lowA.length, lowB.length);
        for (let k = maxOv; k >= 1; k--) {
          let match = true;
          for (let j = 0; j < k; j++) {
            if (lowA[lowA.length - k + j] !== lowB[j]) { match = false; break; }
          }
          if (match) { overlap = k; break; }
        }
        combinedWords = combinedWords.concat(words.slice(overlap));
      }
      return combinedWords.join(' ').trim();
    }

    function flushPending(rec) {
      if (silenceTimer) { clearTimeout(silenceTimer); silenceTimer = null; }
      const finalSentence = pendingText.trim();
      pendingText = '';
      if (finalSentence) {
        try { rec.stop(); } catch (_) {}
        sendTurn(finalSentence);
      }
    }

    function initSpeechRecognition() {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) return null;
      const rec = new SR();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = 'en-US';
      rec.onstart = () => {
        listening = true;
        pendingText = '';
        btnMic.classList.add('listening');
        btnMic.textContent = 'Listening... (Pause when done)';
        if ('speechSynthesis' in window) stopAudio();
      };
      rec.onend = () => {
        listening = false;
        btnMic.classList.remove('listening');
        btnMic.textContent = 'Speak via Mic';
        if (!agentSpeaking && pendingText.trim()) flushPending(rec);
      };
      rec.onresult = (event) => {
        if (agentSpeaking) return;
        const merged = mergeResults(event.results);
        if (!merged) return;
        pendingText = merged;
        subStatus.textContent = 'Hearing: "' + merged + '..." (pause to send)';
        if (silenceTimer) clearTimeout(silenceTimer);
        silenceTimer = setTimeout(() => flushPending(rec), 1150);
      };
      return rec;
    }

    recognition = initSpeechRecognition();

    function setCallActive(active) {
      btnStart.disabled = active;
      btnHangup.disabled = !active;
      btnMic.disabled = !active || !recognition;
      btnStopTts.disabled = !active;
      textInput.disabled = !active;
      btnSend.disabled = !active;
    }

    function sendTurn(text) {
      if (!ws || ws.readyState !== WebSocket.OPEN || !text.trim()) return;
      if ('speechSynthesis' in window) stopAudio();
      addMsg('user', text.trim());
      ws.send(JSON.stringify({ type: 'user_speech', text: text.trim() }));
    }

    btnStart.addEventListener('click', () => {
      transcriptEl.innerHTML = '';
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      ws = new WebSocket(`${proto}//${location.host}/ws/browser-call`);

      ws.onopen = () => {
        setCallActive(true);
        subStatus.textContent = recognition
          ? 'Connected! Click "Speak via Mic" or type below.'
          : 'Connected! (Browser SpeechRecognition unavailable — use text input below.)';
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'call_started') {
          providerBadge.textContent = `LLM: ${msg.llm_provider} | Booking: ${msg.booking_mode}`;
          addMsg('assistant', msg.greeting);
          speakText(msg.greeting, msg.language);
          refreshPanels();
        } else if (msg.type === 'assistant_reply') {
          (msg.tool_events || []).forEach(te => {
            addMsg('tool', `[Tool: ${te.tool_name}] ${JSON.stringify(te.arguments)} -> ${te.result.spoken_hint || te.result.error || 'ok'}`);
          });
          addMsg('assistant', msg.text);
          speakText(msg.text);
          refreshPanels();
        } else if (msg.type === 'call_ended') {
          subStatus.textContent = `Call ${msg.call_sid} ended.`;
          setCallActive(false);
          refreshPanels();
        }
      };

      ws.onclose = () => {
        setCallActive(false);
        refreshPanels();
      };
    });

    btnHangup.addEventListener('click', () => {
      stopAudio();
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'hangup' }));
      }
    });

    btnMic.addEventListener('click', () => {
      if (!recognition) return;
      resumeMicAfterSpeak = false;
      if (listening) recognition.stop();
      else {
        stopAudio();
        recognition.start();
      }
    });

    btnStopTts.addEventListener('click', () => {
      resumeMicAfterSpeak = false;
      stopAudio();
    });

    document.getElementById('textForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const val = textInput.value;
      textInput.value = '';
      sendTurn(val);
    });

    document.querySelectorAll('.chip').forEach(btn => {
      btn.addEventListener('click', () => {
        const prompt = btn.getAttribute('data-prompt');
        if (ws && ws.readyState === WebSocket.OPEN) {
          sendTurn(prompt);
        } else {
          textInput.value = prompt;
        }
      });
    });

    function renderRows(container, items, buildRowFn, emptyMsg) {
      container.replaceChildren();
      if (!items.length) {
        const empty = document.createElement('div');
        empty.className = 'small';
        empty.textContent = emptyMsg;
        container.appendChild(empty);
        return;
      }
      items.forEach(item => container.appendChild(buildRowFn(item)));
    }

    async function refreshPanels() {
      try {
        const [healthRes, aptRes, callsRes] = await Promise.all([
          fetch('/api/v1/health').then(r => r.json()),
          fetch('/api/v1/appointments').then(r => r.json()),
          fetch('/api/v1/calls?limit=8').then(r => r.json()),
        ]);
        providerBadge.textContent = `LLM: ${healthRes.llm_provider} | Booking: ${healthRes.booking_mode}`;

        const aptBox = document.getElementById('appointmentsBox');
        const apts = (aptRes.appointments || []).slice(0, 8);
        renderRows(aptBox, apts, (a) => {
          const row = document.createElement('div');
          row.className = 'item-row';
          const codeEl = document.createElement('strong');
          codeEl.textContent = a.confirmation_code || '';
          row.appendChild(codeEl);
          row.appendChild(document.createTextNode(` — ${a.service_name || ''} (${a.status || ''})`));
          const sub = document.createElement('div');
          sub.className = 'small';
          sub.textContent = `${a.customer_name || ''} • ${a.day || ''} at ${a.slot || ''}`;
          row.appendChild(sub);
          return row;
        }, 'No appointments yet.');

        const callsBox = document.getElementById('callsBox');
        renderRows(callsBox, Array.isArray(callsRes) ? callsRes : [], (c) => {
          const row = document.createElement('div');
          row.className = 'item-row';
          const sidEl = document.createElement('strong');
          sidEl.textContent = c.call_sid || '';
          row.appendChild(sidEl);
          row.appendChild(document.createTextNode(` (${c.channel || ''} • ${c.status || ''})`));
          const sub = document.createElement('div');
          sub.className = 'small';
          sub.textContent = `${c.outcome || ''} — ${c.summary || 'In progress'}`;
          row.appendChild(sub);
          return row;
        }, 'No calls recorded yet.');
      } catch (err) {
        console.error(err);
      }
    }

    document.getElementById('btnRefresh').addEventListener('click', refreshPanels);
    refreshPanels();
  </script>
</body>
</html>
"""


@simulator_router.get("/simulator", response_class=HTMLResponse, dependencies=[Depends(require_admin_auth)])
async def browser_simulator_page() -> HTMLResponse:
    """Serve the built-in zero-cost Browser Mic & Speaker Phone Simulator."""
    return HTMLResponse(content=_SIMULATOR_HTML)
