import { useState } from "react";
import type { FormEvent } from "react";
import type { CreateWorkflowRequest } from "../api/types";

const PROFILES = [
  "python-pytest-playwright-voya",
  "python-pytest-playwright",
  "java-testng-selenium",
  "java-restassured",
];

interface Props {
  busy: boolean;
  onSubmit: (payload: CreateWorkflowRequest) => Promise<void>;
}

export function CreateWorkflowForm({ busy, onSubmit }: Props) {
  const [ticketId, setTicketId] = useState("");
  const [repository, setRepository] = useState("");
  const [profile, setProfile] = useState("");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const payload: CreateWorkflowRequest = {
      ticket_id: ticketId.trim(),
    };
    const repo = repository.trim();
    if (repo) {
      payload.repository = repo;
    }
    if (profile) {
      payload.automation_profile = profile;
    }
    await onSubmit(payload);
  }

  return (
    <form className="panel" onSubmit={handleSubmit}>
      <h2>Create Workflow</h2>
      <p className="muted">
        Enter the Azure work item ID. The repository is taken from the git commit
        (or PR) linked on that work item via the QA catalog.
      </p>
      <div className="form-grid">
        <label>
          Azure Ticket ID
          <input
            required
            value={ticketId}
            onChange={(e) => setTicketId(e.target.value)}
            placeholder="166825"
            autoComplete="off"
          />
        </label>
        <label>
          Repository override (optional)
          <input
            value={repository}
            onChange={(e) => setRepository(e.target.value)}
            placeholder="Auto from linked commit"
            autoComplete="off"
          />
        </label>
        <label>
          Automation Profile (optional)
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            <option value="">Auto from catalog surface</option>
            {PROFILES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="actions">
        <button type="submit" disabled={busy}>
          {busy ? "Starting…" : "Start Workflow"}
        </button>
      </div>
    </form>
  );
}
