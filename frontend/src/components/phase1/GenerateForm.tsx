import { useState } from "react";
import type { CreateTestGenerationRequest } from "../../api/types";

interface GenerateFormProps {
  busy: boolean;
  onSubmit: (payload: CreateTestGenerationRequest) => void;
}

export function GenerateForm({ busy, onSubmit }: GenerateFormProps) {
  const [ticketId, setTicketId] = useState("");
  const [repository, setRepository] = useState("");
  const [profile, setProfile] = useState("python-pytest-playwright-voya");

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!ticketId.trim()) return;
    onSubmit({
      ticket_id: ticketId.trim(),
      repository: repository.trim() || undefined,
      automation_profile: profile || undefined,
    });
  }

  return (
    <form className="generate-form" onSubmit={handleSubmit}>
      <h2>Generate Test Cases</h2>
      <p className="muted">
        Enter a ticket and we'll generate structured test cases with deduplication and
        automation recommendations.
      </p>

      <label className="field">
        <span className="field-label">
          Ticket ID <span className="required">*</span>
        </span>
        <input
          type="text"
          placeholder="AB#166825"
          value={ticketId}
          onChange={(e) => setTicketId(e.target.value)}
          required
          disabled={busy}
        />
      </label>

      <label className="field">
        <span className="field-label">Repository</span>
        <input
          type="text"
          placeholder="Auto-detect from ticket"
          value={repository}
          onChange={(e) => setRepository(e.target.value)}
          disabled={busy}
        />
        <span className="field-hint">Auto-resolved from linked PRs/commits if left blank</span>
      </label>

      <label className="field">
        <span className="field-label">Automation Profile</span>
        <select value={profile} onChange={(e) => setProfile(e.target.value)} disabled={busy}>
          <option value="python-pytest-playwright-voya">python-pytest-playwright-voya</option>
          <option value="python-pytest-playwright">python-pytest-playwright</option>
          <option value="java-restassured">java-restassured</option>
        </select>
      </label>

      <button type="submit" className="btn btn-primary" disabled={busy || !ticketId.trim()}>
        {busy ? "Generating..." : "Generate Test Cases"}
      </button>
    </form>
  );
}
