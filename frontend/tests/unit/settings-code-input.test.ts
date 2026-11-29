import assert from "node:assert/strict";
import test from "node:test";

import { settingsCodeText } from "../../src/features/profiles/settings-code-input.ts";

test("a shared code is recognized in text dragged or pasted from a chat", () => {
  assert.equal(settingsCodeText("Try **TuckCS2MontageM17Xq2mPz9KcTb**!"), "TuckCS2MontageM17Xq2mPz9KcTb");
  assert.equal(settingsCodeText("TuckŁukaszC1abcd"), "TuckŁukaszC1abcd");
  assert.equal(settingsCodeText("TuckCS2M1"), "TuckCS2M1");
});

test("ordinary text stays ordinary text", () => {
  for (const text of ["Tuck is great", "my PIN is 1234", "OtherTuckM1abcd", "", "TuckM"])
    assert.equal(settingsCodeText(text), "");
});

test("code candidates keep their order so the backend can find a valid one", () => {
  // each code also comes with the word after it, in case a wrap split it; the backend's check
  // turns the pair down
  assert.equal(settingsCodeText("TuckBadM1abcd or TuckGoodC1efgh"), "TuckBadM1abcd\nTuckBadM1abcdor\nTuckGoodC1efgh");
});

test("code candidates have the same length and count bounds as the native clipboard read", () => {
  assert.equal(settingsCodeText(`TuckM1${"a".repeat(1024)}`), "");
  assert.equal(settingsCodeText(Array(12).fill("TuckM1abcd").join(" ")).split("\n").length, 8);
});

test("a code wrapped over two lines or split by an invisible character still comes through whole", () => {
  const code = "TuckValorantClipsC1Kog9gtMGqBncEFRE754diHd";
  for (const text of [`${code.slice(0, 12)}\u200b${code.slice(12)}`, `${code.slice(0, 9)}\n${code.slice(9)}`, `${code.slice(0, 24)} ${code.slice(24)}`])
    assert.ok(settingsCodeText(text).split("\n").includes(code), text);
  assert.equal(settingsCodeText("Tuckerman M1 is here"), "");
});
