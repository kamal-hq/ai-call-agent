export type CallChannel = "Browser Sim" | "Twilio Gather" | "Media Stream" | "CLI / Web";
export type CallOutcome = "Booked" | "Rescheduled" | "Cancelled" | "FAQ Answered" | "Callback" | "Transferred" | "Inquiry";

export interface TranscriptItem {
  id: number;
  role: "caller" | "agent" | "tool";
  text: string;
  time: string;
  tool?: string;
}

export interface CallRecord {
  sid: string;
  caller: string;
  channel: CallChannel;
  rawChannel?: string;
  outcome: CallOutcome;
  rawOutcome?: string;
  status: string;
  duration: string;
  durationSec: number;
  time: string;
  summary: string;
  messages?: TranscriptItem[];
}

export interface Appointment {
  code: string;
  customer: string;
  phone: string;
  service: string;
  day: string;
  slot: string;
  time: string;
  status: "BOOKED" | "RESCHEDULED" | "CANCELLED";
}

export interface ServiceOption {
  code: string;
  name: string;
  price: number;
  duration_min?: number;
  capacity?: number;
}

export type BusinessTemplateId = "wellness" | "dental" | "medical" | "agency";

export interface AvailabilitySlot {
  service_code: string;
  service_name: string;
  day: string;
  slot: string;
  price: number;
  spots_left: number;
}

export interface CallbackTicket {
  id: number;
  call_sid: string;
  caller_name: string;
  caller_phone: string;
  reason: string;
  urgency: string;
  status: "PENDING" | "IN_PROGRESS" | "RESOLVED";
  created_at: string;
}

export interface AgentProfile {
  agent_name: string;
  business_name: string;
  business_hours: string;
  greeting: string;
  system_prompt: string;
  voice: string;
  language: string;
  voice_mode: "gather" | "stream";
  transfer_number: string;
  booking_mode: "local" | "booking_engine";
  booking_engine_url: string;
  schedule_slots?: string;
}

export interface KnowledgeItem {
  id: number;
  category: string;
  title: string;
  keywords: string;
  content: string;
  updated_at: string;
}

export interface ProviderEntry {
  id: string;
  tier: string;
  name: string;
  model?: string;
  configured: boolean;
  description?: string;
}

export interface ProvidersMatrix {
  active_llm_provider: string;
  active_realtime_provider: string;
  llm_providers: ProviderEntry[];
  realtime_providers: ProviderEntry[];
  telephony: {
    twilio_configured: boolean;
    public_base_url_set: boolean;
    validate_twilio_signature: boolean;
    sms_confirmations: boolean;
  };
}

export interface DashboardStats {
  total_calls: number;
  active_calls: number;
  avg_duration_sec: number;
  active_bookings: number;
  pending_callbacks: number;
  knowledge_items: number;
  channels: Record<string, number>;
  outcomes: Record<string, number>;
}

export interface ToolEventPayload {
  tool_name: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
}
