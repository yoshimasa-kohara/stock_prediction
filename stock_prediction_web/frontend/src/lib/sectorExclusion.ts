// 業種の除外(評価の改善案 A1-10-4)の2行の文言。メール(core/sector_strength.py)と同じ
import type { BatchSettings, ExcludedSector } from "../api/types";
import { formatPercent } from "./format";

/** 1行目(例: 本日除外の業種: 非鉄金属 -11.6%、銀行業 -7.4%)。除外がない日は「なし」 */
export function excludedLine(sectors: ExcludedSector[]): string {
  const items = sectors.map((s) => `${s.name} ${formatPercent(s.strength)}`).join("、");
  return `本日除外の業種: ${items || "なし"}`;
}

/** 2行目(日数とボーダーはバッチの const.py の値) */
export function exclusionNote(batch: BatchSettings): string {
  return (
    `※業種の強さ = 業種の銘柄の直近${batch.sector_exclude_days}営業日の騰落率(市場比)の中央値。` +
    `${formatPercent(batch.sector_exclude_threshold)} 未満の業種の銘柄は、買い候補・業種分散に出しません`
  );
}
