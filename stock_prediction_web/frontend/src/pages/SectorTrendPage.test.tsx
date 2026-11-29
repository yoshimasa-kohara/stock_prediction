import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";

import { SECTOR_TREND_ACCURACY, SECTOR_TREND_CHANGES } from "../test/apiData";
import { renderApp, urlsOf } from "../test/renderApp";

function handler(p: string, q: URLSearchParams) {
  if (p === "/api/sector-trend/changes") return { body: SECTOR_TREND_CHANGES };
  if (p === "/api/sector-trend/accuracy") {
    return {
      body: { ...SECTOR_TREND_ACCURACY, horizon: Number(q.get("horizon")), direction: q.get("direction") ?? "up" },
    };
  }
  return undefined;
}

const CHANGE_TABLE = "実際の騰落率(中央値 / 上がった割合・下がった割合)";
const ACCURACY_TABLE = (cond: string) => `予測の的中率(${cond}。上乗せ / 的中・件数・銘柄数。予測日の月)`;

/** 文字(色を変える部分に分かれていてもよい)が一致する表のセル */
function cellOf(text: string): HTMLElement {
  return screen.getByText((_, el) => el?.tagName === "TD" && el.textContent === text);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("業種の騰落", () => {
  it("実際の騰落率: 新しい月を左、最新の月の高い順、最後に市場全体。業種名の列は左に固定", async () => {
    renderApp("/sector-trend", handler);
    const table = within(await screen.findByRole("table", { name: CHANGE_TABLE }));
    expect(document.title).toBe("株価予測-業種の騰落");
    expect(screen.getByRole("heading", { name: "業種の騰落" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "実際の騰落率" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("開始月")).toHaveValue("2026-10");
    expect(screen.getByLabelText("終了月")).toHaveValue("2026-11");
    expect(table.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["業種", "2026-11(途中: 11-27 まで)", "2026-10"]);
    const rows = table.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.firstChild?.textContent)).toEqual(["電気機器", "銀行業", "その他", "市場全体"]);
    expect(table.getByRole("columnheader", { name: "業種" })).toHaveClass("fix");
    expect(table.getByText("電気機器")).toHaveClass("fix");
    // 色は背景(赤・青)で、太字は使わない。上がった割合は赤の文字、下がった割合は青の文字。銘柄数が5未満のセルは灰色
    const bank = cellOf("+3.2% / 62%・35%");
    expect(bank.getAttribute("style")).toContain("rgba(204, 0, 0");
    expect(bank).not.toHaveClass("up");
    expect(within(bank).getByText("62%")).toHaveClass("r");
    expect(within(bank).getByText("35%")).toHaveClass("bl");
    expect(cellOf("+20.0% / 100%・0%")).toHaveClass("few");
    // 説明文(常に出す)と色の見本は、表示の切り替えの上
    const note = screen.getByLabelText("実際の騰落率の説明");
    expect(note).toHaveTextContent("セルの見方: 「+3.2% / 62%・35%」= 業種の騰落率の中央値");
    expect(note).toHaveTextContent("灰色の文字: 銘柄が5未満で、値がぶれやすい");
    expect(within(note).getByLabelText("色の見本")).toHaveTextContent("+8%以上");
    expect(note.compareDocumentPosition(screen.getByRole("tablist", { name: "表示" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("表示を「市場との差」、並びを「業種コードの順」に切り替える", async () => {
    const user = userEvent.setup();
    renderApp("/sector-trend", handler);
    await screen.findByRole("table", { name: CHANGE_TABLE });
    await user.click(screen.getByRole("tab", { name: "市場との差" }));
    const table = within(screen.getByRole("table", { name: /市場との差/ }));
    expect(table.getByText("-6.0%")).toBeInTheDocument();
    // 色の見本は 1% 刻み
    expect(screen.getByLabelText("色の見本")).toHaveTextContent("+4%以上");
    await user.click(screen.getByRole("tab", { name: "業種コードの順" }));
    const rows = table.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.firstChild?.textContent)).toEqual(["銀行業", "電気機器", "その他", "市場全体"]);
  });

  it("予測の的中率: 予測日数(初期値は主の20日)と絞り込み(初期値は上昇予測)で読み直す", async () => {
    const user = userEvent.setup();
    const calls = renderApp("/sector-trend", handler);
    await screen.findByRole("table", { name: CHANGE_TABLE });
    await user.click(screen.getByRole("tab", { name: "予測の的中率" }));
    const table = within(await screen.findByRole("table", { name: ACCURACY_TABLE("20日後(主)・上昇予測") }));
    // 絞り込みは上昇予測・下降予測の2つ
    const dirTabs = screen.getByRole("tablist", { name: "絞り込み" });
    expect(within(dirTabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["上昇予測", "下降予測"]);
    expect(within(dirTabs).getByRole("tab", { name: "上昇予測" })).toHaveAttribute("aria-selected", "true");
    // 上乗せの高い順。「その他」は一番下。銘柄数が5未満は灰色。上乗せを大きく
    const rows = table.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.firstChild?.textContent)).toEqual(["電気機器", "銀行業", "その他", "全業種の合計"]);
    const elec = cellOf("+8pt / 的中 60%・4件・3銘柄");
    expect(elec).toHaveClass("few");
    expect(within(elec).getByText("+8pt")).toHaveClass("lift");
    expect(elec.getAttribute("style")).toContain("rgba(0, 140, 60");
    // 説明文と色の見本は、予測日数・絞り込みの切り替えの上
    const note = screen.getByLabelText("予測の的中率の説明");
    expect(note).toHaveTextContent("・上乗せ = 的中 − 予測を見ずに当たる割合");
    expect(note).toHaveTextContent("相場全体の上げ下げを除いた、モデルの腕前");
    expect(within(note).getByLabelText("色の見本")).toHaveTextContent("+8pt以上");
    expect(note.compareDocumentPosition(screen.getByRole("tablist", { name: "予測日数" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(urlsOf(calls, "/api/sector-trend/accuracy")[0]).toBe("/api/sector-trend/accuracy?horizon=20&direction=up");
    await user.click(screen.getByRole("tab", { name: "5日後" }));
    await user.click(screen.getByRole("tab", { name: "下降予測" }));
    await waitFor(() =>
      expect(urlsOf(calls, "/api/sector-trend/accuracy").at(-1)).toBe("/api/sector-trend/accuracy?horizon=5&direction=down"),
    );
    expect(await screen.findByRole("table", { name: ACCURACY_TABLE("5日後・下降予測") })).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/予想/);
  });

  it("期間を変えると、両方の API を読み直す", async () => {
    const calls = renderApp("/sector-trend", handler);
    await screen.findByRole("table", { name: CHANGE_TABLE });
    expect(urlsOf(calls, "/api/sector-trend/changes")[0]).toBe("/api/sector-trend/changes");
    fireEvent.change(screen.getByLabelText("開始月"), { target: { value: "2026-01" } });
    await waitFor(() => expect(urlsOf(calls, "/api/sector-trend/changes").at(-1)).toBe("/api/sector-trend/changes?from=2026-01"));
    expect(urlsOf(calls, "/api/sector-trend/accuracy").at(-1)).toContain("from=2026-01");
  });

  it("「Markdown でコピー(Claude で確認用)」で、確認のお願いと両方のタブの表をコピーする", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal("isSecureContext", true);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderApp("/sector-trend", handler);
    await screen.findByRole("table", { name: CHANGE_TABLE });
    expect(screen.getByText(/そのまま Claude のチャットに貼ると、確認の依頼になります/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Markdown でコピー(Claude で確認用)" }));
    expect(await screen.findByText("コピーしました")).toBeInTheDocument();
    const text = (writeText.mock.calls[0] as unknown as [string])[0];
    expect(text.startsWith("# 株価予測システム「業種の騰落」の確認のお願い\n")).toBe(true);
    expect(text).toContain("## 実際の騰落率(中央値 / 上がった割合・下がった割合)");
    expect(text).toContain(`## ${ACCURACY_TABLE("20日後(主)・上昇予測")}`);
  });

  it("コピーできなければ Markdown を枠に出し、条件を変えると消す", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("isSecureContext", false);
    document.execCommand = vi.fn(() => false);
    renderApp("/sector-trend", handler);
    await screen.findByRole("table", { name: CHANGE_TABLE });
    await user.click(screen.getByRole("button", { name: "Markdown でコピー(Claude で確認用)" }));
    expect((await screen.findByRole("textbox", { name: "コピーする Markdown" }) as HTMLTextAreaElement).value).toContain("業種の騰落");
    await user.click(screen.getByRole("tab", { name: "業種コードの順" }));
    expect(screen.queryByRole("textbox", { name: "コピーする Markdown" })).not.toBeInTheDocument();
  });

  it("データがない・API のエラーを出す", async () => {
    renderApp("/sector-trend", (p) =>
      p === "/api/sector-trend/changes"
        ? { status: 400, body: { detail: "期間は 60 か月以内で指定してください" } }
        : { body: { ...SECTOR_TREND_ACCURACY, months: [], sectors: [], total: {} } },
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("期間は 60 か月以内で指定してください");
    expect(screen.getByRole("button", { name: "Markdown でコピー(Claude で確認用)" })).toBeDisabled();
  });
});
