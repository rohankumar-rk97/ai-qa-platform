import { useState } from "react";
import type { CreateAutomationExecutionRequest, TestCase } from "../../api/types";
import { FileUpload } from "../common/FileUpload";
import { ExcelPreview } from "./ExcelPreview";

interface AutomateFormProps {
  busy: boolean;
  onSubmit: (file: File, payload: CreateAutomationExecutionRequest) => void;
}

export function AutomateForm({ busy, onSubmit }: AutomateFormProps) {
  const [file, setFile] = useState<File | null>(null);
  const [repository, setRepository] = useState("TTL-QA/voya-playwright-automation");
  const [profile, setProfile] = useState("python-pytest-playwright-voya");
  const [targetUrl, setTargetUrl] = useState("");
  const [previewCases, setPreviewCases] = useState<TestCase[]>([]);

  function handleFileSelected(f: File) {
    setFile(f);
    // Preview would be extracted client-side in a full implementation;
    // for now just show file name
    setPreviewCases([]);
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    onSubmit(file, {
      repository,
      automation_profile: profile,
      target_url: targetUrl || undefined,
    });
  }

  return (
    <form className="automate-form" onSubmit={handleSubmit}>
      <h2>Automate Test Cases</h2>
      <p className="muted">
        Upload an Excel file to generate Playwright test code and create a pull request.
      </p>

      <FileUpload onFileSelected={handleFileSelected} />

      {file && previewCases.length > 0 && <ExcelPreview cases={previewCases} />}

      {file && (
        <>
          <label className="field">
            <span className="field-label">Repository</span>
            <select value={repository} onChange={(e) => setRepository(e.target.value)} disabled={busy}>
              <option value="TTL-QA/voya-playwright-automation">
                TTL-QA/voya-playwright-automation
              </option>
              <option value="TTL-QA/tbo-playwright-automation">
                TTL-QA/tbo-playwright-automation
              </option>
              <option value="TTL-QA/tbo-api-automation">TTL-QA/tbo-api-automation</option>
            </select>
          </label>

          <label className="field">
            <span className="field-label">Automation Profile</span>
            <select value={profile} onChange={(e) => setProfile(e.target.value)} disabled={busy}>
              <option value="python-pytest-playwright-voya">python-pytest-playwright-voya</option>
              <option value="python-pytest-playwright">python-pytest-playwright</option>
              <option value="java-restassured">java-restassured</option>
            </select>
          </label>

          <label className="field">
            <span className="field-label">Target URL (for DOM inspection)</span>
            <input
              type="url"
              placeholder="https://stage.voya.com"
              value={targetUrl}
              onChange={(e) => setTargetUrl(e.target.value)}
              disabled={busy}
            />
            <span className="field-hint">
              Optional. Enables Playwright MCP to inspect real DOM for accurate selectors.
            </span>
          </label>

          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? "Starting..." : "Start Automation"}
          </button>
        </>
      )}
    </form>
  );
}
