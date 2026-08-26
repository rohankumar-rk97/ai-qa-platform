import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusBadge } from "./StatusBadge";

describe("StatusBadge", () => {
  it("renders workflow status text", () => {
    render(<StatusBadge status="waiting_approval" />);
    expect(screen.getByText("waiting_approval")).toBeInTheDocument();
  });
});
