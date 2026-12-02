import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RichText } from "./RichText";

describe("RichText", () => {
  it("renders bold, code and lists without showing the markers", () => {
    const { container } = render(
      <RichText text={"Depende:\n\n- **Before-save flow** roda antes\n- `after` roda depois"} />,
    );
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("strong")?.textContent).toBe("Before-save flow");
    expect(container.querySelector("code")?.textContent).toBe("after");
    expect(container.textContent).not.toContain("**");
  });

  it("never turns model text into markup", () => {
    const { container } = render(<RichText text={'<img src=x onerror="alert(1)">'} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img");
  });
});
