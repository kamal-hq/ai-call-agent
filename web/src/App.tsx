import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowUpRight,
  Bot,
  CalendarDays,
  Check,
  ChevronDown,
  CircleDot,
  Clock3,
  Headphones,
  LayoutDashboard,
  Lock,
  Menu,
  Mic,
  MicOff,
  MoreHorizontal,
  Phone,
  PhoneCall,
  PhoneOff,
  Plus,
  Radio,
  Search,
  Send,
  Settings2,
  Sparkles,
  Trash2,
  Users,
  Volume2,
  X,
  Zap,
} from "lucide-react";
import {
  api,
  AuthRequiredError,
  clearLocalDemoState,
  getAdminToken,
  isLiveBackend,
  setAdminToken,
  startBrowserVoiceSession,
  type VoiceSessionHandle,
} from "./lib/api";
import { LegalModal, type LegalTab } from "./components/LegalModal";
import type {
  AgentProfile,
  Appointment,
  AvailabilitySlot,
  BusinessTemplateId,
  CallbackTicket,
  CallRecord,
  DashboardStats,
  KnowledgeItem,
  ProvidersMatrix,
  ServiceOption,
  TranscriptItem,
} from "./types";

type View = "overview" | "simulator" | "calls" | "appointments" | "studio";

interface SpeechRecognitionAlternative {
  transcript: string;
}
interface SpeechRecognitionResultItem {
  0: SpeechRecognitionAlternative;
  isFinal?: boolean;
}
interface SpeechRecognitionEventLike {
  resultIndex?: number;
  results: ArrayLike<SpeechRecognitionResultItem> & { length: number };
}
interface BrowserSpeechRecognition {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onerror: (() => void) | null;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  start: () => void;
  stop: () => void;
  abort?: () => void;
}

function createSpeechRecognizer(lang = "en-US"): BrowserSpeechRecognition | null {
  const win = window as unknown as {
    SpeechRecognition?: new () => BrowserSpeechRecognition;
    webkitSpeechRecognition?: new () => BrowserSpeechRecognition;
  };
  const Ctor = win.SpeechRecognition || win.webkitSpeechRecognition;
  if (!Ctor) return null;
  const rec = new Ctor();
  rec.continuous = true;
  rec.interimResults = true;
  rec.lang = lang;
  return rec;
}

const TRAILING_CONTINUATIONS = new Set([
  "and", "or", "but", "for", "at", "on", "in", "to", "of", "with", "my", "the", "a", "an", "um", "uh", "like", "so", "is",
]);

function mergeWordArrays(baseWords: string[], nextWords: string[]): string[] {
  if (baseWords.length === 0) return nextWords;
  if (nextWords.length === 0) return baseWords;
  const lowA = baseWords.map((w) => w.toLowerCase());
  const lowB = nextWords.map((w) => w.toLowerCase());
  if (lowB.length >= lowA.length && lowA.every((w, i) => lowB[i] === w)) {
    return nextWords;
  }
  const maxOverlap = Math.min(lowA.length, lowB.length);
  let overlap = 0;
  for (let k = maxOverlap; k >= 1; k--) {
    let matches = true;
    for (let j = 0; j < k; j++) {
      if (lowA[lowA.length - k + j] !== lowB[j]) {
        matches = false;
        break;
      }
    }
    if (matches) {
      overlap = k;
      break;
    }
  }
  return [...baseWords, ...nextWords.slice(overlap)];
}

function mergeRecognitionResults(
  results: ArrayLike<SpeechRecognitionResultItem> & { length: number },
): { text: string; allFinal: boolean } {
  let words: string[] = [];
  let allFinal = results.length > 0;
  for (let i = 0; i < results.length; i++) {
    const item = results[i];
    if (item && item.isFinal === false) allFinal = false;
    const chunk = (item?.[0]?.transcript || "").trim();
    if (!chunk) continue;
    words = mergeWordArrays(words, chunk.split(/\s+/));
  }
  return { text: words.join(" ").trim(), allFinal };
}

function combineTurnPrefix(prefix: string, current: string): string {
  const p = prefix.trim();
  const c = current.trim();
  if (!p) return c;
  if (!c) return p;
  return mergeWordArrays(p.split(/\s+/), c.split(/\s+/)).join(" ").trim();
}

function normWord(w: string): string {
  return w.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function stripTrailingAgentEcho(recognizedText: string, agentText: string): string {
  const trimmed = recognizedText.trim();
  if (!trimmed || !agentText.trim()) return trimmed;

  const agentNorm = agentText.split(/\s+/).map(normWord).filter(Boolean);
  if (agentNorm.length < 3) return trimmed;
  const tailNorm = agentNorm.slice(-10);

  const rawTokens = trimmed.split(/\s+/);
  const recEntries = rawTokens
    .map((raw, idx) => ({ raw, norm: normWord(raw), idx }))
    .filter((entry) => entry.norm.length > 0);
  if (recEntries.length === 0) return "";
  const recNorm = recEntries.map((e) => e.norm);

  const matchesSpan = (haystack: string[], needle: string[]): boolean => {
    if (needle.length === 0 || needle.length > haystack.length) return false;
    for (let start = 0; start <= haystack.length - needle.length; start++) {
      let ok = true;
      for (let j = 0; j < needle.length; j++) {
        if (haystack[start + j] !== needle[j]) {
          ok = false;
          break;
        }
      }
      if (ok) return true;
    }
    return false;
  };

  let matchedCount = 0;
  for (let k = Math.min(recNorm.length, tailNorm.length); k >= 3; k--) {
    if (matchesSpan(tailNorm, recNorm.slice(0, k))) {
      matchedCount = k;
      break;
    }
  }
  if (matchedCount === 0) {
    for (let k = Math.min(recNorm.length, agentNorm.length); k >= 5; k--) {
      if (matchesSpan(agentNorm, recNorm.slice(0, k))) {
        matchedCount = k;
        break;
      }
    }
  }
  if (matchedCount === 0) return trimmed;
  if (matchedCount >= recEntries.length) return "";
  const cutRawIdx = recEntries[matchedCount].idx;
  return rawTokens.slice(cutRawIdx).join(" ").trim();
}

function pickBestBrowserVoice(lang = "en-US"): SpeechSynthesisVoice | null {
  if (!("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices();
  if (!voices.length) return null;
  const langPrefix = lang.toLowerCase().slice(0, 2);
  const scored = voices
    .map((v) => {
      const name = v.name.toLowerCase();
      const vLang = v.lang.toLowerCase();
      let score = 0;
      if (vLang === lang.toLowerCase()) score += 40;
      else if (vLang.startsWith(langPrefix)) score += 25;
      if (name.includes("natural")) score += 50;
      if (name.includes("neural")) score += 45;
      if (name.includes("online")) score += 35;
      if (name.includes("ava") || name.includes("aria") || name.includes("jenny") || name.includes("sonia")) score += 25;
      if (name.includes("google") || name.includes("guy") || name.includes("andrew")) score += 18;
      if (name.includes("desktop") || name.includes("zira") || name.includes("david")) score -= 12;
      return { v, score };
    })
    .sort((a, b) => b.score - a.score);
  return scored[0]?.v ?? null;
}

let activeSpeechToken = 0;
let activeAudio: HTMLAudioElement | null = null;
let activeBlobUrl: string | null = null;

function stopSpeaking(): void {
  activeSpeechToken += 1;
  if (activeAudio) {
    activeAudio.onended = null;
    activeAudio.onerror = null;
    activeAudio.onloadedmetadata = null;
    activeAudio.onplaying = null;
    try {
      activeAudio.pause();
    } catch {
      // ignore
    }
    activeAudio = null;
  }
  if (activeBlobUrl) {
    URL.revokeObjectURL(activeBlobUrl);
    activeBlobUrl = null;
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

function speakAloud(
  text: string,
  lang = "en-US",
  voice?: string,
  onDone?: () => void,
  onEngineUsed?: (engine: "neural" | "browser") => void,
): void {
  stopSpeaking();
  const myToken = activeSpeechToken;
  let finished = false;
  let safetyId: number | undefined;

  const finishOnce = () => {
    if (finished) return;
    finished = true;
    if (safetyId !== undefined) window.clearTimeout(safetyId);
    if (myToken === activeSpeechToken) {
      if (activeAudio) {
        activeAudio.onended = null;
        activeAudio.onerror = null;
        activeAudio.onloadedmetadata = null;
        activeAudio.onplaying = null;
        try {
          activeAudio.pause();
        } catch {
          // ignore
        }
        activeAudio = null;
      }
      if (activeBlobUrl) {
        URL.revokeObjectURL(activeBlobUrl);
        activeBlobUrl = null;
      }
      if ("speechSynthesis" in window && window.speechSynthesis.speaking) {
        window.speechSynthesis.cancel();
      }
    }
    onDone?.();
  };

  const speakBrowserFallback = () => {
    if (myToken !== activeSpeechToken) return;
    if (!("speechSynthesis" in window)) {
      finishOnce();
      return;
    }
    onEngineUsed?.("browser");
    window.speechSynthesis.cancel();
    const startedAt = Date.now();
    const armSynthWatchdog = (delayMs: number) => {
      if (safetyId !== undefined) window.clearTimeout(safetyId);
      safetyId = window.setTimeout(() => {
        if (finished || myToken !== activeSpeechToken) return;
        if (window.speechSynthesis.speaking && Date.now() - startedAt < 35000) {
          armSynthWatchdog(700);
          return;
        }
        finishOnce();
      }, delayMs);
    };
    armSynthWatchdog(Math.max(4000, text.length * 95));
    const utter = new SpeechSynthesisUtterance(text);
    const chosen = pickBestBrowserVoice(lang);
    if (chosen) utter.voice = chosen;
    utter.lang = lang;
    utter.rate = 1.02;
    utter.onend = finishOnce;
    utter.onerror = finishOnce;
    window.speechSynthesis.speak(utter);
  };

  void api.synthesizeSpeech(text, voice, lang).then((blob) => {
    if (myToken !== activeSpeechToken) return;
    if (!blob) {
      speakBrowserFallback();
      return;
    }
    const url = URL.createObjectURL(blob);
    activeBlobUrl = url;
    const audio = new Audio(url);
    activeAudio = audio;
    onEngineUsed?.("neural");
    safetyId = window.setTimeout(finishOnce, 18000);
    const syncSafetyToDuration = () => {
      if (finished || myToken !== activeSpeechToken) return;
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        if (safetyId !== undefined) window.clearTimeout(safetyId);
        const remMs = Math.max(0, (audio.duration - audio.currentTime) * 1000);
        safetyId = window.setTimeout(finishOnce, Math.ceil(remMs) + 2500);
      }
    };
    audio.onloadedmetadata = syncSafetyToDuration;
    audio.onplaying = syncSafetyToDuration;
    audio.onended = finishOnce;
    audio.onerror = () => {
      if (safetyId !== undefined) window.clearTimeout(safetyId);
      speakBrowserFallback();
    };
    void audio.play().catch(() => {
      if (safetyId !== undefined) window.clearTimeout(safetyId);
      if (myToken === activeSpeechToken) speakBrowserFallback();
    });
  });
}

const nav: { id: View; label: string; icon: typeof Activity }[] = [
  { id: "overview", label: "Live overview", icon: LayoutDashboard },
  { id: "simulator", label: "Voice simulator", icon: Headphones },
  { id: "calls", label: "Call logs", icon: PhoneCall },
  { id: "appointments", label: "Appointments", icon: CalendarDays },
  { id: "studio", label: "Receptionist studio", icon: Settings2 },
];

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

function Badge({
  children,
  tone = "default",
}: {
  children: React.ReactNode;
  tone?: "default" | "green" | "amber" | "blue";
}) {
  return (
    <span className={`badge badge-${tone}`}>
      <span className="badge-dot" />
      {children}
    </span>
  );
}

function Waveform({ active = false }: { active?: boolean }) {
  return (
    <div className={`wave ${active ? "is-active" : ""}`}>
      {Array.from({ length: 30 }, (_, i) => (
        <i key={i} style={{ "--i": i } as React.CSSProperties} />
      ))}
    </div>
  );
}

function formatProviderLabel(id: string): string {
  const map: Record<string, string> = {
    rule: "Free Offline Brain",
    ollama: "Ollama Local",
    groq: "Groq LPU",
    gemini: "Gemini Flash",
    openai: "OpenAI GPT-4o",
    echo: "Echo Test Mode",
  };
  return map[id] || id;
}

function Sidebar({
  view,
  setView,
  open,
  setOpen,
  profile,
  liveConnected,
  onOpenLegal,
  hasAdminToken,
  onLockConsole,
}: {
  view: View;
  setView: (v: View) => void;
  open: boolean;
  setOpen: (v: boolean) => void;
  profile: AgentProfile | null;
  liveConnected: boolean;
  onOpenLegal: (tab: LegalTab) => void;
  hasAdminToken: boolean;
  onLockConsole: () => void;
}) {
  const agentName = profile?.agent_name || "Ava";
  const businessName = profile?.business_name || "Harbor Wellness Studio";
  const initials = businessName
    .split(" ")
    .slice(0, 2)
    .map((w) => w[0] || "")
    .join("")
    .toUpperCase();

  return (
    <aside className={`sidebar ${open ? "sidebar-open" : ""}`}>
      <div className="brand">
        <div className="brand-mark">
          <Waveform active />
        </div>
        <div>
          <strong>VoxDesk</strong>
          <span>VOICE OPERATIONS</span>
        </div>
      </div>
      <button className="close-mobile" onClick={() => setOpen(false)} aria-label="Close navigation">
        <X size={18} />
      </button>
      <div className="workspace-label">WORKSPACE</div>
      <nav>
        {nav.map((item) => (
          <button
            key={item.id}
            className={view === item.id ? "active" : ""}
            onClick={() => {
              setView(item.id);
              setOpen(false);
            }}
          >
            <item.icon size={18} />
            <span>{item.label}</span>
            {item.id === "simulator" && <i>LIVE</i>}
          </button>
        ))}
      </nav>
      <div className="sidebar-spacer" />
      <div className="system-card">
        <div>
          <span className="live-pulse" />
          <small>SYSTEM STATUS</small>
        </div>
        <strong>{liveConnected ? "FastAPI Voice Engine Live" : "Browser Demo Mode"}</strong>
        <p>{agentName} receptionist ready for calls</p>
      </div>
      <div className="profile">
        <div className="avatar">{initials || "VD"}</div>
        <div>
          <strong>{businessName}</strong>
          <span>Receptionist: {agentName}</span>
        </div>
        <MoreHorizontal size={18} />
      </div>
      <div
        style={{
          display: "flex",
          gap: 10,
          alignItems: "center",
          justifyContent: "space-between",
          padding: "8px 10px 0",
          fontSize: 10,
          color: "#858c97",
        }}
      >
        <div style={{ display: "flex", gap: 10 }}>
          <button
            type="button"
            onClick={() => onOpenLegal("privacy")}
            style={{ background: "none", border: 0, padding: 0, color: "inherit", cursor: "pointer", fontSize: 10 }}
          >
            Privacy
          </button>
          <button
            type="button"
            onClick={() => onOpenLegal("terms")}
            style={{ background: "none", border: 0, padding: 0, color: "inherit", cursor: "pointer", fontSize: 10 }}
          >
            Terms
          </button>
        </div>
        {hasAdminToken && (
          <button
            type="button"
            onClick={onLockConsole}
            title="Clear session admin key"
            style={{ background: "none", border: 0, padding: 0, color: "#94a3b8", cursor: "pointer", display: "inline-flex", alignItems: "center", gap: 4, fontSize: 10 }}
          >
            <Lock size={11} /> Lock
          </button>
        )}
      </div>
    </aside>
  );
}

function Topbar({
  view,
  onMenu,
  setView,
  profile,
  providers,
  liveConnected,
}: {
  view: View;
  onMenu: () => void;
  setView: (v: View) => void;
  profile: AgentProfile | null;
  providers: ProvidersMatrix | null;
  liveConnected: boolean;
}) {
  const titles: Record<View, [string, string]> = {
    overview: [`${profile?.business_name || "VoxDesk"} Operations`, "Your AI voice receptionist desk is active."],
    simulator: ["Live voice simulator", "Speak through your microphone or trigger test turns over WebSocket."],
    calls: ["Call intelligence", "Inspect full transcripts, outcomes, and function-calling audit logs."],
    appointments: ["Schedule desk", "Manage bookings and check real-time slot availability."],
    studio: ["Receptionist studio", "Configure persona, FAQ knowledge base, routing, and AI providers."],
  };

  const llmBadge = formatProviderLabel(providers?.active_llm_provider || "rule");
  const transportBadge = profile?.voice_mode === "stream" ? "Media Streams WS" : "TwiML Gather + Barge-In";
  const bookingBadge = !liveConnected
    ? "Local Browser Store"
    : profile?.booking_mode === "booking_engine"
      ? "Booking Engine API"
      : "SQLite Connected";

  return (
    <header className="topbar">
      <button className="menu-button" onClick={onMenu} aria-label="Open menu">
        <Menu size={20} />
      </button>
      <div className="title">
        <h1>{titles[view][0]}</h1>
        <p>{titles[view][1]}</p>
      </div>
      <div className="top-actions">
        <div className="top-badges">
          <Badge tone="blue">{llmBadge}</Badge>
          <Badge>{transportBadge}</Badge>
          <Badge tone="green">{bookingBadge}</Badge>
        </div>
        <button className="primary" onClick={() => setView("simulator")}>
          <PhoneCall size={16} />
          Launch live test
        </button>
      </div>
    </header>
  );
}

function StatCard({
  label,
  value,
  change,
  icon: Icon,
}: {
  label: string;
  value: string;
  change: string;
  icon: typeof Activity;
}) {
  return (
    <div className="panel stat-card">
      <div className="stat-top">
        <span>{label}</span>
        <div className="icon-box">
          <Icon size={18} />
        </div>
      </div>
      <div className="stat-value">{value}</div>
      <div className="stat-change">
        <ArrowUpRight size={13} />
        {change}
        <span>live status</span>
      </div>
    </div>
  );
}

function ConversationCards({
  calls,
  onSelect,
}: {
  calls: CallRecord[];
  onSelect: (c: CallRecord) => void;
}) {
  if (calls.length === 0) {
    return (
      <div className="panel" style={{ padding: 24, fontSize: 12 }}>
        No conversations logged yet. Click <strong>Launch live test</strong> to place your first voice call!
      </div>
    );
  }
  return (
    <div className="conversation-grid">
      {calls.slice(0, 4).map((call, index) => (
        <button className="conversation-card" key={call.sid} onClick={() => onSelect(call)}>
          <div className="card-top">
            <span className="conversation-number">0{index + 1}</span>
            <span className={`outcome ${call.outcome.toLowerCase().replace(" ", "-")}`}>
              {call.outcome}
            </span>
            <ArrowUpRight size={16} />
          </div>
          <div className="caller-line">
            <strong>{call.caller}</strong>
            <span>{call.time}</span>
          </div>
          <p>{call.summary}</p>
          <div className="card-meta">
            <span>{call.channel}</span>
            <i />
            <span>{call.duration}</span>
            <code>{call.sid}</code>
          </div>
        </button>
      ))}
    </div>
  );
}

function Overview({
  stats,
  calls,
  callbacks,
  agentName,
  onResolveCallback,
  onSelectCall,
  setView,
}: {
  stats: DashboardStats | null;
  calls: CallRecord[];
  callbacks: CallbackTicket[];
  agentName: string;
  onResolveCallback: (id: number) => Promise<void>;
  onSelectCall: (call: CallRecord) => void;
  setView: (v: View) => void;
}) {
  const totalCalls = stats?.total_calls ?? calls.length;
  const avgSec = stats?.avg_duration_sec ?? 0;
  const avgLabel = `${Math.floor(avgSec / 60)}m ${String(Math.round(avgSec % 60)).padStart(2, "0")}s`;
  const activeBookings = stats?.active_bookings ?? 0;
  const pendingCount = callbacks.length;

  const outcomes = stats?.outcomes ?? {};
  const bookedCount = (outcomes.booked_appointment || 0) + (outcomes.rescheduled_appointment || 0);
  const faqCount = (outcomes.faq_answered || 0) + (outcomes.general_inquiry || 0);
  const cbCount = outcomes.callback_requested || 0;
  const transferCount = outcomes.transferred_to_human || 0;
  const denom = Math.max(1, bookedCount + faqCount + cbCount + transferCount);

  const pct = (n: number) => `${Math.round((n / denom) * 100)}%`;
  const selfServicePct = totalCalls === 0 ? 100 : Math.round(((denom - transferCount) / denom) * 100);

  const channels = stats?.channels ?? {};
  const browserCalls = (channels.browser || 0) + (channels.web_chat || 0) + (channels.cli || 0);
  const gatherCalls = (channels.twilio_gather || 0) + (channels.simulated_outbound || 0);
  const streamCalls = channels.twilio_stream || 0;

  return (
    <div className="view-stack">
      <div className="hero-strip">
        <div>
          <span className="hero-kicker">
            <i />
            {agentName.toUpperCase()} IS ONLINE
          </span>
          <h2>
            Every call answered.
            <br />
            <em>Nothing slips through.</em>
          </h2>
          <p>
            {totalCalls} conversations handled with real-time FAQ lookup, live appointment booking, and instant caller barge-in.
          </p>
          <button className="hero-action" onClick={() => setView("simulator")}>
            <Mic size={15} />
            Talk to {agentName}
          </button>
        </div>
        <div className="hero-visual">
          <div className="orb small-orb">
            <Waveform active />
          </div>
          <div className="hero-caption">
            <span>LIVE VOICE</span>
            <strong>WebSocket Ready</strong>
          </div>
        </div>
      </div>

      <div className="stats-grid">
        <StatCard label="TOTAL CALLS" value={String(totalCalls)} change={`${stats?.active_calls || 0} active`} icon={PhoneCall} />
        <StatCard label="AVG. DURATION" value={avgLabel} change="Spoken concise" icon={Clock3} />
        <StatCard label="ACTIVE BOOKINGS" value={String(activeBookings)} change="Synced live" icon={CalendarDays} />
        <StatCard
          label="PENDING CALLBACKS"
          value={String(pendingCount).padStart(2, "0")}
          change={pendingCount === 0 ? "All clear" : "Needs follow-up"}
          icon={Users}
        />
      </div>

      <section className="operations-board">
        <div className="board-heading">
          <div>
            <span className="section-index">01 / CALL FLOW</span>
            <h3>
              Most calls end with
              <br />a clear next step.
            </h3>
            <p>Live resolution mix across all channels.</p>
          </div>
          <button className="round-link" onClick={() => setView("calls")} aria-label="View calls">
            <ArrowUpRight size={17} />
          </button>
        </div>

        <div className="outcome-landscape">
          <div className="resolution-score">
            <span>SELF-SERVICE RESOLUTION</span>
            <strong>
              {selfServicePct}
              <sup>%</sup>
            </strong>
            <p>
              {Math.max(0, totalCalls - transferCount)} of {totalCalls} calls handled autonomously without live transfer.
            </p>
          </div>
          <div className="outcome-routes">
            {(
              [
                ["01", "Appointments", "Booked and confirmed", pct(bookedCount), "cyan"],
                ["02", "Questions", "Answered from knowledge", pct(faqCount), "blue"],
                ["03", "Callbacks", "Captured for staff", pct(cbCount), "amber"],
                ["04", "Transfers", "Warm human handoff", pct(transferCount), "gray"],
              ] as const
            ).map(([n, title, detail, value, color]) => (
              <div className="route" key={title}>
                <span>{n}</span>
                <div>
                  <strong>{title}</strong>
                  <small>{detail}</small>
                </div>
                <div className="route-track">
                  <i className={color} style={{ width: value }} />
                </div>
                <b>{value}</b>
              </div>
            ))}
          </div>
          <div className="channel-dock">
            <div>
              <Radio size={15} />
              <span>Browser</span>
              <strong>{browserCalls}</strong>
            </div>
            <div>
              <Phone size={15} />
              <span>Gather</span>
              <strong>{gatherCalls}</strong>
            </div>
            <div>
              <Zap size={15} />
              <span>Live stream</span>
              <strong>{streamCalls}</strong>
            </div>
          </div>
        </div>

        <aside className="callback-dock">
          <div className="queue-top">
            <div>
              <span className="section-index">02 / HUMAN FOLLOW-UP</span>
              <h3>
                {callbacks.length === 0
                  ? "Queue is clear."
                  : `${callbacks.length} call${callbacks.length === 1 ? "" : "s"} need you.`}
              </h3>
            </div>
            <span className="queue-number">
              <strong>{String(callbacks.length).padStart(2, "0")}</strong>
              <small>OPEN</small>
            </span>
          </div>
          <div className="callback-list">
            {callbacks.slice(0, 3).map((cb, index) => (
              <div className="callback" key={cb.id}>
                <span className="callback-order">0{index + 1}</span>
                <div>
                  <strong>{cb.caller_name}</strong>
                  <span>{cb.reason}</span>
                  <small>
                    CB-{cb.id} · {cb.caller_phone}
                  </small>
                </div>
                <button
                  onClick={() => onResolveCallback(cb.id)}
                  aria-label={`Resolve callback for ${cb.caller_name}`}
                >
                  <Check size={14} />
                  Resolve
                </button>
              </div>
            ))}
            {callbacks.length === 0 && (
              <div className="empty">
                <Check size={22} />
                Everything is handled
              </div>
            )}
          </div>
          <footer>
            <span>Callback queue</span>
            <strong>{callbacks.length} pending</strong>
          </footer>
        </aside>
      </section>

      <section className="conversation-section">
        <div className="conversation-heading">
          <div>
            <span className="section-index">03 / LATEST ACTIVITY</span>
            <h3>Recent conversations</h3>
          </div>
          <button className="text-button" onClick={() => setView("calls")}>
            All conversations <ArrowUpRight size={14} />
          </button>
        </div>
        <ConversationCards calls={calls} onSelect={onSelectCall} />
      </section>
    </div>
  );
}

function Simulator({
  profile,
  providers,
  services,
  scheduleSlots,
  onActivityUpdate,
  onOpenProviders,
}: {
  profile: AgentProfile | null;
  providers: ProvidersMatrix | null;
  services: ServiceOption[];
  scheduleSlots: string[];
  onActivityUpdate: () => Promise<void>;
  onOpenProviders: () => void;
}) {
  const [active, setActive] = useState(false);
  const [callSid, setCallSid] = useState("READY");
  const [elapsedSec, setElapsedSec] = useState(0);
  const [listening, setListening] = useState(false);
  const [micMuted, setMicMuted] = useState(false);
  const [micMode, setMicMode] = useState<"auto" | "ptt">("auto");
  const [voiceEngine, setVoiceEngine] = useState<"neural" | "browser" | "">("");
  const [interimSpeech, setInterimSpeech] = useState("");
  const [state, setState] = useState<"Idle" | "Listening" | "Muted" | "Agent speaking" | "Tool executing">("Idle");
  const [items, setItems] = useState<TranscriptItem[]>([]);
  const [textTurn, setTextTurn] = useState("");
  const [callerPhone, setCallerPhone] = useState("+15550182");

  const [outboundPhone, setOutboundPhone] = useState("+15550199");
  const [dryRun, setDryRun] = useState(true);
  const [dialStatus, setDialStatus] = useState("");

  const sessionRef = useRef<VoiceSessionHandle | null>(null);
  const recognizerRef = useRef<BrowserSpeechRecognition | null>(null);
  const transcriptBoxRef = useRef<HTMLDivElement | null>(null);
  const silenceTimerRef = useRef<number | null>(null);
  const restartTimerRef = useRef<number | null>(null);
  const postSpeakTimerRef = useRef<number | null>(null);
  const lastAgentSpeechRef = useRef<{ text: string; endedAt: number }>({ text: "", endedAt: 0 });
  const committedPrefixRef = useRef<string>("");
  const pendingSpeechRef = useRef<string>("");
  const callActiveRef = useRef(false);
  const micMutedRef = useRef(false);
  const micModeRef = useRef<"auto" | "ptt">("auto");
  const agentBusyRef = useRef(false);
  const pttHoldingRef = useRef(false);

  useEffect(() => {
    micModeRef.current = micMode;
  }, [micMode]);

  useEffect(() => {
    if (!active) {
      setElapsedSec(0);
      return;
    }
    const id = window.setInterval(() => setElapsedSec((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [active]);

  useEffect(() => {
    if (transcriptBoxRef.current) {
      transcriptBoxRef.current.scrollTop = transcriptBoxRef.current.scrollHeight;
    }
  }, [items, interimSpeech]);

  const stopListeningCycle = useCallback(() => {
    if (silenceTimerRef.current !== null) {
      window.clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
    if (restartTimerRef.current !== null) {
      window.clearTimeout(restartTimerRef.current);
      restartTimerRef.current = null;
    }
    if (postSpeakTimerRef.current !== null) {
      window.clearTimeout(postSpeakTimerRef.current);
      postSpeakTimerRef.current = null;
    }
    const rec = recognizerRef.current;
    recognizerRef.current = null;
    if (rec) {
      rec.onstart = null;
      rec.onresult = null;
      rec.onend = null;
      rec.onerror = null;
      try {
        if (rec.abort) rec.abort();
        else rec.stop();
      } catch {
        // ignore if already stopped
      }
    }
    setListening(false);
  }, []);

  useEffect(() => {
    return () => {
      callActiveRef.current = false;
      stopSpeaking();
      stopListeningCycle();
      sessionRef.current?.hangup();
    };
  }, [stopListeningCycle]);

  const pushItem = useCallback((entry: Omit<TranscriptItem, "id">) => {
    setItems((prev) => [...prev, { ...entry, id: prev.length + 1 }]);
  }, []);

  const nowClock = () => new Date().toLocaleTimeString([], { hour12: false });

  const flushPendingSpeechNow = useCallback(() => {
    if (silenceTimerRef.current !== null) {
      window.clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
    const finalSentence = pendingSpeechRef.current.trim();
    committedPrefixRef.current = "";
    pendingSpeechRef.current = "";
    pttHoldingRef.current = false;
    setInterimSpeech("");
    if (!finalSentence || !sessionRef.current) return;

    agentBusyRef.current = true;
    stopListeningCycle();
    stopSpeaking();
    pushItem({ role: "caller", text: finalSentence, time: nowClock() });
    setState("Tool executing");
    sessionRef.current.sendSpeech(finalSentence);
  }, [pushItem, stopListeningCycle]);

  const startListeningCycle = useCallback(() => {
    if (!callActiveRef.current || micMutedRef.current || agentBusyRef.current) return;
    if (micModeRef.current === "ptt" && !pttHoldingRef.current) return;
    stopListeningCycle();

    const rec = createSpeechRecognizer(profile?.language || "en-US");
    if (!rec) {
      setState("Idle");
      return;
    }

    rec.onstart = () => {
      if (!callActiveRef.current || micMutedRef.current) return;
      setListening(true);
      setState("Listening");
    };

    rec.onresult = (ev) => {
      if (!callActiveRef.current || micMutedRef.current || agentBusyRef.current) return;
      const { text: rawChunk, allFinal } = mergeRecognitionResults(ev.results);
      if (!rawChunk) return;

      let currentChunk = rawChunk;
      if (
        !committedPrefixRef.current &&
        lastAgentSpeechRef.current.text &&
        (lastAgentSpeechRef.current.endedAt === 0 || Date.now() - lastAgentSpeechRef.current.endedAt < 2600)
      ) {
        currentChunk = stripTrailingAgentEcho(currentChunk, lastAgentSpeechRef.current.text);
      }
      if (!currentChunk) return;

      const combined = combineTurnPrefix(committedPrefixRef.current, currentChunk);
      pendingSpeechRef.current = combined;
      setInterimSpeech(combined);

      if (micModeRef.current === "ptt") {
        // Push-to-Talk never auto-sends mid-pause; wait until user taps Done & send
        return;
      }

      if (silenceTimerRef.current !== null) {
        window.clearTimeout(silenceTimerRef.current);
      }
      const lastWord = combined.toLowerCase().replace(/[^a-z]+$/g, "").split(/\s+/).pop() || "";
      const waitMs = allFinal && !TRAILING_CONTINUATIONS.has(lastWord) ? 780 : 1600;
      silenceTimerRef.current = window.setTimeout(() => {
        flushPendingSpeechNow();
      }, waitMs);
    };

    rec.onerror = () => {
      setListening(false);
    };

    rec.onend = () => {
      setListening(false);
      if (!callActiveRef.current || micMutedRef.current || agentBusyRef.current) return;

      // Preserve spoken words across Chrome's silent recognizer restarts so mid-sentence pauses stay ONE turn
      if (pendingSpeechRef.current.trim()) {
        committedPrefixRef.current = pendingSpeechRef.current.trim();
      }

      if (restartTimerRef.current !== null) {
        window.clearTimeout(restartTimerRef.current);
        restartTimerRef.current = null;
      }

      if (micModeRef.current === "ptt") {
        if (pttHoldingRef.current) {
          restartTimerRef.current = window.setTimeout(() => {
            restartTimerRef.current = null;
            startListeningCycle();
          }, 180);
        }
        return;
      }

      if (committedPrefixRef.current && silenceTimerRef.current === null) {
        silenceTimerRef.current = window.setTimeout(() => {
          flushPendingSpeechNow();
        }, 650);
      }
      restartTimerRef.current = window.setTimeout(() => {
        restartTimerRef.current = null;
        if (callActiveRef.current && !micMutedRef.current && !agentBusyRef.current) {
          startListeningCycle();
        }
      }, 180);
    };

    recognizerRef.current = rec;
    try {
      rec.start();
    } catch {
      // ignore concurrent start race
    }
  }, [flushPendingSpeechNow, profile?.language, stopListeningCycle]);

  const resumeAfterAgentSpeech = useCallback(
    (shouldHangup = false) => {
      lastAgentSpeechRef.current = { text: lastAgentSpeechRef.current.text, endedAt: Date.now() };
      if (postSpeakTimerRef.current !== null) {
        window.clearTimeout(postSpeakTimerRef.current);
        postSpeakTimerRef.current = null;
      }
      if (shouldHangup || !callActiveRef.current) {
        agentBusyRef.current = false;
        setState("Idle");
        return;
      }
      postSpeakTimerRef.current = window.setTimeout(() => {
        postSpeakTimerRef.current = null;
        if (!callActiveRef.current) return;
        agentBusyRef.current = false;
        committedPrefixRef.current = "";
        pendingSpeechRef.current = "";
        setInterimSpeech("");
        if (!micMutedRef.current && micModeRef.current === "auto") {
          startListeningCycle();
        } else {
          setState(micMutedRef.current ? "Muted" : "Idle");
        }
      }, 380);
    },
    [startListeningCycle],
  );

  const sendCallerUtterance = useCallback(
    (utterance: string, customHandle?: VoiceSessionHandle) => {
      const target = customHandle || sessionRef.current;
      const clean = utterance.trim();
      if (!target || !clean) return;
      committedPrefixRef.current = "";
      pendingSpeechRef.current = "";
      pttHoldingRef.current = false;
      setInterimSpeech("");
      agentBusyRef.current = true;
      stopListeningCycle();
      stopSpeaking();
      pushItem({ role: "caller", text: clean, time: nowClock() });
      setState("Tool executing");
      target.sendSpeech(clean);
    },
    [pushItem, stopListeningCycle],
  );

  const startCall = async (initialPrompt?: string) => {
    stopSpeaking();
    stopListeningCycle();
    committedPrefixRef.current = "";
    pendingSpeechRef.current = "";
    pttHoldingRef.current = false;
    setInterimSpeech("");
    setItems([]);
    setMicMuted(false);
    micMutedRef.current = false;
    callActiveRef.current = true;
    agentBusyRef.current = true;
    setActive(true);
    setState("Agent speaking");

    const handle = await startBrowserVoiceSession(callerPhone, {
      onStarted: ({ callSid: sid, greeting }) => {
        setCallSid(sid);
        agentBusyRef.current = true;
        committedPrefixRef.current = "";
        pendingSpeechRef.current = "";
        setInterimSpeech("");
        stopListeningCycle();
        lastAgentSpeechRef.current = { text: greeting, endedAt: 0 };
        pushItem({ role: "agent", text: greeting, time: nowClock() });
        if (initialPrompt) {
          window.setTimeout(() => sendCallerUtterance(initialPrompt, handle), 250);
        } else {
          speakAloud(
            greeting,
            profile?.language || "en-US",
            profile?.voice,
            () => resumeAfterAgentSpeech(false),
            setVoiceEngine,
          );
        }
        void onActivityUpdate();
      },
      onReply: ({ text, toolEvents, shouldHangup }) => {
        if (toolEvents.length > 0) {
          setState("Tool executing");
          for (const te of toolEvents) {
            const hint = String(te.result?.spoken_hint || te.result?.error || "ok");
            pushItem({
              role: "tool",
              tool: te.tool_name,
              text: `${JSON.stringify(te.arguments)} → ${hint}`,
              time: nowClock(),
            });
          }
        }
        agentBusyRef.current = true;
        committedPrefixRef.current = "";
        pendingSpeechRef.current = "";
        setInterimSpeech("");
        stopListeningCycle();
        lastAgentSpeechRef.current = { text, endedAt: 0 };
        setState("Agent speaking");
        pushItem({ role: "agent", text, time: nowClock() });
        speakAloud(
          text,
          profile?.language || "en-US",
          profile?.voice,
          () => resumeAfterAgentSpeech(shouldHangup),
          setVoiceEngine,
        );
        void onActivityUpdate();
      },
      onEnded: () => {
        callActiveRef.current = false;
        agentBusyRef.current = false;
        committedPrefixRef.current = "";
        pendingSpeechRef.current = "";
        pttHoldingRef.current = false;
        stopListeningCycle();
        setInterimSpeech("");
        setActive(false);
        setState("Idle");
        sessionRef.current = null;
        void onActivityUpdate();
      },
    });
    sessionRef.current = handle;
  };

  const endCall = () => {
    callActiveRef.current = false;
    agentBusyRef.current = false;
    committedPrefixRef.current = "";
    pendingSpeechRef.current = "";
    pttHoldingRef.current = false;
    setInterimSpeech("");
    stopSpeaking();
    stopListeningCycle();
    if (sessionRef.current) {
      sessionRef.current.hangup();
      sessionRef.current = null;
    }
    setActive(false);
    setState("Idle");
  };

  const toggleMicMute = () => {
    if (!active) return;
    if (micModeRef.current === "ptt") {
      if (pttHoldingRef.current || listening) {
        flushPendingSpeechNow();
      } else {
        if (postSpeakTimerRef.current !== null) {
          window.clearTimeout(postSpeakTimerRef.current);
          postSpeakTimerRef.current = null;
        }
        stopSpeaking();
        lastAgentSpeechRef.current = { text: lastAgentSpeechRef.current.text, endedAt: Date.now() };
        agentBusyRef.current = false;
        micMutedRef.current = false;
        setMicMuted(false);
        pttHoldingRef.current = true;
        committedPrefixRef.current = "";
        pendingSpeechRef.current = "";
        startListeningCycle();
      }
      return;
    }
    const nextMuted = !micMutedRef.current;
    micMutedRef.current = nextMuted;
    setMicMuted(nextMuted);
    if (nextMuted) {
      committedPrefixRef.current = "";
      pendingSpeechRef.current = "";
      setInterimSpeech("");
      stopListeningCycle();
      if (!agentBusyRef.current) setState("Muted");
    } else if (!agentBusyRef.current) {
      startListeningCycle();
    }
  };

  const switchMicMode = (nextMode: "auto" | "ptt") => {
    setMicMode(nextMode);
    micModeRef.current = nextMode;
    committedPrefixRef.current = "";
    pendingSpeechRef.current = "";
    pttHoldingRef.current = false;
    setInterimSpeech("");
    stopListeningCycle();
    if (active && nextMode === "auto" && !micMutedRef.current && !agentBusyRef.current) {
      startListeningCycle();
    } else if (active && !agentBusyRef.current) {
      setState("Idle");
    }
  };

  const triggerBargeIn = () => {
    if (postSpeakTimerRef.current !== null) {
      window.clearTimeout(postSpeakTimerRef.current);
      postSpeakTimerRef.current = null;
    }
    stopSpeaking();
    lastAgentSpeechRef.current = { text: lastAgentSpeechRef.current.text, endedAt: Date.now() };
    agentBusyRef.current = false;
    if (active && micModeRef.current === "ptt") {
      pttHoldingRef.current = true;
      startListeningCycle();
    } else if (active && !micMutedRef.current) {
      startListeningCycle();
    } else if (active) {
      setState("Muted");
    }
  };

  const handleQuickPrompt = (prompt: string) => {
    if (!active || !sessionRef.current) {
      void startCall(prompt);
    } else {
      sendCallerUtterance(prompt);
    }
  };

  const dialOutbound = async () => {
    setDialStatus("Connecting…");
    try {
      const res = await api.triggerOutbound(outboundPhone, dryRun);
      setDialStatus(`${dryRun ? "Logged simulated call" : "Twilio dialed"}: ${res.call_sid}`);
      await onActivityUpdate();
    } catch (err) {
      setDialStatus(err instanceof Error ? err.message : "Outbound dial failed");
    }
  };

  const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
  const ss = String(elapsedSec % 60).padStart(2, "0");
  const primarySvc = services[0]?.name || "Yoga Flow";
  const primaryShort = primarySvc.split(" ")[0];
  const sampleSlot = scheduleSlots[1] || scheduleSlots[0] || "11:00";

  return (
    <div className="sim-layout">
      <section className="voice-stage panel">
        <div className="stage-top">
          <Badge tone={active ? "green" : "default"}>
            {active ? `CALL ACTIVE · ${mm}:${ss}` : "BROWSER VOICE CALL ($0)"}
          </Badge>
          <span className="mono">{voiceEngine === "neural" ? "NEURAL TTS" : voiceEngine === "browser" ? "BROWSER TTS" : callSid}</span>
        </div>

        <div className={`orb ${active ? "active" : ""}`}>
          <div className="orb-core">
            {micMuted || (micMode === "ptt" && active && !listening) ? <MicOff size={26} /> : <Mic size={26} />}
          </div>
          <Waveform active={active && (listening || state === "Agent speaking")} />
        </div>

        <div className="voice-state">
          <span>{state}</span>
          <p>
            {active
              ? micMode === "ptt"
                ? listening
                  ? "Recording your turn — click the mic button when done to send"
                  : `Push-to-Talk ready — click the mic button to speak to ${profile?.agent_name || "Ava"}`
                : micMuted
                  ? "Microphone is muted — click the mic button to unmute"
                  : listening
                    ? "Speak naturally — adaptive pause timer sends one clean sentence"
                    : state === "Agent speaking"
                      ? `${profile?.agent_name || "Ava"} is speaking — click ⚡ to interrupt mid-sentence`
                      : "Processing your request…"
              : "$0 live mic & neural voice call over WebSocket"}
          </p>
        </div>

        <div style={{ display: "flex", gap: 6, justifyContent: "center", marginBottom: 10 }}>
          <button
            type="button"
            onClick={() => switchMicMode("auto")}
            style={{
              padding: "5px 10px",
              borderRadius: 999,
              fontSize: 10,
              fontWeight: 600,
              border: micMode === "auto" ? "1px solid #7ed8f4" : "1px solid rgba(255,255,255,0.16)",
              background: micMode === "auto" ? "rgba(126,216,244,0.16)" : "transparent",
              color: micMode === "auto" ? "#eaf7fb" : "#91abb5",
            }}
          >
            Auto Hands-Free
          </button>
          <button
            type="button"
            onClick={() => switchMicMode("ptt")}
            style={{
              padding: "5px 10px",
              borderRadius: 999,
              fontSize: 10,
              fontWeight: 600,
              border: micMode === "ptt" ? "1px solid #7ed8f4" : "1px solid rgba(255,255,255,0.16)",
              background: micMode === "ptt" ? "rgba(126,216,244,0.16)" : "transparent",
              color: micMode === "ptt" ? "#eaf7fb" : "#91abb5",
            }}
          >
            Push-to-Talk
          </button>
        </div>

        <div className="call-controls">
          <button
            className={!active || micMuted || (micMode === "ptt" && !listening) ? "muted-control" : ""}
            onClick={toggleMicMute}
            disabled={!active}
            title={
              micMode === "ptt"
                ? listening
                  ? "Done & Send"
                  : "Tap to Speak"
                : micMuted
                  ? "Unmute Microphone"
                  : "Mute Microphone"
            }
          >
            {active && !micMuted && (micMode === "auto" || listening) ? <Mic size={19} /> : <MicOff size={19} />}
          </button>
          {!active ? (
            <button className="call-main" onClick={() => void startCall()}>
              <Phone size={19} />
              Start voice call
            </button>
          ) : (
            <button className="call-main danger" onClick={endCall}>
              <PhoneOff size={19} />
              End call
            </button>
          )}
          <button onClick={triggerBargeIn} disabled={!active} title="Interrupt Agent & Speak Now (Barge-In)">
            <Zap size={19} />
          </button>
        </div>

        <div className="quick-prompts">
          <span>1-CLICK TEST SENTENCES</span>
          {[
            ["Hours & pricing", "What are your hours and service prices?"],
            [`Check ${primaryShort}`, `What ${primaryShort} times are available on Monday?`],
            ["Book appointment", `Book ${primarySvc} on Monday at ${sampleSlot} for Maya Chen, 555-0182`],
            ["Leave callback", "Please leave a callback message for Alex at 555-0177 about pricing"],
            ["Human transfer", "Please transfer me to a human representative"],
          ].map(([label, fullPrompt]) => (
            <button key={label} onClick={() => handleQuickPrompt(fullPrompt)}>
              {label}
            </button>
          ))}
        </div>
      </section>

      <section className="panel transcript-panel">
        <div className="panel-head">
          <div>
            <h3>Live transcript</h3>
            <p>Deduplicates partial speech and sends one clean turn</p>
          </div>
          <Badge tone={active ? "green" : "default"}>{active ? "WEBSOCKET LIVE" : "STANDBY"}</Badge>
        </div>

        <div className="transcript" ref={transcriptBoxRef}>
          {items.length === 0 && !interimSpeech && (
            <div style={{ padding: "28px 12px", textAlign: "center", opacity: 0.7, fontSize: 11 }}>
              Click <strong>Start voice call</strong> to talk with neural voice playback, or tap any{" "}
              <strong>1-Click Test Sentence</strong>.
            </div>
          )}
          {items.map((item) =>
            item.role === "tool" ? (
              <details key={item.id} className="tool-card" open>
                <summary>
                  <span>
                    <Zap size={14} />
                    {item.tool}
                  </span>
                  <small>
                    {item.time}
                    <ChevronDown size={14} />
                  </small>
                </summary>
                <code>{item.text}</code>
              </details>
            ) : (
              <div key={item.id} className={`message ${item.role}`}>
                <div className="message-avatar">{item.role === "agent" ? <Bot size={15} /> : "CL"}</div>
                <div>
                  <span>
                    {item.role === "agent"
                      ? `${(profile?.agent_name || "AVA").toUpperCase()} · RECEPTIONIST`
                      : "CALLER"}{" "}
                    <small>{item.time}</small>
                  </span>
                  <p>{item.text}</p>
                </div>
              </div>
            ),
          )}
          {interimSpeech && (
            <div className="message caller" style={{ opacity: 0.85 }}>
              <div className="message-avatar">🎙</div>
              <div>
                <span style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  CALLER · HEARING LIVE… <small>{micMode === "ptt" ? "tap mic when done" : "pause to send"}</small>
                  <button
                    type="button"
                    onClick={flushPendingSpeechNow}
                    style={{
                      padding: "2px 7px",
                      borderRadius: 6,
                      fontSize: 9,
                      fontWeight: 600,
                      border: "1px solid rgba(126,216,244,0.5)",
                      background: "rgba(56,189,248,0.16)",
                      color: "#38bdf8",
                      cursor: "pointer",
                    }}
                  >
                    Send now
                  </button>
                </span>
                <p style={{ fontStyle: "italic" }}>{interimSpeech}…</p>
              </div>
            </div>
          )}
        </div>

        <form
          className="typing"
          style={{ display: "flex", gap: 8, alignItems: "center" }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!textTurn.trim()) return;
            const msg = textTurn;
            setTextTurn("");
            handleQuickPrompt(msg);
          }}
        >
          <input
            placeholder={active ? "Or type a message here and press Enter…" : "Type here to auto-start call…"}
            value={textTurn}
            onChange={(e) => setTextTurn(e.target.value)}
            style={{ flex: 1 }}
          />
          <button type="submit" className="primary" style={{ padding: "7px 11px" }}>
            <Send size={13} />
          </button>
        </form>
      </section>

      <aside className="side-stack">
        <section className="panel outbound">
          <div className="panel-head">
            <div>
              <h3>Outbound phone dialer</h3>
              <p>Dry-run logs a test call locally; real dialing rings an allowlisted phone via Twilio</p>
            </div>
            <PhoneCall size={18} />
          </div>
          <label>
            YOUR SIMULATOR CALLER ID
            <input value={callerPhone} onChange={(e) => setCallerPhone(e.target.value)} />
          </label>
          <label>
            NUMBER FOR {(profile?.agent_name || "AVA").toUpperCase()} TO CALL
            <input value={outboundPhone} onChange={(e) => setOutboundPhone(e.target.value)} />
          </label>
          <div className="toggle-row">
            <div>
              <strong>Dry-run test log</strong>
              <span>{dryRun ? "Logs fake outbound call (no Twilio needed)" : "Places real Twilio phone call"}</span>
            </div>
            <button
              type="button"
              className={`toggle ${dryRun ? "on" : ""}`}
              onClick={() => setDryRun(!dryRun)}
              aria-label="Toggle dry run"
            >
              <i />
            </button>
          </div>
          <button className="primary full" onClick={() => void dialOutbound()}>
            <Phone size={16} />
            {dryRun ? "Log simulated outbound call" : "Ring real phone via Twilio"}
          </button>
          <p style={{ margin: "6px 0 0", fontSize: 10, color: "var(--muted, #858c97)" }}>
            Real outbound dialing requires server <code>ADMIN_API_KEY</code> +{" "}
            <code>OUTBOUND_ALLOWLIST</code>. Only call numbers you own or have prior consent for.
          </p>
          {dialStatus && (
            <div className="success-note">
              <Check size={14} />
              {dialStatus}
            </div>
          )}
        </section>

        <section className="panel connection">
          <h4>ACTIVE AI BRAIN</h4>
          <div>
            <span>Intelligence</span>
            <Badge tone="blue">{formatProviderLabel(providers?.active_llm_provider || "rule")}</Badge>
          </div>
          <div>
            <span>Voice TTS</span>
            <strong>{voiceEngine === "neural" ? "Edge Neural MP3" : voiceEngine === "browser" ? "Browser Fallback" : "Auto (Neural)"}</strong>
          </div>
          <div>
            <span>Transport</span>
            <strong>{isLiveBackend() ? "FastAPI WebSocket" : "Browser Engine"}</strong>
          </div>
          <div>
            <span>Booking</span>
            <strong className="green">{profile?.booking_mode || "local"}</strong>
          </div>
          <p style={{ margin: "8px 0 0", fontSize: 10, color: "var(--muted, #858c97)", lineHeight: 1.45 }}>
            Offline Rule Brain works at $0 with zero keys; add <code>GROQ_API_KEY</code> or{" "}
            <code>GEMINI_API_KEY</code> in <code>.env</code> for open-ended LLM calls.
          </p>
          <div style={{ paddingTop: 10 }}>
            <button
              type="button"
              className="text-button"
              onClick={onOpenProviders}
              style={{ width: "100%", justifyContent: "space-between", fontWeight: 600 }}
            >
              <span>Switch to Groq / Gemini / Ollama AI</span>
              <ArrowUpRight size={14} />
            </button>
          </div>
        </section>
      </aside>
    </div>
  );
}

function Calls({
  calls,
  initialSelectedSid,
  onDeleteCall,
}: {
  calls: CallRecord[];
  initialSelectedSid: string | null;
  onDeleteCall: (sid: string) => Promise<void>;
}) {
  const [selectedSid, setSelectedSid] = useState<string>(initialSelectedSid || calls[0]?.sid || "");
  const [detail, setDetail] = useState<CallRecord | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "booked" | "staff">("all");

  useEffect(() => {
    if (initialSelectedSid) {
      setSelectedSid(initialSelectedSid);
    } else if (!selectedSid && calls[0]) {
      setSelectedSid(calls[0].sid);
    }
  }, [initialSelectedSid, calls, selectedSid]);

  useEffect(() => {
    if (!selectedSid) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    api
      .getCallDetail(selectedSid)
      .then((d) => {
        if (!cancelled) setDetail(d);
      })
      .catch(() => {
        const fallback = calls.find((c) => c.sid === selectedSid) || null;
        if (!cancelled) setDetail(fallback);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedSid, calls]);

  const filtered = calls.filter((c) => {
    const matchesText = `${c.sid} ${c.caller} ${c.outcome} ${c.summary}`
      .toLowerCase()
      .includes(query.toLowerCase());
    if (!matchesText) return false;
    if (filter === "booked") return c.outcome === "Booked" || c.outcome === "Rescheduled";
    if (filter === "staff") return c.outcome === "Callback" || c.outcome === "Transferred";
    return true;
  });

  const activeCall = detail || filtered[0] || calls[0] || null;
  const messages = activeCall?.messages || [];
  const toolCount = messages.filter((m) => m.role === "tool").length;

  return (
    <div className="master-detail">
      <section className="panel call-list">
        <div className="search">
          <Search size={16} />
          <input
            placeholder="Search calls, SID, or caller…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="filter-tabs">
          <button className={filter === "all" ? "active" : ""} onClick={() => setFilter("all")}>
            All calls ({calls.length})
          </button>
          <button className={filter === "booked" ? "active" : ""} onClick={() => setFilter("booked")}>
            Booked
          </button>
          <button className={filter === "staff" ? "active" : ""} onClick={() => setFilter("staff")}>
            Needs staff
          </button>
        </div>
        {filtered.map((call) => (
          <button
            key={call.sid}
            className={`call-item ${activeCall?.sid === call.sid ? "active" : ""}`}
            onClick={() => setSelectedSid(call.sid)}
          >
            <div>
              <span className={`outcome ${call.outcome.toLowerCase().replace(" ", "-")}`}>
                {call.outcome}
              </span>
              <small>{call.time}</small>
            </div>
            <strong>{call.caller}</strong>
            <p>{call.summary}</p>
            <footer>
              <span className="mono">{call.sid}</span>
              <span>{call.duration}</span>
            </footer>
          </button>
        ))}
        {filtered.length === 0 && (
          <div style={{ padding: 20, fontSize: 11, opacity: 0.7 }}>No calls match this filter.</div>
        )}
      </section>

      {activeCall ? (
        <section className="panel call-detail">
          <div className="detail-head">
            <div>
              <span className="eyebrow">CALL RECORD · {activeCall.status.toUpperCase()}</span>
              <h2>{activeCall.caller}</h2>
              <p className="mono">
                {activeCall.sid} · {activeCall.time}
              </p>
            </div>
            <div>
              <span className={`outcome ${activeCall.outcome.toLowerCase().replace(" ", "-")}`}>
                {activeCall.outcome}
              </span>
              <button
                className="icon-button"
                title="Delete call record"
                onClick={async () => {
                  await onDeleteCall(activeCall.sid);
                  setSelectedSid("");
                }}
              >
                <Trash2 size={17} />
              </button>
            </div>
          </div>

          <div className="summary-box">
            <Sparkles size={18} />
            <div>
              <span>CALL SUMMARY</span>
              <p>{activeCall.summary}</p>
            </div>
          </div>

          <div className="detail-metrics">
            <div>
              <span>CHANNEL</span>
              <strong>{activeCall.channel}</strong>
            </div>
            <div>
              <span>DURATION</span>
              <strong>{activeCall.duration}</strong>
            </div>
            <div>
              <span>TOOLS EXECUTED</span>
              <strong>{toolCount} actions</strong>
            </div>
          </div>

          <div className="section-title">
            TRANSCRIPT <span>{messages.length} EVENTS</span>
          </div>
          <div className="transcript detail-transcript">
            {messages.map((item) =>
              item.role === "tool" ? (
                <div className="tool-card" key={item.id}>
                  <span>
                    <Zap size={14} />
                    {item.tool}
                  </span>
                  <code>{item.text}</code>
                </div>
              ) : (
                <div className={`message ${item.role}`} key={item.id}>
                  <div className="message-avatar">{item.role === "agent" ? <Bot size={15} /> : "CL"}</div>
                  <div>
                    <span>
                      {item.role === "agent" ? "RECEPTIONIST" : "CALLER"} <small>{item.time}</small>
                    </span>
                    <p>{item.text}</p>
                  </div>
                </div>
              ),
            )}
          </div>
        </section>
      ) : (
        <section className="panel call-detail" style={{ padding: 28 }}>
          Select a call record to inspect its transcript.
        </section>
      )}
    </div>
  );
}

function Appointments({
  appointments,
  services,
  scheduleSlots,
  onRefresh,
}: {
  appointments: Appointment[];
  services: ServiceOption[];
  scheduleSlots: string[];
  onRefresh: () => Promise<void>;
}) {
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [selectedService, setSelectedService] = useState(services[0]?.name || "Yoga Flow");
  const [selectedDay, setSelectedDay] = useState("Monday");
  const [openSlots, setOpenSlots] = useState<AvailabilitySlot[]>([]);
  const [selectedSlot, setSelectedSlot] = useState("09:00");
  const [customerName, setCustomerName] = useState("");
  const [customerPhone, setCustomerPhone] = useState("+15550160");
  const [rescheduleTarget, setRescheduleTarget] = useState<string | null>(null);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (services.length > 0 && !services.some((s) => s.name === selectedService)) {
      setSelectedService(services[0].name);
    }
  }, [services, selectedService]);

  useEffect(() => {
    api
      .getAvailability(selectedService, selectedDay)
      .then((slots) => {
        setOpenSlots(slots);
        if (slots[0]) setSelectedSlot(slots[0].slot);
      })
      .catch(() => setOpenSlots([]));
  }, [selectedService, selectedDay, appointments.length]);

  const filtered =
    statusFilter === "ALL" ? appointments : appointments.filter((a) => a.status === statusFilter);

  const handleBookOrReschedule = async () => {
    setNotice("");
    try {
      if (rescheduleTarget) {
        await api.rescheduleAppointment(rescheduleTarget, selectedDay, selectedSlot);
        setNotice(`Rescheduled ${rescheduleTarget} to ${selectedDay} at ${selectedSlot}`);
        setRescheduleTarget(null);
      } else {
        if (!customerName.trim()) {
          setNotice("Enter customer name in the booking panel first.");
          return;
        }
        const created = await api.createAppointment({
          customer_name: customerName.trim(),
          customer_phone: customerPhone.trim() || "+15550100",
          service: selectedService,
          day: selectedDay,
          slot: selectedSlot,
        });
        setCustomerName("");
        setNotice(`Booked ${created.code} for ${created.customer}`);
      }
      await onRefresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Action failed");
    }
  };

  const handleCancel = async (code: string) => {
    await api.cancelAppointment(code);
    setNotice(`Cancelled ${code}`);
    await onRefresh();
  };

  const uniqueSlotTimes = Array.from(new Set(openSlots.map((s) => s.slot)));
  const displaySlots =
    uniqueSlotTimes.length > 0
      ? uniqueSlotTimes
      : scheduleSlots.length > 0
        ? scheduleSlots
        : ["09:00", "11:00", "14:00", "16:30"];

  return (
    <div className="view-stack">
      <div className="appointment-head">
        <div className="filter-tabs">
          {["ALL", "BOOKED", "RESCHEDULED", "CANCELLED"].map((s) => (
            <button
              key={s}
              className={statusFilter === s ? "active" : ""}
              onClick={() => setStatusFilter(s)}
            >
              {s}
            </button>
          ))}
        </div>
        {rescheduleTarget && (
          <button className="primary" onClick={() => setRescheduleTarget(null)}>
            Cancel reschedule ({rescheduleTarget})
          </button>
        )}
      </div>

      <div className="schedule-grid">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>Appointments calendar</h3>
              <p>{filtered.length} reservations shown</p>
            </div>
            <CalendarDays size={18} />
          </div>
          <div className="appointment-list">
            {filtered.map((apt) => (
              <div className="appointment" key={apt.code}>
                <div className="date-tile">
                  <strong>{apt.day || apt.time.split(",")[0]}</strong>
                  <span>{apt.slot || apt.time.split(",")[1]}</span>
                </div>
                <div>
                  <span className={`outcome ${apt.status.toLowerCase()}`}>{apt.status}</span>
                  <h4>{apt.customer}</h4>
                  <p>
                    {apt.service} {apt.phone ? `· ${apt.phone}` : ""}
                  </p>
                  <small className="mono">{apt.code}</small>
                </div>
                <div className="appointment-actions">
                  {apt.status !== "CANCELLED" && (
                    <>
                      <button
                        onClick={() => {
                          setRescheduleTarget(apt.code);
                          setSelectedDay(apt.day || "Monday");
                          setNotice(`Pick a new day & slot on the right for ${apt.code}`);
                        }}
                      >
                        Reschedule
                      </button>
                      <button onClick={() => void handleCancel(apt.code)}>Cancel</button>
                    </>
                  )}
                </div>
              </div>
            ))}
            {filtered.length === 0 && (
              <div style={{ padding: "24px 4px", fontSize: 11, opacity: 0.7 }}>
                No appointments in this category.
              </div>
            )}
          </div>
        </section>

        <aside className="panel availability">
          <div className="panel-head">
            <div>
              <h3>{rescheduleTarget ? `Reschedule ${rescheduleTarget}` : "Book open slot"}</h3>
              <p>{openSlots.length} open spots matching filter</p>
            </div>
            <Plus size={18} />
          </div>

          {!rescheduleTarget && (
            <>
              <label>
                CUSTOMER NAME
                <input
                  placeholder="e.g. Sarah Connor"
                  value={customerName}
                  onChange={(e) => setCustomerName(e.target.value)}
                />
              </label>
              <label>
                PHONE NUMBER
                <input value={customerPhone} onChange={(e) => setCustomerPhone(e.target.value)} />
              </label>
              <label>
                SERVICE
                <select value={selectedService} onChange={(e) => setSelectedService(e.target.value)}>
                  {(services.length > 0
                    ? services
                    : [
                        { code: "YOGA", name: "Yoga Flow", price: 25 },
                        { code: "PILATES", name: "Reformer Pilates", price: 30 },
                        { code: "HIIT", name: "HIIT Conditioning", price: 28 },
                        { code: "CONSULT", name: "Wellness Consultation", price: 60 },
                      ]
                  ).map((svc) => (
                    <option key={svc.code} value={svc.name}>
                      {svc.name} (${svc.price})
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}

          <label>
            DAY OF WEEK
            <select value={selectedDay} onChange={(e) => setSelectedDay(e.target.value)}>
              {DAYS.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </label>

          <div className="slots">
            {displaySlots.map((slot) => (
              <button
                key={slot}
                type="button"
                className={selectedSlot === slot ? "selected" : ""}
                onClick={() => setSelectedSlot(slot)}
              >
                {slot}
              </button>
            ))}
          </div>

          <button className="primary full" onClick={() => void handleBookOrReschedule()}>
            {rescheduleTarget ? `Confirm move to ${selectedSlot}` : `Book ${selectedDay} · ${selectedSlot}`}
          </button>

          {notice && (
            <div className="success-note">
              <Check size={14} />
              {notice}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

function Studio({
  profile,
  providers,
  services,
  scheduleSlots,
  initialTab = "persona",
  onProfileSaved,
}: {
  profile: AgentProfile | null;
  providers: ProvidersMatrix | null;
  services: ServiceOption[];
  scheduleSlots: string[];
  initialTab?: "persona" | "services" | "knowledge" | "providers";
  onProfileSaved: () => Promise<void>;
}) {
  const [tab, setTab] = useState<"persona" | "services" | "knowledge" | "providers">(initialTab);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);
  const [draft, setDraft] = useState<AgentProfile>({
    agent_name: profile?.agent_name || "Ava",
    business_name: profile?.business_name || "Harbor Wellness Studio",
    business_hours: profile?.business_hours || "Monday to Saturday, 8:00 AM to 7:00 PM",
    greeting:
      profile?.greeting ||
      "Hi, thank you for calling Harbor Wellness Studio. This is Ava. How can I help you today?",
    system_prompt: profile?.system_prompt || "",
    voice: profile?.voice || "Polly.Joanna",
    language: profile?.language || "en-US",
    voice_mode: profile?.voice_mode || "gather",
    transfer_number: profile?.transfer_number || "",
    booking_mode: profile?.booking_mode || "local",
    booking_engine_url: profile?.booking_engine_url || "http://localhost:8080",
  });
  const [savedMsg, setSavedMsg] = useState("");

  useEffect(() => {
    if (profile) setDraft(profile);
  }, [profile]);

  const savePersona = async () => {
    await api.updateProfile(draft);
    setSavedMsg("Saved live receptionist configuration");
    await onProfileSaved();
    setTimeout(() => setSavedMsg(""), 3000);
  };

  return (
    <div className="view-stack">
      <div className="studio-tabs">
        <button className={tab === "persona" ? "active" : ""} onClick={() => setTab("persona")}>
          Persona & routing
        </button>
        <button className={tab === "services" ? "active" : ""} onClick={() => setTab("services")}>
          Services & schedule
        </button>
        <button className={tab === "knowledge" ? "active" : ""} onClick={() => setTab("knowledge")}>
          Knowledge base
        </button>
        <button className={tab === "providers" ? "active" : ""} onClick={() => setTab("providers")}>
          Provider matrix
        </button>
      </div>

      {tab === "persona" && (
        <div className="studio-grid">
          <section className="panel form-panel">
            <div className="panel-head">
              <div>
                <h3>Receptionist identity & routing</h3>
                <p>Voice, greeting, human handoff, and booking backend</p>
              </div>
              <Bot size={19} />
            </div>

            <div className="form-grid">
              <label>
                AGENT NAME
                <input
                  value={draft.agent_name}
                  onChange={(e) => setDraft({ ...draft, agent_name: e.target.value })}
                />
              </label>
              <label>
                BUSINESS NAME
                <input
                  value={draft.business_name}
                  onChange={(e) => setDraft({ ...draft, business_name: e.target.value })}
                />
              </label>
              <label>
                BUSINESS HOURS
                <input
                  value={draft.business_hours}
                  onChange={(e) => setDraft({ ...draft, business_hours: e.target.value })}
                />
              </label>
              <label>
                HUMAN TRANSFER PHONE
                <input
                  placeholder="+15550199"
                  value={draft.transfer_number}
                  onChange={(e) => setDraft({ ...draft, transfer_number: e.target.value })}
                />
              </label>
              <label className="full-span">
                SPOKEN GREETING
                <textarea
                  value={draft.greeting}
                  onChange={(e) => setDraft({ ...draft, greeting: e.target.value })}
                />
              </label>
              <label>
                TWILIO TTS VOICE
                <select
                  value={draft.voice}
                  onChange={(e) => setDraft({ ...draft, voice: e.target.value })}
                >
                  <option value="Polly.Joanna">Polly.Joanna · Warm US Female</option>
                  <option value="Polly.Matthew">Polly.Matthew · Clear US Male</option>
                  <option value="Polly.Amy">Polly.Amy · British Female</option>
                  <option value="Google.en-US-Neural2-F">Google Neural2-F</option>
                </select>
              </label>
              <label>
                TWILIO VOICE TRANSPORT
                <select
                  value={draft.voice_mode}
                  onChange={(e) =>
                    setDraft({ ...draft, voice_mode: e.target.value as "gather" | "stream" })
                  }
                >
                  <option value="gather">TwiML Gather + Barge-In (All Free/Paid LLMs)</option>
                  <option value="stream">Twilio Media Streams WebSocket (Realtime)</option>
                </select>
              </label>
              <label>
                BOOKING BACKEND
                <select
                  value={draft.booking_mode}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      booking_mode: e.target.value as "local" | "booking_engine",
                    })
                  }
                >
                  <option value="local">Built-in SQLite Calendar (Standalone)</option>
                  <option value="booking_engine">Java Booking Engine REST API (/api/v1/*)</option>
                </select>
              </label>
              <label>
                BOOKING ENGINE URL
                <input
                  value={draft.booking_engine_url}
                  onChange={(e) => setDraft({ ...draft, booking_engine_url: e.target.value })}
                />
              </label>
              <label className="full-span">
                SYSTEM INSTRUCTIONS
                <textarea
                  className="tall"
                  value={draft.system_prompt}
                  onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
                />
              </label>
            </div>

            <button className="primary" onClick={() => void savePersona()}>
              Save changes
            </button>
            {savedMsg && (
              <span className="success-note" style={{ display: "inline-flex", marginLeft: 12 }}>
                <Check size={14} />
                {savedMsg}
              </span>
            )}
          </section>

          <aside className="panel persona-preview">
            <span className="eyebrow">VOICE PREVIEW</span>
            <div className="orb mini">
              <Volume2 size={20} />
            </div>
            <h3>
              {draft.agent_name} · {draft.voice.replace("Polly.", "")}
            </h3>
            <p>{draft.business_name}</p>
            <button onClick={() => speakAloud(draft.greeting, draft.language, draft.voice)}>
              <Volume2 size={16} />
              Play greeting
            </button>
            <div className="routing">
              <h4>ACTIVE ROUTING</h4>
              <div>
                <span>Voice mode</span>
                <strong>{draft.voice_mode === "stream" ? "Media Stream" : "TwiML Gather"}</strong>
              </div>
              <div>
                <span>Booking mode</span>
                <strong>{draft.booking_mode === "booking_engine" ? "Booking Engine" : "SQLite Local"}</strong>
              </div>
              <div>
                <span>Human transfer</span>
                <strong>{draft.transfer_number || "Callback fallback"}</strong>
              </div>
            </div>
          </aside>
        </div>
      )}

      {tab === "services" && (
        <ServicesStudio
          services={services}
          scheduleSlots={scheduleSlots}
          activeBusinessName={profile?.business_name || ""}
          onUpdated={onProfileSaved}
        />
      )}
      {tab === "knowledge" && <Knowledge />}
      {tab === "providers" && <Providers matrix={providers} onActivated={onProfileSaved} />}
    </div>
  );
}

const TEMPLATE_CARDS: { id: BusinessTemplateId; title: string; role: string; desc: string }[] = [
  { id: "wellness", title: "Harbor Wellness Studio", role: "Ava · Studio Desk", desc: "Yoga, Pilates, HIIT & consultations" },
  { id: "dental", title: "Summit Dental Care", role: "Maya · Dental Front Desk", desc: "Cleanings, whitening, urgent toothache & Invisalign" },
  { id: "medical", title: "Northstar Family Clinic", role: "Clara · Clinic Reception", desc: "Checkups, pediatrics, labs & telehealth visits" },
  { id: "agency", title: "Apex Digital Advisory", role: "Liam · Strategy Desk", desc: "Discovery calls, AI audits, CRM scoping & kickoffs" },
];

function ServicesStudio({
  services,
  scheduleSlots,
  activeBusinessName,
  onUpdated,
}: {
  services: ServiceOption[];
  scheduleSlots: string[];
  activeBusinessName: string;
  onUpdated: () => Promise<void>;
}) {
  const [svcName, setSvcName] = useState("");
  const [svcCode, setSvcCode] = useState("");
  const [svcPrice, setSvcPrice] = useState("50");
  const [svcDuration, setSvcDuration] = useState("45");
  const [svcCapacity, setSvcCapacity] = useState("4");
  const [slotInput, setSlotInput] = useState("");
  const [statusMsg, setStatusMsg] = useState("");
  const [errMsg, setErrMsg] = useState("");

  const flash = (msg: string, isErr = false) => {
    if (isErr) {
      setErrMsg(msg);
      setStatusMsg("");
    } else {
      setStatusMsg(msg);
      setErrMsg("");
    }
  };

  const handleApplyTemplate = async (id: BusinessTemplateId, title: string) => {
    try {
      await api.applyTemplate(id);
      flash(`Switched receptionist preset to ${title}.`);
      await onUpdated();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not apply preset.", true);
    }
  };

  const handleSaveService = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!svcName.trim()) {
      flash("Enter a service name.", true);
      return;
    }
    try {
      const saved = await api.saveService({
        code: svcCode.trim(),
        name: svcName.trim(),
        price: Number(svcPrice) || 0,
        duration_min: Number(svcDuration) || 45,
        capacity: Number(svcCapacity) || 4,
      });
      setSvcName("");
      setSvcCode("");
      flash(`Saved service "${saved.name}".`);
      await onUpdated();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not save service.", true);
    }
  };

  const handleDeleteService = async (code: string) => {
    try {
      await api.deleteService(code);
      flash(`Removed service ${code}.`);
      await onUpdated();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not remove service.", true);
    }
  };

  const saveSlots = async (next: string[]) => {
    try {
      await api.updateProfile({ schedule_slots: next.join(",") });
      flash(`Updated schedule slots (${next.join(", ")}).`);
      await onUpdated();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Invalid time slot format (use HH:MM).", true);
    }
  };

  const handleAddSlot = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = slotInput.trim();
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(clean)) {
      flash("Use 24-hour HH:MM format, e.g. 10:30 or 15:00.", true);
      return;
    }
    if (scheduleSlots.includes(clean)) {
      flash(`${clean} is already in your schedule.`, true);
      return;
    }
    setSlotInput("");
    await saveSlots([...scheduleSlots, clean].sort());
  };

  return (
    <div className="view-stack">
      {statusMsg && (
        <div className="panel" style={{ padding: "12px 16px", fontSize: 11 }}>
          <span className="green">✓ {statusMsg}</span>
        </div>
      )}
      {errMsg && (
        <div className="panel" style={{ padding: "12px 16px", fontSize: 11, color: "#ef4444" }}>
          {errMsg}
        </div>
      )}

      <section className="panel" style={{ padding: 18 }}>
        <div className="panel-head" style={{ padding: "0 0 12px", borderBottom: "1px solid var(--border-soft, rgba(128,128,128,0.16))" }}>
          <div>
            <h3>1-Click industry receptionist templates</h3>
            <p>Swap business persona, services, time slots, and FAQs instantly</p>
          </div>
          <Sparkles size={18} />
        </div>
        <div className="provider-grid" style={{ marginTop: 14 }}>
          {TEMPLATE_CARDS.map((tpl) => {
            const isActive = activeBusinessName.toLowerCase() === tpl.title.toLowerCase();
            return (
              <article
                key={tpl.id}
                className="panel provider"
                style={{ cursor: "pointer", padding: 14 }}
                onClick={() => void handleApplyTemplate(tpl.id, tpl.title)}
              >
                <div>
                  <h3>{tpl.title}</h3>
                  <p>{tpl.desc}</p>
                  <small style={{ color: "var(--muted)", fontSize: 10 }}>{tpl.role}</small>
                </div>
                <Badge tone={isActive ? "green" : "blue"}>{isActive ? "Active" : "Apply"}</Badge>
              </article>
            );
          })}
        </div>
      </section>

      <div className="studio-grid">
        <section className="panel form-panel">
          <div className="panel-head">
            <div>
              <h3>Bookable services</h3>
              <p>Changes update both the Appointments desk and offline AI brain immediately</p>
            </div>
            <CalendarDays size={18} />
          </div>

          <div className="appointment-list" style={{ padding: "0 18px 12px" }}>
            {services.map((svc) => (
              <div className="appointment" key={svc.code} style={{ alignItems: "center" }}>
                <div className="date-tile" style={{ minWidth: 64 }}>
                  <strong>{svc.code}</strong>
                  <span>${Number(svc.price).toFixed(0)}</span>
                </div>
                <div>
                  <h4>{svc.name}</h4>
                  <p>
                    {svc.duration_min ?? 45} min · capacity {svc.capacity ?? 4} per slot
                  </p>
                </div>
                <div className="appointment-actions">
                  <button
                    type="button"
                    onClick={() => {
                      setSvcCode(svc.code);
                      setSvcName(svc.name);
                      setSvcPrice(String(svc.price));
                      setSvcDuration(String(svc.duration_min ?? 45));
                      setSvcCapacity(String(svc.capacity ?? 4));
                    }}
                  >
                    Edit
                  </button>
                  <button type="button" onClick={() => void handleDeleteService(svc.code)}>
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>

          <form onSubmit={(e) => void handleSaveService(e)} style={{ padding: "12px 18px 18px", borderTop: "1px solid var(--border-soft, rgba(128,128,128,0.16))" }}>
            <div className="form-grid">
              <label>
                SERVICE NAME
                <input placeholder="e.g. Deep Tissue Massage" value={svcName} onChange={(e) => setSvcName(e.target.value)} />
              </label>
              <label>
                CODE (OPTIONAL)
                <input placeholder="e.g. MASSAGE" value={svcCode} onChange={(e) => setSvcCode(e.target.value)} />
              </label>
              <label>
                PRICE ($)
                <input type="number" min="0" step="1" value={svcPrice} onChange={(e) => setSvcPrice(e.target.value)} />
              </label>
              <label>
                DURATION (MIN)
                <input type="number" min="5" step="5" value={svcDuration} onChange={(e) => setSvcDuration(e.target.value)} />
              </label>
              <label>
                CAPACITY / SLOT
                <input type="number" min="1" step="1" value={svcCapacity} onChange={(e) => setSvcCapacity(e.target.value)} />
              </label>
            </div>
            <button type="submit" className="primary">
              <Plus size={15} />
              Save service
            </button>
          </form>
        </section>

        <aside className="panel form-panel">
          <div className="panel-head">
            <div>
              <h3>Daily time slots</h3>
              <p>24-hour HH:MM start times offered to callers</p>
            </div>
            <Clock3 size={18} />
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, padding: "0 18px 14px" }}>
            {scheduleSlots.map((slot) => (
              <span
                key={slot}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "6px 10px",
                  borderRadius: 8,
                  border: "1px solid var(--border, rgba(128,128,128,0.2))",
                  fontSize: 12,
                  fontWeight: 600,
                }}
              >
                {slot}
                {scheduleSlots.length > 1 && (
                  <button
                    type="button"
                    aria-label={`Remove ${slot}`}
                    onClick={() => void saveSlots(scheduleSlots.filter((s) => s !== slot))}
                    style={{ border: 0, background: "transparent", color: "inherit", cursor: "pointer", padding: 0, opacity: 0.7 }}
                  >
                    <X size={12} />
                  </button>
                )}
              </span>
            ))}
          </div>
          <form onSubmit={(e) => void handleAddSlot(e)} style={{ display: "flex", gap: 8, padding: "0 18px 18px" }}>
            <input
              placeholder="e.g. 10:30"
              value={slotInput}
              onChange={(e) => setSlotInput(e.target.value)}
              style={{ flex: 1 }}
            />
            <button type="submit" className="primary">
              Add
            </button>
          </form>
        </aside>
      </div>
    </div>
  );
}

function Knowledge() {
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("POLICY");
  const [content, setContent] = useState("");

  const load = useCallback(async () => {
    const data = await api.getKnowledge(query);
    setItems(data);
  }, [query]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !content.trim()) return;
    await api.createKnowledge({
      title: title.trim(),
      category: category.trim() || "GENERAL",
      content: content.trim(),
      keywords: title.toLowerCase(),
    });
    setTitle("");
    setContent("");
    setAdding(false);
    await load();
  };

  return (
    <>
      <div className="appointment-head">
        <div className="search wide-search">
          <Search size={16} />
          <input
            placeholder="Search FAQs, pricing, policies…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <button className="primary" onClick={() => setAdding(!adding)}>
          <Plus size={16} />
          {adding ? "Close form" : "Add answer"}
        </button>
      </div>

      {adding && (
        <form className="panel form-panel" onSubmit={(e) => void handleCreate(e)}>
          <div className="form-grid">
            <label>
              TOPIC TITLE
              <input
                placeholder="e.g. Weekend Parking Rules"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </label>
            <label>
              CATEGORY TAG
              <input
                placeholder="HOURS / PRICING / POLICY"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              />
            </label>
            <label className="full-span">
              SPOKEN ANSWER
              <textarea
                placeholder="Write a concise 1-2 sentence answer the receptionist can read aloud..."
                value={content}
                onChange={(e) => setContent(e.target.value)}
              />
            </label>
          </div>
          <button type="submit" className="primary">
            Save FAQ entry
          </button>
        </form>
      )}

      <div className="knowledge-grid">
        {items.map((item) => (
          <article className="panel knowledge-card" key={item.id}>
            <div>
              <span>{item.category.toUpperCase()}</span>
              <button
                className="icon-button"
                style={{ width: 24, height: 24 }}
                title="Delete FAQ"
                onClick={async () => {
                  await api.deleteKnowledge(item.id);
                  await load();
                }}
              >
                <Trash2 size={13} />
              </button>
            </div>
            <h3>{item.title}</h3>
            <p>{item.content}</p>
            <footer>
              <CircleDot size={13} />
              Active in search_knowledge_base
            </footer>
          </article>
        ))}
      </div>
    </>
  );
}

function Providers({
  matrix,
  onActivated,
}: {
  matrix: ProvidersMatrix | null;
  onActivated: () => Promise<void>;
}) {
  const activeLlm = matrix?.active_llm_provider || "rule";
  const activeRt = matrix?.active_realtime_provider || "mock";
  const llms = matrix?.llm_providers || [];

  const [selectedId, setSelectedId] = useState<string>("");
  const [modelInput, setModelInput] = useState("");
  const [statusNote, setStatusNote] = useState("");
  const [errorNote, setErrorNote] = useState("");

  const findStatus = (id: string) => {
    if (activeLlm === id) return "Active";
    const found = llms.find((p) => p.id === id);
    return found?.configured ? "Click to activate" : "Set key in server .env";
  };

  const handleCardClick = async (id: string, defaultModel: string, needsKey: boolean) => {
    setErrorNote("");
    setStatusNote("");
    const found = llms.find((p) => p.id === id);
    if (!needsKey || found?.configured) {
      try {
        await api.activateProvider({ provider: id });
        setSelectedId("");
        setStatusNote(`Activated ${formatProviderLabel(id)} (active provider stored in local database).`);
        await onActivated();
        return;
      } catch (err) {
        setErrorNote(err instanceof Error ? err.message : "Could not activate provider");
        return;
      }
    }
    setSelectedId(id);
    setModelInput(found?.model || defaultModel);
  };

  const handleSaveAndActivate = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorNote("");
    setStatusNote("");
    try {
      await api.activateProvider({
        provider: selectedId,
        model: modelInput.trim() || undefined,
      });
      setStatusNote(`Switched live AI brain to ${formatProviderLabel(selectedId)}.`);
      setSelectedId("");
      await onActivated();
    } catch (err) {
      setErrorNote(err instanceof Error ? err.message : "Could not activate provider");
    }
  };

  const sections = [
    [
      "OFFLINE & LOCAL · $0 FREE",
      [
        {
          id: "rule",
          name: "Built-in Rule Brain",
          status: findStatus("rule"),
          desc: "Zero-key offline receptionist for studio FAQs, availability, booking, and callbacks",
          defaultModel: "rule-slot-filler-v1",
          needsKey: false,
        },
        {
          id: "ollama",
          name: "Ollama Local (Llama / Qwen)",
          status: findStatus("ollama"),
          desc: "100% free local open-source LLM at http://localhost:11434/v1 for natural open-ended conversation",
          defaultModel: "llama3.2",
          needsKey: false,
        },
      ],
    ],
    [
      "CLOUD · FREE TIER (NATURAL CONVERSATIONAL AI)",
      [
        {
          id: "groq",
          name: "Groq LPU Cloud (Free Key)",
          status: findStatus("groq"),
          desc: "Free key from console.groq.com — ultra-fast (~250ms) Llama 3.3 70B natural conversation + tools",
          defaultModel: "llama-3.3-70b-versatile",
          needsKey: true,
        },
        {
          id: "gemini",
          name: "Google Gemini Flash (Free Key)",
          status: findStatus("gemini"),
          desc: "Free key from aistudio.google.com — Gemini 2.5 Flash natural reasoning + function calling",
          defaultModel: "gemini-2.5-flash",
          needsKey: true,
        },
      ],
    ],
    [
      "PRODUCTION · PAID INDUSTRY-GRADE",
      [
        {
          id: "openai",
          name: "OpenAI GPT-4o / mini",
          status: findStatus("openai"),
          desc: "Production OpenAI Chat Completions + 8 receptionist tools",
          defaultModel: "gpt-4o-mini",
          needsKey: true,
        },
        {
          id: "openai_realtime",
          name: "OpenAI Realtime + Twilio Streams",
          status: activeRt === "openai_realtime" ? "Active" : matrix?.telephony.twilio_configured ? "Ready" : "Set in .env",
          desc: "Sub-second speech-to-speech over /ws/twilio-media (configure TWILIO_* + REALTIME_PROVIDER in .env)",
          defaultModel: "gpt-4o-realtime-preview",
          needsKey: true,
        },
      ],
    ],
  ] as const;

  return (
    <div className="provider-sections">
      {statusNote && (
        <div className="panel" style={{ padding: "12px 16px", fontSize: 11 }}>
          <span className="green">✓ {statusNote}</span>
        </div>
      )}

      {selectedId && selectedId !== "openai_realtime" && (
        <form className="panel form-panel" onSubmit={(e) => void handleSaveAndActivate(e)}>
          <div className="panel-head">
            <div>
              <h3>Configure {formatProviderLabel(selectedId)}</h3>
              <p>
                API keys are read only from server environment variables (<code>.env</code>) and are never submitted
                through the browser. Set <code>{selectedId.toUpperCase()}_API_KEY</code> in your server{" "}
                <code>.env</code>, restart, then activate here.
              </p>
            </div>
            <button type="button" className="icon-button" onClick={() => setSelectedId("")}>
              <X size={15} />
            </button>
          </div>
          <div className="form-grid">
            <label>
              MODEL NAME
              <input value={modelInput} onChange={(e) => setModelInput(e.target.value)} />
            </label>
          </div>
          <button type="submit" className="primary">
            Activate {formatProviderLabel(selectedId)}
          </button>
          {errorNote && (
            <div style={{ margin: "10px 18px 0", color: "#dc2626", fontSize: 10 }}>{errorNote}</div>
          )}
        </form>
      )}
      {!selectedId && errorNote && (
        <div className="panel" style={{ padding: "12px 16px", fontSize: 11, color: "#ef4444" }}>
          {errorNote}
        </div>
      )}

      {sections.map(([title, cards]) => (
        <section key={title}>
          <h4>{title}</h4>
          <div className="provider-grid">
            {cards.map((card, i) => (
              <article
                className="panel provider"
                key={card.id}
                style={{ cursor: card.id === "openai_realtime" ? "default" : "pointer" }}
                onClick={() => {
                  if (card.id !== "openai_realtime") {
                    void handleCardClick(card.id, card.defaultModel, card.needsKey);
                  }
                }}
              >
                <div className="provider-logo">{i === 0 ? <Bot size={20} /> : <Sparkles size={20} />}</div>
                <div>
                  <h3>{card.name}</h3>
                  <p>{card.desc}</p>
                </div>
                <Badge
                  tone={
                    card.status === "Active"
                      ? "green"
                      : card.status === "Click to activate"
                        ? "blue"
                        : "default"
                  }
                >
                  {card.status}
                </Badge>
              </article>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

export default function App() {
  const [view, setView] = useState<View>("overview");
  const [mobileNav, setMobileNav] = useState(false);
  const [liveConnected, setLiveConnected] = useState(false);

  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [profile, setProfile] = useState<AgentProfile | null>(null);
  const [providers, setProviders] = useState<ProvidersMatrix | null>(null);
  const [calls, setCalls] = useState<CallRecord[]>([]);
  const [callbacks, setCallbacks] = useState<CallbackTicket[]>([]);
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [services, setServices] = useState<ServiceOption[]>([]);
  const [scheduleSlots, setScheduleSlots] = useState<string[]>(["09:00", "11:00", "14:00", "16:30"]);
  const [selectedCallSid, setSelectedCallSid] = useState<string | null>(null);
  const [studioTab, setStudioTab] = useState<"persona" | "services" | "knowledge" | "providers">("persona");
  const [legalTab, setLegalTab] = useState<LegalTab | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [adminKeyInput, setAdminKeyInput] = useState("");
  const [authError, setAuthError] = useState("");
  const [hasAdminToken, setHasAdminToken] = useState(() => Boolean(getAdminToken()));

  const refreshAll = useCallback(async () => {
    const mode = await api.checkConnection();
    setLiveConnected(mode === "live");
    try {
      const [st, prof, prov, callList, cbList, aptData] = await Promise.all([
        api.getStats(),
        api.getProfile(),
        api.getProviders(),
        api.getCalls(),
        api.getCallbacks("PENDING"),
        api.getAppointments(),
      ]);
      setStats(st);
      setProfile(prof);
      setProviders(prov);
      setCalls(callList);
      setCallbacks(cbList);
      setAppointments(aptData.appointments);
      setServices(aptData.services);
      setScheduleSlots(aptData.slots || ["09:00", "11:00", "14:00", "16:30"]);
      setAuthRequired(false);
      setAuthError("");
    } catch (err) {
      if (err instanceof AuthRequiredError) {
        setAuthRequired(true);
      } else {
        throw err;
      }
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleResolveCallback = useCallback(
    async (id: number) => {
      await api.updateCallback(id, "RESOLVED");
      await refreshAll();
    },
    [refreshAll],
  );

  const handleDeleteCall = useCallback(
    async (sid: string) => {
      await api.deleteCall(sid);
      await refreshAll();
    },
    [refreshAll],
  );

  const handleSelectCallFromOverview = useCallback((call: CallRecord) => {
    setSelectedCallSid(call.sid);
    setView("calls");
  }, []);

  const content = useMemo(
    () =>
      ({
        overview: (
          <Overview
            stats={stats}
            calls={calls}
            callbacks={callbacks}
            agentName={profile?.agent_name || "Ava"}
            onResolveCallback={handleResolveCallback}
            onSelectCall={handleSelectCallFromOverview}
            setView={setView}
          />
        ),
        simulator: (
          <Simulator
            profile={profile}
            providers={providers}
            services={services}
            scheduleSlots={scheduleSlots}
            onActivityUpdate={refreshAll}
            onOpenProviders={() => {
              setStudioTab("providers");
              setView("studio");
            }}
          />
        ),
        calls: (
          <Calls
            calls={calls}
            initialSelectedSid={selectedCallSid}
            onDeleteCall={handleDeleteCall}
          />
        ),
        appointments: (
          <Appointments
            appointments={appointments}
            services={services}
            scheduleSlots={scheduleSlots}
            onRefresh={refreshAll}
          />
        ),
        studio: (
          <Studio
            profile={profile}
            providers={providers}
            services={services}
            scheduleSlots={scheduleSlots}
            initialTab={studioTab}
            onProfileSaved={refreshAll}
          />
        ),
      })[view],
    [
      view,
      stats,
      calls,
      callbacks,
      profile,
      providers,
      appointments,
      services,
      scheduleSlots,
      selectedCallSid,
      studioTab,
      handleResolveCallback,
      handleSelectCallFromOverview,
      handleDeleteCall,
      refreshAll,
    ],
  );

  return (
    <div className="app-shell">
      <Sidebar
        view={view}
        setView={setView}
        open={mobileNav}
        setOpen={setMobileNav}
        profile={profile}
        liveConnected={liveConnected}
        onOpenLegal={setLegalTab}
        hasAdminToken={hasAdminToken}
        onLockConsole={() => {
          setAdminToken("");
          setHasAdminToken(false);
          void refreshAll();
        }}
      />
      {mobileNav && <div className="scrim" onClick={() => setMobileNav(false)} />}
      <main>
        <Topbar
          view={view}
          onMenu={() => setMobileNav(true)}
          setView={setView}
          profile={profile}
          providers={providers}
          liveConnected={liveConnected}
        />
        <div className="content">{content}</div>
      </main>
      {authRequired && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Operator Authentication"
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 90,
            background: "rgba(5, 8, 13, 0.85)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 18,
          }}
        >
          <form
            className="panel"
            style={{ maxWidth: 420, width: "100%", padding: 22, display: "grid", gap: 12 }}
            onSubmit={async (e) => {
              e.preventDefault();
              setAuthError("");
              setAdminToken(adminKeyInput);
              setHasAdminToken(Boolean(adminKeyInput.trim()));
              try {
                await refreshAll();
                setAdminKeyInput("");
              } catch {
                setAuthError("Could not authenticate with that key.");
              }
            }}
          >
            <h3 style={{ margin: 0 }}>Operator Authentication Required</h3>
            <p style={{ margin: 0, fontSize: 12, color: "#94a3b8" }}>
              Enter your server <code>ADMIN_API_KEY</code>. It is stored only in your browser tab&apos;s{" "}
              <code>sessionStorage</code> (never in <code>localStorage</code> or Vite env vars).
            </p>
            <input
              type="password"
              value={adminKeyInput}
              onChange={(e) => setAdminKeyInput(e.target.value)}
              placeholder="Paste ADMIN_API_KEY…"
              required
            />
            {authError && <div style={{ color: "#ef4444", fontSize: 11 }}>{authError}</div>}
            <button type="submit" className="primary">
              Unlock Operations Console
            </button>
          </form>
        </div>
      )}
      <LegalModal
        tab={legalTab}
        onChangeTab={setLegalTab}
        onClose={() => setLegalTab(null)}
        liveConnected={liveConnected}
        onClearLocalData={() => {
          clearLocalDemoState();
          setHasAdminToken(false);
          setLegalTab(null);
          void refreshAll();
        }}
      />
    </div>
  );
}
