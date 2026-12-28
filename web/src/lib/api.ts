import type {
  AgentProfile,
  Appointment,
  AvailabilitySlot,
  BusinessTemplateId,
  CallbackTicket,
  CallChannel,
  CallOutcome,
  CallRecord,
  DashboardStats,
  KnowledgeItem,
  ProvidersMatrix,
  ServiceOption,
  ToolEventPayload,
  TranscriptItem,
} from "../types";

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";
export const API_BASE = `${RAW_BASE}/api/v1`;
const STORAGE_KEY = "voxdesk_local_demo_state_v1";
const ADMIN_SESSION_KEY = "voxdesk_admin_session_key";

let backendMode: "unknown" | "live" | "local" = "unknown";
let memoryAdminToken = "";

export class AuthRequiredError extends Error {
  constructor(message = "Operator authentication required.") {
    super(message);
    this.name = "AuthRequiredError";
  }
}

export function getAdminToken(): string {
  if (memoryAdminToken) return memoryAdminToken;
  try {
    const val = sessionStorage.getItem(ADMIN_SESSION_KEY) || "";
    memoryAdminToken = val;
    return val;
  } catch {
    return memoryAdminToken;
  }
}

export function setAdminToken(token: string): void {
  const clean = token.trim();
  memoryAdminToken = clean;
  try {
    if (clean) {
      sessionStorage.setItem(ADMIN_SESSION_KEY, clean);
    } else {
      sessionStorage.removeItem(ADMIN_SESSION_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function clearLocalDemoState(): void {
  setAdminToken("");
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore
  }
}

export function isLiveBackend(): boolean {
  return backendMode === "live";
}

function formatDuration(sec: number): string {
  const s = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function formatRelativeTime(iso: string): string {
  if (!iso) return "just now";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} min ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} hr ago`;
  return dt.toLocaleDateString();
}

function formatClock(iso?: string): string {
  const dt = iso ? new Date(iso) : new Date();
  if (Number.isNaN(dt.getTime())) return new Date().toLocaleTimeString([], { hour12: false });
  return dt.toLocaleTimeString([], { hour12: false });
}

function mapChannel(ch: string): CallChannel {
  const c = (ch || "").toLowerCase();
  if (c.includes("stream")) return "Media Stream";
  if (c.includes("gather") || c.includes("twilio")) return "Twilio Gather";
  if (c.includes("browser")) return "Browser Sim";
  return "CLI / Web";
}

function mapOutcome(out: string): CallOutcome {
  const o = (out || "").toLowerCase();
  if (o.includes("booked")) return "Booked";
  if (o.includes("resched")) return "Rescheduled";
  if (o.includes("cancel")) return "Cancelled";
  if (o.includes("faq")) return "FAQ Answered";
  if (o.includes("callback")) return "Callback";
  if (o.includes("transfer")) return "Transferred";
  return "Inquiry";
}

interface RawCallMessage {
  id: number;
  role: string;
  content: string;
  tool_name?: string;
  tool_args_json?: string;
  created_at?: string;
}

interface RawCall {
  call_sid: string;
  channel: string;
  caller_number: string;
  status: string;
  outcome: string;
  summary: string;
  started_at: string;
  duration_sec: number;
  messages?: RawCallMessage[];
}

function normalizeCall(raw: RawCall): CallRecord {
  const messages: TranscriptItem[] | undefined = raw.messages?.map((m, idx) => {
    if (m.role === "tool") {
      return {
        id: m.id || idx + 1,
        role: "tool",
        tool: m.tool_name || "tool_call",
        text: `${m.tool_args_json || "{}"} → ${m.content}`,
        time: formatClock(m.created_at),
      };
    }
    return {
      id: m.id || idx + 1,
      role: m.role === "user" ? "caller" : "agent",
      text: m.content,
      time: formatClock(m.created_at),
    };
  });

  return {
    sid: raw.call_sid,
    caller: raw.caller_number || (raw.channel === "browser" ? "Browser caller" : "Inbound caller"),
    channel: mapChannel(raw.channel),
    rawChannel: raw.channel,
    outcome: mapOutcome(raw.outcome),
    rawOutcome: raw.outcome,
    status: raw.status || "completed",
    duration: formatDuration(raw.duration_sec),
    durationSec: raw.duration_sec || 0,
    time: formatRelativeTime(raw.started_at),
    summary: raw.summary || "Call active or completed.",
    messages,
  };
}

interface RawAppointment {
  confirmation_code: string;
  customer_name: string;
  customer_phone?: string;
  service_name: string;
  day: string;
  slot: string;
  status: "BOOKED" | "RESCHEDULED" | "CANCELLED";
}

function normalizeAppointment(a: RawAppointment): Appointment {
  return {
    code: a.confirmation_code,
    customer: a.customer_name || "Guest",
    phone: a.customer_phone || "",
    service: a.service_name,
    day: a.day,
    slot: a.slot,
    time: `${a.day}, ${a.slot}`,
    status: a.status,
  };
}

// ============================================================================
// Offline / Vercel LocalStorage Fallback Store
// ============================================================================
interface LocalDemoState {
  profile: AgentProfile;
  knowledge: KnowledgeItem[];
  services: ServiceOption[];
  appointments: Appointment[];
  callbacks: CallbackTicket[];
  calls: CallRecord[];
}

const DEFAULT_DEMO_STATE: LocalDemoState = {
  profile: {
    agent_name: "Ava",
    business_name: "Harbor Wellness Studio",
    business_hours: "Monday to Saturday, 8:00 AM to 7:00 PM",
    greeting: "Hi, thank you for calling Harbor Wellness Studio. This is Ava. How can I help you today?",
    system_prompt:
      "You are Ava, an attentive and natural AI phone receptionist. Confirm details clearly before booking and keep replies to 1-2 short spoken sentences.",
    voice: "Polly.Joanna",
    language: "en-US",
    voice_mode: "gather",
    transfer_number: "+15550199",
    booking_mode: "local",
    booking_engine_url: "http://localhost:8080",
    schedule_slots: "09:00,11:00,14:00,16:30",
  },
  services: [
    { code: "YOGA", name: "Yoga Flow", price: 25, duration_min: 50, capacity: 4 },
    { code: "PILATES", name: "Reformer Pilates", price: 30, duration_min: 50, capacity: 4 },
    { code: "HIIT", name: "HIIT Conditioning", price: 28, duration_min: 45, capacity: 4 },
    { code: "CONSULT", name: "Wellness Consultation", price: 60, duration_min: 45, capacity: 2 },
  ],
  knowledge: [
    {
      id: 1,
      category: "HOURS",
      title: "Business Hours & Location",
      keywords: "hours open close location parking",
      content: "We are open Monday through Saturday from 8:00 AM to 7:00 PM at 240 Harbor Avenue, Suite 3B. Free visitor parking is behind the building.",
      updated_at: new Date().toISOString(),
    },
    {
      id: 2,
      category: "PRICING",
      title: "Services & Pricing",
      keywords: "price cost yoga pilates hiit consultation",
      content: "Yoga Flow is $25, Reformer Pilates is $30, HIIT Conditioning is $28, and private Wellness Consultations are $60.",
      updated_at: new Date().toISOString(),
    },
    {
      id: 3,
      category: "POLICY",
      title: "Cancellation & Rescheduling Policy",
      keywords: "cancel reschedule refund policy",
      content: "You can reschedule or cancel free of charge up to 4 hours before your appointment using your confirmation code or phone number.",
      updated_at: new Date().toISOString(),
    },
    {
      id: 4,
      category: "FIRST_VISIT",
      title: "First-Time Visitor Guide",
      keywords: "first visit mat towel water arrive",
      content: "Please arrive 10 minutes early for your first visit. Complimentary mats, towels, and filtered water are provided.",
      updated_at: new Date().toISOString(),
    },
  ],
  appointments: [
    { code: "APT-1001", customer: "Elena Rostova", phone: "+15550142", service: "Yoga Flow", day: "Monday", slot: "09:00", time: "Monday, 09:00", status: "BOOKED" },
    { code: "APT-1002", customer: "Marcus Vance", phone: "+15550188", service: "Reformer Pilates", day: "Wednesday", slot: "14:00", time: "Wednesday, 14:00", status: "BOOKED" },
    { code: "APT-1003", customer: "Maya Chen", phone: "+15550182", service: "Wellness Consultation", day: "Thursday", slot: "11:00", time: "Thursday, 11:00", status: "RESCHEDULED" },
  ],
  callbacks: [
    { id: 1, call_sid: "SIM-8AE021", caller_name: "Nora Wilson", caller_phone: "+15550174", reason: "Membership billing question", urgency: "normal", status: "PENDING", created_at: new Date(Date.now() - 14 * 60000).toISOString() },
    { id: 2, call_sid: "CA-7D44B1", caller_name: "Daniel Park", caller_phone: "+15550163", reason: "Private group session request", urgency: "high", status: "PENDING", created_at: new Date(Date.now() - 36 * 60000).toISOString() },
  ],
  calls: [
    {
      sid: "CA-9F31A02",
      caller: "+1 415 555 0182",
      channel: "Media Stream",
      rawChannel: "twilio_stream",
      outcome: "Booked",
      rawOutcome: "booked_appointment",
      status: "completed",
      duration: "01:42",
      durationSec: 102,
      time: "4 min ago",
      summary: "Booked Wellness Consultation for Maya Chen on Thursday at 11:00 (APT-1003).",
      messages: [
        { id: 1, role: "agent", text: "Hi, thank you for calling Harbor Wellness Studio. This is Ava. How can I help you today?", time: "10:42:08" },
        { id: 2, role: "caller", text: "Hi, I'd like to book a Wellness Consultation on Thursday at 11:00 for Maya Chen, 555-0182.", time: "10:42:15" },
        { id: 3, role: "tool", tool: "book_appointment", text: '{"customer_name":"Maya Chen","service":"Wellness Consultation","day":"Thursday","slot":"11:00"} → Booked APT-1003', time: "10:42:17" },
        { id: 4, role: "agent", text: "You're all booked, Maya Chen! I've reserved Wellness Consultation on Thursday at 11:00. Your confirmation code is APT-1003.", time: "10:42:18" },
      ],
    },
    {
      sid: "CA-1BC94E7",
      caller: "+1 212 555 0147",
      channel: "Twilio Gather",
      rawChannel: "twilio_gather",
      outcome: "FAQ Answered",
      rawOutcome: "faq_answered",
      status: "completed",
      duration: "00:54",
      durationSec: 54,
      time: "22 min ago",
      summary: "Answered caller questions regarding studio pricing, parking, and hours.",
      messages: [
        { id: 1, role: "agent", text: "Hi, thank you for calling Harbor Wellness Studio. This is Ava. How can I help you today?", time: "10:20:02" },
        { id: 2, role: "caller", text: "What are your hours and class prices?", time: "10:20:09" },
        { id: 3, role: "tool", tool: "search_knowledge_base", text: '{"query":"hours and class prices"} → Matched Services & Pricing', time: "10:20:10" },
        { id: 4, role: "agent", text: "We are open Monday through Saturday from 8:00 AM to 7:00 PM. Yoga Flow is $25, Reformer Pilates is $30, and HIIT Conditioning is $28.", time: "10:20:11" },
      ],
    },
  ],
};

const LOCAL_TEMPLATES: Record<
  BusinessTemplateId,
  {
    agent_name: string;
    business_name: string;
    business_hours: string;
    voice: string;
    schedule_slots: string;
    services: ServiceOption[];
    knowledge: Omit<KnowledgeItem, "id" | "updated_at">[];
  }
> = {
  wellness: {
    agent_name: "Ava",
    business_name: "Harbor Wellness Studio",
    business_hours: "Monday to Saturday, 8:00 AM to 7:00 PM",
    voice: "Polly.Joanna",
    schedule_slots: "09:00,11:00,14:00,16:30",
    services: [
      { code: "YOGA", name: "Yoga Flow", price: 25, duration_min: 50, capacity: 4 },
      { code: "PILATES", name: "Reformer Pilates", price: 30, duration_min: 50, capacity: 4 },
      { code: "HIIT", name: "HIIT Conditioning", price: 28, duration_min: 45, capacity: 4 },
      { code: "CONSULT", name: "Wellness Consultation", price: 60, duration_min: 45, capacity: 2 },
    ],
    knowledge: DEFAULT_DEMO_STATE.knowledge.map(({ category, title, keywords, content }) => ({
      category,
      title,
      keywords,
      content,
    })),
  },
  dental: {
    agent_name: "Maya",
    business_name: "Summit Dental Care",
    business_hours: "Monday to Saturday, 8:30 AM to 6:00 PM",
    voice: "Polly.Joanna",
    schedule_slots: "09:00,10:30,13:30,15:30",
    services: [
      { code: "CLEAN", name: "Routine Cleaning & Exam", price: 95, duration_min: 45, capacity: 2 },
      { code: "WHITE", name: "Laser Teeth Whitening", price: 220, duration_min: 60, capacity: 1 },
      { code: "EMERG", name: "Same-Day Toothache Exam", price: 110, duration_min: 30, capacity: 2 },
      { code: "ORTHO", name: "Invisalign Consultation", price: 75, duration_min: 40, capacity: 2 },
    ],
    knowledge: [
      { category: "HOURS", title: "Clinic Hours & Parking", keywords: "hours open close location parking", content: "Summit Dental Care is open Monday through Saturday from 8:30 AM to 6:00 PM at 180 Ridgeway Medical Plaza, Suite 210, with free patient parking out front." },
      { category: "INSURANCE", title: "Insurance & Payment Plans", keywords: "insurance ppo delta cigna payment", content: "We accept most major PPO dental plans including Delta Dental, Cigna, and Aetna, and offer 0 percent monthly payment plans." },
      { category: "EMERGENCY", title: "Emergency & Toothache Visits", keywords: "emergency pain toothache urgent", content: "We reserve same-day toothache exam slots every afternoon for sudden pain or chipped teeth." },
      { category: "POLICY", title: "Cancellation Policy", keywords: "cancel reschedule policy fee", content: "You can reschedule or cancel free of charge with at least 24 hours notice." },
    ],
  },
  medical: {
    agent_name: "Clara",
    business_name: "Northstar Family Clinic",
    business_hours: "Monday to Saturday, 8:00 AM to 6:30 PM",
    voice: "Polly.Amy",
    schedule_slots: "08:30,10:00,14:00,16:00",
    services: [
      { code: "CHECKUP", name: "General Health Checkup", price: 110, duration_min: 30, capacity: 3 },
      { code: "PEDIA", name: "Pediatric Wellness Visit", price: 95, duration_min: 30, capacity: 2 },
      { code: "LABS", name: "Blood Panel & Diagnostics", price: 65, duration_min: 20, capacity: 4 },
      { code: "TELE", name: "Telehealth Follow-Up", price: 70, duration_min: 20, capacity: 4 },
    ],
    knowledge: [
      { category: "HOURS", title: "Clinic Hours & Directions", keywords: "hours open close location parking", content: "Northstar Family Clinic is open Monday through Saturday from 8:00 AM to 6:30 PM at 420 Oakridge Boulevard." },
      { category: "PRICING", title: "Visit Fees & Insurance", keywords: "price cost fee checkup labs telehealth", content: "Self-pay visits are $110 for a General Health Checkup, $95 for Pediatric Wellness, $65 for Blood Panel & Diagnostics, and $70 for Telehealth Follow-Ups." },
      { category: "PREP", title: "What to Bring", keywords: "bring id insurance fasting blood", content: "Please bring a photo ID, insurance card, and list of current medications. Fast 8 hours for blood panels." },
      { category: "POLICY", title: "Cancellation Policy", keywords: "cancel reschedule refill policy", content: "Appointments may be rescheduled free of charge up to 4 hours before your slot." },
    ],
  },
  agency: {
    agent_name: "Liam",
    business_name: "Apex Digital Advisory",
    business_hours: "Monday to Friday, 9:00 AM to 6:00 PM",
    voice: "Polly.Matthew",
    schedule_slots: "10:00,11:30,14:00,16:00",
    services: [
      { code: "DISC", name: "Discovery Strategy Call", price: 0, duration_min: 30, capacity: 3 },
      { code: "ARCH", name: "Architecture & AI Audit", price: 250, duration_min: 60, capacity: 1 },
      { code: "CRM", name: "Custom CRM Scoping", price: 150, duration_min: 45, capacity: 2 },
      { code: "ONBOARD", name: "Client Kickoff Session", price: 0, duration_min: 45, capacity: 2 },
    ],
    knowledge: [
      { category: "HOURS", title: "Office Hours & Format", keywords: "hours open close zoom remote", content: "Apex Digital Advisory operates Monday through Friday from 9:00 AM to 6:00 PM via Google Meet or Zoom." },
      { category: "PRICING", title: "Advisory Rates", keywords: "price cost discovery audit crm", content: "Discovery Strategy Calls and Client Kickoff Sessions are complimentary. Custom CRM Scoping is $150, and an Architecture & AI Audit is $250." },
      { category: "PROCESS", title: "Project Timelines", keywords: "timeline delivery build crm website", content: "Most web and CRM builds deliver an interactive milestone within 2 to 4 weeks." },
      { category: "POLICY", title: "Rescheduling & NDAs", keywords: "cancel reschedule nda policy", content: "You can move or cancel any strategy call with 2 hours notice. Mutual NDAs are available on request." },
    ],
  },
};

function parseSlots(raw?: string): string[] {
  const list = (raw || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return list.length > 0 ? list : ["09:00", "11:00", "14:00", "16:30"];
}

function loadLocal(): LocalDemoState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) return JSON.parse(raw) as LocalDemoState;
  } catch {
    // ignore storage errors
  }
  return structuredClone(DEFAULT_DEMO_STATE);
}

function saveLocal(state: LocalDemoState): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // ignore
  }
}

async function detectBackend(): Promise<"live" | "local"> {
  if (backendMode !== "unknown") return backendMode;
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), RAW_BASE ? 12000 : 2000);
    const res = await fetch(`${API_BASE}/health`, { signal: ctrl.signal });
    clearTimeout(timer);
    const contentType = (res.headers.get("content-type") || "").toLowerCase();
    if (res.ok && contentType.includes("application/json")) {
      const data = await res.json();
      if (data?.status === "ok") {
        backendMode = "live";
        return "live";
      }
    }
  } catch {
    // fallback to local browser mode
  }
  backendMode = "local";
  return "local";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAdminToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });
  if (!response.ok) {
    let detail = `API error ${response.status}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore
    }
    if (response.status === 401 || response.status === 403) {
      if (response.status === 401) {
        throw new AuthRequiredError(detail);
      }
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

// ============================================================================
// Unified Dual-Mode Console API
// ============================================================================
export const api = {
  async checkConnection(): Promise<"live" | "local"> {
    backendMode = "unknown";
    return detectBackend();
  },

  async getStats(): Promise<DashboardStats> {
    if ((await detectBackend()) === "live") {
      return request<DashboardStats>("/stats");
    }
    const s = loadLocal();
    const channels: Record<string, number> = {};
    const outcomes: Record<string, number> = {};
    let totalDur = 0;
    for (const c of s.calls) {
      const rc = c.rawChannel || "browser";
      const ro = c.rawOutcome || "general_inquiry";
      channels[rc] = (channels[rc] || 0) + 1;
      outcomes[ro] = (outcomes[ro] || 0) + 1;
      totalDur += c.durationSec;
    }
    return {
      total_calls: s.calls.length,
      active_calls: 0,
      avg_duration_sec: s.calls.length ? Math.round(totalDur / s.calls.length) : 0,
      active_bookings: s.appointments.filter((a) => a.status !== "CANCELLED").length,
      pending_callbacks: s.callbacks.filter((cb) => cb.status === "PENDING").length,
      knowledge_items: s.knowledge.length,
      channels,
      outcomes,
    };
  },

  async getProviders(): Promise<ProvidersMatrix> {
    if ((await detectBackend()) === "live") {
      return request<ProvidersMatrix>("/providers");
    }
    return {
      active_llm_provider: "rule",
      active_realtime_provider: "mock",
      llm_providers: [
        { id: "rule", tier: "free_offline", name: "Built-in Receptionist Brain", model: "rule-slot-filler-v1", configured: true, description: "Zero-cost offline intent & slot-filling receptionist." },
        { id: "ollama", tier: "free_local", name: "Ollama Local", model: "llama3.2", configured: true, description: "Run local Llama & Qwen models for $0." },
        { id: "groq", tier: "free_cloud", name: "Groq LPU Cloud", model: "openai/gpt-oss-120b", configured: false, description: "Free-tier ultra-fast (~250ms) cloud tool calling." },
        { id: "gemini", tier: "free_cloud", name: "Google Gemini Flash", model: "gemini-2.5-flash", configured: false, description: "Free-tier Google AI Studio multimodal reasoning." },
        { id: "openai", tier: "paid_production", name: "OpenAI GPT-4o", model: "gpt-4o-mini", configured: false, description: "Industry-grade GPT voice tool workflows." },
      ],
      realtime_providers: [
        { id: "mock", tier: "free_offline", name: "Mock Media Stream Bridge", configured: true },
        { id: "openai_realtime", tier: "paid_production", name: "OpenAI Realtime + Twilio", model: "gpt-4o-realtime-preview", configured: false },
      ],
      telephony: {
        twilio_configured: false,
        public_base_url_set: false,
        validate_twilio_signature: false,
        sms_confirmations: false,
      },
    };
  },

  async activateProvider(payload: {
    provider: string;
    model?: string;
  }): Promise<ProvidersMatrix> {
    if ((await detectBackend()) === "live") {
      return request<ProvidersMatrix>("/providers/activate", {
        method: "POST",
        body: JSON.stringify({
          provider: payload.provider,
          ...(payload.model ? { model: payload.model } : {}),
        }),
      });
    }
    throw new Error("Start the Python backend (python run.py) to switch live AI providers.");
  },

  async getProfile(): Promise<AgentProfile> {
    if ((await detectBackend()) === "live") {
      return request<AgentProfile>("/profile");
    }
    return loadLocal().profile;
  },

  async updateProfile(patch: Partial<AgentProfile>): Promise<AgentProfile> {
    if ((await detectBackend()) === "live") {
      return request<AgentProfile>("/profile", { method: "PUT", body: JSON.stringify(patch) });
    }
    const s = loadLocal();
    s.profile = { ...s.profile, ...patch };
    saveLocal(s);
    return s.profile;
  },

  async getKnowledge(q = ""): Promise<KnowledgeItem[]> {
    if ((await detectBackend()) === "live") {
      const qs = q.trim() ? `?q=${encodeURIComponent(q.trim())}` : "";
      return request<KnowledgeItem[]>(`/knowledge${qs}`);
    }
    const items = loadLocal().knowledge;
    if (!q.trim()) return items;
    const low = q.toLowerCase();
    return items.filter((k) => `${k.title} ${k.category} ${k.content} ${k.keywords}`.toLowerCase().includes(low));
  },

  async createKnowledge(payload: { title: string; content: string; category: string; keywords?: string }): Promise<KnowledgeItem> {
    if ((await detectBackend()) === "live") {
      return request<KnowledgeItem>("/knowledge", { method: "POST", body: JSON.stringify(payload) });
    }
    const s = loadLocal();
    const item: KnowledgeItem = {
      id: Date.now(),
      title: payload.title,
      content: payload.content,
      category: payload.category || "GENERAL",
      keywords: payload.keywords || "",
      updated_at: new Date().toISOString(),
    };
    s.knowledge.push(item);
    saveLocal(s);
    return item;
  },

  async deleteKnowledge(id: number): Promise<void> {
    if ((await detectBackend()) === "live") {
      await request(`/knowledge/${id}`, { method: "DELETE" });
      return;
    }
    const s = loadLocal();
    s.knowledge = s.knowledge.filter((k) => k.id !== id);
    saveLocal(s);
  },

  async getCalls(): Promise<CallRecord[]> {
    if ((await detectBackend()) === "live") {
      const raw = await request<RawCall[]>("/calls?limit=50");
      return raw.map(normalizeCall);
    }
    return loadLocal().calls;
  },

  async getCallDetail(sid: string): Promise<CallRecord> {
    if ((await detectBackend()) === "live") {
      const raw = await request<RawCall>(`/calls/${encodeURIComponent(sid)}`);
      return normalizeCall(raw);
    }
    const found = loadLocal().calls.find((c) => c.sid === sid);
    if (!found) throw new Error("Call not found");
    return found;
  },

  async deleteCall(sid: string): Promise<void> {
    if ((await detectBackend()) === "live") {
      await request(`/calls/${encodeURIComponent(sid)}`, { method: "DELETE" });
      return;
    }
    const s = loadLocal();
    s.calls = s.calls.filter((c) => c.sid !== sid);
    saveLocal(s);
  },

  async getAppointments(): Promise<{ booking_mode: string; services: ServiceOption[]; slots: string[]; appointments: Appointment[] }> {
    if ((await detectBackend()) === "live") {
      const res = await request<{ booking_mode: string; services: ServiceOption[]; slots?: string[]; appointments: RawAppointment[] }>("/appointments");
      return {
        booking_mode: res.booking_mode,
        services: res.services,
        slots: res.slots && res.slots.length > 0 ? res.slots : ["09:00", "11:00", "14:00", "16:30"],
        appointments: res.appointments.map(normalizeAppointment),
      };
    }
    const s = loadLocal();
    return {
      booking_mode: s.profile.booking_mode,
      services: s.services,
      slots: parseSlots(s.profile.schedule_slots),
      appointments: s.appointments,
    };
  },

  async getServices(): Promise<{ services: ServiceOption[]; slots: string[] }> {
    if ((await detectBackend()) === "live") {
      return request<{ services: ServiceOption[]; slots: string[] }>("/services");
    }
    const s = loadLocal();
    return { services: s.services, slots: parseSlots(s.profile.schedule_slots) };
  },

  async saveService(payload: {
    code?: string;
    name: string;
    price: number;
    duration_min?: number;
    capacity?: number;
  }): Promise<ServiceOption> {
    if ((await detectBackend()) === "live") {
      const res = await request<{ ok: boolean; service: ServiceOption }>("/services", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      return res.service;
    }
    const s = loadLocal();
    const cleanCode = (payload.code?.trim() || payload.name)
      .toUpperCase()
      .replace(/\s+/g, "_")
      .replace(/[^A-Z0-9_]/g, "")
      .slice(0, 16);
    const entry: ServiceOption = {
      code: cleanCode || `SVC_${Date.now().toString().slice(-4)}`,
      name: payload.name.trim(),
      price: Math.max(0, Number(payload.price) || 0),
      duration_min: Math.max(5, Number(payload.duration_min) || 45),
      capacity: Math.max(1, Number(payload.capacity) || 4),
    };
    const idx = s.services.findIndex((x) => x.code.toUpperCase() === entry.code);
    if (idx >= 0) s.services[idx] = entry;
    else s.services.push(entry);
    saveLocal(s);
    return entry;
  },

  async deleteService(code: string): Promise<void> {
    if ((await detectBackend()) === "live") {
      await request(`/services/${encodeURIComponent(code)}`, { method: "DELETE" });
      return;
    }
    const s = loadLocal();
    if (s.services.length <= 1) {
      throw new Error("At least one service must remain configured.");
    }
    s.services = s.services.filter((x) => x.code.toUpperCase() !== code.toUpperCase());
    saveLocal(s);
  },

  async applyTemplate(templateId: BusinessTemplateId): Promise<{
    profile: AgentProfile;
    services: ServiceOption[];
    slots: string[];
    knowledge: KnowledgeItem[];
  }> {
    if ((await detectBackend()) === "live") {
      return request(`/templates/${encodeURIComponent(templateId)}`, { method: "POST" });
    }
    const tpl = LOCAL_TEMPLATES[templateId];
    const s = loadLocal();
    s.profile = {
      ...s.profile,
      agent_name: tpl.agent_name,
      business_name: tpl.business_name,
      business_hours: tpl.business_hours,
      voice: tpl.voice,
      schedule_slots: tpl.schedule_slots,
      greeting: `Hi, thank you for calling ${tpl.business_name}. This is ${tpl.agent_name}, an AI virtual assistant. Calls and transcripts may be logged to assist with your request. How can I help you today?`,
    };
    s.services = tpl.services.map((svc) => ({ ...svc }));
    s.knowledge = tpl.knowledge.map((item, i) => ({
      ...item,
      id: Date.now() + i,
      updated_at: new Date().toISOString(),
    }));
    saveLocal(s);
    return {
      profile: s.profile,
      services: s.services,
      slots: parseSlots(tpl.schedule_slots),
      knowledge: s.knowledge,
    };
  },

  async synthesizeSpeech(text: string, voice?: string, language?: string): Promise<Blob | null> {
    if ((await detectBackend()) !== "live") return null;
    try {
      const token = getAdminToken();
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 5000);
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (token) headers["Authorization"] = `Bearer ${token}`;
      const res = await fetch(`${API_BASE}/tts`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          text,
          ...(voice ? { voice } : {}),
          ...(language ? { language } : {}),
        }),
        signal: ctrl.signal,
      });
      clearTimeout(timer);
      if (res.ok && (res.headers.get("content-type") || "").includes("audio")) {
        return await res.blob();
      }
    } catch {
      // Fall back smoothly to browser speechSynthesis
    }
    return null;
  },

  async getAvailability(service: string, day: string): Promise<AvailabilitySlot[]> {
    if ((await detectBackend()) === "live") {
      const qs = new URLSearchParams();
      if (service) qs.set("service", service);
      if (day) qs.set("day", day);
      const res = await request<{ ok: boolean; slots: AvailabilitySlot[] }>(`/appointments/availability?${qs.toString()}`);
      return res.slots || [];
    }
    const s = loadLocal();
    const stdSlots = parseSlots(s.profile.schedule_slots);
    const svc = s.services.find((x) => x.name.toLowerCase().includes(service.toLowerCase()) || x.code.toLowerCase() === service.toLowerCase()) || s.services[0];
    return stdSlots.map((sl) => ({
      service_code: svc.code,
      service_name: svc.name,
      day: day || "Monday",
      slot: sl,
      price: svc.price,
      spots_left: svc.capacity ?? 3,
    }));
  },

  async createAppointment(payload: {
    customer_name: string;
    customer_phone: string;
    service: string;
    day: string;
    slot: string;
  }): Promise<Appointment> {
    if ((await detectBackend()) === "live") {
      const res = await request<{ ok: boolean; appointment: RawAppointment }>("/appointments", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      return normalizeAppointment(res.appointment);
    }
    const s = loadLocal();
    const code = `APT-${1001 + s.appointments.length}`;
    const created: Appointment = {
      code,
      customer: payload.customer_name,
      phone: payload.customer_phone,
      service: payload.service,
      day: payload.day,
      slot: payload.slot,
      time: `${payload.day}, ${payload.slot}`,
      status: "BOOKED",
    };
    s.appointments.unshift(created);
    saveLocal(s);
    return created;
  },

  async rescheduleAppointment(code: string, new_day: string, new_slot: string): Promise<Appointment> {
    if ((await detectBackend()) === "live") {
      const res = await request<{ ok: boolean; appointment: RawAppointment }>(
        `/appointments/${encodeURIComponent(code)}/reschedule`,
        { method: "PATCH", body: JSON.stringify({ new_day, new_slot }) },
      );
      return normalizeAppointment(res.appointment);
    }
    const s = loadLocal();
    const target = s.appointments.find((a) => a.code === code);
    if (!target) throw new Error("Appointment not found");
    target.day = new_day;
    target.slot = new_slot;
    target.time = `${new_day}, ${new_slot}`;
    target.status = "RESCHEDULED";
    saveLocal(s);
    return target;
  },

  async cancelAppointment(code: string): Promise<void> {
    if ((await detectBackend()) === "live") {
      await request(`/appointments/${encodeURIComponent(code)}/cancel`, { method: "POST" });
      return;
    }
    const s = loadLocal();
    s.appointments = s.appointments.map((a) => (a.code === code ? { ...a, status: "CANCELLED" } : a));
    saveLocal(s);
  },

  async getCallbacks(status = "PENDING"): Promise<CallbackTicket[]> {
    if ((await detectBackend()) === "live") {
      const qs = status ? `?status=${encodeURIComponent(status)}` : "";
      return request<CallbackTicket[]>(`/callbacks${qs}`);
    }
    const all = loadLocal().callbacks;
    return status ? all.filter((c) => c.status === status) : all;
  },

  async updateCallback(id: number, status: "IN_PROGRESS" | "RESOLVED"): Promise<void> {
    if ((await detectBackend()) === "live") {
      await request(`/callbacks/${id}`, { method: "PATCH", body: JSON.stringify({ status }) });
      return;
    }
    const s = loadLocal();
    s.callbacks = s.callbacks.map((cb) => (cb.id === id ? { ...cb, status } : cb));
    saveLocal(s);
  },

  async triggerOutbound(to_number: string, simulate: boolean): Promise<{ ok: boolean; call_sid: string }> {
    if ((await detectBackend()) === "live") {
      return request<{ ok: boolean; call_sid: string }>("/calls/outbound", {
        method: "POST",
        body: JSON.stringify({ to_number, simulate }),
      });
    }
    const s = loadLocal();
    const sid = `CA-SIM-${Math.floor(100000 + Math.random() * 900000)}`;
    s.calls.unshift({
      sid,
      caller: to_number,
      channel: "Twilio Gather",
      rawChannel: "simulated_outbound",
      outcome: "Inquiry",
      rawOutcome: "general_inquiry",
      status: "completed",
      duration: "00:25",
      durationSec: 25,
      time: "just now",
      summary: `Simulated outbound dial to ${to_number}.`,
      messages: [{ id: 1, role: "agent", text: `Simulated outbound call placed to ${to_number}.`, time: formatClock() }],
    });
    saveLocal(s);
    return { ok: true, call_sid: sid };
  },
};

// ============================================================================
// Live WebSocket / Offline Fallback Voice Session Controller
// ============================================================================
export interface VoiceSessionCallbacks {
  onStarted: (info: { callSid: string; greeting: string; llmProvider: string; bookingMode: string }) => void;
  onReply: (reply: { text: string; toolEvents: ToolEventPayload[]; shouldHangup: boolean }) => void;
  onEnded: (callSid: string) => void;
  onError?: (err: string) => void;
}

export interface VoiceSessionHandle {
  sendSpeech: (text: string) => void;
  hangup: () => void;
}

export async function startBrowserVoiceSession(
  callerNumber: string,
  callbacks: VoiceSessionCallbacks,
): Promise<VoiceSessionHandle> {
  const mode = await detectBackend();

  if (mode === "live") {
    const wsBase = RAW_BASE
      ? RAW_BASE.replace(/^http/, "ws")
      : `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}`;
    const ws = new WebSocket(`${wsBase}/ws/browser-call?caller_number=${encodeURIComponent(callerNumber || "+15550100")}`);
    const adminToken = getAdminToken();

    ws.onopen = () => {
      if (adminToken) {
        ws.send(JSON.stringify({ type: "auth", token: adminToken }));
      }
    };

    ws.onmessage = (ev) => {
      const data = JSON.parse(ev.data);
      if (data.type === "call_started") {
        callbacks.onStarted({
          callSid: data.call_sid,
          greeting: data.greeting,
          llmProvider: data.llm_provider,
          bookingMode: data.booking_mode,
        });
      } else if (data.type === "assistant_reply") {
        callbacks.onReply({
          text: data.text,
          toolEvents: data.tool_events || [],
          shouldHangup: Boolean(data.should_hangup),
        });
      } else if (data.type === "call_ended") {
        callbacks.onEnded(data.call_sid);
      } else if (data.type === "error") {
        callbacks.onError?.(String(data.detail || "Operator authentication required."));
      }
    };

    ws.onerror = () => {
      callbacks.onError?.("WebSocket connection interrupted.");
    };

    return {
      sendSpeech(text: string) {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "user_speech", text }));
        }
      },
      hangup() {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "hangup" }));
        } else {
          ws.close();
        }
      },
    };
  }

  // Offline / Vercel interactive browser voice engine
  const state = loadLocal();
  const callSid = `SIM-${Math.random().toString(16).slice(2, 8).toUpperCase()}`;
  const startedMs = Date.now();
  const messages: TranscriptItem[] = [
    { id: 1, role: "agent", text: state.profile.greeting, time: formatClock() },
  ];
  let callOutcome: CallOutcome = "Inquiry";
  let rawOutcome = "general_inquiry";
  let pendingService = "";
  let pendingDay = "";
  let pendingSlot = "";
  let offeredSlots = false;

  const parseDemoDay = (low: string): string => {
    if (low.includes("today")) {
      return ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][new Date().getDay()];
    }
    if (low.includes("tomorrow")) {
      return ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][(new Date().getDay() + 1) % 7];
    }
    return ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"].find((d) =>
      low.includes(d.toLowerCase().slice(0, 3)),
    ) || "";
  };

  const parseDemoSlot = (low: string, activeSlots: string[]): string => {
    const tm = low.match(/\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b/);
    if (tm) {
      let hr = Number(tm[1]);
      const mins = tm[2] || "00";
      const mer = tm[3];
      if (mer === "pm" && hr < 12) hr += 12;
      else if (mer === "am" && hr === 12) hr = 0;
      else if (!mer && hr >= 1 && hr <= 6) hr += 12;
      const cand = `${String(hr).padStart(2, "0")}:${mins}`;
      return activeSlots.find((sl) => sl === cand || sl.startsWith(`${String(hr).padStart(2, "0")}:`)) || "";
    }
    return activeSlots.find((sl) => low.includes(sl)) || "";
  };

  setTimeout(() => {
    callbacks.onStarted({
      callSid,
      greeting: state.profile.greeting,
      llmProvider: "rule (browser)",
      bookingMode: "local",
    });
  }, 60);

  const handle: VoiceSessionHandle = {
    sendSpeech(text: string) {
      const s = loadLocal();
      const low = text.toLowerCase();
      const activeSlots = parseSlots(s.profile.schedule_slots);
      messages.push({ id: messages.length + 1, role: "caller", text, time: formatClock() });

      const toolEvents: ToolEventPayload[] = [];
      let reply = "";
      let shouldHangup = false;

      const parsedDay = parseDemoDay(low);
      const parsedSlot = parseDemoSlot(low, activeSlots);
      const matchedSvc = s.services.find((sv) =>
        sv.name.toLowerCase().split(/\s+/).some((w) => w.length >= 3 && low.includes(w)),
      )?.name || "";
      if (parsedDay) pendingDay = parsedDay;
      if (parsedSlot) pendingSlot = parsedSlot;
      if (matchedSvc) pendingService = matchedSvc;

      const wantsBook =
        low.includes("book") ||
        low.includes("schedule") ||
        low.includes("reserve") ||
        low.includes("meeting") ||
        low.includes("appointment") ||
        low.includes("slot") ||
        (offeredSlots && (["yes", "yeah", "sure", "ok", "please"].some((y) => low.includes(y)) || Boolean(parsedDay || parsedSlot)));

      if (["bye", "goodbye", "hang up"].some((p) => low.includes(p))) {
        reply = "Thanks for calling! Have a wonderful day. Goodbye!";
        shouldHangup = true;
      } else if (["hear me", "listen", "are you there", "mic check"].some((p) => low.includes(p))) {
        reply = "Loud and clear! I can hear you just fine. Ask me about our services, pricing, open times, or booking an appointment.";
      } else if (["who are you", "what are you", "your name"].some((p) => low.includes(p))) {
        reply = `I'm ${s.profile.agent_name}, the virtual receptionist for ${s.profile.business_name}.`;
      } else if (low.includes("hour") || low.includes("price") || low.includes("cost") || low.includes("where") || low.includes("park")) {
        const match = s.knowledge.find((k) =>
          low.includes("price") || low.includes("cost") ? k.category === "PRICING" : k.category === "HOURS",
        ) || s.knowledge[0];
        toolEvents.push({
          tool_name: "search_knowledge_base",
          arguments: { query: text },
          result: { spoken_hint: match.content },
        });
        callOutcome = "FAQ Answered";
        rawOutcome = "faq_answered";
        reply = match.content;
      } else if (wantsBook && !low.includes("available") && !low.includes("open")) {
        const svc = pendingService || s.services[0]?.name || "Appointment";
        if (!pendingDay || !pendingSlot) {
          offeredSlots = true;
          reply = `I'd be happy to book ${svc}. Which day (${pendingDay || "Monday–Saturday"}) and time (${activeSlots.join(", ")}) works best for you?`;
        } else {
          const nameMatch = text.match(/(?:for|name is|i am|i'm)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)/i);
          const customer = nameMatch ? nameMatch[1].trim() : "Browser Caller";
          const code = `APT-${1001 + s.appointments.length}`;
          const apt: Appointment = {
            code,
            customer,
            phone: callerNumber || "+15550100",
            service: svc,
            day: pendingDay,
            slot: pendingSlot,
            time: `${pendingDay}, ${pendingSlot}`,
            status: "BOOKED",
          };
          s.appointments.unshift(apt);
          saveLocal(s);
          toolEvents.push({
            tool_name: "book_appointment",
            arguments: { customer_name: customer, service: svc, day: pendingDay, slot: pendingSlot, customer_phone: apt.phone },
            result: { spoken_hint: `Booked ${code}` },
          });
          callOutcome = "Booked";
          rawOutcome = "booked_appointment";
          reply = `You're all set, ${customer}! I've booked ${svc} on ${pendingDay} at ${pendingSlot}. Your confirmation code is ${code}.`;
          pendingService = "";
          pendingDay = "";
          pendingSlot = "";
          offeredSlots = false;
        }
      } else if (low.includes("available") || low.includes("open")) {
        const dayFilter = pendingDay || "Monday";
        offeredSlots = true;
        toolEvents.push({
          tool_name: "check_availability",
          arguments: { day: dayFilter },
          result: { spoken_hint: `${activeSlots.join(", ")} open on ${dayFilter}` },
        });
        reply = `We have openings on ${dayFilter} at ${activeSlots.join(", ")}. Which time would you like me to book?`;
      } else if (low.includes("callback") || low.includes("message")) {
        const cb: CallbackTicket = {
          id: Date.now(),
          call_sid: callSid,
          caller_name: "Browser Caller",
          caller_phone: callerNumber || "+15550100",
          reason: text,
          urgency: "normal",
          status: "PENDING",
          created_at: new Date().toISOString(),
        };
        s.callbacks.unshift(cb);
        saveLocal(s);
        toolEvents.push({
          tool_name: "take_message_or_callback",
          arguments: { caller_phone: cb.caller_phone, reason: text },
          result: { spoken_hint: "Callback ticket logged" },
        });
        callOutcome = "Callback";
        rawOutcome = "callback_requested";
        reply = "I've logged your callback request for our team, and someone will reach out shortly.";
      } else if (low.includes("transfer") || low.includes("human") || low.includes("person")) {
        toolEvents.push({
          tool_name: "request_human_transfer",
          arguments: { reason: text },
          result: { spoken_hint: `Transferring to ${s.profile.transfer_number || "front desk"}` },
        });
        callOutcome = "Transferred";
        rawOutcome = "transferred_to_human";
        reply = "Connecting you to our front desk staff right now. Please hold.";
      } else {
        reply = "I can check class availability, book or cancel appointments, answer hours and pricing questions, or log a callback. How can I help?";
      }

      for (const te of toolEvents) {
        messages.push({
          id: messages.length + 1,
          role: "tool",
          tool: te.tool_name,
          text: `${JSON.stringify(te.arguments)} → ${String(te.result.spoken_hint || "ok")}`,
          time: formatClock(),
        });
      }
      messages.push({ id: messages.length + 1, role: "agent", text: reply, time: formatClock() });

      setTimeout(() => {
        callbacks.onReply({ text: reply, toolEvents, shouldHangup });
        if (shouldHangup) {
          handle.hangup();
        }
      }, 180);
    },
    hangup() {
      const s = loadLocal();
      const dur = Math.max(5, Math.round((Date.now() - startedMs) / 1000));
      s.calls.unshift({
        sid: callSid,
        caller: callerNumber || "Browser caller",
        channel: "Browser Sim",
        rawChannel: "browser",
        outcome: callOutcome,
        rawOutcome,
        status: "completed",
        duration: formatDuration(dur),
        durationSec: dur,
        time: "just now",
        summary: `Browser voice test (${messages.filter((m) => m.role === "caller").length} caller turns, outcome: ${callOutcome}).`,
        messages,
      });
      saveLocal(s);
      callbacks.onEnded(callSid);
    },
  };
  return handle;
}
