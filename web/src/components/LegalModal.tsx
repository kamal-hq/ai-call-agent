import { X } from "lucide-react";

export type LegalTab = "privacy" | "terms";

interface LegalModalProps {
  tab: LegalTab | null;
  onChangeTab: (tab: LegalTab) => void;
  onClose: () => void;
  onClearLocalData: () => void;
  liveConnected: boolean;
}

export function LegalModal({
  tab,
  onChangeTab,
  onClose,
  onClearLocalData,
  liveConnected,
}: LegalModalProps) {
  if (!tab) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={tab === "privacy" ? "Privacy Policy" : "Terms of Service"}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 80,
        background: "rgba(5, 8, 13, 0.78)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 18,
      }}
      onClick={onClose}
    >
      <div
        className="panel"
        style={{
          maxWidth: 680,
          width: "100%",
          maxHeight: "86vh",
          overflowY: "auto",
          padding: 22,
          borderRadius: 14,
          border: "1px solid var(--border, #262b33)",
          background: "var(--panel, #111419)",
          color: "var(--text, #f1f3f5)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            marginBottom: 14,
          }}
        >
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className={tab === "privacy" ? "primary" : "ghost"}
              onClick={() => onChangeTab("privacy")}
            >
              Privacy Policy
            </button>
            <button
              type="button"
              className={tab === "terms" ? "primary" : "ghost"}
              onClick={() => onChangeTab("terms")}
            >
              Terms of Service
            </button>
          </div>
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close legal modal">
            <X size={16} />
          </button>
        </div>

        {tab === "privacy" ? (
          <div style={{ display: "grid", gap: 12, fontSize: 13, lineHeight: 1.55, color: "#cbd5e1" }}>
            <p style={{ margin: 0, color: "#94a3b8", fontSize: 12 }}>
              Effective Date: December 14, 2026 · Contact:{" "}
              <a href="mailto:muhammad.kamal.hq@gmail.com" style={{ color: "#38bdf8" }}>
                muhammad.kamal.hq@gmail.com
              </a>
            </p>
            <div>
              <strong style={{ color: "#f8fafc" }}>1. Data Collected</strong>
              <p style={{ margin: "4px 0 0" }}>
                When running with the Python backend ({liveConnected ? "currently connected" : "offline demo fallback"}),
                VoxDesk processes caller phone numbers, caller names, optional email addresses, appointment bookings,
                callback requests, and text transcripts of call turns and tool calls. In Browser Demo Mode without the
                backend, sample data and test turns are stored locally in your browser&apos;s{" "}
                <code>localStorage</code>. Operator session unlock keys are kept only in{" "}
                <code>sessionStorage</code> / memory for the active browser tab.
              </p>
            </div>
            <div>
              <strong style={{ color: "#f8fafc" }}>2. Third-Party Processors</strong>
              <p style={{ margin: "4px 0 0" }}>
                Depending on your server configuration, call audio or transcripts may be processed by Twilio (voice
                telephony, Media Streams, optional SMS), your selected cloud LLM provider (Groq, Google Gemini, or
                OpenAI), or your browser&apos;s Web Speech engine. Local offline mode (<code>rule</code> or local{" "}
                <code>ollama</code>) keeps turns on your machine.
              </p>
            </div>
            <div>
              <strong style={{ color: "#f8fafc" }}>3. Caller Notice, Retention &amp; Deletion</strong>
              <p style={{ margin: "4px 0 0" }}>
                Inbound greetings disclose that Ava is an AI virtual assistant and that transcripts may be logged.
                Operators can purge expired records via <code>POST /api/v1/privacy/purge-expired</code> (default 30
                days) or delete individual caller records via <code>DELETE /api/v1/privacy/caller-data</code>.
              </p>
            </div>
            <div>
              <strong style={{ color: "#f8fafc" }}>4. Children&apos;s Privacy</strong>
              <p style={{ margin: "4px 0 0" }}>
                This operations console and voice receptionist are not directed to children under 13, and operators
                must not knowingly collect children&apos;s data.
              </p>
            </div>
            <div style={{ paddingTop: 6, borderTop: "1px solid var(--border, #262b33)", display: "flex", gap: 10, alignItems: "center", justifyContent: "space-between", flexWrap: "wrap" }}>
              <span style={{ fontSize: 12, color: "#94a3b8" }}>
                Reset local browser demo state &amp; session key:
              </span>
              <button type="button" className="ghost" onClick={onClearLocalData}>
                Clear Local Data
              </button>
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 12, fontSize: 13, lineHeight: 1.55, color: "#cbd5e1" }}>
            <p style={{ margin: 0, color: "#94a3b8", fontSize: 12 }}>
              Effective Date: December 14, 2026 · Contact:{" "}
              <a href="mailto:muhammad.kamal.hq@gmail.com" style={{ color: "#38bdf8" }}>
                muhammad.kamal.hq@gmail.com
              </a>
            </p>
            <div>
              <strong style={{ color: "#f8fafc" }}>1. Acceptable Use &amp; Outbound Call Consent</strong>
              <p style={{ margin: "4px 0 0" }}>
                You may only operate VoxDesk and its Twilio outbound dialer in compliance with applicable telecom,
                robocall, AI-disclosure, and call-recording laws. AI-initiated outbound calls require the recipient&apos;s
                prior consent in many jurisdictions; configure <code>OUTBOUND_ALLOWLIST</code> only with numbers you
                own or have documented permission to call.
              </p>
            </div>
            <div>
              <strong style={{ color: "#f8fafc" }}>2. No Warranty (&ldquo;As-Is&rdquo;)</strong>
              <p style={{ margin: "4px 0 0" }}>
                This software is provided &ldquo;as is&rdquo; without warranties of any kind. Operators are responsible for
                verifying Twilio signatures, HTTPS/TLS setup, provider spend limits, and regional compliance notices
                before connecting live phone lines.
              </p>
            </div>
            <div>
              <strong style={{ color: "#f8fafc" }}>3. Limitation of Liability</strong>
              <p style={{ margin: "4px 0 0" }}>
                To the maximum extent permitted by law, the author shall not be liable for carrier charges, LLM API
                usage fees, service interruptions, or indirect damages arising from deployment or misuse.
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
