// 買い候補の種類(買い候補・買い候補(業種分散))の切り替え
import type { BatchSettings, CandidateKind } from "../api/types";
import type { TabItem } from "../components/Tabs";

/** URL の kind の値から、買い候補の種類を返す(sector 以外は買い候補) */
export function parseKind(value: string | null): CandidateKind {
  return value === "sector" ? "sector" : "top";
}

/** 切り替えのタブ */
export const KIND_TABS: TabItem<CandidateKind>[] = [
  { value: "top", label: "買い候補" },
  { value: "sector", label: "買い候補(業種分散)" },
];

/** 見出しに使う名前 */
export function kindLabel(kind: CandidateKind): string {
  return kind === "sector" ? "買い候補(業種分散)" : "買い候補";
}

/** 買い候補の中身の説明(例: 上位20銘柄 / 同じ33業種は3銘柄まで、上位30銘柄) */
export function kindDescription(kind: CandidateKind, batch: BatchSettings): string {
  return kind === "sector"
    ? `同じ33業種は${batch.sector_cap_per_sector}銘柄まで、上位${batch.buy_candidate_sector_count}銘柄`
    : `上位${batch.buy_candidate_count}銘柄`;
}

/** URL の検索条件に入れる kind(買い候補は省略する) */
export function kindParam(kind: CandidateKind): Record<string, string> {
  return kind === "sector" ? { kind } : {};
}

/**
 * 買い候補の並べ方の説明(2026-11-27 から方式B。評価の改善案 B7)。
 * 方式B でも、業種比の確率がない日(業種比用のモデルがない日と、方式B を入れる前の予測)は、市場比の確率が高い順に並べている
 */
export function rankingDescription(batch: BatchSettings): string {
  const filter = `上昇確率が${Math.round(batch.up_prob_threshold * 100)}%以上で見込みがプラスの銘柄の中で、主となる日数(${batch.main_horizon}日後、緑の見出し)の`;
  if (batch.ranking_method !== "B") return `${filter}市場比の確率が高い順。`;
  const rel = Math.round(batch.blend_weight_rel * 10);
  return (
    `${filter}市場比の確率と業種比の確率を、それぞれ候補の中の順位の割合にして${rel}:${10 - rel}で混ぜた点数が高い順` +
    "(業種比の確率がない日は、市場比の確率が高い順)。"
  );
}
