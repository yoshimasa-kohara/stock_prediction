import { describe, expect, it } from "vitest";

import { SETTINGS } from "../test/fixtures";
import { rankingDescription } from "./candidateKind";

describe("rankingDescription", () => {
  it("方式B は市場比と業種比の順位を混ぜる説明。業種比の確率がない日は市場比の順と書く", () => {
    expect(rankingDescription(SETTINGS.batch)).toBe(
      "上昇確率が50%以上で見込みがプラスの銘柄の中で、主となる日数(20日後、緑の見出し)の" +
        "市場比の確率と業種比の確率を、それぞれ候補の中の順位の割合にして7:3で混ぜた点数が高い順" +
        "(業種比の確率がない日は、市場比の確率が高い順)。",
    );
  });

  it("方式R は市場比の確率が高い順(今までの説明)", () => {
    expect(rankingDescription({ ...SETTINGS.batch, ranking_method: "R" })).toBe(
      "上昇確率が50%以上で見込みがプラスの銘柄の中で、主となる日数(20日後、緑の見出し)の市場比の確率が高い順。",
    );
  });
});
