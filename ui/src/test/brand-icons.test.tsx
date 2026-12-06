import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ToolgentMark } from "@/components/icons/brand";

describe("brand icons", () => {
  it("Toolgent 마크는 둥근 네모에 글자를 얹고, 크기가 달라도 면과 글자 둘뿐이다", () => {
    const { container } = render(
      <>
        <ToolgentMark size={28} className="shrink-0" />
        <ToolgentMark size={52} />
      </>,
    );
    const [small, large] = Array.from(container.querySelectorAll("svg"));
    expect(small.getAttribute("width")).toBe("28");
    // 면과 글자는 마크의 토큰이고 테마를 따른다. 모서리는 한 변(32 칸)의 22% 다
    for (const mark of [small, large]) {
      expect(mark.querySelector("rect")?.getAttribute("fill")).toBe("var(--ui-brand)");
      expect(mark.querySelector("rect")?.getAttribute("rx")).toBe("7.04");
      expect(mark.querySelector("path")?.getAttribute("fill")).toBe("var(--ui-brand-ink)");
      expect(mark.children).toHaveLength(2);
    }
  });
});
