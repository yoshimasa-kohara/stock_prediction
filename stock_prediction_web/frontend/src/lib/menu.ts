// 上のメニューの画面(銘柄詳細はメニューに出さない)

export interface MenuItem {
  path: string;
  label: string;
}

export const MENU_ITEMS: MenuItem[] = [
  { path: "/", label: "トップ" },
  { path: "/candidates", label: "買い候補" },
  { path: "/candidates/results", label: "買い候補と実際の株価" },
  { path: "/search", label: "銘柄検索" },
  { path: "/rankings", label: "ランキング" },
  { path: "/sector-trend", label: "業種の騰落" },
  { path: "/holdings", label: "保有銘柄" },
  { path: "/watch-stocks", label: "検討中銘柄" },
  { path: "/accuracy", label: "的中率" },
  { path: "/accuracy/compare", label: "精度の比較" },
  { path: "/runs", label: "実行履歴" },
];
