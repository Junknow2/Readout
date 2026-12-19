# Readout デザインシステム仕様書 — Precision Editorial Audio

> **レイヤー位置づけ**: Layer 2（Readout 固有デザインシステム）  
> **上位規約（Layer 1）**: [jp-craft-ui](file:///C:/Users/Jun/Documents/Dev/.agents/skills/jp-craft-ui/SKILL.md)（全アプリ共通グランドルール）  
> **兄弟仕様**: [Forma/DESIGN.md](file:///C:/Users/Jun/Documents/Dev/Forma/DESIGN.md)（Precision Cyber / Tactical HUD ファミリー）  
> **対象バージョン**: Readout v16 UI 刷新（`readout-v16`）

---

## 1. 位置づけとコンセプト

### レイヤー構造

| レイヤー | 役割 | 制約 |
| :--- | :--- | :--- |
| **Layer 1: `jp-craft-ui`** | 全アプリ共通の品質ガード（日本語ゴシック固定、`serif` 禁止、WCAG AA ≥ 4.5:1、最小 11px、`tabular-nums`、絵文字アイコン排除、囲み枠 ≤ 2 層） | 例外なし |
| **Layer 2: `Readout/DESIGN.md`（本書）** | Forma の Precision Cyber 思想を継承しつつ、音声再生・長文確認・屋外タッチ操作に適した Readout 固有トークン・幾何学ディテール・ロゴ仕様 | Layer 1 に準拠 |
| **Layer 3: 本番実装** | `templates/index.html`、`static/css/style.css`、`static/js/app.js`、`static/icon.svg`、`static/sw.js`、`static/manifest.json` | 既存文言・PWA・音声再生ロジックを完全保持 |

### コンセプト：**Precision Editorial Audio**

Forma と同じ深い宇宙系ダークキャンバス（`#0B0F19`）、シャープ寄り角丸（`4〜6px`）、極薄 1px 構造線、高精度な線画 SVG アイコンを共有しつつ、**「長時間の記事確認・ランニング中の音声操作で目が疲れない、静かでコントラストの高い計器盤」**として設計する。

- **残すもの（Readout らしさ）**: 3 タブ構成（`再生キュー` / `Curator` / `追加 (URL/PDF)`）、屋外でも押しやすい大型タッチターゲット（特大再生/一時停止ボタン、`-10s` / `+30s`）、高視認性ステータス表示、既存の全 UI 文言・PWA オフライン・MediaSession 機能。
- **捨てるもの（旧 UI のノイズ要素）**: 蛍光イエロー（`#CCFF00`）の常時ネオン発光（`box-shadow: 0 0 25px ...`）、2 色グラデーションのシークバー/ボタン、`20px`〜`30px` のぼってりしたピル型角丸、絵文字アイコン、低コントラストなプレースホルダー（`#555566`）。

---

## 2. デザイントークン（CSS 変数）

```css
:root {
  /* === Typography (jp-craft-ui Layer 1 固定) === */
  --font-sans: "Inter", "Noto Sans JP", "BIZ UDPGothic", "Hiragino Sans",
    "Hiragino Kaku Gothic ProN", "Yu Gothic UI", "Meiryo", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", "SF Mono", "BIZ UDGothic", monospace;

  /* === Surfaces (Forma ファミリー共通階調) === */
  --ro-base: #0B0F19;          /* Deep Space Base: 主背景 */
  --ro-surface: #111827;       /* Surface: プレイヤー・ツールバー・ドロワー面 */
  --ro-card: #131C2E;          /* Card: キューカード・推薦カード・アクティブ面 */
  --ro-card-hover: #18233A;    /* Hover: 控えめな明度上昇 */
  --ro-inset: #0E1525;         /* Inset: 入力欄・スコアボックス・セグメント背景 */
  --ro-cobalt: #1E3A8A;        /* Deep Cobalt: 構造ライン・選択帯 */
  --ro-cobalt-line: rgba(30, 58, 138, 0.72);
  --ro-cobalt-tint: rgba(30, 58, 138, 0.22);

  /* === Borders (シャープな 1px 構造線) === */
  --ro-border-subtle: rgba(138, 155, 179, 0.16);
  --ro-border-default: rgba(138, 155, 179, 0.28);
  --ro-border-strong: rgba(56, 189, 248, 0.50);

  /* === Text (WCAG AA 4.5:1 以上を厳守) === */
  --ro-text-primary: #F1F5F9;  /* 主見出し・タイトル */
  --ro-text-editorial: #CBD5E1;/* 長文抜粋・推薦理由・サマリー */
  --ro-text-secondary: #A8B8CE;/* 非アクティブナビ・補足説明 */
  --ro-text-muted: #8A9BB3;    /* メタ情報・日付・時刻・プレースホルダー */

  /* === High-Saturation Accents (小面積・意味専用) === */
  --ro-cyan: #38BDF8;          /* Tactical Cyan: 再生中・シークバー・主アクセント・フォーカス */
  --ro-cyan-tint: rgba(56, 189, 248, 0.11);
  --ro-lime: #A3E635;          /* Telemetry Lime: 再生完了・ONLINE・準備完了・オフライン済 */
  --ro-lime-tint: rgba(163, 230, 53, 0.11);
  --ro-orange: #F97316;        /* Signal Orange: 新着・注意・生成失敗・重要シグナル */
  --ro-orange-tint: rgba(249, 115, 22, 0.12);
  --ro-rose: #FB7185;          /* Danger / Delete: 削除ホバー・OFFLINE・不採用 */
  --ro-rose-tint: rgba(251, 113, 133, 0.12);
  --ro-pink: #F472B6;          /* Category: Wild Card / PDF 識別 */
  --ro-purple: #C084FC;        /* Category: Connections / VOICEPEAK 識別 */

  /* === Geometry (シャープ寄り) === */
  --ro-radius-xs: 2px;         /* 極小シグナル灯 */
  --ro-radius-sm: 4px;         /* ボタン・入力・バッジ・通常カード */
  --ro-radius-md: 6px;         /* プレイヤー・ツールバー・ドロワー・モーダル */

  /* === Elevation (浮遊要素のみ影) === */
  --ro-shadow-float: 0 14px 36px rgba(2, 6, 15, 0.72);
}
```

---

## 3. カラーパレット役割とコントラスト検証

### アクセント役割分担（全面塗り禁止・小面積適用）

| トークン / HEX | 名称 | 主な役割 |
| :--- | :--- | :--- |
| `#38BDF8` | Tactical Cyan | **主アクセント**：再生中状態、シークバー進行、アクティブタブ下線、L 字照準ブラケット、フォーカス枠、AivisSpeech バッジ |
| `#A3E635` | Telemetry Lime | **完了・稼働状態**：`ONLINE`、音声準備完了、オフラインキャッシュ済、Core 推薦識別、Matrix 送信済 |
| `#F97316` | Signal Orange | **重要・注意シグナル**：警告バナー、生成失敗・要確認、期限切れ、重要通知 |
| `#FB7185` | Alert Rose | **破壊的操作・オフライン**：`OFFLINE`、削除ボタンホバー、Research Log 除外 |
| `#F472B6` / `#C084FC` | Track Category | Curator 枠識別（`Wild Card` / `Connections`）および `PDF` / `VOICEPEAK` の控えめなティントバッジ |

> **主ボタン（特大再生/一時停止ボタン）の例外設計**: 屋外ランニング中の瞬時視認性・誤操作防止を最優先し、中央の再生/一時停止ボタンのみ `#38BDF8` のソリッド面＋`#0B0F19` アイコン（コントラスト `8.94:1`、常時グローなし・押下時の明度変化のみ）を許可する。

### WCAG 2.1 コントラスト実測値（通常テキスト基準 4.5:1）

| 文字色 | `#0B0F19` 上 | `#111827` 上 | `#131C2E` 上 | `#1E3A8A` 上 | 判定 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `#F1F5F9` | 17.48 : 1 | 16.19 : 1 | 15.54 : 1 | 9.45 : 1 | 全背景 AAA |
| `#CBD5E1` | 12.90 : 1 | 11.95 : 1 | 11.47 : 1 | 6.98 : 1 | 全背景 AAA/AA |
| `#A8B8CE` | 9.50 : 1 | 8.80 : 1 | 8.44 : 1 | 5.14 : 1 | 全背景 AA |
| `#8A9BB3` | 6.77 : 1 | 6.27 : 1 | 6.02 : 1 | 3.66 : 1 | 基調 3 面 AA（`#1E3A8A` 上は不可） |
| `#38BDF8` | 8.94 : 1 | 8.28 : 1 | 7.95 : 1 | 4.84 : 1 | 全背景 AA |
| `#A3E635` | 12.70 : 1 | 11.77 : 1 | 11.29 : 1 | 6.87 : 1 | 全背景 AA |
| `#F97316` | 6.83 : 1 | 6.33 : 1 | 6.07 : 1 | 3.70 : 1 | 基調 3 面 AA |
| `#FB7185` | 7.12 : 1 | 6.59 : 1 | 6.33 : 1 | 3.85 : 1 | 基調 3 面 AA |
| `#F472B6` | 7.23 : 1 | 6.70 : 1 | 6.43 : 1 | 3.91 : 1 | 基調 3 面 AA |
| `#C084FC` | 7.25 : 1 | 6.71 : 1 | 6.44 : 1 | 3.92 : 1 | 基調 3 面 AA |
| `#0B0F19` on `#38BDF8` | — | — | — | — | **8.94 : 1（AAA）** |
| `#0B0F19` on `#A3E635` | — | — | — | — | **12.70 : 1（AAA）** |
| `#0B0F19` on `#F97316` | — | — | — | — | **6.83 : 1（AA）** |

---

## 4. 日本語タイポグラフィ規律

- **ゴシック固定**: `--font-sans` の最終フォールバックは必ず `sans-serif`。明朝体（`serif`）は全面禁止。
- **サイズ基準**:
  - プレイヤー曲名・主要見出し: `1.18〜1.25rem`（`19〜20px`）
  - カード見出し: `0.98〜1.05rem`（`15.5〜17px`）
  - 長文サマリー・推薦理由・説明文: `13.5〜14px`（行間 **`1.7〜1.75`** で疲労を軽減）
  - ボタン・タブ・メタ: `12〜13px`
  - バッジ・時刻・スコア・シークラベル: **最小 `11px`**（`0.65rem` / `0.68rem` 等の `11px` 未満を廃止）
- **字間（`letter-spacing`）**: 日本語要素は `0〜0.02em`。大文字英字タグ（`ONLINE`, `NOW PLAYING`, `[AUDIO]`）のみ `0.04〜0.06em` を許容。
- **数値の等幅化（`tabular-nums`）**: 再生時間、総尺、件数、`1.0x` 速度、`-10s` / `+30s`、進捗パーセンテージ、7 軸スコア、日付セレクタ、Research Log 統計値に必ず適用。

---

## 5. Precision Cyber 幾何学ディテール

1. **マイクログリッド背景**: `#0B0F19` 上に `24px` ピッチ、`rgba(138, 155, 179, 0.045)` の極薄ライングリッドを敷く。放射オーブ発光は廃止。
2. **選択的 L 字照準ブラケット（`.reticle`）**: 一辺 `7px`・線幅 `1px`。**全カードへの常時付与は禁止**し、視線アンカー（メインプレイヤー、再生中カード、PDF ドロップゾーン、モーダル）に限定する。
3. **左端アクセントバー**: アクティブ再生トラック（`3px solid #38BDF8`）、処理中トラック（`3px solid #38BDF8` 破線または控えめなティント）、推薦理由ボックス（`3px solid #38BDF8`）、Curator カード（枠別 `2px` 左バー）。
4. **囲み枠 ≤ 2 層**: `.add-section-card` や `.curator-card` 内のグループ（URL 入力枠、スコアボックス、フィードバック欄）は過剰な多重枠を避け、`1px` の水平ディバイダーまたは控えめな背景面差で整理する。
5. **精密線画 SVG アイコン**: 絵文字アイコンを廃止し、`14px`（大アイコンは `16〜24px`）・`fill="none"`・`stroke="currentColor"`・`stroke-width="1.5"`・`stroke-linecap="square"`・`stroke-linejoin="miter"` で統一する。

---

## 6. カスタム SVG ロゴ — **Signal Bookmark**

Forma のロゴ案 A（Geometric Prism）と兄弟感を持たせた幾何学マーク＋面取り `READOUT` タイポ＋`[AUDIO]` 等幅タグ。

- **`static/icon.svg`（`128×128` アプリアイコン / Favicon）**:
  - 外枠: `#0B0F19` 塗り＋`#1E3A8A` `2.5px` 枠＋四隅 `#38BDF8` マイクロ照準（Forma と共通）。
  - シンボル: シャープな面取りブックマーク輪郭（`#131C2E` ベース＋左面 `#1E3A8A` ティント＋`#38BDF8` 外周線）の内側に、3 本の垂直イコライザー/音波バー（左右 `#38BDF8`、中央 `#F1F5F9`＋上端 `#A3E635` シグナルドット）。
- **ヘッダー横組みロックアップ（`196×24` インライン SVG）**:
  - 左: `22×22` Signal Bookmark シンボル
  - 中央: 面取り幾何学パスによる `READOUT` ワードマーク（`#F1F5F9`）
  - 右: `[AUDIO]` 等幅タグ（`#38BDF8`, `11px`）
  - アクセシビリティ用テキスト `Readout` を `aria-label` / `.sr-only` で保持。

---

## 7. コンポーネント別適用方針

| コンポーネント | 方針 |
| :--- | :--- |
| **Header** | 1px 下線（`--ro-cobalt-line`）、横組み SVG ロゴ、`4px` シャープ操作ボタン、`ONLINE`（`#A3E635` 6px ドット＋`#A3E635` 文字、ピル禁止・`4px` 角丸） |
| **View Tabs（3 タブ）** | `#111827` トラック＋`1px` 境界＋`6px` 角丸。アクティブタブは `#131C2E` 面＋下端 `2px solid #38BDF8`（発光なし）。タブアイコンは `1.5px` 線画 SVG |
| **Player Card** | `.reticle` アンカー＋`#111827` 面＋`1px solid --ro-cobalt-line`＋`6px` 角丸。シークバーはフラット `#38BDF8` 単色（グラデ廃止）、再生時間 `tabular-nums`。中央再生ボタンは `76〜80px` 円形ソリッド `#38BDF8`＋`#0B0F19`（手袋・ランニング操作性維持、発光なし） |
| **Queue Cards** | `#131C2E` 面、`4px` 角丸、`1px` 境界。再生中は左端 `3px solid #38BDF8`＋`.reticle`。サマリー行間 `1.65〜1.7`。絵文字をすべて `1.5px` 線画 SVG 化 |
| **Curator Cards** | 囲み枠最大 2 層（スコアボックスは inset 面＋1px 区切り線）。推薦理由ボックスは左端 `3px solid #38BDF8`＋行間 `1.7`。バッジは `4px` 角丸・最小 `11px`・等幅数値 |
| **Add Tab / Dropzone** | PDF ドロップゾーンは `#0E1525` 面＋`1px dashed var(--ro-border-default)`＋`.reticle`。ドラッグオーバー時は `#38BDF8` 枠＋薄いティント（強い発光なし） |
| **Bookmarklet Modal** | `#111827` 面、`6px` 角丸、`.reticle`、`--ro-shadow-float`（浮遊面のみ影） |
| **Toast** | `#111827` 面、`1px solid #38BDF8`、`4px` 角丸、`--ro-shadow-float`（ピル廃止） |
