# 🏃 Readout (リードアウト)

マラソンや屋外ランニング中に「耳で聴いて知識をインプットする」ためのパーソナル音声ニュース・ポッドキャスト生成プラットフォーム。

Web上の記事（技術ブログ、note、海外テックニュース等）のURLや**PDFドキュメント（学術論文、技術レポート、調査資料等）**を入力・アップロードすると、本文抽出 ➜ **OpenAI `gpt-6-luna`（Web記事・Curator） / Gemini 3.8 Flash（マルチモーダルPDF解析）**による耳用リライト・翻訳 ➜ **ローカル音声合成「AivisSpeech」（話者: morioki・ノーマル / ID `497929760`、プリセット `speed=1.08 / intonation=1.0 / tempoDynamics=0.69 / pitch=-0.06`）**による自然でクリアなナレーション音声（192kbps MP3）を非同期自動生成（VOICEPEAK ➜ Edge-TTS の2段自動フォールバック対応）。屋外や直射日光下でも操作しやすい**高視認性PWA（Progressive Web App）**および**Pocket Casts等で購読できるプライベートPodcast RSSフィード**を提供します。

---

## 🚀 主な機能と特徴

1. **Gemini 3.8 Flash ネイティブ PDF 解析 ＆ 音声化 (`poc_pipeline.py`, `main.py`)**:
   - **ドラッグ＆ドロップ ＆ スマホファイル選択**: PWA画面の専用エリアへPDFファイルをドロップ、またはタップして端末内のPDFを選択するだけでワンステップ登録。
   - **PDF 直接URL対応 ＆ マジックバイト事前検証ガード (`validate_pdf_bytes`)**: `.pdf` で終わるURLや `application/pdf` のURLも `/api/queue` 経由で自動判別・直接ダウンロードしてパイプラインへ投入。ダウンロード直後および PDF 解析開始時に `%PDF-` マジックバイトを検証し、サイト側がボット対策・ログイン画面等の HTML や空データ・非 PDF レスポンスを返した場合は Gemini API を 1 回も呼ばずに即失敗とし、PDF アップロード機能からの登録を案内する分かりやすい日本語エラーを返却。
   - **Gemini 3.8 Flash マルチモーダルネイティブ解析（`thinking_budget=512` 上限付き）**: `google-genai` SDK の `types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")` を採用（`gemini-3.5-flash` / `3.5-flash-lite` 自動フォールバック対応）。外部OCRや重厚なPDF解析ライブラリ不要で、英語論文や複雑な2段組・数式・図表の文脈を直接高精度に理解しつつ思考トークン上限を制御。
   - **学術・技術資料用リライトプロンプト**:
     - 脚注（Footnotes）、ヘッダー、フッター、ページ番号、図表注釈、参考文献リスト（References / Bibliography）を【完全に無視・除外】。
     - ラジオ風挨拶を徹底排除し、「{タイトル}についての解説。」から即座に本題へ導入。
     - 2段組やページ跨ぎの文をシームレスに結合し、自然な日本語「です・ます調」のナレーション原稿として出力。
   - **AivisSpeech（morioki・ノーマル）高音質朗読**: 生成された原稿を140文字前後の文単位チャンクに分割し、ヘッドレス常駐の AivisSpeech-Engine (`127.0.0.1:10101`) で自然な日本語音声化 ➜ ffmpeg で 192kbps MP3 に結合（障害時は VOICEPEAK ➜ Edge-TTS へ自動フォールバック）。

2. **FastAPI バックエンド & 非同期パイプライン (`main.py`, `queue_manager.py`)**:
   - 内部ポート: `127.0.0.1:8002`
   - FastAPI BackgroundTasks による非同期音声生成（キュー投入後即レスポンス）。
   - キュー管理（`data/queue.json`）による状態永続化（`pending` ➜ `processing` ➜ `ready` ➜ `listened`）。
   - PDFアップロード: `POST /api/upload-pdf`（アップロードされたファイルは `data/pdfs/` へ保存、削除時に自動クリーンアップ）。
   - PDF配信: `GET /pdf/{id}.pdf` で原本PDFの確認・ダウンロードが可能。
   - 音声ストリーミング: `GET /audio/{filename}`（HTTP Range 206 Partial Content に対応し、シーク再生も滑らか）。
   - プライベート Podcast RSS: `GET /feed.xml`（Pocket Casts や Apple Podcasts で直接購読可能）。

3. **ランナー特化・完全オフライン対応 PWA (`templates/index.html`, `static/`)**:
   - **4 タブ構成（`Radar` 追加・内蔵 RSS リーダータブは廃止・Podcast `/feed.xml` は維持）**:
     - **`🎧 再生キュー`**: オーディオプレイヤー＋未読（デフォルト）/ 既読切替＋再生キュー一覧のみに特化し、再生操作に集中できる画面。
     - **`✨ Curator`**: 毎日の AI 厳選推薦 9 本と Research Log を閲覧・即キュー投入・フィードバック・Matrix Note 送信できる画面。
     - **`📡 Radar`**: 独自データ収集・発想＆生活者/消費財クライアント現場のデイリーレーダーを閲覧し、ダイジェスト音声 1 本の再生・キュー即追加・Matrix Note 送信ができる画面（`v18`）。
     - **`📥 追加 (URL/PDF)`**: PDF ファイルアップロード（ドラッグ＆ドロップ／スマホファイル選択）を主役に据え、Web 記事・PDF URL 直接入力およびブックマークレット案内を集約。追加完了後は自動で `🎧 再生キュー` タブへ遷移。
     - ※ 内蔵 RSS リーダータブは Curator への役割集約に伴い廃止（Pocket Casts 等向けプライベート Podcast 出力 `GET /feed.xml` は引き続き維持）。
   - **Precision Editorial Audio デザインシステム（`DESIGN.md` / v16）**: `jp-craft-ui`（日本語ゴシック固定・`serif` 禁止・WCAG AA 4.5:1+・最小 `11px`・`tabular-nums`・囲み枠 ≤ 2 層）および Forma の Precision Cyber 思想に基づく刷新。`#0B0F19` マイクログリッド背景、`#111827` / `#131C2E` 面、`#1E3A8A` コバルト構造線、シアン `#38BDF8`（再生中・シークバー・フォーカス）・ライム `#A3E635`（`ONLINE`・準備完了・オフライン済）・オレンジ `#F97316`（注意・失敗シグナル）の小面積アクセント、シャープ角丸（`4〜6px`）、選択的 L 字照準ブラケット、カスタム SVG ロゴ **Signal Bookmark**（ヘッダー横組み `READOUT [AUDIO]` ＆ `static/icon.svg` / `icon-192.png` / `icon-512.png`）、および全 UI 絵文字の `1.5px` 単色線画 SVG 統一を適用（既存 UI 文言は完全保持）。
   - **大型タッチUI**: 揺れや手袋着用時でも誤タップしない特大再生ボタン（高コントラスト `#38BDF8` ソリッド・常時グローなし）、10秒戻し（-10s）/ 30秒送り（+30s）ボタン。
   - **再生速度変更**: 1.0x / 1.25x / 1.5x / 2.0x をワンタップ切り替え。
   - **Service Worker (`sw.js`) による完全オフライン再生 ＆ バックグラウンド連続再生安定化（`readout-v19`）**:
     - 静的アセットキャッシュに加え、再生開始・トラック読込時に現在トラック＋次トラック最大 2 件を優先的に CacheStorage へ先読みキャッシュ（`CACHE_AUDIO` 重複排除対応）。
     - 地下鉄や電波圏外のランニングコースでもキャッシュから途切れず再生可能。
     - CacheStorage からの Range リクエスト（206 Partial Content、`blob.slice()` による低メモリ応答・末尾バイト範囲/クランプ対応・`206` レスポンスのキャッシュ汚染防止）ハンドリングを実装。`GET /sw.js` は `Cache-Control: no-cache` で配信し、`<audio>` は `preload="auto"` を設定。
     - 記事間チャイム（`static/audio/transition_chime.mp3`）はバックエンドで各番組 MP3 の冒頭へ焼き込む仕様のため、フロントエンドではフォアグラウンド／バックグラウンド問わず常に次トラックへ直接遷移し、二重鳴りおよび 2 段階 `audio.src` 差し替えによるバックグラウンド中断リスクを解消。
     - ロック画面連続再生時の「新記事 3 秒停止」対策として遷移ガードと遷移直後の一時停止自動復帰、`stalled` / `waiting` 停滞時やバックグラウンド切替直後の `audio.play()` 一時エラーに対する回数制限付き安全リカバリ、およびフォアグラウンド復帰時（`visibilitychange`）の UI・再生状態同期を実装。
   - **MediaSession API 完全連動**:
     - Android / Pixel のロック画面ウィジェット、通知コントロール、および骨伝導イヤホン（Shokz等）の物理ボタン（`play`, `pause`, `seekbackward`, `seekforward`, `previoustrack`, `nexttrack`, `seekto`）と同期。
     - `play` / `playing` / `pause` / `ended` に連動した `playbackState` 更新、および `loadedmetadata` / `durationchange` / `ratechange` / `seeked` / スロットル付き `timeupdate` による `setPositionState` 同期に対応。

4. **複数ページ・連載コラム記事の自動検出 ＆ 1本化マージ (`poc_pipeline.py`)**:
   - 日経BP、東洋経済、ダイヤモンド、ITmedia 等の複数ページ分割記事（`?P=2` や `<link rel="next">`、ページネーション）や連載コラム（`data-content-type="nextArticle"` 等）を自動検出。
   - 最大10ページまで安全に再帰・反復クロールし、同一ドメイン・同一パス整合性検証および無限ループ防止ガードを適用。
   - ページ間の重複タイトルやフッターノイズを自動除去し、`gpt-6-luna`（障害時は Gemini `3.5-flash-lite` / `3.5-flash` フォールバック、本文入力上限 80,000 文字 `MAX_REWRITE_CONTENT_CHARS` で長文論考にも対応）で1本の自然なポッドキャスト原稿としてリライト ➜ 1つの高品質音声（MP3）に統合生成。
   - PWAのキュー画面にも「全Nページ結合」バッジを自動表示。

5. **ローカル音声合成「AivisSpeech」（morioki・ノーマル）既定採用 ＆ 2段フォールバック・エンジン可視化 (`poc_pipeline.py`, `run_aivisspeech.ps1`)**:
   - **AivisSpeech-Engine ヘッドレス常駐（`127.0.0.1:10101`）**: `run_aivisspeech.ps1` により `AivisSpeech-Engine\run.exe` を `--host 127.0.0.1 --port 10101 --no-use_gpu --cpu_num_threads 2 --disable_sentry` で WMI 非表示起動（`run_server.ps1` からも自動連携）。環境変数（`TTS_ENGINE=aivisspeech`, `AIVISSPEECH_URL`, `AIVISSPEECH_SPEAKER_ID=497929760`, `AIVISSPEECH_SPEED_SCALE=1.08`, `AIVISSPEECH_INTONATION_SCALE=1.0`, `AIVISSPEECH_TEMPO_DYNAMICS_SCALE=0.69`, `AIVISSPEECH_PITCH_SCALE=-0.06`）でカスタマイズ可能。
   - **文脈読みの活用 ＆ チャンク合成**: AivisSpeech 送信時は `sanitize_script_for_tts()`（Markdown 記号除去・改行/空白正規化のみ）を適用し、VOICEPEAK 専用の `katakanize_english_for_voicepeak()` / `normalize_numbers_for_tts()` は適用せず AivisSpeech 本来の文脈読み（`AI` / `API` / `GDP` / `SaaS` 等の自然な英語・略語表記や「4月1日」「10分」「十分」等）を活用。文境界で 140 文字前後へ自動分割し、排他ロック `_AIVISSPEECH_LOCK` 下で `/audio_query` ➜ プリセット上書き ➜ `/synthesis` をチャンク単位リトライ付きで実行。
   - **VOICEPEAK（女性2）フォールバック用安定化・英字略語カタカナ化・漢数字/読み分け正規化**: VOICEPEAK へフォールバック（または `TTS_ENGINE=voicepeak` 指定）した際は、120 文字チャンク分割・クールダウン（0.4 秒）・リトライ（最大 3 回、1.5 秒→3 秒バックオフ）に加え、VOICEPEAK 専用の `katakanize_english_for_voicepeak()`（英字略語の安全ネットカタカナ変換）および `normalize_numbers_for_tts()` / `normalize_jubun_for_tts()`（「十分（じゅうぶん / じゅっぷん）」・分数「1/10・10分の1」の読み分けおよび年号・数値・連続漢数字・全角数字の漢数字正規化）を自動適用（画面表示用テキストは自然な英語表記・算用数字・漢字のまま保持）。
   - **記事公開日の冒頭読み上げ**: Web記事（`<meta>` / JSON-LD / `<time>`）、PDF（`CreationDate`）、Curator 記事から公開日（`published_at`）を自動抽出し、有効な日付がある場合はタイトル直後に「`{YYYY}年{M}月{D}日の記事です。`」（年月のみの場合は「`{YYYY}年{M}月の記事です。`」）を自動挿入（不明時は省略）。
   - **ffmpeg concat 192kbps エンコード ＆ 冒頭チャイム焼き込み**: 生成されたチャンク WAV 群を共通ヘルパー `_convert_wavs_to_mp3()`（ffmpeg concat demuxer）で無劣化・シームレスに結合し 192kbps MP3 として高速エンコード。さらに `generate_speech_async()` 内の共通ヘルパー `prepend_transition_chime_to_mp3()` により、`static/audio/transition_chime.mp3` ＋ 350ms 無音を本編音声のサンプルレート・チャンネル構成に整合させて冒頭へデコード結合（全経路・全エンジン共通。チャイム欠損・結合エラー時は警告ログを出して本編のみで安全継続）。作業後の一時ファイルは自動安全消去。
   - **2段自動フォールバック ＆ 使用エンジンバッジ表示**: `AivisSpeech` ➜ `VOICEPEAK`（`Japanese Female 2`） ➜ `Edge-TTS`（`ja-JP-NanamiNeural`）の順で自動フォールバック。実際に使用したエンジン（`tts_engine`）を各アイテム・Curator パートへ記録し、UI 上にバッジ（`✨ AivisSpeech` / `🎙️ VOICEPEAK` / `🔊 Edge-TTS`）を表示。

6. **Personal Knowledge Curator（1〜6章集中：AI 記事発見・選定 ＆ 元記事忠実リライト ＆ 深夜事前音声化）(`curator_sources.py`, `curator_engine.py`, `usage_tracker.py`, `run_curator_daily.bat`)**:
   - **34 媒体 RSS 拡充・深掘り走査 ＆ 相対リンク自動解決 ＆ 厳格なハルシネーション/ペイウォール排除（Search Grounding デフォルト無効化で従量課金ゼロ化）**:
     - **優先 RSS 34 媒体（全件 HTTP 200・無料全文検証済み）**: Core 25 媒体（経営・戦略・実務: MIT Sloan Management Review、Harvard Business School Working Knowledge、LSE Business Review、Stanford Social Innovation Review、ProMarket、Harvard Law CorpGov、RIETI、One Useful Thing、Kellogg Insight、First Round Review、California Management Review (CMR Insights)、Commoncog／企業文化・組織開発: Charter (Charter Works)／マーケティング・調査: Ipsos、YouGov US、Pew Research Center、Marketing Dive、Gallup Workplace、Gallup Business、Think with Google、Forrester Blogs、Nielsen Norman Group／テック・AI 戦略: Benedict Evans、IEEE Spectrum、Publickey）、Discovery 6 媒体（Behavioral Scientist、The Conversation、NBER Working Papers、Noahpinion、Freakonomics、Visual Capitalist）、Wild Card 3 媒体（Our World in Data、Asterisk Magazine、Pudding.cool）。各フィード最大 25 件まで走査して既読・スキップ対象・求人/イベント告知等の非記事を除外し、相対パス `link` は `urllib.parse.urljoin` で絶対 URL へ自動正規化した上で未読の上位最大 4 件を取得。
     - **OpenAlex / J-STAGE 日替わりローテーション**: OpenAlex 18 クエリ・J-STAGE 15 クエリ（`pubyearfrom=2020` 指定、書評・学会報告・巻頭言・編集後記等の非論文を除外）を日替わりでローテーション巡回。
     - **検証上限 60 件（媒体別ラウンドロビン配分）＆ 30 日スキップリスト**: Python 側で最大 60 件（各トラック 20 件のバランス配分）を実アクセス・本文検証（404・ログイン壁・ペイウォール・本文不足 800 字未満を機械的に除外し Research Log へ記録）。優先 RSS 候補は `interleave_candidates_round_robin()` により媒体ごとにグループ化し、日付ベースで開始媒体をローテーションした上で 1 媒体 1 件目 ➜ 全媒体一周後に 2 件目…のラウンドロビン順へインターリーブすることで、Core 25 媒体・Discovery 6 媒体・Wild Card 3 媒体が毎日偏りなく検証枠へ回る設計。検証落ち・低スコア（`weighted_score < 2.2`）の URL は `history.json` に 30 日間記録して再取得を防止（`weighted_score >= 2.2` の良記事は除外せず、30 日超過エントリは自動クリーンアップ）。Google Search Grounding は検索クエリ課金防止のためデフォルト無効（`READOUT_ENABLE_SEARCH_GROUNDING=1` 指定時のみ有効化）。
   - **1〜6章集中（良い記事の発見・選定特化）＆ 3 独立探索 ＆ 7 軸加重評価（`gpt-6-luna` 採用・2,200 字抜粋評価）**: Core / Discovery / Wild Card の 3 トラックを `gpt-6-luna`（`reasoning_effort="low"`、`max_completion_tokens=8192`・指数バックオフリトライ＆診断ログ強化、障害時は Gemini フォールバック。`gemini-3.5-flash-lite` では `thinking_budget=0` を `256` へ自動変換し HTTP 400 を回避）で独立評価（**Wild Card には過去の好みプロファイルを一切渡さず過剰適合を構造的に防止**）。採点時は本文の**冒頭 1,300 字＋末尾 900 字（計 2,200 字、2,200 字以下は重複なく全文）**を投入して論旨と結論の双方を評価。なぜその現象が起きるか・定説の実証検証・流行のその後・成功と失敗の構造差・数年後も価値が残る論考を高く評価し、個別企業のレイオフ・人事・決算・新商品発表・単なる AI ツール紹介・「7つの習慣」系一般論・根拠の薄いトレンド予測は厳しく減点。7 軸加重スコア（問いの深さ 20%、説明力 20%、根拠の質 20%、独自性 15%、長期的価値 10%、好奇心 10%、音声適性 5%）と関心適合度・新規性から枠別選考。
   - **独立 9 パート編成（Core×3 / Discovery×3 / Wild Card×3、Part 4 Connections 廃止）＆ 元記事忠実リライト（`gpt-6-luna`・本文上限 80,000 文字・AI追記/誇張表現禁止）**: Core Deep Dive×3（`part1_core_1/2/3`）、Discovery Deep Dive×3（`part2_discovery_1/2/3`）、Wild Card×3（`part3_wildcard_1/2/3`）の計 9 パートを同一 URL・同一テーマ重複なしで選出（Part 4 の Connections 統合パートは廃止し、良質な記事発見・選定に集中。良質な候補が不足する場合は水増しせず不足を明示。既存の 6 パート / 3 パート形式および旧 `part4_connections` も完全後方互換）。音声原稿は **`gpt-6-luna`（`reasoning_effort="low"`、本文入力上限 80,000 文字 `SCRIPT_BODY_MAX_CHARS` により長文論考の途中切れを防止）により AI による勝手な考察・反論・教訓の追記や「革新的な」「画期的な」「パラダイムシフト」等の誇張表現を完全禁止** し、元記事の内容（問い・主張・根拠・データ・具体例・結論）のみを落ち着いた日本語ナレーション（通常 1,200〜2,800 字＝約 4〜8 分目安・情報量に応じて自然伸縮、冒頭は「{媒体名}、『{日本語タイトル}』。」、一般的な英語・英字略語は無理にカタカナ化せず自然な表記）へ忠実に翻訳・口語化。
   - **エコシステム共通 API 利用台帳への自動記録 (`usage_tracker.py`)**: Web リライト（`url_rewrite`）、PDF 解析（`pdf_rewrite`）、Curator 候補評価（`curator_eval`）・原稿生成（`curator_script`）の全 OpenAI / Gemini API 呼び出しトークン数と USD/JPY コストを `Fal/data/api_usage.db`（SQLite WAL モード）へ非ブロッキングで自動記録。
   - **毎日 03:00 自動事前音声化 ＆ 逐次公開 ＆ 手動「⚡ もう1セット追加」**: Windows タスクスケジューラ `ReadoutDailyCurator` が毎日 `03:00` に起動し、AivisSpeech（morioki・ノーマル、障害時 VOICEPEAK ➜ Edge-TTS フォールバック）で 1 パート完了するごとに `data/curator/daily_YYYY-MM-DD.json` へ即時公開（使用エンジン `tts_engine` も記録）。お出かけ前などにもう 1 セット聴きたいときは `✨ Curator` タブの **`⚡ もう1セット追加`** ボタンから、当日の定期セットを上書きせず **`YYYY-MM-DD_set2`**（さらに実行すれば `_set3`, `_set4` ...）として重複排除済みの新しい 9 本を追加生成可能（プルダウンには `YYYY-MM-DD（追加 #2）` として表示）。14 日より前の未採用 MP3（追加セット含む）および 7 日以上前の既読キュー MP3 は自動削除（JSON・原稿・Research Log・履歴は永久保存）。
   - **待ち時間 0 秒の即キュー投入 ＆ 5 段階フィードバック**: `✨ Curator` タブからワンタップで事前音声化済み MP3 を即座にメイン再生キューへ追加（`status="ready"`、`tts_engine` 引き継ぎ）。5 段階評価＋理由チップ＋任意メモで Core 関心プロファイルを継続学習。Research Log の不採用記事も「＋ 自分で聴く」で通常キューへ投入可能。

7. **未読 / 既読切替 ＆ Matrix Note 連携 ＆ 既読音声7日自動削除 (`queue_manager.py`, `main.py`)**:
   - **未読 / 既読セグメント切替 ＆ 再生完了時の自動既読化・冒頭チャイム焼き込み**: `🎧 再生キュー` のヘッダーから「未読（デフォルト）」と「既読」をワンタップ切替（`GET /api/queue?filter=unread|listened|all`）。各番組 MP3 の冒頭には優しい2音チャイム（`static/audio/transition_chime.mp3` ＋ 350ms 無音）が生成時に焼き込まれており、トラックを最後まで聴き終えると自動で既読化してフォアグラウンド／バックグラウンド問わず直接次トラックへ連続遷移（ロック画面バックグラウンド再生や Podcast RSS 購読時でも同一のチャイム付きで再生）。既読一覧でもタイトル・紹介文・出典リンクの閲覧、残存音声の再生、「未読に戻す（`POST /api/queue/{id}/unread`）」、Matrix Note 送信が可能。
   - **Matrix Note メモ送信（Readout ⇄ LifeLog 連携）**: 再生キュー（未読・既読両方）および Curator カードの **`📝 Matrix Note`** ボタンから、ローカルの LifeLog / Matrix Note API（`http://127.0.0.1:8000/api/notes`）へタイトル・紹介文・出典情報・タグ（`["Readout"]` / `["Readout", "Curator"]`）をワンタップ送信。二重送信防止と送信済みバッジ（`✅ Matrix済`）表示に対応。
   - **既読 MP3 の7日自動削除（ディスク容量保護）**: `status == "listened"` かつ既読化（`listened_at`）から 7 日以上経過したアイテムの MP3 のみをサーバー起動時および毎日 03:00 の Curator 実行時に自動削除（`POST /api/queue/cleanup-listened` からの手動実行も可能）。キュー JSON メタデータと `.txt` 原稿は永久保持され、UI 上には「音声削除済み（テキスト保持）」バッジを表示。

8. **Radar — 独自データ＆生活者/消費財現場デイリーレーダー (`radar_sources.py`, `radar_archive.py`, `radar_engine.py`, `readout-v23`)**:
   - **ハイブリッド構成・意味的重複排除**: 1 日 10〜14 本を「最新枠（0〜5 件、無理に埋めない）」＋「過去アイデアアーカイブ枠（7〜10 件、最新が少ない日は補填）」で編成。`data/radar/history.json` の URL・正規化タイトル除外に加え、直近 30 日分の `recent_topics` を選定プロンプトへ注入して別媒体・別タイトルの意味的重複を排除（同日 `entity` 重複ガード付き）。
   - **曜日別クエリローテーション**: 特化 RSS 24 媒体・Show HN・Google News RSS（8 クエリ）・Tavily API（Basic ≤6 クレジット/日、未設定時はスキップ）を月〜日 7 テーマで日替わりローテーション。
   - **過去アイデアアーカイブ＆自動補充 (`radar_archive.py`)**: 8 領域 × 6 取得手段 × 3 ラウンド＝**144 セル**のマトリクスを管理（検証済みストック **291 件**・未探索 47 セル）。1 セル単位の LLM 抽出＋`source_url` 完全一致エコー検証＋生レスポンスキャッシュ（`archive_raw_cache.json`）で誤紐づけを防止。日次実行時に未配信残数 **30 件未満**（または日曜かつ 150 件未満）で 4 セルを自動補充。
     - 手動 CLI: `python radar_archive.py --stats` / `--refill --queries 5` / `--bulk --queries 80 --target-total 290`
   - **Sci-Fi Interfaces 連携フィルタ (`scifi_backlog.py`)**: Curator 日次 `wildcard_3` 専用枠に WP REST API 同期済みアーカイブを割り当て、2 層フィルタで Overview / Report Card / お知らせ・雑記など 158 件を自動除外して個別 UI 分析 540 件に厳選。
   - **音声・自動実行・連携**: `gpt-6-luna` でダイジェスト台本（最新→発想のヒント）を生成し `radar_YYYY-MM-DD.mp3`（AivisSpeech 優先・チャイム焼き込み）を事前合成。`run_curator_daily.bat` に Curator と独立して組み込み、未採用 14 日超 MP3 のみ自動削除。4 タブ目の `Radar` UI から `最新` / `アーカイブ` バッジ確認・手動収集・Range 再生・即時キュー追加・Matrix Note 送信が可能。単体テスト `test_radar_verification.py`（11 件）を同梱。

---

## 📁 ディレクトリ構成

```text
Readout/
├── data/
│   ├── queue.json         # 再生キュー永続化ストア
│   ├── curator/           # Personal Knowledge Curator 成果物 (daily_*.json, scripts_*.txt, research_log_*.json, history.json, scifi_interfaces_state.json, audio/)
│   ├── radar/             # Radar 成果物 (daily_*.json, history.json, archive_pool.json, archive_raw_cache.json, audio/)
│   ├── pdfs/              # アップロードされた原本PDFファイル保管
│   └── logs/              # バックグラウンド起動・Curator日次ログ
├── output/                # 生成された MP3 および テキスト原稿
├── DESIGN.md              # Precision Editorial Audio デザインシステム仕様書 (v16)
├── static/
│   ├── icon.svg           # Signal Bookmark カスタム SVG ロゴ / Favicon
│   ├── css/
│   │   └── style.css      # Precision Editorial Audio CSS (v23・4タブ・Curator・Radar・PDF/URL追加)
│   ├── js/
│   │   └── app.js         # PWA クライアントロジック (Dual<audio>/MediaSession/キャッシュ/Curator/Radar/PDF/URL追加)
│   ├── icons/             # 192x192, 512x512 PWA アプリアイコン (icon.svg から生成)
│   ├── manifest.json      # PWA Web App Manifest
│   └── sw.js              # オフライン & Rangeリクエスト対応 Service Worker (readout-v23・オンライン時音声非介入)
├── templates/
│   └── index.html         # PWA UI テンプレート (4タブ: 再生キュー / Curator / Radar / 追加 (URL・PDF))
├── main.py                # FastAPI メインアプリケーション (Curator/Radar/PDF/キュー/Podcast RSS API)
├── usage_tracker.py       # エコシステム共通 SQLite WAL API トークン・コスト記録モジュール
├── curator_sources.py     # Curator 情報ソース巡回・実アクセス検証・ペイウォール排除
├── curator_engine.py      # Curator 7軸評価・枠別選考・元記事忠実リライト(gpt-6-luna)・逐次TTS音声化
├── scifi_backlog.py       # Sci-Fi Interfaces 専用枠WP同期・2層フィルタ(個別UI分析540件厳選)
├── radar_sources.py       # Radar 情報ソース巡回 (特化RSS / Show HN / Google News / Tavily 曜日別ローテーション)
├── radar_archive.py       # Radar 過去アイデアアーカイブ (144セル/3ラウンド・検証済み291件・自動補充CLI)
├── radar_engine.py        # Radar 30日意味的重複排除・ハイブリッド選定・台本＆音声生成・14日MP3自動削除
├── queue_manager.py       # キュー永続化マネージャー (PDF削除連動)
├── poc_pipeline.py        # 抽出・gpt-6-luna Webリライト・Gemini PDFリライト・AivisSpeech/VOICEPEAK/Edge-TTS パイプライン
├── test_aivisspeech_tts.py        # AivisSpeech TTS 統合・フォールバック単体テスト
├── test_llm_resilience.py         # gpt-6-luna リトライ・診断ログ・Gemini 400 回避単体テスト
├── test_curator_verification.py   # Personal Knowledge Curator 自動検証テスト
├── test_radar_verification.py     # Radar デイリーレーダー検証テスト
├── test_voicepeak_verification.py # VOICEPEAK 統合・音声検証テストスクリプト
├── test_pdf_verification.py       # PDF 解析・音声化結合テストスクリプト
├── run_aivisspeech.ps1    # AivisSpeech-Engine ヘッドレス常駐起動 PowerShell (:10101)
├── run_curator_daily.bat  # 毎日03:00 自動キュレーション＆事前音声化バッチ (ReadoutDailyCurator)
├── run_server.bat         # サーバー起動バッチ
├── run_server.ps1         # サーバー起動 PowerShell (AivisSpeech連携 + Win32_Process非表示自立起動)
├── requirements.txt       # 依存ライブラリ
└── venv/                  # 専用仮想環境 (Python 3.12)

```

---

## 🛠️ サーバーの起動方法

### 1. バッチファイルまたはPowerShellで起動
```powershell
cd C:\Users\Jun\Documents\Dev\Readout
.\run_server.bat
# または
.\run_server.ps1
```
サーバーが `http://127.0.0.1:8002` で起動します。

---

## 📱 PWA の使用方法

1. スマホまたはPCのブラウザ（Chrome / Edge / Safari）で `http://127.0.0.1:8002`（または公開トンネルURL）を開きます。
2. 「ホーム画面に追加」「アプリをインストール」でPWAとしてインストール可能。
3. 「📥 追加 (URL/PDF)」タブから PDF ファイルをアップロード、または聴きたい記事の URL をペーストして「追加」を押すと、自動で「🎧 再生キュー」タブへ移動し生成状況を確認できます。
4. Web 記事は `gpt-6-luna`、PDF は `Gemini 3.8 Flash` によるリライトと AivisSpeech（morioki・ノーマル）による高品質音声化が完了し、キューに「READY」として追加されます（万一の障害時は VOICEPEAK ➜ Edge-TTS に自動フォールバック）。
5. 「⚡ オフライン済」バッジが表示されたら、スマホを機内モード（オフライン）にしてもそのまま高音質再生が可能です。
6. 右上の「Podcast RSS」ボタンを押すと、Pocket Casts 購読用のプライベート RSS フィード URL（`/feed.xml`）がコピーされます。

---

## 📡 API エンドポイント一覧

| メソッド | パス | 説明 |
|---|---|---|
| `GET` | `/` | PWA UI 画面 (HTML) |
| `GET` | `/manifest.json` | Web App Manifest |
| `GET` | `/sw.js` | Service Worker (Rootスコープ配信) |
| `GET` | `/api/queue` | キューアイテム一覧取得（`?filter=unread\|listened\|all`、デフォルト `unread`） |
| `POST` | `/api/queue` | 新規URL追加（Web記事 / PDF直リンク対応、バックグラウンド生成開始） |
| `POST` | `/api/upload-pdf` | **PDFファイルアップロード（Gemini 3.8 Flash ＋ AivisSpeech 音声化［VOICEPEAK/Edge-TTS フォールバック］）** |
| `GET` | `/pdf/{id}.pdf` | アップロード済み原本PDFダウンロード・プレビュー |
| `GET` | `/api/bookmarklet` | ワンクリック登録ブックマークレット用エンドポイント（自動クローズ確認画面返却） |
| `POST` | `/api/queue/{id}/listened` | 既読フラグ更新（`listened_at` 記録、既読一覧へ移動） |
| `POST` | `/api/queue/{id}/unread` | 既読アイテムを未読（`ready`）へ復帰（MP3残存時のみ） |
| `POST` | `/api/queue/cleanup-listened` | 既読から `retention_days`（デフォルト7日）以上経過した MP3 のみ削除 |
| `POST` | `/api/queue/{id}/send-to-matrix-note` | 再生キューアイテムを Matrix Note (`:8000/api/notes`) へメモ送信 |
| `DELETE` | `/api/queue/{id}` | キュー削除およびMP3/原本PDFファイル削除 |
| `GET` | `/api/curator/dates` | Curator 日次データが存在する日付一覧を取得 |
| `GET` | `/api/curator/status` | バックグラウンド実行中の Curator 進捗ステータスを取得 |
| `GET` | `/api/curator/daily` | 指定日（または最新日）の Curator 9本推薦データ＋Research Log＋ステータスを取得 |
| `POST` | `/api/curator/run` | Curator の手動キュレーション＆事前音声化をバックグラウンド起動（`append_set=true` デフォルトで当日既存セットを上書きせず `YYYY-MM-DD_set2` 等を追加生成） |
| `POST` | `/api/curator/enqueue` | Curator 推薦パートを再生キューへ投入（事前音声化済みなら待ち時間 0 秒で `ready`） |
| `POST` | `/api/curator/feedback` | 5 段階評価＋理由チップ＋メモを保存し Core 関心プロファイルを更新 |
| `POST` | `/api/curator/pick-candidate` | Research Log 上の候補記事（不採用含む）を通常再生キューへ手動投入 |
| `POST` | `/api/curator/send-to-matrix-note` | Curator 推薦パートを Matrix Note (`:8000/api/notes`) へメモ送信 |
| `GET` | `/api/radar/status` | Radar バックグラウンド実行ステータスを取得 |
| `GET` | `/api/radar/today` | 最新日の Radar データ・利用可能日付一覧・ステータスを取得 |
| `GET` | `/api/radar/date/{date_str}` | 指定日（`YYYY-MM-DD`）の Radar データを取得 |
| `POST` | `/api/radar/run` | Radar 手動収集・ダイジェスト音声生成をバックグラウンド起動（多重起動防止） |
| `GET` | `/api/radar/audio/{date_str}` | Radar ダイジェスト MP3 ストリーミング（HTTP Range 206 対応） |
| `POST` | `/api/radar/enqueue` | Radar ダイジェスト音声をメイン再生キューへ即時追加 |
| `POST` | `/api/radar/send-to-matrix-note` | Radar 記事を Matrix Note (`:8000/api/notes`) へメモ送信 |
| `GET` | `/audio/{filename}` | MP3 音声ストリーミング（HTTP Range 206 対応） |
| `GET` | `/feed.xml` | Pocket Casts 購読用 Podcast RSS 2.0 フィード |

