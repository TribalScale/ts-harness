import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StylexSmoke } from "./StylexSmoke";

describe("StyleX compiler", () => {
  it("compiles stylex.create() in app source (no runtime error, atomic class names applied)", () => {
    render(<StylexSmoke />);
    const box = screen.getByText("StyleX compiled");
    // Compiled StyleX emits atomic class names (x + hash); the runtime fallback throws instead.
    expect(box.className).toMatch(/\bx[a-z0-9]{4,}\b/);
  });
});
