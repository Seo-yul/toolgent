import { cleanApiKey } from "@/lib/apiKey";

describe("cleanApiKey (lib/apiKey.ts)", () => {
  it("takes whitespace and invisible characters out of a pasted key, at the ends and in the middle", () => {
    expect(cleanApiKey("sk-plain_Key.123")).toBe("sk-plain_Key.123");
    // 앞뒤 공백, 줄이 나뉘어 복사된 키, 탭
    expect(cleanApiKey("  sk-abc\r\n   def\t ")).toBe("sk-abcdef");
    // 줄바꿈 없는 공백, 폭 없는 공백, BOM, 단어 결합자, 부드러운 하이픈, 방향 표시, 제어 문자
    expect(cleanApiKey("\ufeffsk-\u200bab\u00a0c\u2060d\u00ade\u200ef\u0000g\u3000")).toBe("sk-abcdefg");
    expect(cleanApiKey(" \u200b\n")).toBe("");
    expect(cleanApiKey(undefined)).toBe("");
    expect(cleanApiKey(null)).toBe("");
  });

  it("keeps visible characters, so that the server refuses what is not a key", () => {
    expect(cleanApiKey("sk-키 값")).toBe("sk-키값");
    expect(cleanApiKey("“sk-quoted”")).toBe("“sk-quoted”");
    expect(cleanApiKey("sk—dash")).toBe("sk—dash");
  });
});
