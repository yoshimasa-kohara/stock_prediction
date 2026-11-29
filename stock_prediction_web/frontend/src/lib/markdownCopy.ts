// 「Markdown でコピー(Claude で確認用)」の共通の部分(精度の比較、業種の騰落)。
// コピーした Markdown をそのまま Claude のチャットに貼ると確認の依頼になるように、先頭に「確認のお願い」を入れる

/** ボタンの名前 */
export const COPY_BUTTON_LABEL = "Markdown でコピー(Claude で確認用)";
/** ボタンの横に小さく出す説明 */
export const COPY_HINT = "コピーした内容をそのまま Claude のチャットに貼ると、確認の依頼になります(書き足さなくて構いません)";

/**
 * 先頭の「確認のお願い」(見出し、説明、確認してほしいことの番号付きの一覧)
 * @param screenName 画面名(例: 業種の騰落)
 * @param items 確認してほしいこと
 */
export function reviewRequest(screenName: string, items: string[]): string[] {
  return [
    `# 株価予測システム「${screenName}」の確認のお願い`,
    "",
    `これは株価予測システムの「${screenName}」画面からコピーした表です。この Markdown だけで次を確認してください。`,
    "",
    ...items.map((item, i) => `${i + 1}. ${item}`),
  ];
}

/** Markdown の表のセル(| と改行をそのまま出さない) */
export function mdCell(text: string): string {
  return text.replace(/\|/g, "\\|").replace(/\n/g, " ");
}

/** Markdown の表の行(見出し、区切り、行。行がなければ「(なし)」の行を1つ出す) */
export function markdownTable(headers: string[], rows: string[][]): string[] {
  const lines = [
    `| ${headers.map(mdCell).join(" | ")} |`,
    `| ${headers.map(() => "---").join(" | ")} |`,
    ...rows.map((r) => `| ${r.map(mdCell).join(" | ")} |`),
  ];
  if (rows.length === 0) lines.push(`| ${headers.map((_, i) => (i === 0 ? "(なし)" : "")).join(" | ")} |`);
  return lines;
}

/** 行を改行でつなぎ、最後に改行を付ける */
export function joinLines(lines: string[]): string {
  return `${lines.join("\n")}\n`;
}
