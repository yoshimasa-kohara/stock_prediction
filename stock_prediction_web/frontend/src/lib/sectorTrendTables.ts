// 業種の騰落(業種 × 月の、実際の騰落率と予測の的中率)の表の中身。
// 画面の表と、コピーする Markdown の両方をここから作る(画面と同じ内容をコピーするため)
import type {
  SectorAccuracyTrendResponse,
  SectorChangeCell,
  SectorChangesResponse,
  SectorHitCell,
  SectorTrendMonth,
} from "../api/types";
import { formatInteger, formatPercent, formatSignedPercent } from "./format";
import { joinLines, markdownTable, reviewRequest } from "./markdownCopy";

/** 実際の騰落率の表示(中央値か、市場との差) */
export type ChangeView = "median" | "diff";
/** 並び(最新の月の値の高い順か、業種コードの順) */
export type SortKey = "latest" | "code";
/** 予測の的中率の絞り込み */
export type Direction = "up" | "down";

export const DIRECTION_LABELS: Record<Direction, string> = { up: "上昇予測", down: "下降予測" };
export const SORT_LABELS: Record<SortKey, string> = { latest: "最新の月の値の高い順", code: "業種コードの順" };
export const VIEW_LABELS: Record<ChangeView, string> = { median: "中央値", diff: "市場との差" };

/** 33業種の「その他」の業種コード(並び順に関係なく、一番下(合計・市場全体の行の直前)に置く) */
export const OTHER_SECTOR_CODE = "9999";

/** 色の段階(5段階)。step は1段の幅(値の単位。0.02 = 2%・2pt)、unit は凡例の単位 */
export interface HeatScale {
  step: number;
  unit: "%" | "pt";
  /** プラス・マイナスの色(RGB) */
  plus: string;
  minus: string;
  /** 凡例の名前 */
  plusLabel: string;
  minusLabel: string;
}

const RED = "204, 0, 0";
const BLUE = "0, 85, 204";
const GREEN = "0, 140, 60";
const ORANGE = "230, 120, 0";
/** 中央値: 2% 刻み。市場との差: 1% 刻み(赤 = 上がった、青 = 下がった) */
export const SCALE_MEDIAN: HeatScale = { step: 0.02, unit: "%", plus: RED, minus: BLUE, plusLabel: "上がった", minusLabel: "下がった" };
export const SCALE_DIFF: HeatScale = { step: 0.01, unit: "%", plus: RED, minus: BLUE, plusLabel: "上がった", minusLabel: "下がった" };
/** 上乗せ: 2pt 刻み(緑 = プラス、橙 = マイナス) */
export const SCALE_LIFT: HeatScale = { step: 0.02, unit: "pt", plus: GREEN, minus: ORANGE, plusLabel: "プラス", minusLabel: "マイナス" };
/** 段階の数と、各段階の不透明度(一番濃くても、中の赤・青の文字が読める薄さ) */
export const HEAT_LEVELS = 5;
const LEVEL_ALPHAS = [0.06, 0.1, 0.14, 0.18, 0.22];

/** 値の段階(1〜5。0 と値がないときは 0) */
export function heatLevel(value: number | null, step: number): number {
  if (value === null || value === 0) return 0;
  // 割り算の誤差で境目の値(例: 0.08 / 0.02)が下の段階にならないよう、少し足す
  return Math.min(Math.floor(Math.abs(value) / step + 1e-9) + 1, HEAT_LEVELS);
}

/** 段階の背景の色 */
export function levelColor(rgb: string, level: number): string {
  return `rgba(${rgb}, ${LEVEL_ALPHAS[level - 1]!.toFixed(2)})`;
}

/** 値から背景の色を決める(0・値がなければ色を付けない) */
export function heatColor(value: number | null, scale: HeatScale): string | undefined {
  const level = heatLevel(value, scale.step);
  if (level === 0 || value === null) return undefined;
  return levelColor(value > 0 ? scale.plus : scale.minus, level);
}

/** 凡例の1段階(例: 「+2〜4%」「+8%以上」) */
export function legendLabel(scale: HeatScale, level: number, sign: 1 | -1): string {
  const k = Math.round(scale.step * 100);
  const s = sign > 0 ? "+" : "−";
  return level === HEAT_LEVELS
    ? `${s}${k * (level - 1)}${scale.unit}以上`
    : `${s}${k * (level - 1)}〜${k * level}${scale.unit}`;
}

/** セルの中の文字の一部(cls は文字の色・大きさのクラス) */
export interface CellPart {
  text: string;
  cls?: string;
}

/** 表の1つのセル */
export interface TrendCell {
  /** 画面に出す文字(parts をつないだもの) */
  text: string;
  /** 画面で色・大きさを変える部分(なければ text をそのまま出す) */
  parts?: CellPart[];
  /** Markdown に出す文字(銘柄数・件数を付ける) */
  md: string;
  /** 背景の色(5段階。値が大きいほど濃い) */
  bg?: string;
  /** 銘柄数が少ない(灰色の文字) */
  few: boolean;
}

/** 表の1行(total は最後の行「市場全体」「全業種の合計」) */
export interface TrendRow {
  label: string;
  cells: TrendCell[];
  total?: boolean;
}

export interface TrendTable {
  title: string;
  headers: string[];
  rows: TrendRow[];
}

/** 割合を整数の % にする(例: 0.62 → "62%") */
function pct0(rate: number | null): string {
  return rate === null ? "-" : `${Math.round(rate * 100)}%`;
}

/** 差をポイントの整数にする(例: 0.08 → "+8pt"、-0.031 → "-3pt") */
export function formatPt(value: number | null): string {
  if (value === null) return "-";
  const v = Math.round(value * 100);
  return `${v > 0 ? "+" : v < 0 ? "-" : ""}${Math.abs(v)}pt`;
}

/** 月の見出し(途中の月は「2026-11(途中: 11-27 まで)」) */
export function monthHeader(m: SectorTrendMonth): string {
  return m.partial ? `${m.month}(途中: ${m.end_date.slice(5)} まで)` : m.month;
}

const EMPTY: TrendCell = { text: "-", md: "-", few: false };

/** 実際の騰落率の1セル(上がった割合は赤の文字、下がった割合は青の文字) */
function changeCell(c: SectorChangeCell | undefined, view: ChangeView, minCount: number, isMarket: boolean): TrendCell {
  if (!c || c.count === 0) return EMPTY;
  const few = c.count < minCount;
  const n = `(${formatInteger(c.count)}銘柄)`;
  if (view === "diff" && !isMarket) {
    const text = formatSignedPercent(c.diff);
    return { text, md: `${text} ${n}`, bg: heatColor(c.diff, SCALE_DIFF), few };
  }
  const parts: CellPart[] = [
    { text: `${formatSignedPercent(c.median)} / ` },
    { text: pct0(c.up_rate), cls: "r" },
    { text: "・" },
    { text: pct0(c.down_rate), cls: "bl" },
  ];
  const text = parts.map((p) => p.text).join("");
  return { text, parts, md: `${text} ${n}`, bg: heatColor(c.median, SCALE_MEDIAN), few };
}

/** 並べ替え(値がない行は後ろ。同じ値・業種コードの順は業種コードの順。「その他」はいつも一番下) */
function sortRows<T extends { sector33_code: string }>(rows: T[], sort: SortKey, value: (r: T) => number | null): T[] {
  const byCode = [...rows].sort((a, b) => a.sector33_code.localeCompare(b.sector33_code));
  const sorted =
    sort === "code"
      ? byCode
      : byCode.sort((a, b) => {
          const va = value(a);
          const vb = value(b);
          if (va === null || vb === null) return (va === null ? 1 : 0) - (vb === null ? 1 : 0);
          return vb - va;
        });
  return [...sorted.filter((r) => r.sector33_code !== OTHER_SECTOR_CODE), ...sorted.filter((r) => r.sector33_code === OTHER_SECTOR_CODE)];
}

/** 実際の騰落率の表(行 = 業種、列 = 月(新しい月を左)。最後の行は市場全体) */
export function changeTable(data: SectorChangesResponse, view: ChangeView, sort: SortKey): TrendTable {
  const months = [...data.months].reverse();
  const latest = months[0]?.month;
  const sorted = sortRows(data.sectors, sort, (r) => {
    const c = latest === undefined ? undefined : r.cells[latest];
    return c ? (view === "diff" ? c.diff : c.median) : null;
  });
  const rows: TrendRow[] = sorted.map((s) => ({
    label: s.sector33,
    cells: months.map((m) => changeCell(s.cells[m.month], view, data.min_count, false)),
  }));
  rows.push({
    label: "市場全体",
    cells: months.map((m) => changeCell(data.market[m.month], view, data.min_count, true)),
    total: true,
  });
  const title =
    view === "diff" ? "実際の騰落率(市場との差 = 業種の中央値 − 市場の中央値)" : "実際の騰落率(中央値 / 上がった割合・下がった割合)";
  return { title, headers: ["業種", ...months.map(monthHeader)], rows };
}

/** 予測の的中率の1セル(「+8pt / 的中 72%・28件・3銘柄」。上乗せを大きく、残りを小さく) */
function hitCell(c: SectorHitCell | undefined, minCount: number): TrendCell {
  if (!c || c.count === 0) return EMPTY;
  const parts: CellPart[] = [
    { text: formatPt(c.lift), cls: "lift" },
    { text: ` / 的中 ${pct0(c.hit_rate)}・${formatInteger(c.count)}件・${formatInteger(c.codes)}銘柄`, cls: "sub" },
  ];
  const text = parts.map((p) => p.text).join("");
  return { text, parts, md: text, bg: heatColor(c.lift, SCALE_LIFT), few: c.codes < minCount };
}

/** 予測の的中率の表(行 = 業種、列 = 予測日の月(新しい月を左)。初期の並びは最新の月の上乗せの高い順。最後の行は全業種の合計) */
export function accuracyTable(data: SectorAccuracyTrendResponse, sort: SortKey, mainHorizon: number): TrendTable {
  const months = [...data.months].reverse();
  const latest = months[0];
  const sorted = sortRows(data.sectors, sort, (r) => (latest === undefined ? null : (r.cells[latest]?.lift ?? null)));
  const rows: TrendRow[] = sorted.map((s) => ({
    label: s.sector33,
    cells: months.map((m) => hitCell(s.cells[m], data.min_count)),
  }));
  rows.push({ label: "全業種の合計", cells: months.map((m) => hitCell(data.total[m], data.min_count)), total: true });
  const main = data.horizon === mainHorizon ? "(主)" : "";
  const direction = DIRECTION_LABELS[data.direction as Direction] ?? data.direction;
  return {
    title: `予測の的中率(${data.horizon}日後${main}・${direction}。上乗せ / 的中・件数・銘柄数。予測日の月)`,
    headers: ["業種", ...months],
    rows,
  };
}

/** 説明文(画面のタブの中に常に出し、Markdown の条件にも入れる)。sub は字下げした続きの行 */
export interface NoteLine {
  text: string;
  sub?: string;
}

/** 実際の騰落率の説明文 */
export const CHANGE_NOTE: NoteLine[] = [
  { text: "セルの見方: 「+3.2% / 62%・35%」= 業種の騰落率の中央値 / 上がった銘柄の割合(赤)・下がった銘柄の割合(青)(残りは変わらず)" },
  { text: "・騰落率 = 月の最終営業日の終値 ÷ 前の月の最終営業日の終値 − 1(株式分割などを調整した終値)" },
  { text: "・中央値 = その業種の銘柄の騰落率を並べた真ん中の値(一部の銘柄の大きな動きに引っ張られない)" },
  { text: "・「市場との差」= 業種の中央値 − 市場全体の中央値。市場全体の上げ下げを除いた、業種そのものの強さ" },
  { text: "・業種は今の33業種。途中の月は、書いてある日までの値" },
  { text: "色: 赤 = 上がった、青 = 下がった。濃いほど動きが大きい(中央値は ±8% 以上、市場との差は ±4% 以上で一番濃い)" },
  { text: "灰色の文字: 銘柄が5未満で、値がぶれやすい" },
];

/** 予測の的中率の説明文 */
export const ACCURACY_NOTE: NoteLine[] = [
  { text: "セルの見方: 「+8pt / 的中 72%・28件・3銘柄」" },
  { text: "・的中 = 予測が当たった割合(上昇予測は実際に上がった、下降予測は実際に上がらなかった(変わらずを含む))" },
  {
    text: "・上乗せ = 的中 − 予測を見ずに当たる割合(同じ業種・同じ月の全銘柄で、上がった割合または上がらなかった割合)",
    sub: "相場全体の上げ下げを除いた、モデルの腕前。プラスならモデルの予測が役立った",
  },
  { text: "・件数は予測した日ごとに数える(同じ銘柄を何度も数える)。銘柄数は重なりを除いた数" },
  { text: "・月 = 予測日の月。業種 = 予測した時点の33業種。最近の月は答え合わせ前で空になる" },
  { text: "色: 緑 = 上乗せがプラス、橙 = マイナス。濃いほど差が大きい(±8ポイント以上で一番濃い)" },
  { text: "灰色の文字: 銘柄数が5未満で、値がぶれやすい" },
];

/** 説明文を Markdown の行にする(続きの行は字下げする) */
function noteMarkdown(title: string, note: NoteLine[]): string[] {
  return [
    `- ${title}`,
    ...note.flatMap((l) => [`  - ${l.text}`, ...(l.sub ? [`    ${l.sub}`] : [])]),
  ];
}

/** 先頭の「確認のお願い」で、確認してほしいこと */
export const SECTOR_TREND_REVIEW_ITEMS: string[] = [
  "続けて強い・弱い業種と、その変わり目",
  "実際の騰落率と予測の上乗せの関係(業種が弱い月に上乗せが下がっているかなど)",
  "本番の業種の判定(A1-10-4: 10営業日の業種の強さが -4% 未満の業種を買い候補から外す)と、買い候補の並べ方(B7)との関係で気になる点",
  "業種の強さ(業種の中央値 − 市場の中央値)を特徴量に足す評価をする価値があるか",
  "件数が少なく判断に使えない所",
];

/** 条件と計算方法(Markdown の頭と、画面の説明に出す) */
export function conditionLines(
  changes: SectorChangesResponse,
  accuracy: SectorAccuracyTrendResponse,
  sort: SortKey,
  upProbThreshold: number,
): string[] {
  const direction = DIRECTION_LABELS[accuracy.direction as Direction] ?? accuracy.direction;
  const border = formatPercent(upProbThreshold);
  return [
    `期間: ${changes.from_month}〜${changes.to_month}(月単位) / 予測日数: ${accuracy.horizon}日後 / 絞り込み: ${direction} / 並び: ${SORT_LABELS[sort]}`,
    "実際の騰落率: 対象の市場(プライム・スタンダード・グロースなど)の銘柄。業種は今の33業種。株価は調整済み終値(株式分割を調整)。" +
      "月の最終営業日 = その月に株価がある最後の日。銘柄の月間騰落率 = 当月の最終営業日の終値 ÷ 前月の最終営業日の終値 − 1(どちらかの日に終値がない銘柄はその月は除く)。" +
      "業種ごとに騰落率の中央値、上がった銘柄の割合(> 0)、下がった割合(< 0)、銘柄数。市場全体は対象の全銘柄。市場との差 = 業種の中央値 − 市場の中央値。" +
      "月が終わっていない月は「途中」とし、何日までかを見出しに書く",
    `予測の的中率: 検証済みの予測。業種は予測した時点の33業種、月は予測日の月。上昇確率が ${border} 以上の予測は上昇予測、未満は下降予測。` +
      "的中 = 上昇予測で実際に上がった、または下降予測で上がらなかった(的中率の画面の業種別と同じ定義)。" +
      "予測を見ずに当たる割合 = 同じ業種・月・予測日数の検証済みの全ての予測のうち、実際に上がった割合(上昇予測)・上がらなかった割合(下降予測)。" +
      "上乗せ = 的中 − 予測を見ずに当たる割合(ポイント)。全業種の合計には、33業種がない予測も入る",
    `銘柄数が ${changes.min_count} 未満のセルは、値がぶれやすく判断に使いにくい(画面では灰色の文字)。業種「その他」は並び順に関係なく一番下`,
  ];
}

/** 1つの表の Markdown */
function tableMarkdown(table: TrendTable): string[] {
  return markdownTable(
    table.headers,
    table.rows.map((r) => [r.label, ...r.cells.map((c) => c.md)]),
  );
}

/** 両方のタブの表を Markdown にする(先頭に確認のお願いを入れ、Claude に貼って確認してもらうため) */
export function sectorTrendMarkdown(
  changes: SectorChangesResponse,
  accuracy: SectorAccuracyTrendResponse,
  sort: SortKey,
  mainHorizon: number,
  upProbThreshold: number,
): string {
  const lines: string[] = [
    ...reviewRequest("業種の騰落", SECTOR_TREND_REVIEW_ITEMS),
    "",
    "## 条件と計算方法",
    "",
    ...conditionLines(changes, accuracy, sort, upProbThreshold).map((l) => `- ${l}`),
    ...noteMarkdown("実際の騰落率の表の見方(画面の説明文)", CHANGE_NOTE),
    ...noteMarkdown("予測の的中率の表の見方(画面の説明文)", ACCURACY_NOTE),
  ];
  for (const table of [changeTable(changes, "median", sort), changeTable(changes, "diff", sort), accuracyTable(accuracy, sort, mainHorizon)]) {
    lines.push("", `## ${table.title}`, "", ...tableMarkdown(table));
  }
  return joinLines(lines);
}
