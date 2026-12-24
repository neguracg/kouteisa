# 指示書: 断面図まわりの監査所見の修正（app-audit 2026-10-08・断面図重点）

> ✅ 完了・封印（2026-10-11 実装、2026-12-24 に main へ統合・公開）。帯と断面図の作りは 2026-12-24 の作り替え（`docs/task_20261224_cliff_core.md`）で置き換わった。

作業場所: **worktree `C:\Claude\52_kouteisa\.claude\worktrees\audit-section`**（ブランチ `worktree-audit-section`）。
本体 `C:\Claude\52_kouteisa` 直下と、別worktree `kadai-635-elevcache` には**一切書かない**。
`joukan_20260822.html` は**絶対に触らない**（凍結版）。本体 main へのマージ・push はしない（オーケストレータがやる）。

## 0. 監査で実証した所見（CONFIRMED・ヘッドレスChromeで実データ）
函南物件で「2H影響帯を生成」(シアン35本検出) → 全断面を `showStripSection(i)` で開いてチャート側の判定と帯を突合した。

| # | 所見 | 実測 |
|---|---|---|
| B1 | **崖上の敷地（シアン）で断面図・地図の2H方向が逆**（崖から離れる下側へ描く）。2H到達点が測線の外（`d2 > xHi`）に描かれ画面外へ出る | 函南 35/35 断面で帯と逆側・35/35 で測線外。平井 1/1。原因: `twoHSign()` は「稜線→下端の延長」固定＝**崖下の敷地しか想定していない**。条例（下記）は「下端から2H」で崖上・崖下の両方に効く |
| B2 | **帯の断面をクリックしたチャートが、帯が使った崖と別の崖を判定する**。`showStripSection()`→`runAuto()`→`detectCore(全断面)` に対し、帯は `detectStripSide()`（土地の縁で片側に切り・谷で打切り）で判定している | 函南 fresh: H差>0.5m 23/35・崖ヘリ点ズレ>3m 25/35（最大10.5m）。**保存呼び出し／共有URLの復元経路**（再サンプリング後に全線 detectCore）では全35本で H=23〜25m と出る（帯は 16〜22m） |
| B3 | **「がけ該当」判定の食い違い**。`detectCore`（u(x)法＝条例の定義）が崖と判定した断面でも、`isCliffPair()`/`updateResults()` の「2点間平均勾配>30°」で非該当になり、地図に2H線が出ず readout が「該当しない可能性」になる。帯は同じ断面を崖として塗る | 函南 fresh 6/35（例: 断面17 dx=39.5m,H=22.8m → 30.0°）、restored 10/35。機構: detectCore は平滑化 zS で `u(Q)≥u(foot)−0.2m` を許容、再判定は生値で `>30` 厳密 |
| I1 | **縦横の表示倍率が断面ごとに変わる**。同じ地形が断面ごとに違う傾斜に見え、「白破線=30°基準線」も画面上は30°に見えない | 函南 縦/横=0.53〜0.77（30°線が画面上≈17°）、平井 2.2〜2.3（≈52°） |
| I2 | 軸ラベル「左=崖上側 / 右=崖下側」が固定文字列。復元断面（シアン）は低い側から始まるので逆 | コード読み |

**条例の正本**（静岡県 解説詳細版 R4.4 `joureijuujoukaisetu.pdf` 第10条）:
> がけの高さ（がけの下端を通る30度の勾配の斜線をこえる部分について、がけの下端からその最高部までの高さをいう）が2メートルをこえるがけの**下端からの水平距離ががけの高さの2倍以内**の位置に建築物を建築する場合は…安全な擁壁を設けなければならない。
> 規制の対象範囲は がけの法面下端から、がけの高さの2倍以内の範囲。
> がけ上に建築する建築物の位置が、がけの上端から10m以上離れており…安全上支障がないと認められる場合は、高さの2倍以内であっても「がけ崩れに対して安全」とみなす。がけの上端とは、斜面の傾斜が30度を下回る最初の地点（局所的な緩傾斜部＝30度未満となる部分の高さが5m以下となる地点は除く）。

**B4（業務ルール・2026-10-08 23:16 腱さん決定「条例通りで」＝消込表#799 A案）**: 帯のシアン側（崖上の敷地）は `reach = 上端(Q) + 2H` で描いていた。条例は崖の上下を問わず「**下端**から2H」。→ **シアン側も下端起点に改める**（単位0として最初に実装）。

## 1. 着手前5問（kaishu-policy・回答済み）
1. 同じ知識を持つ場所: 2H方向の符号は `twoHSign()`/`twoHDir()`（断面図・地図・確定・サマリ）と `detectStripSide()` の `intoSign`（帯）の2系統。がけ該当判定は `isCliffPair()`（drawCliff/confirmCliff）と `updateResults()` 内のベタ書き `H>thH && ang>thA` の2箇所。
2. 同種の既存機能（B4: 2Hの起点は `detectStripSide()` の `near` 1箇所。赤は元から下端起点）: 帯の片側検出 `detectStripSide()`。共有URL `L`/`L2` の形式は `shareURL()`/`saveBandAuto()`/`buildSharedBand()` の3箇所が同じ配列を読む。
3. 引っ越しか: いいえ。
4. 過去の類似改修: BUGLOG 🔴要対策表「向き・符号を外部基準点で決める」（同型3回）。今回の B1 は **4件目**（twoHSign が「土地は下端側」と暗黙に仮定）。DESIGN.md §4「2H方向の符号」を必読。
5. 所有モジュール: index.html の「断面図」セクション（`detectCore`〜`drawPicks`〜chart click）と「2H影響帯」セクション（`generateBand`/`showStripSection`/`buildSharedBand`/`saveBandAuto`/`shareURL`）。新規ファイルは `tools/check_section_consistency.py` のみ。

## 2. やること（作業単位ごとにコミット＋ docs/WORKLOG.md 1行）

### 単位0: B4（帯のシアン側の2H起点を下端へ）
- `generateBand()` 内 `detectStripSide()`: `const near=(type==='red')?foot:crest;` を **両側とも `foot`**（崖下端）にする。`reach = foot + intoSign*(De,Dn)*2H` の式はそのまま（intoSign は土地の向き）。シアンは崖ヘリ線(base)も下端になる＝リボンが「下端→下端+2H」の正しい形になる（base=上端のままだと 2H < 斜面の水平幅 のとき reach が上端より手前に来てリボンが裏返るため、base も下端に揃える）。
- 2H が斜面の水平幅より短く reach が土地に届かない断面は、帯が土地の外だけに乗る＝セル集計で影響0になる（正しい挙動）。
- `drawBand()` のシアン側ツールチップ「崖下側 崖ヘリライン」を「崖上の敷地 崖下端ライン」、「崖下側 2H影響ライン（シアン）」を「崖上の敷地 2H影響ライン（シアン・下端から2H）」に。`drawCellsAndAreas()`・`buildCliffBandCanvas()`・CSV の凡例/注記に「崖上（シアン）は上端から」の記述があれば同様に直す（`grep -n "上端" index.html` で棚卸し）。
- 条例の別枠「がけ上の建物が上端から10m以上離れ安全上支障なければ2H以内でも安全とみなす」（`p10` 入力・サマリ文言）は**今回は描画しない**（現状の参考表示のまま）。
- `docs/DESIGN.md` §4「基本の考え方」と「🔴 2H方向の符号」の『崖下(cyan)は上端から土地へ』を『崖下端から土地へ（崖の上下を問わず起点は下端。条例第10条・2026-10-08腱さん決定#799）』に改める。§7「共有URLの注意」に「2026-10-08 B4で帯の形が変わった＝それ以前に発行した共有URL・保存済みの帯（kouteisa_bandauto_*）は古い形のまま」を追記。
- 単位0の受入: 函南で帯生成→シアン35本の各 `reach` と「崖下端から土地側へ 2H」の理論点の距離 <0.5m、セル集計の「使用可」が修正前（監査時の値）より増えること（修正前後の数値を報告）。平井（赤）の reach は不変（修正前後で全本 <0.01m）。

### 単位1: B2＋B3（帯の断面を開いたら帯の崖をそのまま表示／自動判定モードの該当判定）
- `detectStripSide()` の戻り値に `foot`/`crest`（検出に使った sub の sample オブジェクト＝`{dist,elev,lat,lon}`）を足し、`rec.foot/rec.crest`（赤）・`rec.cyan.foot/crest`（シアン）に保存する（両崖モードの分岐も同じ）。
- `showStripSection(i)`: `st.foot && st.crest`（赤）または `st.cyan.foot && st.cyan.crest`（シアン）があれば **`runAuto()` を呼ばず**、`picks=[sampleToPick(foot), sampleToPick(crest)]`、`cliffMode='auto'`、`autoDet={status:'ok', H, base:foot, q:crest, uTop:crest, fromBand:true}` を立ててから `drawChart(); updateReadout(); drawCliff(); recompute();`。赤・シアン両方ある断面（両崖モード）は赤を優先し、`secProg` に「（帯の崖上側/崖下側の判定を表示）」と書く。無ければ従来どおり `runAuto()`（古い共有URL互換）。
  - `autoDet.fromBand` のとき `updateResults()` の modeTxt は「帯の判定」とする。
- **復元経路**: `shareURL()`・`saveBandAuto()` の `L`/`L2` 各要素を **8要素** `[base.lat,base.lon,reach.lat,reach.lon,foot.lat,foot.lon,crest.lat,crest.lon]`（toFixed(6)）にする。`buildSharedBand()` は `a.length>=8` のとき `footLL`/`crestLL` を strip に持つ（4要素の古いURLは従来どおり）。`showStripSection()` は再サンプリング後、`footLL`/`crestLL` があれば **最近傍サンプル**（haversine 最小）を picks にし、上と同じ経路に乗せる。復元した `BAND_STRIPS` の strip にも `foot/crest`（最近傍サンプル）を書き戻す。
- B3: `isCliffPair(c, ang)` を「`cliffMode==='auto' && autoDet && (autoDet.status==='ok'||autoDet.status==='short')` なら `c.H>thH` だけで該当（勾配はu(x)法で保証済み）、手動（`manual`）は従来の `H>thH && ang>thA`」にする。`updateResults()` のベタ書き `const isCliff = H>thH && ang>thA;` を `isCliffPair(c,ang)` に差し替える（ヨコテン: `grep -n "ang>thA"` で全箇所を潰す）。readout の「平均勾配 X°」表示は残す（参考値）。
- 単位1の受入: 函南で帯生成→全断面で `picks` の foot/crest と `BAND_STRIPS[i]` の foot/crest の距離が 0.1m 未満、H差 0、`isCliffPair` true（35/35）。保存呼び出し後も同じ（35/35）。

### 単位2a: B5（帯の崖高Hが土地の縁で打ち切られる）— 単位2より先に実装
**所見（単位1ワーカーが実測・オーケストレータがバグと判定 2026-10-09）**: 函南は帯35断面中27断面で `detectCore()` が `short`
（崖の最高部Qが sub の土地側の切り口＝土地の縁＋`OVERLAP`(3m) に達している）。全区間判定との H 差は最大2.7m（2H換算5.4m）。
例: 断面#18 は帯 H=21.5m・全区間 H=23.6m。条例の崖高は「下端を通る30度線を超える部分の**最高部**まで」なので、
斜面が敷地の内側へ続いているのに切り口で止めるのは定義の実装漏れ＝**危険側（2H範囲を狭く出す）のバグ**。業務ルールの新解釈ではない。
- 修正: `detectStripSide()` を呼んだ結果が `short` で、かつ Q が **土地側の端**（`intoSign>0` なら sub の末尾側・`<0` なら先頭側）から2点以内のとき、
  sub を**土地の内側へ延長して再判定**する。延長は 10m 刻みで、土地区間 `lint` の反対側の縁（`lint[1]`／`lint[0]`）まで。
  各延長で `short` でなくなる（Qが端から離れる）か土地の反対縁に達したら止める。両崖モード（`aMin`/`aMax` 固定）も同じヘルパーを通す。
- **ガード（採用条件）**: 延長後の結果は、**崖下端 foot が延長前と同じ点（距離 ≤ 1.0m）で、H が延長前以上**の時だけ採用する。
  foot が動いた（別の崖を拾った）ら延長前の結果を使い、`detStatus='short'` のまま残す（右パネルの警告はそのまま出る）。
- 赤側（外が高い＝Qが外側の端）の `short` は対象外（±30mマージンの話。DESIGN §4 の判断どおり）。
- `rec.detStatus` は再判定後の値。帯の `reach`・`twoH`・`H`・`crest` も再判定後の値で書く（`foot`/`base` はガードにより不変）。
- yokoten: `detectStripSide()` を通らずに sub を切って `detectCore()` に渡している箇所が他に無いか `grep -n "detectCore(" index.html` で全数確認。
- `docs/DESIGN.md` §4「崖の検出」に「土地側の切り口でQが止まった時は土地の内側へ延長して再判定（footが動かない時だけ採用）」を追記。BUGLOG に B5 を1行（`ヨコテン:`付き）。
- 単位2aの受入（検査スクリプトに `--units 2a` を足す）: 函南で ①`short` の本数が 27 から減る（残った本数と理由を報告）②延長を採用した断面すべてで foot 不変（<0.01m）・H が延長前以上・`twoH = 倍率×H` ③延長後の H と、その断面の全区間 `detectCore()` の H の差の分布（中央値・最大）④セル集計「使用可」の修正前後（204㎡から減る見込み＝安全側へ戻る）⑤平井の赤1本は不変。単位0・1の既存検査が全部合格のまま。

### 単位2: B1（2Hを下端から両側へ）
- 新ヘルパー `twoHBoth(c, mul)` → `{down:{dist,lat,lon}, up:{dist,lat,lon}}`。`down` = 下端から稜線と反対側へ 2H（現 `twoHSign/twoHDir` と同じ）、`up` = 下端から稜線側へ 2H（上端を越えて敷地内へ）。地図側は `destination(c.bottom, brng, twoH)` と `brng+π`。
- `drawPicks()`: 2H点を2つ描く。ラベルは「2H 崖下側」「2H 崖上側」。`curStrip>=0` で `BAND_STRIPS[curStrip]` が赤なら崖下側を太線・崖上側を細い破線、シアンなら逆。帯の断面でなければ両方同じ太さ。**2H点が測線の外**（`d2<xLo` or `>xHi`）のときはチャートの端にマーカーを置き「線外 ◯m先」とラベル（画面外に描かない）。`elevAtDist()` が端の値を返す件もこのクランプで隠れないよう、ラベルで明示。
- `chartWindow()`: `left=min(lo,d2down,d2up)-6`, `right=max(hi,d2down,d2up)+8`（従来の `sd` 包含は維持）。
- `drawCliff()`/`confirmCliff()`: 地図に2本（下端→崖下側、下端→崖上側）。`confirmedCliffs` に `endDown/endUp` を持たせ `buildSummary()` は「2H到達点 崖下側 lat/lon ／ 崖上側 lat/lon」を出す。`updateResults()` の文言「崖下端から崖上方向へ水平◯m」を「崖下端から水平◯m（崖上側・崖下側の両方）」に直す。
- `twoHSign()`/`twoHDir()` は `down` 側の実装として残す（削除しない）。
- 単位2の受入: 函南で帯の断面を開くと、強調される2H点（シアン＝崖上側）が帯の `reach` と **0.5m 以内**（単位0で起点が両方とも下端に揃うため）・`same side` 35/35。平井の赤1本も同様。

### 単位3: I1＋I2（表示）
- `drawChart()`: 縦/横の px/m 比 `exag` を計算し、チャート左上に「縦倍率 ×N.N」を常時表示（1.0±0.05 なら「縦横1:1」）。ヘッダーに `<button class="small" id="chartEqBtn" onclick="toggleChartEqualScale()">縦横1:1</button>` を追加し、ON時は Y レンジを `pxY===pxX` になるよう（表示窓の標高中央を中心に）取る。1:1 で描画高さに入り切らない（標高幅が大きい）時は自動スケールに落とし、ボタンにその旨（title）を出す。状態 `chartEqualScale` は `resetSectionState()`・`switchSite()` で**リセットしない**（表示の好みで断面に紐づかない。`chartClickMode` とは扱いを分ける理由をコメントに書く）。
- I2: 軸ラベルを `view` 両端の標高で動的に「左=高い側(崖上) / 右=低い側(崖下)」等に出す。

### 単位4: 回帰スクリプト＋文書
- `tools/check_section_consistency.py`（冒頭 `@owns 断面図チャートと2H影響帯の整合性の実機回帰確認`）。ヘッドレスPlaywright（`channel="chrome"`、`python -m http.server` をサブプロセス起動し終了時 kill。参考: `C:\Claude\101_KaihatsuHyoujun\shiken\tools\browser_check.py`、雛形はオーケストレータの `band_vs_chart.py`＝この指示書と同じフォルダに `tools/_audit_band_vs_chart.py` としてコピー済み）。函南で `switchSite('hannan')`→`generateBand()`→各断面 `showStripSection(i)` で (a) picks の foot/crest と帯の foot/crest の距離 <0.1m (b) 強調側の2H点が帯の reach と同じ側 (c) `isCliffPair` true、を全断面で検査。`clearBand(); loadBandAuto()` 後も同じ検査。1件でも落ちたら exit 1 で件数と断面番号を出す。
- `docs/DESIGN.md` §4「2H方向の符号」段落に B1（4件目・twoHSign は崖下の敷地しか想定していなかった→下端から両側へ描く設計に変更）を追記、「単一断面プレビュー…には触れない」の記述を現状に合わせる。§7 共有URLの `L/L2` が8要素になった（4要素の旧URLも読める）ことを追記。§9 は変更なし（`chartEqualScale` を**リセットしない**理由だけ追記）。
- `docs/BUGLOG.md`: B1・B2・B3 を各1行（書式は `bug-review` buglog-rules.md）。B1 は冒頭 🔴要対策表の「向き・符号」行を **4回** に更新し、`恒久化:` を書く（正本 `~/.claude/skills/yokoten/references/kokyuka.md` を読んで書式に従う。恒久化の中身＝「2Hは常に下端から**両側**を計算し、どちらを強調するかだけを土地側の情報で決める＝符号を推定しない」）。行末に `ヨコテン:済N件`。
- 各コミット末尾 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。

**（単位0・1のワーカー記入・2026-10-08）単位4のうち先に済んだ分**:
- `tools/check_section_consistency.py` は単位0のコミットで作成済み。`--units 0,1` が単位0・1の検査（既定）。単位2以降は `run_checks()` 末尾のコメントの位置に `check_b1_two_h_side(rep, d)` を足す（dump には `fresh[].chart.end2H` / `d2` と帯の `reach` を既に入れてある）。単位3の検査は `--units 3` で足すとよい。ブラウザを使わず保存済み dump を再検査する `--from-dump-dir` もある。
- DESIGN.md §4「帯の断面を開いた時のチャート（B2/B3）」と §7「`L`/`L2` が8要素」は**単位1のコミットで記載済み**。単位4で重ねて書かない（B1 の段落・「単一断面プレビュー…には触れない」の現状合わせ・§9 の `chartEqualScale` だけ残る）。
- BUGLOG の **B2・B3 の行は単位1のコミットで記帳済み**（コミット関所が `ヨコテン:`/`グローバル:` を要求するため）。残りは B1 の行と 🔴要対策表「向き・符号」行の4回更新・`恒久化:`。
- **`tools/check_section_consistency.py` は約770行（単位1時点）**。1,000行で file-size-guard が遮断するので、単位2・3の検査を足す前に、ブラウザ側の JS プローブ（`JS_COLLECT`/`JS_SHARED_STATE`/`JS_UNIT_TESTS`/`JS_UI_FLOWS`）を `tools/check_section_consistency_probes.js` などへ切り出すこと（`page.evaluate` に読み込んだ文字列を渡すだけ）。
- 検査の流儀: 検査は dump（`--dump-dir`）→ Python 側で判定、の2段。判定だけ直すなら `--from-dump-dir` でブラウザ無しに再検査できる。修正前との比較（`--baseline-dir`）は、修正前のコードを `git archive <旧SHA>` で別フォルダへ展開して `--root` に渡し `--dump-dir` で作る（スクリプトは新しい方を使う）。

## 3. 報告に含めるもの
- `カイシュウ5問:済`、変更分類 **A**（B1/B2/B3＝実装バグ修正。DESIGN.md の追記は現状説明の同期）＋ B4 は **B**（業務ルールの解釈変更・DESIGN.md 同コミット更新）＋ I1/I2 は **B**（表示仕様の追加）。
- ヨコテン表（`ang>thA` の箇所・`L/L2` を読む3箇所・2H点を描く4経路: 断面図SVG/地図プレビュー/確定/サマリ）。
- 受入条件（単位1〜3）の実測値＝ `tools/check_section_consistency.py` の出力をそのまま。
- 共有URL互換: 旧4要素URLを `applyShared()` 経路で開いて帯が従来どおり描かれること（スクリプトで `#d=` を組み立てて確認）。
- `spawn_task` は使わない。気づいた別件は報告に書く。
