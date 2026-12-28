import { X } from "lucide-react";

export type LegalTab = "privacy" | "terms";

interface LegalModalProps {
  tab: LegalTab | null;
  onChangeTab: (tab: LegalTab) => void;
  onClose: () => void;
  onClearLocalData: () => void;
  liveConnected: boolean;
}

const headingStyle = { color: "#0f222b", fontWeight: 700, fontSize: 13.5 } as const;
const bodyTextStyle = { margin: "4px 0 0", color: "#2b424c" } as const;
const codeChipStyle = {
  background: "rgba(22, 61, 75, 0.1)",
  color: "#113442",
  padding: "1px 5px",
  borderRadius: 5,
  fontSize: 12,
  fontFamily: '"IBM Plex Mono", monospace',
} as const;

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
        background: "rgba(11, 24, 31, 0.62)",
        backdropFilter: "blur(3px)",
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
          padding: 24,
          borderRadius: 16,
          border: "1px solid rgba(28, 60, 71, 0.22)",
          background: "#f2f7f9",
          color: "#14262f",
          boxShadow: "0 24px 60px rgba(8, 22, 30, 0.28)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            marginBottom: 16,
            paddingBottom: 12,
            borderBottom: "1px solid rgba(28, 60, 71, 0.14)",
          }}
        >
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              onClick={() => onChangeTab("privacy")}
              style={{
                padding: "8px 14px",
                borderRadius: 9,
                fontSize: 13,
                fontWeight: 700,
                border: tab === "privacy" ? "1px solid #163d4b" : "1px solid rgba(28, 60, 71, 0.22)",
                background: tab === "privacy" ? "#163d4b" : "#ffffff",
                color: tab === "privacy" ? "#f4fbfd" : "#1c3642",
              }}
            >
              Privacy Policy
            </button>
            <button
              type="button"
              onClick={() => onChangeTab("terms")}
              style={{
                padding: "8px 14px",
                borderRadius: 9,
                fontSize: 13,
                fontWeight: 700,
                border: tab === "terms" ? "1px solid #163d4b" : "1px solid rgba(28, 60, 71, 0.22)",
                background: tab === "terms" ? "#163d4b" : "#ffffff",
                color: tab === "terms" ? "#f4fbfd" : "#1c3642",
              }}
            >
              Terms of Service
            </button>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close legal modal"
            style={{
              background: "#ffffff",
              border: "1px solid rgba(28, 60, 71, 0.2)",
              color: "#1b3440",
            }}
          >
            <X size={16} />
          </button>
        </div>

        {tab === "privacy" ? (
          <div style={{ display: "grid", gap: 14, fontSize: 13, lineHeight: 1.6, color: "#2b424c" }}>
            <p style={{ margin: 0, color: "#526b76", fontSize: 12 }}>
              Effective Date: December 14, 2026 · Contact:{" "}
              <a
                href="mailto:muhammad.kamal.hq@gmail.com"
                style={{ color: "#0e6f8f", fontWeight: 600, textDecoration: "underline" }}
              >
                muhammad.kamal.hq@gmail.com
              </a>
            </p>
            <div>
              <strong style={headingStyle}>1. Data Collected</strong>
              <p style={bodyTextStyle}>
                When running with the Python backend ({liveConnected ? "currently connected" : "offline demo fallback"}),
                VoxDesk processes caller phone numbers, caller names, optional email addresses, appointment bookings,
                callback requests, and text transcripts of call turns and tool calls. In Browser Demo Mode without the
                backend, sample data and test turns are stored locally in your browser&apos;s{" "}
                <code style={codeChipStyle}>localStorage</code>. Operator session unlock keys are kept only in{" "}
                <code style={codeChipStyle}>sessionStorage</code> / memory for the active browser tab.
              </p>
            </div>
            <div>
              <strong style={headingStyle}>2. Third-Party Processors</strong>
              <p style={bodyTextStyle}>
                Depending on your server configuration, call audio or transcripts may be processed by Twilio (voice
                telephony, Media Streams, optional SMS), your selected cloud LLM provider (Groq, Google Gemini, or
                OpenAI), or your browser&apos;s Web Speech engine. Local offline mode (<code style={codeChipStyle}>rule</code>{" "}
                or local <code style={codeChipStyle}>ollama</code>) keeps turns on your machine.
              </p>
            </div>
            <div>
              <strong style={headingStyle}>3. Caller Notice, Retention &amp; Deletion</strong>
              <p style={bodyTextStyle}>
                Inbound greetings disclose that the receptionist is an AI virtual assistant and that transcripts may be
                logged. Operators can purge expired records via{" "}
                <code style={codeChipStyle}>POST /api/v1/privacy/purge-expired</code> (default 30 days) or delete
                individual caller records via <code style={codeChipStyle}>DELETE /api/v1/privacy/caller-data</code>.
              </p>
            </div>
            <div>
              <strong style={headingStyle}>4. Children&apos;s Privacy</strong>
              <p style={bodyTextStyle}>
                This operations console and voice receptionist are not directed to children under 13, and operators
                must not knowingly collect children&apos;s data.
              </p>
            </div>
            <div
              style={{
                paddingTop: 12,
                borderTop: "1px solid rgba(28, 60, 71, 0.14)",
                display: "flex",
                gap: 10,
                alignItems: "center",
                justifyContent: "space-between",
                flexWrap: "wrap",
              }}
            >
              <span style={{ fontSize: 12, color: "#4e6772" }}>
                Reset local browser demo state &amp; session key:
              </span>
              <button
                type="button"
                onClick={onClearLocalData}
                style={{
                  padding: "7px 13px",
                  borderRadius: 8,
                  fontSize: 12.5,
                  fontWeight: 600,
                  border: "1px solid rgba(185, 28, 28, 0.35)",
                  background: "#ffffff",
                  color: "#991b1b",
                }}
              >
                Clear Local Data
              </button>
            </div>
          </div>
        ) : (
          <div style={{ display: "grid", gap: 14, fontSize: 13, lineHeight: 1.6, color: "#2b424c" }}>
            <p style={{ margin: 0, color: "#526b76", fontSize: 12 }}>
              Effective Date: December 14, 2026 · Contact:{" "}
              <a
                href="mailto:muhammad.kamal.hq@gmail.com"
                style={{ color: "#0e6f8f", fontWeight: 600, textDecoration: "underline" }}
              >
                muhammad.kamal.hq@gmail.com
              </a>
            </p>
            <div>
              <strong style={headingStyle}>1. Acceptable Use &amp; Outbound Call Consent</strong>
              <p style={bodyTextStyle}>
                You may only operate VoxDesk and its Twilio outbound dialer in compliance with applicable telecom,
                robocall, AI-disclosure, and call-recording laws. AI-initiated outbound calls require the recipient&apos;s
                prior consent in many jurisdictions; configure <code style={codeChipStyle}>OUTBOUND_ALLOWLIST</code> only
                with numbers you own or have documented permission to call.
              </p>
            </div>
            <div>
              <strong style={headingStyle}>2. No Warranty (&ldquo;As-Is&rdquo;)</strong>
              <p style={bodyTextStyle}>
                This software is provided &ldquo;as is&rdquo; without warranties of any kind. Operators are responsible for
                verifying Twilio signatures, HTTPS/TLS setup, provider spend limits, and regional compliance notices
                before connecting live phone lines.
              </p>
            </div>
            <div>
              <strong style={headingStyle}>3. Limitation of Liability</strong>
              <p style={bodyTextStyle}>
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
