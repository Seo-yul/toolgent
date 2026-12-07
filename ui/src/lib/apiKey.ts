/**
 * 화면에 붙여 넣은 API 키를 보내기 전에 다듬는다. LLM provider 의 키와 웹 검색의 키가 함께 쓴다.
 */

// 공백(줄바꿈, 탭, 줄바꿈 없는 공백 포함), 제어 문자, 보이지 않는 서식 문자(폭 없는 공백, BOM, 방향 표시 등)
const NOT_IN_A_KEY = /[\s\p{Cc}\p{Cf}]/gu;

/**
 * 키에서 공백과 보이지 않는 글자를 뺀 것. 다른 곳에서 복사한 키는 가운데에 줄바꿈이 끼거나 보이지 않는 글자가 딸려 오는데,
 * API 키에는 그런 글자가 없으므로 앞뒤와 가운데 모두에서 뺀다. 눈에 보이는 글자는 그대로 둔다. ASCII 가 아닌 글자(한글, 둥근
 * 따옴표, 긴 줄표)가 든 값은 키가 아니므로 서버가 `invalid_api_key` 로 거절한다.
 */
export function cleanApiKey(input: string | null | undefined): string {
  return (input ?? "").replace(NOT_IN_A_KEY, "");
}
