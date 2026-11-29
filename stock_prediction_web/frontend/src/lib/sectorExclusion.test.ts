import { describe, expect, it } from "vitest";

import { SETTINGS } from "../test/fixtures";
import { excludedLine, exclusionNote } from "./sectorExclusion";

describe("sectorExclusion", () => {
  it("1行目は業種の強さの低い順に並んだ業種名と強さ(小数1桁)。除外がない日は「なし」", () => {
    expect(
      excludedLine([
        { code: "3500", name: "非鉄金属", strength: -0.116 },
        { code: "7050", name: "銀行業", strength: -0.074 },
      ]),
    ).toBe("本日除外の業種: 非鉄金属 -11.6%、銀行業 -7.4%");
    expect(excludedLine([])).toBe("本日除外の業種: なし");
  });

  it("2行目の日数とボーダーはバッチの設定値から作る", () => {
    expect(exclusionNote(SETTINGS.batch)).toBe(
      "※業種の強さ = 業種の銘柄の直近10営業日の騰落率(市場比)の中央値。-4.0% 未満の業種の銘柄は、買い候補・業種分散に出しません",
    );
    expect(exclusionNote({ ...SETTINGS.batch, sector_exclude_days: 20, sector_exclude_threshold: -0.025 })).toBe(
      "※業種の強さ = 業種の銘柄の直近20営業日の騰落率(市場比)の中央値。-2.5% 未満の業種の銘柄は、買い候補・業種分散に出しません",
    );
  });
});
