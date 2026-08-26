import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./client";

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("lists workflows from GET /api/v1/workflows", async () => {
    const payload = [
      {
        id: "wf-1",
        ticket_id: "100",
        repository: "org/repo",
        automation_profile: "python-pytest-playwright",
        status: "queued",
        test_case_count: 0,
        has_automation: false,
        pull_request_url: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        statusText: "OK",
        text: async () => JSON.stringify(payload),
      }),
    );

    const result = await api.listWorkflows();
    expect(result).toEqual(payload);
    expect(fetch).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/v1\/workflows$/),
      expect.objectContaining({ headers: expect.any(Object) }),
    );
  });

  it("raises ApiError with detail on failure", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        statusText: "Bad Request",
        text: async () => JSON.stringify({ detail: "ticket_id required" }),
      }),
    );

    await expect(api.createWorkflow({ ticket_id: "", repository: "r", automation_profile: "p" })).rejects.toBeInstanceOf(
      ApiError,
    );
  });
});
