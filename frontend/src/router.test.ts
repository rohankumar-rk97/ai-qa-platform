import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { navigate, usePathname } from "./router";

describe("client router", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("updates the current path without reloading", () => {
    const { result } = renderHook(() => usePathname());

    act(() => {
      navigate("/workflows/wf-123");
    });

    expect(result.current).toBe("/workflows/wf-123");
    expect(window.location.pathname).toBe("/workflows/wf-123");
  });

  it("responds to browser back and forward navigation", () => {
    const { result } = renderHook(() => usePathname());
    window.history.pushState(null, "", "/workflows/wf-456");

    act(() => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });

    expect(result.current).toBe("/workflows/wf-456");
  });

  it("rejects cross-origin and malformed paths", () => {
    expect(() => navigate("//attacker.example/path")).toThrow(
      "Navigation path must be an absolute same-origin path",
    );
    expect(() => navigate("https://attacker.example/path")).toThrow(
      "Navigation path must be an absolute same-origin path",
    );
    expect(() => navigate("/workflows\\evil")).toThrow(
      "Navigation path must be an absolute same-origin path",
    );
  });
});
