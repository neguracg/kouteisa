# -*- coding: utf-8 -*-
# @owns 断面図チャートの表示（縦倍率・軸ラベル・ラベル重なり）の実機回帰確認
"""ヘッドレスChrome(Playwright)で index.html を開き、断面図チャートの「表示」が約束どおりかを実データで確かめる回帰確認。
帯と崖の整合は tools/check_section_consistency.py の担当。こちらは見た目の約束だけを見る（docs/task_20261008_section_audit.md 単位3 の I1・I2）。

検査（実データは函南で2H影響帯を生成→全断面を showStripSection(i) で開く／保存呼び出し(loadBandAuto)後の復元断面／既定測線の単一断面）:
  (a) 縦倍率の表示 … チャート左上の『縦倍率 ×N.N』（1±0.05 は『縦横1:1』）が、実際に描かれた目盛りの px/m 比
        （縦の目盛り間隔÷横の目盛り間隔。アプリの SCAL を読まず、DOM の目盛りの数字と位置から独立に求める）と一致する。
  (b) 縦横1:1トグル … ボタンを実際に押す。ON で px/m 比が 1.0±0.05（崖の線が描画枠からはみ出さず、描画枠の中央に寄る）・OFF で元の倍率へ戻る。
        函南は縦倍率<1（縦が足りない）の断面なので横を縮めて1:1にする。縦が余る断面（合成の緩い断面）は縦の表示幅を広げる。
        横を縮めすぎる断面（合成の縦に長い断面）は自動スケールのまま・ボタンの title に理由・チャートの表示に『1:1にできず自動』。
  (c) 横軸ラベル … 『左=高い側 / 右=低い側』が、描いた線の両端の高さ（描いた線の最初と最後の点の y）と一致する
        （復元断面は低い側から始まる線なので、固定文字列では逆になる）。両端がほぼ同じ高さなら『左右の端はほぼ同じ標高』。
  (d) 文字ラベルの重なり … SVG の text 同士の外枠(getBBox)が重ならない（既定測線の単一断面は2H点が両側とも測線の外に出る。全断面も確かめる）。
        外枠は行間の余白を含むので、上下 2px ずつ除いた箱（字が触れる範囲）で、縦横とも 1px 超の重なりを数える。
  (e) 30°基準線の注記 … 縦倍率が1でない時だけ『画面上の角度は縦倍率(×N.N)のぶん違って見える』が付く。
  (f) 純関数の自己テスト（equalScaleFit / chartSideLabel / exagText）と、状態 chartEqualScale を resetSectionState()・switchSite() でリセットしないこと。
  (g) 1:1で描画枠が内側へ寄った時も、チャートのクリックが正しい距離を指す（クリック→最寄りのサンプル）。広がった余白（描画枠の外）のクリックは何も選ばない。

使い方:
  python tools/check_section_display.py                        # 函南(hannan)
  python tools/check_section_display.py --site hannan --site hirai
  python tools/check_section_display.py --viewport 960x720     # 画面が狭い時のチャート幅で（既定 1280x900。単一断面と代表断面は狭い幅でも確かめる）
  python tools/check_section_display.py --elev-cache X.json    # 標高APIの応答をファイルへ貯めて再利用（開発用の高速化。省略時は実データを毎回取る）

1件でも落ちたら exit 1 で、検査名・件数・断面番号を出す。
ブラウザ: playwright(channel="chrome")。HTTPサーバーは python -m http.server をサブプロセスで起動し終了時に必ず kill。標高は国土地理院の標高API(ライブ)。"""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from check_section_consistency import Report, free_port   # 出力の形式と空きポートは既存の検査スクリプトのものをそのまま使う

DEFAULT_ROOT = os.path.dirname(HERE)

TOL_ONE = 0.05            # 『縦横1:1』と言ってよい縦倍率の幅（1±0.05）
TOL_TICK = 0.02           # 目盛りの数字は0.1m刻みに丸めてあるので、目盛りから求めた倍率には最大 1〜2% の誤差が出る
INK_TRIM = 2.0            # 文字の外枠(getBBox)の上下の余白（行間）。これを除いた箱で重なりを数える
OVERLAP_PX = 1.0          # 縦横とも この px を超えて重なったら『重なり』
SIDE_EQ_M = 0.5           # 両端の標高差がこれ未満なら『ほぼ同じ標高』（アプリの SIDE_EQ_M と同じ値）
ML0, MR0 = 58, 18         # 描画枠の左右の基本余白（アプリの ML0・MR0）

# ======================================================================
# ブラウザ側の計測（値を集めるだけ。合否の判定は Python 側）
# ======================================================================
JS_HELPERS = r"""
window.__chk = {
  state(){
    const svg = document.getElementById('chart');
    const T = [...svg.querySelectorAll('text')];
    const xt = T.filter(t => t.getAttribute('text-anchor')==='middle' && /^-?\d+$/.test(t.textContent)).map(t => [+t.getAttribute('x'), +t.textContent]);
    const yt = T.filter(t => t.getAttribute('text-anchor')==='end' && /^-?\d+\.\d$/.test(t.textContent)).map(t => [+t.getAttribute('y'), +t.textContent]);
    const prof = [...svg.querySelectorAll('path')].find(p => p.getAttribute('stroke')==='#3fa7ff' && p.getAttribute('stroke-width')==='2');
    const nums = prof ? prof.getAttribute('d').match(/-?\d+(?:\.\d+)?(?:e-?\d+)?/g).map(Number) : [];
    const pts = []; for (let i=0; i+1<nums.length; i+=2) pts.push([nums[i], nums[i+1]]);
    const txt = sel => { const e = svg.querySelector(sel); return e ? e.textContent : null; };
    const items = T.filter(t => !(t.getAttribute('transform')||'').startsWith('rotate')).map(t => {
      const b = t.getBBox(), m = (t.getAttribute('transform')||'').match(/translate\((-?[\d.]+) (-?[\d.]+)\)/);
      return {text:t.textContent, x:b.x+(m?+m[1]:0), y:b.y+(m?+m[2]:0), w:b.width, h:b.height};
    });
    const btn = document.getElementById('chartEqBtn'), S = SCAL;
    return {W:S.W, H:S.H, ml:S.ml, mr:S.mr, mt:S.mt, mb:S.mb, xLo:S.xLo, xHi:S.xHi, exag:S.exag, eq:S.eqState, e0:S.e0, e1:S.e1,
            xt, yt, first:pts[0]||null, last:pts[pts.length-1]||null,
            minY: pts.length ? Math.min(...pts.map(p=>p[1])) : null, maxY: pts.length ? Math.max(...pts.map(p=>p[1])) : null,
            top:txt('text.exag'), topClass:(svg.querySelector('text.exag')||{getAttribute:()=>null}).getAttribute('class'), axis:txt('text.axis-x'),
            notes:[...svg.querySelectorAll('text.pick')].map(t=>t.textContent).filter(t=>t.indexOf('白破線')===0 || t.indexOf('画面上の角度')===0),
            items, btn:{primary:btn.classList.contains('primary'), pressed:btn.getAttribute('aria-pressed'), title:btn.title},
            picks:picks.map(p=>[p.dist,p.elev]), curStrip, fromBand:!!(autoDet&&autoDet.fromBand)};
  }
};
"""

JS_SWEEP = r"""
async (o) => {
  chartEqualScale = o.eq;
  const out = [];
  for (const i of o.indices) { await showStripSection(i); out.push(Object.assign({i}, window.__chk.state())); }
  return out;
}
"""

JS_SINGLE = r"""
async (eq) => { chartEqualScale = eq; await generateSection(); return window.__chk.state(); }
"""

JS_PURE = r"""
() => {
  const out = {fit:[], side:[], text:[], frac:EQ_MIN_FRAC};
  const grid = [];
  for (const plotW of [320, 860, 1200]) for (const plotH of [180, 267]) for (const span of [20, 60, 100]) for (const rng of [3, 12, 30, 60, 150]) grid.push([plotW, plotH, span, 100, 100+rng]);
  for (const g of grid) { const r = equalScaleFit(...g); out.fit.push({in:g, r}); }
  for (const a of [[10,5,null],[10,5,'left'],[10,5,'right'],[5,10,'left'],[5,10,'right'],[5,5.3,null],[5,5.5,'left'],[5,5.4,'left']]) out.side.push({in:a, r:chartSideLabel(...a)});
  for (const a of [[0.52,'off'],[0.949,'off'],[0.95,'off'],[1,'on'],[1.05,'off'],[1.0501,'off'],[2.26,'off'],[0.2,'fallback'],[0.2,'on']]) out.text.push({in:a, r:exagText(...a)});
  return out;
}
"""

# 合成の断面（描画だけを見る。SAMPLES を差し替えて drawChart する）。終わったら元へ戻す
JS_SYNTH = r"""
async (specs) => {
  const keep = {sm:SAMPLES, pk:picks, bs:BAND_STRIPS, cs:curStrip, cm:cliffMode, ad:autoDet, pp:pointPick, ce:chartEqualScale, fv:chartFullView};
  const lonPerM = 1/(111320*Math.cos(35*Math.PI/180));
  const out = [];
  try {
    for (const sp of specs) {
      const n = Math.round(sp.len/0.5);
      SAMPLES = [...Array(n+1).keys()].map(i => { const d = i*0.5; return {dist:d, elev:eval('(d)=>'+sp.f)(d), lat:35, lon:139+d*lonPerM}; });
      BAND_STRIPS = []; curStrip = -1; pointPick = null; autoDet = null; cliffMode = 'manual'; chartFullView = true;
      picks = (sp.picks||[]).map(([d,e]) => ({dist:d, elev:e, lat:35, lon:139+d*lonPerM}));
      for (const eq of [false, true]) { chartEqualScale = eq; drawChart(); out.push(Object.assign({name:sp.name, eqReq:eq}, window.__chk.state())); }
    }
  } finally {
    SAMPLES = keep.sm; picks = keep.pk; BAND_STRIPS = keep.bs; curStrip = keep.cs; cliffMode = keep.cm; autoDet = keep.ad; pointPick = keep.pp; chartEqualScale = keep.ce; chartFullView = keep.fv;
  }
  return out;
}
"""

JS_PERSIST = r"""
async () => {
  chartEqualScale = true;
  const r = {};
  resetSectionState();            r.afterReset = chartEqualScale;
  switchSite('hirai');            r.afterSwitch = chartEqualScale;
  switchSite('hannan');           r.afterSwitchBack = chartEqualScale;
  chartEqualScale = false;
  return r;
}
"""

JS_CLICK_POINT = r"""
() => {
  const svg = document.getElementById('chart'), S = SCAL;
  const d = S.xLo + (S.xHi - S.xLo) * 0.3;                 // 描画枠の左から30%の距離
  const pt = svg.createSVGPoint(); pt.x = S.X(d); pt.y = (S.mt + S.H - S.mb) / 2;
  const c = pt.matrixTransform(svg.getScreenCTM());
  const pb = svg.createSVGPoint(); pb.x = S.ml / 2; pb.y = (S.mt + S.H - S.mb) / 2;   // 描画枠の左の余白（縦横1:1で内側へ寄ると広い）
  const cb = pb.matrixTransform(svg.getScreenCTM());
  return {x:c.x, y:c.y, d, bx:cb.x, by:cb.y};
}
"""


# ======================================================================
# 判定の部品（アプリの実装とは独立に書く）
# ======================================================================
def px_ratio(st):
    """描かれた目盛りから 縦倍率(縦1mあたりのpx÷横1mあたりのpx) を求める。横の目盛り＝距離(整数)、縦の目盛り＝標高(小数1桁)。"""
    xs, ys = st["xt"], st["yt"]
    if len(xs) < 2 or len(ys) < 2 or xs[-1][1] == xs[0][1] or ys[-1][1] == ys[0][1]:
        return None
    pxx = (xs[-1][0] - xs[0][0]) / (xs[-1][1] - xs[0][1])
    pxy = abs((ys[-1][0] - ys[0][0]) / (ys[-1][1] - ys[0][1]))
    return pxy / pxx


def parse_top(text):
    """チャート左上の表示を (kind, N) にする。kind: 'one'(縦横1:1) / 'x'(縦倍率 ×N.N) / None"""
    if text is None: return (None, None)
    if text.startswith("縦横1:1"): return ("one", 1.0)
    m = re.match(r"縦倍率 ×(\d+(?:\.\d+)?)", text)
    return ("x", float(m.group(1))) if m else (None, None)


def ink_overlaps(items):
    """text 同士の重なり [(文字, 文字, 横px, 縦px)]。縁取りと本体(同じ文字・同じ位置)は1つにまとめる。"""
    uniq = []
    for it in items:
        if any(u["text"] == it["text"] and abs(u["x"] - it["x"]) < 0.5 and abs(u["y"] - it["y"]) < 0.5 for u in uniq): continue
        uniq.append(it)
    hits = []
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            a, b = uniq[i], uniq[j]
            ix = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
            iy = min(a["y"] + a["h"] - INK_TRIM, b["y"] + b["h"] - INK_TRIM) - max(a["y"] + INK_TRIM, b["y"] + INK_TRIM)
            if ix > OVERLAP_PX and iy > OVERLAP_PX:
                hits.append((a["text"][:14], b["text"][:14], round(ix), round(iy), [round(a[k]) for k in "xywh"], [round(b[k]) for k in "xywh"]))
    return hits


def expected_side(st):
    """描いた線の最初と最後の点の高さ（y が小さいほど高い）から、軸ラベルの左右が何と言うべきか: 'high-left' / 'high-right' / 'flat' / 'edge'(境界付近＝どちらでもよい)"""
    (x0, y0), (x1, y1) = st["first"], st["last"]
    pxy = abs((st["yt"][-1][0] - st["yt"][0][0]) / (st["yt"][-1][1] - st["yt"][0][1]))
    de = abs(y1 - y0) / pxy                      # 両端の標高差(m)
    if de < SIDE_EQ_M - 0.15: return "flat"
    if de < SIDE_EQ_M + 0.15: return "edge"
    return "high-left" if y0 < y1 else "high-right"


def axis_says(text):
    if text is None: return None
    if "左右の端はほぼ同じ標高" in text: return "flat"
    if "左=高い側" in text: return "high-left"
    if "左=低い側" in text: return "high-right"
    return None


# ======================================================================
# 検査
# ======================================================================
def check_exag_label(rep, label, rows):
    """(a) 縦倍率の表示が、実際に描かれた目盛りの px/m 比と一致する。rows: [(key, state)]"""
    bad_lbl, bad_tick, bad_scal = [], [], []
    for key, st in rows:
        kind, n = parse_top(st["top"])
        r = px_ratio(st)
        if kind is None: bad_lbl.append((key, st["top"])); continue
        if r is None: bad_tick.append((key, "目盛りが読めない")); continue
        want_one = abs(r - 1) <= TOL_ONE + TOL_TICK
        if kind == "one" and not want_one: bad_tick.append((key, f"縦横1:1と表示・目盛りの比 {r:.3f}"))
        if kind == "x" and abs(n - r) > 0.05 + TOL_TICK * max(r, 1): bad_tick.append((key, f"×{n}と表示・目盛りの比 {r:.3f}"))
        if abs(r - st["exag"]) > TOL_TICK * max(r, 1): bad_scal.append((key, round(r, 3), round(st["exag"], 3)))
        if (kind == "one") != (abs(st["exag"] - 1) <= TOL_ONE): bad_lbl.append((key, st["top"], round(st["exag"], 3)))
    rep.check(f"縦倍率の表示が描いた目盛りの比と一致 — {label}", len(rows), [b[0] for b in bad_lbl + bad_tick + bad_scal],
              "" if not (bad_lbl or bad_tick or bad_scal) else f"{(bad_lbl + bad_tick + bad_scal)[:3]}")


def check_axis(rep, label, rows):
    """(c) 軸ラベルの左右が、描いた線の両端の高さと一致する。"""
    bad, cnt = [], {"high-left": 0, "high-right": 0, "flat": 0, "edge": 0}
    for key, st in rows:
        want = expected_side(st); cnt[want] += 1
        got = axis_says(st["axis"])
        if want != "edge" and got != want: bad.append((key, st["axis"], want))
        if want == "edge" and got is None: bad.append((key, st["axis"], want))
    rep.check(f"軸ラベルの左右が描いた線の両端の高さと一致 — {label}", len(rows), [b[0] for b in bad],
              f"左が高い {cnt['high-left']}本／左が低い {cnt['high-right']}本／ほぼ同じ {cnt['flat']}本" + (f"  {bad[:2]}" if bad else ""))
    return cnt


def check_overlap(rep, label, rows):
    """(d) 文字ラベルの重なり。"""
    bad = [(key, f"{st['W']}x{st['H']}", ink_overlaps(st["items"])) for key, st in rows]
    bad = [(k, wh, h) for k, wh, h in bad if h]
    rep.check(f"文字ラベルが重ならない — {label}", len(rows), [k for k, _, _ in bad], f"{bad[:2]}" if bad else "")


def check_note(rep, label, rows):
    """(e) 30°基準線の注記: 縦倍率が1でない時だけ『画面上の角度は縦倍率(×N.N)のぶん違って見える』が付く（崖が2点決まっている断面だけ）。"""
    bad, n = [], 0
    for key, st in rows:
        if len(st["picks"]) != 2: continue
        n += 1
        has_base = any(t.startswith("白破線=30°基準線") for t in st["notes"])
        cave = [t for t in st["notes"] if t.startswith("画面上の角度は縦倍率")]
        kind, nn = parse_top(st["top"])
        one = abs(st["exag"] - 1) <= TOL_ONE
        if not has_base: bad.append((key, "白破線の注記なし"))
        elif one and cave: bad.append((key, "縦横1:1なのに注記が付く"))
        elif (not one) and (len(cave) != 1 or f"×{nn}" not in cave[0] and abs(float(re.search(r"×(\d+\.\d)", cave[0]).group(1)) - st["exag"]) > 0.051):
            bad.append((key, cave))
    rep.check(f"30°基準線の注記（縦倍率が1でない時だけ縦倍率のぶん違って見えると添える）— {label}", n, [b[0] for b in bad], f"{bad[:2]}" if bad else "")


def check_toggle(page, rep, label, indices, single=False):
    """(b)(g) 縦横1:1ボタンを実際に押して、ON/OFF の状態を見る。page.click でボタンを押すので onclick の配線も確かめる。"""
    bad = {k: [] for k in ("on_state", "ratio", "label", "btn", "fit", "centre", "off_back", "click", "blank", "fallback", "not_one")}
    mode = {"narrow": 0, "expand": 0, "fallback": 0, "off": 0}
    rows = []
    items = [None] if single else indices
    for i in items:
        key = "単一断面" if single else i + 1
        page.evaluate("async (a) => { chartEqualScale = false; if (a.single) await generateSection(); else await showStripSection(a.i); }", {"single": single, "i": i})
        s0 = page.evaluate("()=>window.__chk.state()")
        page.click("#chartEqBtn"); page.wait_for_timeout(150)
        s1 = page.evaluate("()=>window.__chk.state()")
        rows.append((key, s1))
        r0, r1 = px_ratio(s0), px_ratio(s1)
        if s1["eq"] == "on":
            if abs(s1["ml"] - ML0) > 0.5 or abs(s1["mr"] - MR0) > 0.5: mode["narrow"] += 1
            else: mode["expand"] += 1
            if r1 is None or abs(r1 - 1) > TOL_ONE: bad["ratio"].append((key, r1))
            if parse_top(s1["top"])[0] != "one": bad["label"].append((key, s1["top"]))
            if not (s1["btn"]["primary"] and s1["btn"]["pressed"] == "true" and s1["btn"]["title"].startswith("縦横1:1で表示中")): bad["btn"].append((key, s1["btn"]))
            # 崖の線が描画枠(上下)からはみ出さない・描画枠の左右の余白が同じ（中央に寄る）
            if s1["minY"] < s1["mt"] - 0.5 or s1["maxY"] > s1["H"] - s1["mb"] + 0.5: bad["fit"].append((key, round(s1["minY"], 1), round(s1["maxY"], 1)))
            if abs((s1["ml"] - ML0) - (s1["mr"] - MR0)) > 0.5: bad["centre"].append((key, s1["ml"], s1["mr"]))
        elif s1["eq"] == "fallback":
            # 横を縮めすぎるので1:1にしない: 倍率は OFF のまま・左上とボタンの title に理由・ボタンは押された表示
            mode["fallback"] += 1
            bad["not_one"].append(key)
            if not (r0 is not None and r1 is not None and abs(r1 - r0) < 1e-6 and "1:1にできず自動" in (s1["top"] or "")
                    and "自動スケールで表示" in s1["btn"]["title"] and s1["btn"]["primary"] and s1["btn"]["pressed"] == "true"):
                bad["fallback"].append((key, s1["top"], s1["btn"]["title"][:24]))
        else:
            mode["off"] += 1
            bad["on_state"].append((key, s1["eq"]))
        # (g) 描画枠が内側へ寄った時も、クリックが正しい距離を指す
        if s1["eq"] == "on":
            pos = page.evaluate(JS_CLICK_POINT)
            page.evaluate("()=>{ setChartClickMode('point'); pointPick = null; }")
            page.mouse.click(pos["x"], pos["y"]); page.wait_for_timeout(100)
            pp = page.evaluate("()=>pointPick ? pointPick.dist : null")
            if pp is None or abs(pp - pos["d"]) > 0.6: bad["click"].append((key, pos["d"], pp))
            page.evaluate("()=>{ pointPick = null; drawPointPick(); drawPointPickOnMap(); }")
            page.mouse.click(pos["bx"], pos["by"]); page.wait_for_timeout(100)      # 描画枠の外（余白）のクリックは何も選ばない
            if page.evaluate("()=>pointPick") is not None: bad["blank"].append((key, "余白のクリックで選ばれた"))
            page.evaluate("()=>{ pointPick = null; drawPointPick(); drawPointPickOnMap(); }")
        page.click("#chartEqBtn"); page.wait_for_timeout(150)
        s2 = page.evaluate("()=>window.__chk.state()")
        r2 = px_ratio(s2)
        if s2["eq"] != "off" or s2["btn"]["primary"] or r0 is None or r2 is None or abs(r0 - r2) > 1e-6 or s2["top"] != s0["top"] \
                or abs(s2["ml"] - s0["ml"]) > 1e-6: bad["off_back"].append((key, s0["top"], s2["top"]))
    n = len(items)
    tag = label
    rep.check(f"1:1ボタンON → 何かが起きる（1:1になる／横を縮めすぎる時だけ自動のまま） — {tag}", n, [b[0] for b in bad["on_state"]],
              f"横を縮めて{mode['narrow']}本・縦を広げて{mode['expand']}本・自動のまま{mode['fallback']}本")
    rep.check(f"1:1ボタンON → 1:1にできない断面は倍率がOFFと同じ・左上とボタンの title に理由 — {tag}", mode["fallback"], [b[0] for b in bad["fallback"]])
    rep.check(f"1:1ボタンON → 実データの断面は全て1:1になる（横を縮めて入れる。縦の表示幅だけだと函南は0/35） — {tag}", n, bad["not_one"])
    rep.check(f"1:1ボタンON → 目盛りの比が 1.0±{TOL_ONE} — {tag}", n, [b[0] for b in bad["ratio"]])
    rep.check(f"1:1ボタンON → 左上が『縦横1:1』・ボタンが押された表示（primary・aria-pressed・title） — {tag}", n, [b[0] for b in bad["label"] + bad["btn"]])
    rep.check(f"1:1ボタンON → 線が描画枠からはみ出さない・枠が中央に寄る — {tag}", n, [b[0] for b in bad["fit"] + bad["centre"]])
    rep.check(f"1:1ボタンOFF → 元の倍率・表示へ戻る — {tag}", n, [b[0] for b in bad["off_back"]])
    nclk = sum(1 for _, s in rows if s["eq"] == "on")
    rep.check(f"1:1で描画枠が寄っても、クリックが正しい距離を指す（ポイント指定） — {tag}", nclk, [b[0] for b in bad["click"]], f"{bad['click'][:2]}" if bad["click"] else "")
    rep.check(f"1:1で広がった描画枠の外の余白をクリックしても何も選ばない — {tag}", nclk, [b[0] for b in bad["blank"]])
    return rows


def check_pure(rep, page):
    """(f) 純関数の自己テスト。equalScaleFit は等倍・収まる・縮め過ぎは断る、を格子状の入力で確かめる。"""
    r = page.evaluate(JS_PURE)
    frac = r["frac"]            # 横を縮めてよい下限（アプリの EQ_MIN_FRAC。値を変えても、その値に沿って働くかを見る）
    bad = []
    for c in r["fit"]:
        plotW, plotH, span, ymin, ymax = c["in"]; f = c["r"]
        pxx, pxy = plotW / span, plotH / (ymax - ymin)
        if f["ok"]:
            eq = abs((plotH / (f["ymax"] - f["ymin"])) - (f["used"] / span)) < 1e-9          # 縦の1mあたりpx＝横の1mあたりpx
            fits = f["ymin"] <= ymin + 1e-9 and f["ymax"] >= ymax - 1e-9 and f["used"] <= plotW + 1e-9   # 箱が描画枠に収まる
            centred = abs((f["ymin"] + f["ymax"]) / 2 - (ymin + ymax) / 2) < 1e-9
            big = f["used"] / span >= frac * pxx - 1e-9                                        # 横を縮めすぎていない
            if not (eq and fits and centred and big): bad.append(("ok", c["in"], f))
        else:
            if not (f["used"] == plotW and f["ymin"] == ymin and f["ymax"] == ymax and min(pxx, pxy) < frac * pxx): bad.append(("ng", c["in"], f))
    n_ok = sum(1 for c in r["fit"] if c["r"]["ok"])
    rep.check("equalScaleFit: 1:1にできる入力は縦横同倍率・箱が枠に収まる・中央、できない入力は断って何も変えない", len(r["fit"]), [b[1] for b in bad],
              f"1:1にできる{n_ok}件・断る{len(r['fit']) - n_ok}件")
    want_side = {  # (e0, e1, crestSide) → 期待
        (10, 5, None): "左=高い側 / 右=低い側", (10, 5, "left"): "左=高い側(崖上) / 右=低い側(崖下)", (10, 5, "right"): "左=高い側 / 右=低い側",
        (5, 10, "left"): "左=低い側 / 右=高い側", (5, 10, "right"): "左=低い側(崖下) / 右=高い側(崖上)",
        (5, 5.3, None): "左右の端はほぼ同じ標高", (5, 5.5, "left"): "左=低い側 / 右=高い側", (5, 5.4, "left"): "左右の端はほぼ同じ標高"}
    bad_s = [c["in"] for c in r["side"] if want_side[tuple(c["in"])] != c["r"]]
    rep.check("chartSideLabel: 高い側・低い側・崖の側が食い違う時は（崖上）を付けない・ほぼ同じ標高", len(r["side"]), bad_s)
    want_t = {(0.52, "off"): "縦倍率 ×0.5", (0.949, "off"): "縦倍率 ×0.9", (0.95, "off"): "縦横1:1", (1, "on"): "縦横1:1", (1.05, "off"): "縦横1:1",
              (1.0501, "off"): "縦倍率 ×1.1", (2.26, "off"): "縦倍率 ×2.3", (0.2, "fallback"): "縦倍率 ×0.2（1:1にできず自動）", (0.2, "on"): "縦倍率 ×0.2"}
    bad_t = [c["in"] for c in r["text"] if want_t[tuple(c["in"])] != c["r"]]
    rep.check("exagText: 1±0.05 は縦横1:1・それ以外は縦倍率 ×N.N・自動のまま落ちた時の添え書き", len(r["text"]), bad_t)


def check_synth(rep, page):
    """(b)(c) 合成の断面で、実データに無い枝（縦を広げる・縦に長くて自動のまま・両端がほぼ同じ高さ・崖の側が高い側と食い違う）を描いて確かめる。"""
    specs = [
        {"name": "緩い斜面(縦が余る)", "len": 100, "f": "0.04*d"},
        {"name": "中くらい(横を縮める)", "len": 60, "f": "0.4*d"},
        {"name": "縦に長い(横を縮めすぎる)", "len": 40, "f": "3*d"},
        {"name": "下る(左が高い)", "len": 60, "f": "24-0.4*d"},
        {"name": "ほぼ平ら", "len": 60, "f": "10+0.2*Math.sin(d)"},
        {"name": "谷(左が高く崖は右＝低い側)", "len": 60, "f": "d<=30 ? 10-0.33*d : 0.13*(d-30)", "picks": [[30, 0.1], [60, 3.9]]},
        {"name": "登る＋崖は右(高い側と一致)", "len": 60, "f": "0.4*d", "picks": [[10, 4], [50, 20]]},
    ]
    rows = {(r["name"], r["eqReq"]): r for r in page.evaluate(JS_SYNTH, specs)}
    g = lambda n, e: rows[(n, e)]
    bad = []
    # 緩い斜面: 縦を広げて1:1（枠の左右の余白は基本のまま・線は上下の中央）
    off, on = g("緩い斜面(縦が余る)", False), g("緩い斜面(縦が余る)", True)
    ok = (on["eq"] == "on" and abs(on["ml"] - ML0) < 0.5 and abs(on["mr"] - MR0) < 0.5 and abs(px_ratio(on) - 1) <= TOL_ONE and px_ratio(off) > 1.5
          and abs((on["minY"] + on["maxY"]) / 2 - (on["mt"] + on["H"] - on["mb"]) / 2) < 1.5 and on["btn"]["primary"])
    if not ok: bad.append(("緩い斜面", on["eq"], on["ml"], px_ratio(on)))
    # 縦倍率<1の断面（中くらい・縦に長い）: 自動スケールの縦倍率が EQ_MIN_FRAC 以上なら横を縮めて1:1、未満なら縮めすぎるので自動スケールのまま・理由を出す
    frac = page.evaluate("()=>EQ_MIN_FRAC")
    for name in ("中くらい(横を縮める)", "縦に長い(横を縮めすぎる)"):
        off, on = g(name, False), g(name, True)
        r_off = px_ratio(off)
        if r_off >= frac:
            ok = (on["eq"] == "on" and on["ml"] > ML0 + 10 and abs(px_ratio(on) - 1) <= TOL_ONE and on["minY"] >= on["mt"] - 0.5
                  and on["maxY"] <= on["H"] - on["mb"] + 0.5 and on["btn"]["primary"])
        else:
            ok = (on["eq"] == "fallback" and abs(px_ratio(on) - r_off) < 1e-6 and "1:1にできず自動" in on["top"] and "自動スケールで表示" in on["btn"]["title"]
                  and on["btn"]["primary"] and "fb" in on["topClass"])
        if not ok: bad.append((name, on["eq"], on["ml"], px_ratio(on), r_off))
    # 縦に長い断面は、自動スケールの縦倍率が小さすぎて（EQ_MIN_FRAC 未満）自動のままになる＝理由の出し方を確かめる枝が実際に通っていること
    tall = g("縦に長い(横を縮めすぎる)", True)
    if tall["eq"] != "fallback": bad.append(("縦に長い断面が自動のままの枝を通らない（合成の断面が EQ_MIN_FRAC より縦に長くない）", tall["eq"]))
    rep.check("1:1の三つの枝（縦を広げる／横を縮める／縦に長くて自動のまま）が合成の断面で期待どおり", 3, [b[0] for b in bad], f"{bad}" if bad else "")
    # 軸ラベル（描画の配線: drawChart と drawPicks の axisXTitle）
    want = {("下る(左が高い)", False): "左=高い側 / 右=低い側", ("中くらい(横を縮める)", False): "左=低い側 / 右=高い側",
            ("ほぼ平ら", False): "左右の端はほぼ同じ標高",
            ("谷(左が高く崖は右＝低い側)", False): "左=高い側 / 右=低い側",          # 崖の上端は右＝低い端の側なので（崖上）は付かない
            ("登る＋崖は右(高い側と一致)", False): "左=低い側(崖下) / 右=高い側(崖上)"}
    bad_a = [k for k, w in want.items() if not (rows[k]["axis"] or "").endswith(w)]
    rep.check("軸ラベルが合成の断面（下る・登る・ほぼ平ら・谷・崖の側が一致／食い違い）の両端の高さから出る", len(want), bad_a)
    # 手動で崖の2点を選び直した時（drawPicks だけが走る）も、軸ラベルの（崖上）（崖下）が追随する
    r = page.evaluate("""() => {
      const lonPerM = 1/(111320*Math.cos(35*Math.PI/180)), mk = (d,e) => ({dist:d, elev:e, lat:35, lon:139+d*lonPerM});
      const keep = {sm:SAMPLES, pk:picks, bs:BAND_STRIPS, cs:curStrip, fv:chartFullView, eq:chartEqualScale};
      try {
        SAMPLES = [...Array(121).keys()].map(i => mk(i*0.5, 0.4*i*0.5)); BAND_STRIPS = []; curStrip = -1; chartFullView = true; chartEqualScale = false;
        picks = []; drawChart(); const a = document.querySelector('#chart text.axis-x').textContent;
        picks = [mk(10,4), mk(50,20)]; drawPicks(); const b = document.querySelector('#chart text.axis-x').textContent;
        return {a, b};
      } finally { SAMPLES = keep.sm; picks = keep.pk; BAND_STRIPS = keep.bs; curStrip = keep.cs; chartFullView = keep.fv; chartEqualScale = keep.eq; }
    }""")
    rep.check("崖の2点を選び直すと（drawPicks だけ）軸ラベルの（崖上）（崖下）が追随する", 1,
              [] if (r["a"].endswith("左=低い側 / 右=高い側") and r["b"].endswith("左=低い側(崖下) / 右=高い側(崖上)")) else [r])


def run_site(page, rep, site, args):
    """1物件分: 帯を生成して全断面を開く。"""
    t0 = time.time()
    page.evaluate("(s)=>{ switchSite(s); }", site)
    page.wait_for_timeout(300)
    n = page.evaluate("async () => { await generateBand(); return BAND_STRIPS.length; }")
    idx = page.evaluate("()=>BAND_STRIPS.map((s,i)=>i).filter(i=>BAND_STRIPS[i].base||BAND_STRIPS[i].cyan)")
    prog = page.evaluate("()=>document.getElementById('bandProg').textContent")
    rep.say(f"##### 物件 {site}: 帯{n}断面中 検出{len(idx)}本（生成 {time.time() - t0:.0f}秒）  {prog}")
    if not idx:
        rep.say("  検出なし（検査対象なし）"); return
    page.evaluate(JS_HELPERS)
    pick = lambda lst: sorted({lst[round(k * (len(lst) - 1) / 4)] for k in range(5)})   # 代表5本（先頭・1/4・中央・3/4・末尾）
    reps = pick(idx)

    # ---- 生成直後(fresh)：全断面を OFF で（倍率・軸ラベル・重なり・注記）----
    fresh = page.evaluate(JS_SWEEP, {"indices": idx, "eq": False})
    rows = [(f["i"] + 1, f) for f in fresh]
    rep.say("== 縦倍率・軸ラベル・文字の重なり: 生成直後の全断面（1:1ボタンOFF）==")
    check_exag_label(rep, "生成直後(fresh)", rows)
    check_axis(rep, "生成直後(fresh)", rows)
    check_note(rep, "生成直後(fresh)", rows)
    check_overlap(rep, "生成直後(fresh)", rows)
    # ---- 1:1 ON：代表断面はボタンを押して詳しく、全断面は ON のまま重なり・倍率を見る ----
    rep.say("== 縦横1:1ボタン（実際に押す）: 生成直後の代表5断面 ==")
    check_toggle(page, rep, "生成直後(fresh)", reps)
    fresh_on = page.evaluate(JS_SWEEP, {"indices": idx, "eq": True})
    rows_on = [(f["i"] + 1, f) for f in fresh_on]
    rep.say("== 縦横1:1 ON のまま全断面を開く ==")
    check_exag_label(rep, "生成直後(fresh)・1:1 ON", rows_on)
    check_overlap(rep, "生成直後(fresh)・1:1 ON", rows_on)
    page.evaluate("()=>{ chartEqualScale = false; }")

    # ---- 保存呼び出し(restored)：低い側から始まる線＝軸ラベルの左右が固定文字列だと逆になる ----
    saved = page.evaluate("()=>{ const r = localStorage.getItem(bandAutoKey()); return r ? JSON.parse(r) : null; }")
    if saved and ((saved.get("L") or saved.get("L2"))):
        page.evaluate("()=>{ clearBand(); }")
        ok = page.evaluate("()=>loadBandAuto()")
        m = page.evaluate("()=>BAND_STRIPS.length")
        rep.say(f"== 保存呼び出し後(restored) {m}本（loadBandAuto={ok}）==")
        ridx = list(range(m))
        res = page.evaluate(JS_SWEEP, {"indices": ridx, "eq": False})
        rrows = [(r["i"] + 1, r) for r in res]
        check_exag_label(rep, "保存呼び出し後(restored)", rrows)
        cnt = check_axis(rep, "保存呼び出し後(restored)", rrows)
        if cnt["high-right"] == 0:
            rep.fails.append(("復元断面に『左が低い』線が1本も無く、軸ラベルの逆向きを確かめられていない", 1, ["restored"]))
            rep.say("  [NG ] 復元断面に『左が低い』線が1本も無い（軸ラベルの逆向きの検査が空振り）")
        check_note(rep, "保存呼び出し後(restored)", rrows)
        check_overlap(rep, "保存呼び出し後(restored)", rrows)
        rreps = pick(ridx)
        rep.say("== 縦横1:1ボタン（実際に押す）: 保存呼び出し後の代表5断面 ==")
        check_toggle(page, rep, "保存呼び出し後(restored)", rreps)
        res_on = page.evaluate(JS_SWEEP, {"indices": ridx, "eq": True})
        check_overlap(rep, "保存呼び出し後(restored)・1:1 ON", [(r["i"] + 1, r) for r in res_on])
        page.evaluate("()=>{ chartEqualScale = false; }")
    else:
        rep.say("  ※ 帯が保存されなかった(検出が各色2本未満)ので復元断面の検査は対象外")

    # ---- 既定測線の単一断面（2H点が両側とも測線の外に出る）----
    rep.say("== 既定測線の単一断面（generateSection）==")
    s_off = page.evaluate(JS_SINGLE, False)
    check_exag_label(rep, "単一断面", [("単一断面", s_off)])
    check_axis(rep, "単一断面", [("単一断面", s_off)])
    check_note(rep, "単一断面", [("単一断面", s_off)])
    check_overlap(rep, "単一断面", [("単一断面", s_off)])
    check_toggle(page, rep, "単一断面", [], single=True)
    s_on = page.evaluate(JS_SINGLE, True)
    check_overlap(rep, "単一断面・1:1 ON", [("単一断面", s_on)])
    page.evaluate("()=>{ chartEqualScale = false; }")
    # ---- 画面が狭い時（描画枠が細い）にも、単一断面と代表断面で重ならない ----
    if args.narrow:
        w, h = (int(v) for v in args.narrow.split("x"))
        page.set_viewport_size({"width": w, "height": h}); page.wait_for_timeout(500)
        rep.say(f"== 画面が狭い時（{w}x{h}）==")
        nrows, nrows_on = [], []
        for eq, dst in ((False, nrows), (True, nrows_on)):
            dst.append(("単一断面", page.evaluate(JS_SINGLE, eq)))
            for st in page.evaluate(JS_SWEEP, {"indices": reps, "eq": eq}): dst.append((st["i"] + 1, st))
        check_exag_label(rep, f"狭い画面({w}x{h})", nrows)
        check_overlap(rep, f"狭い画面({w}x{h})", nrows)
        check_overlap(rep, f"狭い画面({w}x{h})・1:1 ON", nrows_on)
        page.evaluate("()=>{ chartEqualScale = false; }")
        page.set_viewport_size({"width": args.vw, "height": args.vh}); page.wait_for_timeout(500)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT, help="index.html のあるフォルダ（既定: このスクリプトの親）")
    ap.add_argument("--site", action="append", help="物件ID（複数可。既定 hannan）")
    ap.add_argument("--viewport", default="1280x900", help="ブラウザの大きさ（既定 1280x900）")
    ap.add_argument("--narrow", default="960x720", help="画面が狭い時の大きさ（単一断面と代表断面を追加で確かめる。空文字で省略）")
    ap.add_argument("--elev-cache", help="標高APIの応答を貯めるJSONファイル（開発用。省略時は国土地理院の実データを毎回取る）")
    args = ap.parse_args()
    args.vw, args.vh = (int(v) for v in args.viewport.split("x"))
    sites = args.site or ["hannan"]
    rep = Report()
    srv = None
    from playwright.sync_api import sync_playwright
    cache = {}
    if args.elev_cache and os.path.exists(args.elev_cache):
        cache = json.load(open(args.elev_cache, encoding="utf-8"))
    try:
        port = free_port()
        srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=args.root,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        with sync_playwright() as p:
            br = p.chromium.launch(headless=True, channel="chrome")
            try:
                ctx = br.new_context(viewport={"width": args.vw, "height": args.vh})
                if args.elev_cache:
                    def route(r):
                        v = cache.get(r.request.url)
                        if v is None:
                            v = r.fetch().text(); cache[r.request.url] = v
                        r.fulfill(status=200, content_type="application/json", body=v, headers={"access-control-allow-origin": "*"})
                    ctx.route("**/getelevation.php*", route)
                page = ctx.new_page()
                errs = []
                page.on("pageerror", lambda e: errs.append(str(e)))
                page.on("dialog", lambda d: d.accept())
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load")
                page.wait_for_timeout(1500)
                page.evaluate("()=>{ try{localStorage.clear();}catch(e){} }")
                page.reload(wait_until="load"); page.wait_for_timeout(1500)
                for site in sites:
                    run_site(page, rep, site, args)
                    rep.say()
                rep.say("== 純関数の自己テスト・合成の断面・状態の持ち越し ==")
                page.evaluate(JS_HELPERS)
                check_pure(rep, page)
                check_synth(rep, page)
                head = page.evaluate("()=>document.querySelector('#section .sec-head .muted').textContent")
                rep.check("断面図ヘッダーが線の向きを『上→下』と決めつけない（始点→終点（左→右））", 1, [] if ("(上側)" not in head and "始点→終点" in head) else [head])
                pr = page.evaluate(JS_PERSIST)
                rep.check("chartEqualScale は resetSectionState()・switchSite() でリセットしない（表示の好み）", 3,
                          [k for k in ("afterReset", "afterSwitch", "afterSwitchBack") if pr[k] is not True], f"{pr}")
                rep.check("検査中に pageerror が出ない", 1, errs[:3])
            finally:
                br.close()
    finally:
        if srv: srv.kill()
        if args.elev_cache:
            try: json.dump(cache, open(args.elev_cache, "w", encoding="utf-8"))
            except Exception as e: print("標高キャッシュの保存に失敗", e)
    if rep.fails:
        print("\n" + "=" * 60 + f"\n落ちた検査 {len(rep.fails)} 種:")
        for name, cnt, ids in rep.fails:
            print(f"  - {name}: {cnt}件 断面={ids}")
        sys.exit(1)
    print("すべての検査に合格")


if __name__ == "__main__":
    main()
