import { joinLines, markdownTable, reviewRequest } from "./markdownCopy";

describe("Markdown でコピー(Claude で確認用)の共通の部分", () => {
  it("確認のお願い: 見出し、説明、番号付きの一覧", () => {
    expect(reviewRequest("精度の比較", ["A", "B"])).toEqual([
      "# 株価予測システム「精度の比較」の確認のお願い",
      "",
      "これは株価予測システムの「精度の比較」画面からコピーした表です。この Markdown だけで次を確認してください。",
      "",
      "1. A",
      "2. B",
    ]);
  });

  it("表: | と改行はそのまま出さない。行がなければ(なし)", () => {
    expect(markdownTable(["a", "b"], [["x|y", "1\n2"]])).toEqual(["| a | b |", "| --- | --- |", "| x\\|y | 1 2 |"]);
    expect(markdownTable(["a", "b"], []).at(-1)).toBe("| (なし) |  |");
    expect(joinLines(["a", "b"])).toBe("a\nb\n");
  });
});
