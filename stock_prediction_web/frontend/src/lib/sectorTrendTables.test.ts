import { SECTOR_TREND_ACCURACY as ACCURACY, SECTOR_TREND_CHANGES as CHANGES } from "../test/apiData";
import {
  SCALE_DIFF,
  SCALE_LIFT,
  SCALE_MEDIAN,
  accuracyTable,
  changeTable,
  formatPt,
  heatColor,
  heatLevel,
  legendLabel,
  monthHeader,
  sectorTrendMarkdown,
} from "./sectorTrendTables";

describe("業種の騰落の表と Markdown", () => {
  it("色の段階: 5段階(中央値は 2%、市場との差は 1%、上乗せは 2pt 刻み)。0・値がなければ色なし", () => {
    expect(heatLevel(0.019, 0.02)).toBe(1);
    expect(heatLevel(0.02, 0.02)).toBe(2);
    expect(heatLevel(-0.07, 0.02)).toBe(4);
    expect(heatLevel(0.08, 0.02)).toBe(5);
    expect(heatLevel(0.5, 0.02)).toBe(5);
    expect(heatLevel(0.04, 0.01)).toBe(5);
    expect(heatLevel(0.035, 0.01)).toBe(4);
    expect(heatLevel(0, 0.02)).toBe(0);
    // 一番濃くても薄め(文字が読める)。プラスは赤、マイナスは青。上乗せは緑・橙
    expect(heatColor(0.09, SCALE_MEDIAN)).toBe("rgba(204, 0, 0, 0.22)");
    expect(heatColor(-0.001, SCALE_DIFF)).toBe("rgba(0, 85, 204, 0.06)");
    expect(heatColor(0.05, SCALE_LIFT)).toBe("rgba(0, 140, 60, 0.14)");
    expect(heatColor(-0.03, SCALE_LIFT)).toBe("rgba(230, 120, 0, 0.10)");
    expect(heatColor(0, SCALE_MEDIAN)).toBeUndefined();
    expect(heatColor(null, SCALE_MEDIAN)).toBeUndefined();
  });

  it("凡例の文字とポイントの書式", () => {
    expect(legendLabel(SCALE_MEDIAN, 1, 1)).toBe("+0〜2%");
    expect(legendLabel(SCALE_MEDIAN, 5, 1)).toBe("+8%以上");
    expect(legendLabel(SCALE_DIFF, 5, -1)).toBe("−4%以上");
    expect(legendLabel(SCALE_LIFT, 2, 1)).toBe("+2〜4pt");
    expect(formatPt(0.08)).toBe("+8pt");
    expect(formatPt(-0.031)).toBe("-3pt");
    expect(formatPt(0.004)).toBe("0pt");
    expect(formatPt(null)).toBe("-");
  });

  it("途中の月の見出し", () => {
    expect(monthHeader(CHANGES.months[1]!)).toBe("2026-11(途中: 11-27 まで)");
    expect(monthHeader(CHANGES.months[0]!)).toBe("2026-10");
  });

  it("実際の騰落率: 新しい月を左、最新の月の高い順、「その他」は一番下、最後に市場全体", () => {
    const t = changeTable(CHANGES, "median", "latest");
    expect(t.headers).toEqual(["業種", "2026-11(途中: 11-27 まで)", "2026-10"]);
    expect(t.rows.map((r) => r.label)).toEqual(["電気機器", "銀行業", "その他", "市場全体"]);
    const bank = t.rows[1]!;
    expect(bank.cells[1]).toMatchObject({ text: "+3.2% / 62%・35%", md: "+3.2% / 62%・35% (80銘柄)", few: false });
    // 上がった割合は赤の文字、下がった割合は青の文字
    expect(bank.cells[1]!.parts).toEqual([
      { text: "+3.2% / " },
      { text: "62%", cls: "r" },
      { text: "・" },
      { text: "35%", cls: "bl" },
    ]);
    // -5.0% は 3段階目(4〜6%)の青
    expect(bank.cells[0]!.bg).toBe("rgba(0, 85, 204, 0.14)");
    // 銘柄数が5未満は灰色
    expect(t.rows[2]!.cells[1]!.few).toBe(true);
    expect(t.rows[3]).toMatchObject({ label: "市場全体", total: true });
    // 業種コードの順
    expect(changeTable(CHANGES, "median", "code").rows.map((r) => r.label)).toEqual(["銀行業", "電気機器", "その他", "市場全体"]);
    // 値がない月は「-」
    expect(t.rows[0]!.cells.map((c) => c.text)).toEqual(["+4.0% / 70%・30%", "-"]);
  });

  it("実際の騰落率: 市場との差(市場全体の行は中央値のまま)", () => {
    const t = changeTable(CHANGES, "diff", "latest");
    expect(t.title).toContain("市場との差");
    expect(t.rows[1]!.cells.map((c) => c.text)).toEqual(["-6.0%", "+1.2%"]);
    expect(t.rows[3]!.cells[0]!.text).toBe("+1.0% / 50%・48%");
  });

  it("予測の的中率: 上乗せ / 的中・件数・銘柄数。上乗せの高い順、「その他」は一番下、最後に全業種の合計", () => {
    const t = accuracyTable(ACCURACY, "latest", 20);
    expect(t.title).toBe("予測の的中率(20日後(主)・上昇予測。上乗せ / 的中・件数・銘柄数。予測日の月)");
    expect(t.rows.map((r) => r.label)).toEqual(["電気機器", "銀行業", "その他", "全業種の合計"]);
    // 銘柄数が5未満は灰色(件数ではなく銘柄数で見る)。上乗せは大きく、残りは小さく
    expect(t.rows[0]!.cells[0]).toMatchObject({ text: "+8pt / 的中 60%・4件・3銘柄", few: true, bg: "rgba(0, 140, 60, 0.22)" });
    expect(t.rows[0]!.cells[0]!.parts!.map((p) => p.cls)).toEqual(["lift", "sub"]);
    expect(t.rows[1]!.cells[0]).toMatchObject({ text: "-4pt / 的中 43%・1,600件・80銘柄", few: false, bg: "rgba(230, 120, 0, 0.14)" });
    expect(t.rows[2]!.cells[0]!.few).toBe(false);
    expect(t.rows[3]!.cells[0]!.text).toBe("+2pt / 的中 52%・76,000件・3,800銘柄");
    expect(accuracyTable(ACCURACY, "code", 20).rows.map((r) => r.label)).toEqual(["銀行業", "電気機器", "その他", "全業種の合計"]);
    expect(accuracyTable({ ...ACCURACY, horizon: 5, direction: "down" }, "code", 20).title).toBe(
      "予測の的中率(5日後・下降予測。上乗せ / 的中・件数・銘柄数。予測日の月)",
    );
  });

  it("Markdown: 確認のお願い、条件と計算方法(説明文を含む)、3つの表", () => {
    const md = sectorTrendMarkdown(CHANGES, ACCURACY, "latest", 20, 0.5);
    expect(md.startsWith("# 株価予測システム「業種の騰落」の確認のお願い\n")).toBe(true);
    expect(md).toContain("これは株価予測システムの「業種の騰落」画面からコピーした表です。この Markdown だけで次を確認してください。");
    expect(md).toContain("2. 実際の騰落率と予測の上乗せの関係(業種が弱い月に上乗せが下がっているかなど)");
    expect(md).toContain("3. 本番の業種の判定(A1-10-4: 10営業日の業種の強さが -4% 未満の業種を買い候補から外す)と、買い候補の並べ方(B7)との関係で気になる点");
    expect(md).toContain("- 期間: 2026-10〜2026-11(月単位) / 予測日数: 20日後 / 絞り込み: 上昇予測 / 並び: 最新の月の値の高い順");
    expect(md).toContain("  - セルの見方: 「+8pt / 的中 72%・28件・3銘柄」");
    expect(md).toContain("    相場全体の上げ下げを除いた、モデルの腕前。プラスならモデルの予測が役立った");
    expect(md).toContain("  - ・騰落率 = 月の最終営業日の終値 ÷ 前の月の最終営業日の終値 − 1(株式分割などを調整した終値)");
    expect(md).toContain("| 業種 | 2026-11(途中: 11-27 まで) | 2026-10 |");
    expect(md).toContain("| 銀行業 | -5.0% / 20%・80% (80銘柄) | +3.2% / 62%・35% (80銘柄) |");
    expect(md).toContain("## 実際の騰落率(市場との差 = 業種の中央値 − 市場の中央値)");
    expect(md).toContain("| 全業種の合計 | +2pt / 的中 52%・76,000件・3,800銘柄 |");
    expect(md).not.toContain("予想");
    expect(md.endsWith("\n")).toBe(true);
  });
});
