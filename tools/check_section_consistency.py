# -*- coding: utf-8 -*-
# @owns 断面図チャートと2H影響帯の整合性の実機回帰確認
"""ヘッドレスChrome(Playwright)で index.html を開き、2H影響帯を生成して、
「帯の断面を開いたチャートが、帯が使った崖をそのまま見せているか」を全断面で突合する回帰確認。

検査の単位（docs/task_20261008_section_audit.md の受入条件と1対1）:
  単位0 B4  帯の2H起点は、赤(崖上=敷地が崖下)でもシアン(敷地が崖上)でも「崖下端」。
            reach が「崖下端から土地側へ 2H」の理論点と 0.5m 以内。base(崖ヘリ線)も崖下端。
            --baseline-dir を渡すと、修正前の dump と比べて「赤は不変・シアンは 2H ベクトル不変で外側へ平行移動」を確かめる。
  単位1 B2  チャート側の崖(picks)が帯の崖(foot/crest)と 0.1m 未満で一致し、H差 0。
            B3  その崖が isCliffPair() で「がけ該当」になり、地図に2H到達点が出る。
            保存呼び出し(loadBandAuto＝共有URL復元と同じ buildSharedBand 経路)でも同じ。
            旧4要素の共有URL(#d=)でも帯が従来どおり描かれる（互換）。
  単位2a B5 崖の最高部が土地側の切り口で止まった(short)断面は、土地の内側へ10mずつ延長して再判定する。
            延長を採用した断面は 崖下端不変(<0.01m)・H が延長前以上・twoH＝倍率×H・reach が延長後の理論点と一致。
            全区間 detectCore の H との独立な突合、延長再判定の自己テスト（合成断面）、detectCore() の呼び出し元の静的検査。
            --pre-b5-dir を渡すと、B5より前のコードの dump と比べて short の本数・使用可面積・延長しなかった断面の不変を確かめる。
  単位2 B1  2H点は崖下端から崖下側・崖上側の両方に描かれ（地図・チャート・確定・サマリ）、強調される側（赤＝崖下側／シアン＝崖上側）が
            帯の reach と同じ点・同じ側（生成直後 0.5m以内・復元は H差とずれの分だけ許容）。測線の外の点は端に印＋『線外◯m先』。
            twoHBoth / emphasizedTwoHSide の自己テスト、twoHSign / twoHDir を呼ぶのは twoHBoth だけという静的検査（漏れ検出）。

使い方:
  python tools/check_section_consistency.py                       # 函南(hannan)を全検査
  python tools/check_section_consistency.py --site hannan --site hirai --units 0,1,2a,2
  python tools/check_section_consistency.py --dump-dir D          # 計測値を D/<site>.json に保存
  python tools/check_section_consistency.py --baseline-dir D      # B4より前の dump と比べる(単位0)
  python tools/check_section_consistency.py --pre-b5-dir D        # B5より前の dump と比べる(単位2a)
  python tools/check_section_consistency.py --from-dump-dir D     # ブラウザを使わず保存済み dump を再検査

1件でも落ちたら exit 1 で、検査名・件数・断面番号を出す。
ブラウザ: playwright(channel="chrome")。HTTPサーバーは python -m http.server をサブプロセスで起動し終了時に必ず kill。
標高は国土地理院の標高API(ライブ)。函南の帯生成は約90秒。
ブラウザ側で実行する計測プローブ(JS)は check_section_consistency_probes.js（1,000行の上限のため切り出した）。"""
import argparse, json, math, os, socket, subprocess, sys, time
from urllib.parse import quote

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ROOT = os.path.dirname(HERE)

# ---- 受入条件のしきい値（指示書 docs/task_20261008_section_audit.md §2 と同じ） ----
TOL_REACH_M = 0.5        # 単位0: reach と理論点の距離
TOL_BASE_FOOT_M = 0.01   # 単位0: base は foot そのもの
TOL_PICK_M = 0.1         # 単位1: picks と帯の foot/crest の距離（同一サンプルなら 0）
TOL_H = 1e-6             # 単位1: H差 0
TOL_RESTORE_POS_M = 0.6  # 復元: 最近傍サンプルへの吸着で許される位置ずれ（間隔0.5m/2 + 座標丸め0.1m）。復元の本体検査はこちら
# 復元: 生成時の H との差の上限。再サンプリングで点がずれると DEM(1m格子)の隣のセルに落ちて標高が段差分(急斜面で最大0.7m/セル)
# 変わるので、H は生成時と一致しない（函南で最大0.7m・平井シアンで0.6m）。粗い誤吸着(数m)を見つけるための緩い上限で、位置の検査が本体
TOL_RESTORE_H = 1.5
TOL_VEC_M = 0.01         # 修正前後の比較: 2Hベクトル／赤の reach の不変性
TOL_FOOT_M = 0.01        # 単位2a: 延長を採用した断面の崖下端は延長前と同じ点
TOL_FULL_H_M = 0.5       # 単位2a: 延長後の H は『その断面の全区間を detectCore にかけた H』を超えない（独立な突合。0.5m＝平滑化の差）


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


# ======================================================================
# ブラウザ側の計測（値を集めるだけ。合否の判定は Python 側に置く）
# JS は tools/check_section_consistency_probes.js（「//== 名前 ==」の行で区切った関数式の集まり）。
# 1,000行の上限(file-size-guard)に近づいたため 2026-10 に別ファイルへ切り出した。
# ======================================================================
PROBES_PATH = os.path.join(HERE, "check_section_consistency_probes.js")


def load_probes():
    """プローブ(JS)ファイルを「//== 名前 ==」の行で分割して {名前: 関数式の文字列} にする。"""
    import re
    text = open(PROBES_PATH, encoding="utf-8").read()
    parts = re.split(r"^//==\s*(\w+)\s*==[ \t]*$", text, flags=re.M)
    # parts = [前書き, 名前1, 本体1, 名前2, 本体2, ...]
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


PROBES = load_probes()


def collect(root, site, port, headless=True):
    """ブラウザで1物件分を計測して dict を返す。"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(headless=headless, channel="chrome")
        try:
            ctx = br.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            logs = []
            page.on("console", lambda m: logs.append(f"[{m.type}] {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))
            dialogs = []
            page.on("dialog", lambda d: (dialogs.append(d.message[:120]), d.accept()))
            base_url = f"http://127.0.0.1:{port}/index.html"
            page.goto(base_url, wait_until="load")
            page.wait_for_timeout(1500)
            page.evaluate("()=>{ try{localStorage.clear();}catch(e){} }")
            page.reload(wait_until="load"); page.wait_for_timeout(1500)
            res = page.evaluate(PROBES["COLLECT"], site)
            res["console"] = [l for l in logs if "404" not in l][:30]
            res["dialogs"] = dialogs[:10]
            res["unitTests"] = page.evaluate(PROBES["UNIT_TESTS"])

            def shared_url(L, L2):
                st = {"site": site,
                      "s": [res["siteAdj"]["lat"], res["siteAdj"]["lon"], res["siteAdj"]["rot"], res["siteAdj"]["scale"]],
                      "p": [res["params"][k] for k in ("pH", "pAng", "pMul", "pWin", "pExcl", "p10", "pStep")],
                      "L": L, "g": 1}
                if L2: st["L2"] = L2
                return base_url + "#d=" + quote(json.dumps(st, separators=(",", ":")))

            def open_shared(L, L2, script=None):
                """L/L2 を焼き込んだ共有URL(#d=)を新しいページで開き、代表断面が出るまで待って script の結果を返す。"""
                pg = ctx.new_page()
                pg.on("dialog", lambda d: d.accept())
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                try:
                    pg.goto(shared_url(L, L2), wait_until="load")
                    r = pg.evaluate(script or PROBES["SHARED_STATE"])
                finally:
                    pg.close()
                r["pageerrors"] = errs[:5]
                return r

            # ---- 共有URL互換①：アプリ自身が保存した L/L2 を、旧4要素／新8要素にして開く ----
            res["urlCompat"] = {}
            saved = res.get("saved")
            if saved and (saved.get("L") or saved.get("L2")):
                for label, four in (("old4", True), ("new8", False)):
                    cut = (lambda arr: [a[:4] for a in arr]) if four else (lambda arr: arr)
                    res["urlCompat"][label] = open_shared(cut(saved.get("L") or []), cut(saved.get("L2") or []) or None)

            # ---- 帯の断面を開いた状態での操作：新8要素のURL（帯の崖を表示）と旧4要素のURL（従来の自動判定）の両方 ----
            res["uiFlows"] = {}
            if saved and (saved.get("L") or saved.get("L2")):
                L_, L2_ = saved.get("L") or [], saved.get("L2") or None
                res["uiFlows"]["new8"] = open_shared(L_, L2_, PROBES["UI_FLOWS"])
                res["uiFlows"]["old4"] = open_shared([a[:4] for a in L_], [a[:4] for a in L2_] if L2_ else None, PROBES["UI_FLOWS"])

            # ---- 共有URL互換②：生成直後の foot/crest から8要素を『検査側で』組み立てて開く（保存対象外の単独検出＝赤も含む）。
            #      アプリの書式（bandLine）に頼らず検査側で書式を持つ＝書式の取り違えを検出できる。
            #      あわせて崖の座標が線から大きく外れた壊れたURLでも落ちず、従来の自動判定へ戻ること。
            res["urlSynthetic"] = {}
            f6 = lambda x: round(x, 6)

            def perp_offset_deg(strip, meters=100.0):
                """断面線(startLL→endLL)に直交する向きへ meters ずらす量(緯度経度の度)。線の上に乗らない＝どのサンプルにも吸着できない崖座標を作る
                （線に沿ってずらすと、断面線を延ばして吸着してしまう＝それは壊れたURLではなく『遠い所に崖があるURL』）"""
                lat0 = strip["startLL"]["lat"]
                e = (strip["endLL"]["lon"] - strip["startLL"]["lon"]) * math.cos(math.radians(lat0))
                n = strip["endLL"]["lat"] - strip["startLL"]["lat"]
                length = math.hypot(e, n) or 1.0
                pe, pn = -n / length, e / length
                return pn * meters / 111320.0, pe * meters / (111320.0 * math.cos(math.radians(lat0)))

            for side in ("red", "cyan"):
                items = [(s, s[side]) for s in res["strips"] if s.get(side) and s[side].get("foot") and s[side].get("crest")]
                if not items: continue

                def line(sd, dlat=0.0, dlon=0.0):
                    return [f6(sd["base"]["lat"]), f6(sd["base"]["lon"]), f6(sd["reach"]["lat"]), f6(sd["reach"]["lon"]),
                            f6(sd["foot"]["lat"] + dlat), f6(sd["foot"]["lon"] + dlon), f6(sd["crest"]["lat"] + dlat), f6(sd["crest"]["lon"] + dlon)]
                rep_idx = len(items) // 2          # selectRepresentative() が開く断面（真ん中）
                exp = items[rep_idx][1]
                for label in ("ok", "tampered"):
                    dlat, dlon = perp_offset_deg(items[rep_idx][0]) if label == "tampered" else (0.0, 0.0)
                    lines = [line(sd, dlat, dlon) if i == rep_idx else line(sd) for i, (_, sd) in enumerate(items)]
                    r = open_shared(lines if side == "red" else [], lines if side == "cyan" else None)
                    r.update({"n": len(items), "repIndex": rep_idx,
                              "expected": {"foot": exp["foot"], "crest": exp["crest"], "H": exp["crest"]["elev"] - exp["foot"]["elev"]}})
                    res["urlSynthetic"][f"{side}:{label}"] = r
            return res
        finally:
            br.close()


# ======================================================================
# 幾何ヘルパー（アプリの haversine / 平面近似とは独立に書く＝突合の独立性）
# ======================================================================
R_EARTH = 6371000.0


def hv(a, b):
    f1, f2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lon"] - a["lon"]); dp = f2 - f1
    s = math.sin(dp / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(s))


def to_en(p, o):
    """原点 o からの東・北メートル（等距円筒近似。数十m〜百m規模なら誤差は cm 級）"""
    return ((p["lon"] - o["lon"]) * math.cos(math.radians(o["lat"])) * (math.pi / 180) * R_EARTH,
            (p["lat"] - o["lat"]) * (math.pi / 180) * R_EARTH)


def theoretical_reach(strip, side, mul, centroid):
    """崖下端 foot から、断面線に沿って土地(敷地重心)のある側へ mul*H だけ進んだ点との距離を返す。
    断面線の向きは startLL→endLL。土地の側は『foot→敷地重心』と断面線の内積の符号で決める
    （コード側の intoSign には頼らない）。"""
    foot = side["foot"]
    if not foot: return None
    o = foot
    s0, s1 = to_en(strip["startLL"], o), to_en(strip["endLL"], o)
    dx, dy = s1[0] - s0[0], s1[1] - s0[1]
    L = math.hypot(dx, dy) or 1.0
    dx, dy = dx / L, dy / L
    ce = to_en(centroid, o)
    sgn = 1.0 if (ce[0] * dx + ce[1] * dy) >= 0 else -1.0
    T = mul * (side["crest"]["elev"] - foot["elev"])
    px, py = sgn * dx * T, sgn * dy * T
    r = to_en(side["reach"], o)
    return math.hypot(r[0] - px, r[1] - py), T


def parse_usable(text):
    """bandResult の本文から『使用可能 約N㎡』の N を取る。"""
    import re
    m = re.search(r"使用可能[^：]*：\s*約\s*([\d,]+)\s*㎡", text or "")
    return int(m.group(1).replace(",", "")) if m else None


# ======================================================================
# 検査（1つの検査は 失敗の断面リスト を返す。単位2の検査はここに足す）
# ======================================================================
class Report:
    def __init__(self):
        self.lines = []
        self.fails = []   # (検査名, 件数, 断面一覧)

    def say(self, s=""):
        self.lines.append(s); print(s)

    def check(self, name, total, bad, note=""):
        """bad: 失敗した断面の識別子リスト。total: 検査対象の本数。"""
        ok = max(0, total - len(bad))   # 1件の検査に失敗理由が複数並ぶ場合に負にならないよう下限0
        mark = "OK " if not bad else "NG "
        extra = f"  {note}" if note else ""
        self.say(f"  [{mark}] {name}: {ok}/{total}{extra}" + ("" if not bad else f"  失敗={bad[:20]}"))
        if bad: self.fails.append((name, len(bad), bad[:20]))


def sides_of(strip):
    out = []
    if strip.get("red"): out.append(("red", strip["red"]))
    if strip.get("cyan"): out.append(("cyan", strip["cyan"]))
    return out


def check_b4(rep, d, baseline):
    """単位0（B4）: 2Hの起点は両側とも崖下端。"""
    rep.say("== 単位0 (B4): 帯の2H起点＝崖下端 ==")
    mul = d["mul"]
    cen = d["siteCentroid"]
    for kind in ("red", "cyan"):
        rows = [(s["i"], s, s[kind]) for s in d["strips"] if s.get(kind)]
        if not rows:
            rep.say(f"  [{kind}] 検出なし"); continue
        have_foot = [r for r in rows if r[2].get("foot")]
        rep.say(f"  [{kind}] {len(rows)}本（foot/crest 保存あり {len(have_foot)}本）")
        if have_foot:
            bad_base = [i for i, st, sd in have_foot if hv(sd["base"], sd["foot"]) > TOL_BASE_FOOT_M]
            rep.check(f"{kind}: 崖ヘリ線(base)が崖下端(foot)そのもの(<{TOL_BASE_FOOT_M}m)", len(have_foot), bad_base)
            gaps = []
            bad_reach = []
            for i, st, sd in have_foot:
                r = theoretical_reach(st, sd, mul, cen)
                gaps.append((r[0], i))
                if r[0] >= TOL_REACH_M: bad_reach.append((i, round(r[0], 2)))
            mx = max(gaps)
            rep.check(f"{kind}: reach と『崖下端から土地側へ2H』の理論点の距離 <{TOL_REACH_M}m", len(have_foot), bad_reach,
                      f"max={mx[0]:.3f}m(断面{mx[1]})")
            bad_t = [i for i, st, sd in have_foot if abs(sd["twoH"] - mul * (sd["crest"]["elev"] - sd["foot"]["elev"])) > 1e-6]
            rep.check(f"{kind}: twoH = 倍率×(crest-foot標高差)", len(have_foot), bad_t)
        else:
            rep.say("    ※ このコードは foot/crest を保存していない(B2前)ので理論点との直接比較は不可。baseline 比較で見る")
    if baseline:
        rep.say("  --- 修正前(baseline)との比較 ---")
        bs = {s["i"]: s for s in baseline["strips"]}
        for kind in ("red", "cyan"):
            rows = [(s["i"], s, bs.get(s["i"])) for s in d["strips"] if s.get(kind)]
            if not rows: continue
            miss = [i for i, s, b in rows if not b or not b.get(kind)]
            rep.check(f"{kind}: 修正前と同じ断面で検出されている", len(rows), miss)
            rows = [r for r in rows if r[2] and r[2].get(kind)]
            if kind == "red":
                bad = [(i, round(hv(s["red"]["reach"], b["red"]["reach"]), 3)) for i, s, b in rows
                       if hv(s["red"]["reach"], b["red"]["reach"]) >= TOL_VEC_M or hv(s["red"]["base"], b["red"]["base"]) >= TOL_VEC_M]
                mx = max((hv(s["red"]["reach"], b["red"]["reach"]) for i, s, b in rows), default=0)
                rep.check(f"red: reach/base が修正前と不変(<{TOL_VEC_M}m)", len(rows), bad, f"max差={mx:.4f}m")
            else:
                # B5（単位2a）で崖の最高部を土地の内側へ延ばして H を大きくした断面（ext.adopted）は、修正前(B4前)と H が違うのが正しい。
                # その断面は『延長前の H(ext.H0) が修正前と同じ・2H の向きが修正前と同じ』に読み替える（長さ＝倍率×延長後のH は単位2aの検査が見る）。
                # 延長しなかった断面は従来どおり H・2Hベクトルとも不変。
                ext_of = lambda sd: bool(sd.get("ext") and sd["ext"].get("adopted"))
                bad_vec, moves, n_ext = [], [], 0
                for i, s, b in rows:
                    o = b["cyan"]["base"]
                    nb, nr = to_en(s["cyan"]["base"], o), to_en(s["cyan"]["reach"], o)
                    ob, orr = (0.0, 0.0), to_en(b["cyan"]["reach"], o)
                    v_new = (nr[0] - nb[0], nr[1] - nb[1]); v_old = (orr[0] - ob[0], orr[1] - ob[1])
                    if ext_of(s["cyan"]):
                        n_ext += 1
                        lo_ = math.hypot(*v_old) or 1.0
                        dv = abs(v_new[0] * v_old[1] - v_new[1] * v_old[0]) / lo_      # 向きのずれ（修正前の2H方向に直交する成分）
                    else:
                        dv = math.hypot(v_new[0] - v_old[0], v_new[1] - v_old[1])
                    if dv >= TOL_VEC_M: bad_vec.append((i, round(dv, 3)))
                    moves.append(hv(s["cyan"]["base"], b["cyan"]["base"]))
                rep.check(f"cyan: 2Hベクトル(base→reach)が修正前と不変(<{TOL_VEC_M}m)＝帯が外側へ平行移動しただけ", len(rows), bad_vec,
                          f"（B5で延長した{n_ext}本は向きだけ比べる）" if n_ext else "")
                if moves:
                    ms = sorted(moves)
                    rep.say(f"    base の移動量（修正前の上端→崖下端の水平距離）: min={ms[0]:.1f}m 中央={ms[len(ms)//2]:.1f}m max={ms[-1]:.1f}m")
                hb = []
                for i, s, b in rows:
                    h_now = (s["cyan"]["ext"]["H0"] if ext_of(s["cyan"]) else s["cyan"]["H"]) or 0
                    if abs(h_now - (b["cyan"]["H"] or 0)) > 1e-6: hb.append((i, b["cyan"]["H"], s["cyan"]["H"]))
                rep.check("cyan: H が修正前と不変", len(rows), [x[0] for x in hb],
                          f"（B5で延長した{n_ext}本は延長前の H(ext.H0) を比べる）" if n_ext else "")
        ub, ua = parse_usable(baseline.get("bandResultText")), parse_usable(d.get("bandResultText"))
        if ub is None or ua is None:
            rep.say("  セル集計『使用可』: 帯が成立しない(検出が各色2本未満)ため集計なし")
        else:
            rep.say(f"  セル集計『使用可』: 修正前 {ub} ㎡ → 修正後 {ua} ㎡（{ua-ub:+d} ㎡）")
            if any(s.get("cyan") for s in d["strips"]):
                rep.check("cyan がある物件で『使用可』面積が修正前より増える", 1, [] if ua > ub else ["使用可が増えていない"])
    else:
        ua = parse_usable(d.get("bandResultText"))
        rep.say(f"  セル集計『使用可』: {'集計なし(検出が各色2本未満)' if ua is None else f'{ua} ㎡'}（baseline 未指定のため比較なし）")


def check_b2_b3(rep, label, rows, orig_by_pos=None):
    """単位1（B2・B3）。rows: [{key, chart, strip(side dict の foot/crest を持つ)}]"""
    rep.say(f"== 単位1 (B2/B3): {label} ==")
    n = len(rows)
    if not n:
        rep.say("  対象なし"); return
    not_ok = [r["key"] for r in rows if not r["chart"]["ok"]]
    rep.check("チャートに崖が出る(picks 2点)", n, not_ok)
    rs = [r for r in rows if r["chart"]["ok"]]
    nf = [r["key"] for r in rs if not r["side"] or not r["side"].get("foot") or not r["side"].get("crest")]
    rep.check("帯の strip が foot/crest を持つ", len(rs), nf)
    rs2 = [r for r in rs if r["side"] and r["side"].get("foot") and r["side"].get("crest")]
    gf = [(r["key"], round(hv(r["chart"]["foot"], r["side"]["foot"]), 3)) for r in rs2 if hv(r["chart"]["foot"], r["side"]["foot"]) >= TOL_PICK_M]
    gc = [(r["key"], round(hv(r["chart"]["crest"], r["side"]["crest"]), 3)) for r in rs2 if hv(r["chart"]["crest"], r["side"]["crest"]) >= TOL_PICK_M]
    mxf = max((hv(r["chart"]["foot"], r["side"]["foot"]) for r in rs2), default=0)
    mxc = max((hv(r["chart"]["crest"], r["side"]["crest"]) for r in rs2), default=0)
    rep.check(f"picks の崖下端が帯の foot と一致(<{TOL_PICK_M}m)", len(rs2), gf, f"max={mxf:.4f}m")
    rep.check(f"picks の崖上端が帯の crest と一致(<{TOL_PICK_M}m)", len(rs2), gc, f"max={mxc:.4f}m")
    dh = [(r["key"], round(r["chart"]["H"] - (r["side"]["crest"]["elev"] - r["side"]["foot"]["elev"]), 4)) for r in rs2
          if abs(r["chart"]["H"] - (r["side"]["crest"]["elev"] - r["side"]["foot"]["elev"])) > TOL_H]
    rep.check("チャートの H が帯の crest-foot と一致(差0)", len(rs2), dh)
    bh = [(r["key"], round(r["chart"]["H"] - r["side"]["H"], 4)) for r in rs2 if r["side"].get("H") is not None and abs(r["chart"]["H"] - r["side"]["H"]) > TOL_H]
    nb = sum(1 for r in rs2 if r["side"].get("H") is not None)
    if nb: rep.check("チャートの H が帯が記録した H と一致(差0)", nb, bh)
    rep.check("autoDet.fromBand（帯の判定を表示している）", len(rs), [r["key"] for r in rs if not r["chart"]["fromBand"]])
    rep.check("isCliffPair() が true（がけ該当）", len(rs), [r["key"] for r in rs if not r["chart"]["isCliff"]])
    rep.check("readout が『該当の可能性』(verdict danger)", len(rs), [r["key"] for r in rs if "danger" not in r["chart"]["verdictClass"]])
    rep.check("地図に2H到達点マーカーが出る", len(rs), [r["key"] for r in rs if not r["chart"]["hasTwoHMarker"]])
    # 帯の検出が『崖の最高部が点列の端に達した(short)』の断面は、測線不足ではなく『崖が敷地の内側へさらに続く可能性』を出す
    nshort = sum(1 for r in rs if r["chart"]["status"] == "short")
    badw = [r["key"] for r in rs if (r["chart"]["status"] == "short") != r["chart"]["shortWarnBand"] or r["chart"]["shortWarnLine"]]
    rep.check("short の断面だけに『崖が敷地の内側へさらに続く可能性』の警告が出る（『測線不足』は出ない）", len(rs), badw, f"short={nshort}本")
    if orig_by_pos is not None:
        # 復元: 最初に生成した時の foot/crest（座標の丸め＋最近傍サンプルへの吸着で多少ずれる）と比べる
        pf, pc, ph = [], [], []
        mpf = mpc = mph = 0.0
        for r in rs2:
            o = orig_by_pos.get(r["key"])
            if not o: continue
            a, b = hv(r["chart"]["foot"], o["foot"]), hv(r["chart"]["crest"], o["crest"])
            hh = abs(r["chart"]["H"] - (o["crest"]["elev"] - o["foot"]["elev"]))
            mpf, mpc, mph = max(mpf, a), max(mpc, b), max(mph, hh)
            if a >= TOL_RESTORE_POS_M: pf.append((r["key"], round(a, 2)))
            if b >= TOL_RESTORE_POS_M: pc.append((r["key"], round(b, 2)))
            if hh >= TOL_RESTORE_H: ph.append((r["key"], round(hh, 2)))
        rep.check(f"復元した崖下端が生成時の foot と近い(<{TOL_RESTORE_POS_M}m)", len(rs2), pf, f"max={mpf:.2f}m")
        rep.check(f"復元した崖上端が生成時の crest と近い(<{TOL_RESTORE_POS_M}m)", len(rs2), pc, f"max={mpc:.2f}m")
        rep.check(f"復元した H が生成時の H と近い(<{TOL_RESTORE_H}m)", len(rs2), ph, f"max={mph:.2f}m")


def check_url_compat(rep, d):
    rep.say("== 共有URL互換（applyShared 経路で #d= を開く） ==")
    uc = d.get("urlCompat") or {}
    if not uc:
        rep.say("  保存データが無く未確認"); return
    want = len(d["restored"]) if d.get("restored") else None
    for label, name in (("old4", "旧4要素のURL"), ("new8", "新8要素のURL")):
        r = uc.get(label)
        if not r:
            rep.fails.append((f"URL互換 {name}: 計測できず", 1, [label])); rep.say(f"  [NG ] {name}: 計測できず"); continue
        rep.say(f"  {name}: 帯{r['nStrips']}本(赤{r['nRed']}/シアン{r['nCyan']})・帯ポリゴン{r['nPoly']}個・代表断面#{r['curStrip']+1 if r['curStrip']>=0 else '-'}"
                f" picks={r['nPicks']} fromBand={r['fromBand']} H={r['H']} 使用可={parse_usable(r['bandResultText'])}㎡")
        bad = []
        if want is not None and r["nStrips"] != want: bad.append(f"本数{r['nStrips']}≠{want}")
        if r["nPoly"] < 1: bad.append("帯ポリゴンなし")
        if r["nPicks"] != 2: bad.append("代表断面に崖が出ない")
        if r["pageerrors"]: bad.append(f"pageerror {r['pageerrors']}")
        if label == "old4" and r["fromBand"]: bad.append("4要素なのに fromBand")
        if label == "new8" and not r["fromBand"]: bad.append("8要素なのに fromBand でない")
        rep.check(f"{name}で帯が描かれ代表断面に崖が出る", 1, bad)
    a, b = parse_usable(uc.get("old4", {}).get("bandResultText")), parse_usable(uc.get("new8", {}).get("bandResultText"))
    rep.check("旧4要素と新8要素で帯の形(使用可面積)が同じ", 1, [] if (a is not None and a == b) else [f"{a} vs {b}"])


def check_url_synthetic(rep, d):
    """検査側で組み立てた8要素URL（赤の単独検出も含む）を開く。壊れた崖座標のURLは従来の自動判定へ戻ること。"""
    rep.say("== 共有URL（検査側で組み立てた8要素。保存対象外の単独検出＝赤を含む） ==")
    us = d.get("urlSynthetic") or {}
    if not us:
        rep.say("  対象なし（foot/crest を持つ帯が無い）"); return
    for key, r in us.items():
        side, label = key.split(":")
        exp = r["expected"]
        rep.say(f"  {key}: 帯{r['nStrips']}本 代表断面#{r['curStrip']+1 if r['curStrip']>=0 else '-'}(期待#{r['repIndex']+1}) picks={r['nPicks']} fromBand={r['fromBand']} H={r['H']}"
                f"（生成時 H={exp['H']:.1f}）")
        bad = []
        if r["pageerrors"]: bad.append(f"pageerror {r['pageerrors']}")
        if r["nStrips"] != r["n"]: bad.append(f"本数{r['nStrips']}≠{r['n']}")
        if label == "ok":
            if r["nPicks"] != 2: bad.append("代表断面に崖が出ない")
            if r["curStrip"] != r["repIndex"]: bad.append(f"代表断面#{r['curStrip']+1}≠#{r['repIndex']+1}")
            if not r["fromBand"]: bad.append("fromBand でない")
            if r["foot"] and hv(r["foot"], exp["foot"]) >= TOL_RESTORE_POS_M: bad.append(f"崖下端が{hv(r['foot'], exp['foot']):.2f}m ずれ")
            if r["crest"] and hv(r["crest"], exp["crest"]) >= TOL_RESTORE_POS_M: bad.append(f"崖上端が{hv(r['crest'], exp['crest']):.2f}m ずれ")
            if r["H"] is not None and abs(r["H"] - exp["H"]) >= TOL_RESTORE_H: bad.append(f"H差 {r['H'] - exp['H']:+.2f}m")
            rep.check(f"{side}: 8要素URLを開くと帯の崖(foot/crest)が復元される", 1, bad)
        else:
            # 従来の自動判定(runAuto＝その線の全区間を判定)へ戻るだけなので、崖が見つかるか(picks)はその線次第。
            # ここで見るのは『落ちない・帯の崖として扱わない・代表断面が開く』こと
            if r["fromBand"]: bad.append("壊れた崖座標なのに fromBand")
            if r["curStrip"] != r["repIndex"]: bad.append(f"代表断面#{r['curStrip']+1}≠#{r['repIndex']+1}")
            rep.check(f"{side}: 崖座標が線から外れたURLでも落ちず従来の自動判定に戻る", 1, bad)


def check_ui_flows(rep, d):
    """帯の断面を開いた状態での操作が、帯の崖のまま／従来どおりに動くこと（resetToAuto・判定パラメータ変更・断面の連続切替）。"""
    rep.say("== 帯の断面を開いた状態での操作（自動判定に戻す・判定パラメータ変更・断面の連続切替） ==")
    uf = d.get("uiFlows") or {}
    n8, o4 = uf.get("new8"), uf.get("old4")
    if not n8 or "afterReset" not in n8:
        rep.say("  保存データが無い／関数が無い(単位1より前のコード)ため対象外"); return
    same = lambda a, b: a["foot"] == b["foot"] and a["crest"] == b["crest"] and a["H"] == b["H"]
    i0 = n8["initial"]
    cases = [
        ("新8要素のURL: 代表断面が帯の崖(fromBand)で開く", i0["fromBand"] and i0["nPicks"] == 2),
        ("手動指定へ切り替えると cliffMode=manual", n8["manual"]["cliffMode"] == "manual"),
        ("resetToAuto(): 帯の判定へ戻る(foot/crest/H が開いた時と同じ)", n8["afterReset"]["cliffMode"] == "auto" and n8["afterReset"]["fromBand"] and same(n8["afterReset"], i0)),
        ("判定窓(pWin)を変えても帯の崖のまま(foot/crest/H不変)", n8["afterWin"]["fromBand"] and same(n8["afterWin"], i0)),
        ("勾配しきい値(pAng)を変えても帯の崖のまま", n8["afterAng"]["fromBand"] and same(n8["afterAng"], i0)),
    ]
    if "rapid1" in n8:
        r, e = n8["rapid1"], n8.get("rapid1Exp")
        cases.append(("連続切替(#4→#5→#6): 最後に選んだ#6だけが描かれ SAMPLES と一致・picks が#6の foot/crest",
                      r["curStrip"] == 5 and r["samplesIsStrip"] and r["fromBand"] and "#6" in r["secProg"] and e is not None and r["foot"] == e["foot"] and r["crest"] == e["crest"]))
    if "rapid2" in n8:
        r = n8["rapid2"]
        cases.append(("連続切替(#21→#3): 最後に選んだ#3だけが描かれ SAMPLES と一致", r["curStrip"] == 2 and r["samplesIsStrip"] and r["fromBand"] and "#3" in r["secProg"]))
    if o4:
        cases += [
            ("旧4要素のURL: 代表断面は従来の自動判定(fromBandでない)で崖が出る", (not o4["initial"]["fromBand"]) and o4["initial"]["nPicks"] == 2),
            ("旧4要素のURL: resetToAuto() は従来の自動判定に戻る(H不変)", (not o4["afterReset"]["fromBand"]) and o4["afterReset"]["nPicks"] == 2 and o4["afterReset"]["H"] == o4["initial"]["H"]),
        ]
    errs = (n8.get("pageerrors") or []) + ((o4 or {}).get("pageerrors") or [])
    cases.append(("操作中に pageerror が出ない", not errs))
    rep.check("帯の断面を開いた状態での操作", len(cases), [name for name, ok in cases if not ok])


def check_unit_tests(rep, d):
    """単位1で足した純関数（stripCliff / bandLine / parseBandLine）の自己テスト。"""
    rep.say("== 単位1: 純関数の自己テスト ==")
    u = d.get("unitTests")
    if u is None:
        rep.say("  関数が無い(単位1より前のコード)ため対象外"); return
    kind = lambda x: None if x is None else (x["kind"], bool(x["both"]))
    ll = lambda lat, lon: {"lat": lat, "lon": lon}
    cases = [
        ("赤だけの断面→赤(both=false)", kind(u["redOnly"]) == ("red", False)),
        ("シアンだけの断面→シアン(both=false)", kind(u["cyanOnly"]) == ("cyan", False)),
        ("赤とシアン両方の断面→赤を優先(both=true)", kind(u["both"]) == ("red", True)),
        ("崖(foot/crest)を持たない断面→null", u["none"] is None),
        ("復元直後(座標のみ・サンプル未吸着)→null＝従来の自動判定へ", u["restoredUnresolved"] is None),
        ("bandLine: 座標(footLL/crestLL)ありは8要素・小数6桁", u["line8"] == [1.123457, 2.123457, 3.123457, 4.123457, 5.123457, 6.123457, 7.123457, 8.123457]),
        ("bandLine: サンプル(foot/crest)ありも8要素", u["line8FromSamples"] == [1, 2, 3, 4, 5, 6, 7, 8]),
        ("bandLine: 崖なしは4要素", u["line4"] == [1, 2, 3, 4]),
        ("parseBandLine: 8要素→footLL/crestLL", u["parse8"].get("footLL") == ll(5.123457, 6.123457) and u["parse8"].get("crestLL") == ll(7.123457, 8.123457)),
        ("parseBandLine: 4要素→base/reachのみ", u["parse4"].get("base") == ll(1, 2) and u["parse4"].get("reach") == ll(3, 4) and not u["parse4"].get("footLL")),
        ("bandLine: URLから読んだ座標(footLL/crestLL)を吸着サンプルより優先", u["linePrecedence"] == [1, 2, 3, 4, 5, 6, 7, 8]),
        ("吸着: 近い座標は最近傍サンプルへ（崖下端elev1・崖上端elev8）", u["resolveNear"] == {"foot": 1, "crest": 8}),
        ("吸着: 約111m離れた座標は不採用（foot/crestとも書かない＝従来の自動判定へ）", u["resolveFar"] == {"foot": 0, "crest": 0}),
        ("吸着: 上端が下端より低い座標は不採用", u["resolveInverted"] == {"foot": 0, "crest": 0}),
        ("吸着: シアンは strip.cyan に書き戻す", u["resolveCyan"] == {"foot": 1, "crest": 8, "stripLevel": 0}),
        ("isCliffPair: 自動判定は H だけで該当（H22.8m・平均勾配29.9°でも該当）", u["pairAutoLowAng"] is True and u["pairAutoShort"] is True),
        ("isCliffPair: 自動判定でも H が閾値以下なら非該当", u["pairAutoSmallH"] is False),
        ("isCliffPair: 判定結果なし(status none／autoDetなし)は従来式(H かつ 勾配)", u["pairAutoNone"] is False and u["pairAutoNull"] is False),
        ("isCliffPair: 手動指定は H かつ 平均勾配>30°（29.9°は非該当・30.5°は該当）", u["pairManualLow"] is False and u["pairManualHigh"] is True),
    ]
    rep.check("純関数の自己テスト", len(cases), [name for name, ok in cases if not ok])


def check_static_single_owner(rep, root):
    """B3の恒久化（漏れ検出）：『がけ該当』の判定式（H>しきい値 かつ 平均勾配>しきい値）を isCliffPair() 以外に書き写していないこと。
    index.html を静的に走査し、該当式の形（H>thH && ang>thA）が出てくる関数を全数列挙して、許可した部品だけであることを確かめる。
    （confidence() は信頼度ランクの算定で該当判定ではない＝平均勾配が30°付近なら『基準付近』になるのが正）"""
    import re
    rep.say("== 静的検査: 『がけ該当』の判定式が isCliffPair() に1本化されている ==")
    path = os.path.join(root, "index.html")
    allowed = {"isCliffPair", "confidence"}
    pat = re.compile(r"H\s*>\s*thH\s*&&\s*ang\s*>\s*thA")
    func = None
    hits = []
    for no, line in enumerate(open(path, encoding="utf-8").read().splitlines(), 1):
        m = re.match(r"(?:async\s+)?function\s+(\w+)\s*\(", line)
        if m: func = m.group(1)
        if pat.search(line): hits.append((no, func))
    bad = [f"{func or '(関数外)'}:{no}行" for no, func in hits if func not in allowed]
    rep.check("該当式(H>thH && ang>thA)を持つ関数が isCliffPair / confidence だけ", max(1, len(hits)), bad,
              f"検出 {[(f, n) for n, f in hits]}")


def _median(xs):
    xs = sorted(xs); n = len(xs)
    return None if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def check_b5(rep, d, pre):
    """単位2a（B5）: 30度線を超える領域が土地側の切り口まで続いて崖の最高部が見つからない(short)断面は、土地の内側へ延長して再判定する。
    自己完結の検査（ext の記録と帯の値の整合・全区間 detectCore との独立な突合）＋ pre（修正前の dump）があれば修正前後の比較。"""
    from collections import Counter
    rep.say("== 単位2a (B5): 土地側の切り口で崖が止まった断面は土地の内側へ延長して再判定 ==")
    mul, cen = d["mul"], d["siteCentroid"]
    rows = [(s["i"], k, sd, s) for s in d["strips"] for k, sd in sides_of(s)]
    if not rows:
        rep.say("  検出なし"); return
    full = {f["i"]: f for f in (d.get("fullDet") or []) if f}
    tried = [r for r in rows if r[2].get("ext")]
    adopted = [r for r in tried if r[2]["ext"]["adopted"]]
    short = [r for r in rows if r[2].get("detStatus") == "short"]
    rep.say(f"  検出 {len(rows)}本 / short {len(short)}本 / 延長を試みた {len(tried)}本（採用 {len(adopted)}本） 理由={dict(Counter(r[2]['ext']['reason'] for r in tried))}")
    if tried:
        qn = sum(1 for r in tried if r[2]["ext"].get("qAtEnd0"))
        rep.say(f"    延長の対象 {len(tried)}本のうち、Qが土地側の端から2点以内だった本数＝{qn}本"
                f"（当初の指示『Qが端から2点以内』だけを条件にすると延長の対象はこの{qn}本。残り{len(tried) - qn}本は30度線を超える領域が切り口まで続いているがQは数点手前）")
    if short:
        why = {}
        for i, k, sd, _ in short:
            why.setdefault(sd["ext"]["reason"] if sd.get("ext") else "試行せず(30度線を超える領域の終端が土地側の端に無い＝赤側の外側の端など)", []).append(i)
        for w, ids in why.items():
            rep.say(f"    short が残った理由 {w}: {len(ids)}本 断面={ids}")
    # --- 自己完結の検査（ext＝延長前の記録と、帯が持つ延長後の値の整合） ---
    key = lambda r: (r[0], r[1])
    rep.check(f"延長を採用した断面: 崖下端が延長前と同じ点(<{TOL_FOOT_M}m)", len(adopted),
              [key(r) for r in adopted if hv(r[2]["foot"], r[2]["ext"]["foot0"]) >= TOL_FOOT_M],
              f"max={max((hv(r[2]['foot'], r[2]['ext']['foot0']) for r in adopted), default=0):.4f}m")
    rep.check("延長を採用した断面: H が延長前(H0)以上", len(adopted), [key(r) for r in adopted if r[2]["H"] < r[2]["ext"]["H0"] - 1e-9],
              f"H増加 中央={_median([r[2]['H'] - r[2]['ext']['H0'] for r in adopted]) or 0:+.2f}m 最大={max((r[2]['H'] - r[2]['ext']['H0'] for r in adopted), default=0):+.2f}m")
    rep.check("延長を採用した断面: 帯の H が記録(H1)・crest-foot の標高差と一致", len(adopted),
              [key(r) for r in adopted if abs(r[2]["H"] - r[2]["ext"]["H1"]) > 1e-9 or abs(r[2]["H"] - (r[2]["crest"]["elev"] - r[2]["foot"]["elev"])) > TOL_H])
    keep = [r for r in tried if not r[2]["ext"]["adopted"]]
    rep.check("延長を試みて採らなかった断面: H・崖下端・崖上端が延長前のまま", len(keep),
              [key(r) for r in keep if abs(r[2]["H"] - r[2]["ext"]["H0"]) > 1e-9 or hv(r[2]["foot"], r[2]["ext"]["foot0"]) >= TOL_FOOT_M
               or hv(r[2]["crest"], r[2]["ext"]["crest0"]) >= TOL_FOOT_M])
    rep.check("全断面: twoH = 倍率×H（延長後のH）", len(rows), [key(r) for r in rows if abs(r[2]["twoH"] - mul * r[2]["H"]) > 1e-6])
    bad_reach = []
    for i, k, sd, st in adopted:
        g = theoretical_reach(st, sd, mul, cen)
        if g[0] >= TOL_REACH_M: bad_reach.append((i, k, round(g[0], 2)))
    rep.check(f"延長を採用した断面: reach が『崖下端から土地側へ 倍率×延長後のH』の理論点と<{TOL_REACH_M}m", len(adopted), bad_reach)
    # --- 独立な突合: その断面の『全区間』を detectCore にかけた H（旧 showStripSection が使っていた判定。帯とは別の経路） ---
    gaps, other, over = [], 0, []
    for i, k, sd, _ in adopted:
        f = full.get(i)
        if not f or f.get("H") is None: continue
        if hv(f["foot"], sd["foot"]) > 1.0: other += 1; continue   # 全区間の判定は別の崖を選んでいる＝この突合の対象外
        gaps.append((f["H"] - sd["H"], f["H"] - sd["ext"]["H0"], i))
        if sd["H"] > f["H"] + TOL_FULL_H_M: over.append((i, k, round(sd["H"] - f["H"], 2)))
    rep.check(f"延長後の H が、その断面の全区間 detectCore の H を超えない(+{TOL_FULL_H_M}mまで)", len(gaps), over,
              f"全区間判定が別の崖を選んだ{other}本は除外" if other else "")
    if gaps:
        a, b = sorted(g[0] for g in gaps), sorted(g[1] for g in gaps)
        rep.say(f"    全区間H − 帯のH の分布（正＝帯のほうがまだ低い）: 延長前 中央値={_median(b):+.2f}m 最大={b[-1]:+.2f}m → 延長後 中央値={_median(a):+.2f}m 最大={a[-1]:+.2f}m 最小={a[0]:+.2f}m（{len(gaps)}本）")
    # --- 修正前(pre)との比較 ---
    ua = parse_usable(d.get("bandResultText"))
    if not pre:
        rep.say(f"  セル集計『使用可』: {'集計なし' if ua is None else f'{ua} ㎡'}（--pre-b5-dir 未指定のため修正前との比較なし）"); return
    pr = {(s["i"], k): sd for s in pre["strips"] for k, sd in sides_of(s)}
    rep.check("修正前と同じ断面・同じ色で検出されている", max(len(pr), len(rows)), sorted(set(pr) ^ {key(r) for r in rows}, key=str))
    rows2 = [r for r in rows if key(r) in pr]
    same = lambda a, b: hv(a["reach"], b["reach"]) < TOL_VEC_M and hv(a["base"], b["base"]) < TOL_VEC_M and hv(a["crest"], b["crest"]) < TOL_VEC_M and abs(a["H"] - b["H"]) < 1e-9
    rest = [r for r in rows2 if not (r[2].get("ext") and r[2]["ext"]["adopted"])]
    rep.check(f"延長しなかった断面は修正前と同じ(reach/base/crest/H <{TOL_VEC_M}m)", len(rest), [key(r) for r in rest if not same(r[2], pr[key(r)])])
    rep.check("延長を採用した断面: 修正前(実測)の H・崖下端が、延長前の記録(H0/foot0)と一致", len(adopted),
              [key(r) for r in adopted if key(r) in pr and (abs(pr[key(r)]["H"] - r[2]["ext"]["H0"]) > 1e-9 or hv(pr[key(r)]["foot"], r[2]["foot"]) >= TOL_FOOT_M)])
    sb = sum(1 for sd in pr.values() if sd.get("detStatus") == "short")
    rep.say(f"  short の断面: 修正前 {sb}本 → 修正後 {len(short)}本")
    if sb: rep.check("short の断面が修正前より減る", 1, [] if len(short) < sb else [f"{sb}→{len(short)}"])
    ub = parse_usable(pre.get("bandResultText"))
    if ub is None or ua is None:
        rep.say("  セル集計『使用可』: 帯が成立しない(検出が各色2本未満)ため集計なし")
    else:
        rep.say(f"  セル集計『使用可』: 修正前 {ub} ㎡ → 修正後 {ua} ㎡（{ua - ub:+d} ㎡。安全側＝2H範囲が広がるので減るはず）")
        rep.check("延長を採用した物件で『使用可』面積が修正前より減る(増えない)", 1, [] if (ua < ub if adopted else ua <= ub) else [f"{ub}→{ua}"])


def check_b5_unit(rep, d):
    """B5 の純関数（refineStripCliff / growSubToLand）の自己テスト。合成の断面を本物の detectCore に通した結果。"""
    rep.say("== 単位2a: 延長再判定の自己テスト（合成断面） ==")
    u = d.get("unitTests")
    if not u or "b5A" not in u:
        rep.say("  関数が無い(B5より前のコード)ため対象外"); return
    A, B, C1, C2, D, E, F, G = (u[k] for k in ("b5A", "b5B", "b5C1", "b5C2", "b5D", "b5E", "b5F", "b5Grow"))
    ext = lambda x: x.get("ext") or {}
    near = lambda a, b, t=0.01: a is not None and abs(a - b) < t
    cases = [
        ("A: 土地側の切り口(43m)でQが止まる42°の斜面→10mずつ延ばし、領域が終わる所(83m)で解消（H 20.71→32.41m・崖下端不変・steps=4・reason=resolved・status=ok）",
         ext(A).get("adopted") and ext(A)["steps"] == 4 and ext(A)["reason"] == "resolved" and A["status"] == "ok" and ext(A)["qAtEnd0"] and A["footMove"] < TOL_FOOT_M
         and near(ext(A)["H0"], 20.709) and near(A["H"], 32.414)),
        ("B: 高台が無く斜面が土地の反対縁(70m)まで続く→反対縁まで3回延ばし切る（reason=limit・延長27m・H 45.02m）",
         ext(B).get("adopted") and ext(B)["steps"] == 3 and ext(B)["reason"] == "limit" and near(ext(B)["m"], 27) and near(B["H"], 45.02)),
        ("C1: 延ばすと土地側の端が崖の外側より低くなり種別(赤/シアン)が変わる→採らず延長前のまま（reason=type_changed）",
         not ext(C1).get("adopted") and ext(C1)["reason"] == "type_changed" and near(C1["H"], 20.709)),
        ("C2: 延ばすとすぐ先の別の崖(H約40m)が最高になり崖下端が動く→採らず延長前のまま（reason=foot_moved）",
         not ext(C2).get("adopted") and ext(C2)["reason"] == "foot_moved" and near(C2["H"], 20.709)),
        ("D: Qは端から離れている(高台の始まり)が30度線を超える領域は切り口まで続いている→延ばして判定し直す（領域が終わって short 解消・H は同じ32.41m・qAtEnd0=false＝Qだけで絞ると見落とす型）",
         ext(D).get("adopted") and ext(D)["qAtEnd0"] is False and ext(D)["reason"] == "resolved" and D["status"] == "ok" and near(D["H"], ext(D)["H0"], 1e-9) and near(D["H"], 32.414)),
        ("E: 延長の手段(growSub)を渡さない→延長しない（ext なし・H 20.71m のまま）", E["ext"] is None and near(E["H"], 20.709)),
        ("F: Aの左右反転（土地が小さい a の側＝下側 sub）→ A と同じ結果（steps=4・H 32.41m・崖下端不変）",
         ext(F).get("adopted") and ext(F)["steps"] == 4 and near(F["H"], A["H"], 1e-6) and F["footMove"] < TOL_FOOT_M),
        ("growSubToLand: 上側は末尾に10mずつ(43→53→63m)・下側は先頭に10mずつ(77→67m)・点は昇順で重複なし",
         G["g1Last"] == 53 and G["g1M"] == 10 and G["g2Last"] == 63 and G["g2M"] == 20 and G["dnFirst"] == 67 and G["dnM"] == 10 and G["g1Len"] == G["subLen"] + 20 and G["dnLen"] == G["subFLen"] + 20 and G["sorted"]),
        ("growSubToLand: 限界(45m／下側75m)で打ち切り、限界に達した次の回は null（返し続けると呼び出し側が止まらない）",
         G["limLast"] == 45 and G["limM"] == 2 and G["limNext"] and G["dnLimFirst"] == 75 and G["dnLimM"] == 2 and G["dnLimNext"]),
        ("growSubToLand: 最初から限界に達している／sub が空 → null", G["none"] and G["empty"]),
    ]
    rep.check("延長再判定の自己テスト（採否・ガード・限界・左右反転）", len(cases), [name for name, ok in cases if not ok])


def scan_calls(root, name):
    """index.html のコード（コメントを除く）で `name(` を呼んでいる行を、その行を含むトップレベル関数名つきで返す [(行番号, 関数名)]。"""
    import re
    func, hits, in_block = None, [], False
    pat = re.compile(r"(?<![\w.])" + re.escape(name) + r"\s*\(")
    for no, line in enumerate(open(os.path.join(root, "index.html"), encoding="utf-8").read().splitlines(), 1):
        m = re.match(r"(?:async\s+)?function\s+(\w+)\s*\(", line)
        if m: func = m.group(1)
        code, i = "", 0
        while i < len(line):                      # /* */ と // のコメントを除いたコード部分だけを見る
            if in_block:
                j = line.find("*/", i)
                if j < 0: i = len(line)
                else: in_block, i = False, j + 2
            elif line.startswith("/*", i): in_block, i = True, i + 2
            elif line.startswith("//", i) and line[:i].count("'") % 2 == 0 and line[:i].count('"') % 2 == 0 and line[:i].count("`") % 2 == 0: break
            else: code, i = code + line[i], i + 1
        if pat.search(code) and not (m and m.group(1) == name):
            hits.append((no, func))
    return hits


def check_static_detectcore(rep, root):
    """B5 の漏れ検出: 崖を求める detectCore() を直接呼ぶ関数は detectStripCliff（帯の片側）と detectCliff（単一断面）だけ。
    帯の崖は detectStripCliff() を refineStripCliff() だけが呼ぶ（＝土地側の切り口で止まった時の延長再判定を通らずに、
    sub を切って detectCore() に直接渡す経路が増えたら落ちる）。"""
    rep.say("== 静的検査(B5): detectCore() の呼び出し元 ==")
    a = scan_calls(root, "detectCore")
    rep.check("detectCore() を呼ぶ関数が detectStripCliff / detectCliff だけ", max(1, len(a)), [f"{f or '(関数外)'}:{n}行" for n, f in a if f not in ("detectStripCliff", "detectCliff")],
              f"検出 {[(f, n) for n, f in a]}")
    b = scan_calls(root, "detectStripCliff")
    rep.check("detectStripCliff() を呼ぶ関数が refineStripCliff だけ", max(1, len(b)), [f"{f or '(関数外)'}:{n}行" for n, f in b if f != "refineStripCliff"],
              f"検出 {[(f, n) for n, f in b]}")


SIDE_NAME = {"down": "崖下側", "up": "崖上側"}


def _dot_en(o, a, b):
    """o を原点にした a 方向と b 方向の内積（東・北メートル）。同じ向きなら正、逆向きなら負。"""
    ea, eb = to_en(a, o), to_en(b, o)
    return ea[0] * eb[0] + ea[1] * eb[1]


def check_b1_rows(rep, label, rows, mul, orig_by_pos=None):
    """単位2（B1）: 帯の断面を開くと、崖下端から崖下側・崖上側の2H点が描かれ、強調される側（赤＝崖下側／シアン＝崖上側）が帯の reach と同じ点になる。
    rows: [{key, chart, strip}]。期待値は帯の色（strip.red/cyan）と幾何だけから独立に出し、実際に描かれた点（地図の点・チャートの円）を読む。
    復元（orig_by_pos あり）は reach が保存した生成時の点・2H点が復元した崖（H と崖下端が少しずれる）から求めた点なので、
    許容を『0.5m＋倍率×|H差|＋崖下端のずれ』に広げる（最悪でも 0.5＋倍率×1.5＋0.6m＝倍率2で4.1m）。"""
    rep.say(f"== 単位2 (B1): 2H点は崖下端から両側（強調するのは敷地のある側＝帯の色） — {label} ==")
    rs = [r for r in rows if r["chart"].get("ok")]
    if not rs:
        rep.say("  対象なし"); return
    rep.check("2H点を描いた記録がある(drawn。B1より前のコードには無い)", len(rs), [r["key"] for r in rs if not r["chart"].get("drawn")])
    rs = [r for r in rs if r["chart"].get("drawn") and (r["strip"].get("red") or r["strip"].get("cyan"))]
    if not rs:
        return
    bad = {k: [] for k in ("map_n", "side", "reach", "same", "other", "dist", "chart_n", "chart_pos", "label", "plot")}
    gaps, off_strong, off_weak, old_opp, old_off = [], [], [], 0, 0
    for r in rs:
        k = "red" if r["strip"].get("red") else "cyan"
        sd, ch, key = r["strip"][k], r["chart"], r["key"]
        dr, foot = ch["drawn"], ch["foot"]
        want = "down" if k == "red" else "up"
        other = "up" if want == "down" else "down"
        T = mul * ch["H"]
        tol, o = TOL_REACH_M, (orig_by_pos or {}).get(key)
        if o:
            tol += mul * abs(ch["H"] - (o["crest"]["elev"] - o["foot"]["elev"])) + hv(foot, o["foot"])
        mp = {m["side"]: m for m in dr["map"]}
        if sorted(mp) != ["down", "up"] or len(dr["map"]) != 2 or sum(1 for m in dr["map"] if m["strong"]) != 1:
            bad["map_n"].append(key); continue
        if not mp[want]["strong"]: bad["side"].append(key)
        g = hv(mp[want], sd["reach"]); gaps.append(g)
        if g >= tol: bad["reach"].append((key, round(g, 2), round(tol, 2)))
        if _dot_en(foot, sd["reach"], mp[want]) <= 0: bad["same"].append(key)
        if _dot_en(foot, sd["reach"], mp[other]) >= 0: bad["other"].append(key)
        if any(abs(hv(foot, mp[s]) - T) >= 0.05 for s in mp): bad["dist"].append(key)
        cc = {c["side"]: c for c in dr["chart"]}
        if sorted(cc) != ["down", "up"] or len(dr["chart"]) != 2 or any(cc[s]["strong"] != mp[s]["strong"] for s in cc):
            bad["chart_n"].append(key); continue
        sgn = 1 if ch["crest"]["dist"] > foot["dist"] else -1        # 稜線側が dist の増える側か減る側か
        lo, hi = ch["range"]
        for s in ("down", "up"):
            exp = foot["dist"] + (sgn if s == "up" else -sgn) * T     # 崖下端から稜線側(up)／反対側(down)へ 倍率×H
            clamped = min(max(exp, lo), hi); off = abs(exp - clamped)  # 測線の外なら端まで・はみ出した量
            if abs(cc[s]["dist"] - clamped) > 1e-3 or abs(cc[s]["off"] - off) > 0.06: bad["chart_pos"].append((key, s))
            if off > 1e-6: (off_strong if s == want else off_weak).append(key)
            if not any(f"2H {SIDE_NAME[s]}" in t and ("線外" in t) == (off > 1e-6) for t in dr["labels"]): bad["label"].append((key, s))
            if not (dr["plot"]["left"] - 0.6 <= cc[s]["x"] <= dr["plot"]["right"] + 0.6): bad["plot"].append((key, s))
        if hv(ch["end2H"], sd["reach"]) > 1.0 and _dot_en(foot, sd["reach"], ch["end2H"]) <= 0: old_opp += 1   # 旧方式（崖下側1点）が帯と逆側だった断面
        if not (lo - 1e-6 <= ch["d2"] <= hi + 1e-6): old_off += 1                                              # 旧方式の点が測線の外だった断面
    n = len(rs)
    rep.check("地図に2H点が崖下側・崖上側の2つ置かれ、強調（太い）側が1つだけ", n, bad["map_n"])
    rep.check("強調される側が帯の色どおり（赤＝崖下側／シアン＝崖上側）", n, bad["side"])
    rep.check(f"強調される2H点が帯の reach と一致（{'復元: H差・崖下端のずれの分だけ許容' if orig_by_pos is not None else f'<{TOL_REACH_M}m'}）", n, bad["reach"],
              f"max={max(gaps, default=0):.3f}m" + (f"（許容の最悪値 {TOL_REACH_M + mul * TOL_RESTORE_H + TOL_RESTORE_POS_M:.1f}m）" if orig_by_pos is not None else ""))
    rep.check("強調される2H点が帯の reach と同じ側（same side）", n, bad["same"])
    rep.check("反対側の2H点は崖下端をはさんで逆側", n, bad["other"])
    rep.check("2H点はどちらも崖下端から 倍率×H の距離(<0.05m)", n, bad["dist"])
    rep.check("チャートに2H点が2つ描かれ、強調側が地図と一致", n, bad["chart_n"])
    rep.check("チャートの2H点の位置が『崖下端から稜線側／反対側へ 倍率×H』（測線の外は端）", n, bad["chart_pos"])
    rep.check("『線外◯m先』のラベルは測線の外の2H点にだけ付く", n, bad["label"])
    rep.check("チャートの2H点が描画領域の内側（画面外へ出ない）", n, bad["plot"])
    rep.say(f"    測線の外に出た2H点: 強調側 {len(off_strong)}本／反対側 {len(off_weak)}本（端に印＋『線外』）。"
            f"参考（旧方式＝崖下側1点）: 帯と逆側 {old_opp}/{n}・測線の外 {old_off}/{n}")


def check_b1_confirm(rep, d):
    """確定(confirmCliff)とサマリ(buildSummary)も崖下側・崖上側の両方の2H点を出す（代表断面）。"""
    c = d.get("b1Confirm")
    if not c or not c.get("last"):
        rep.say("  確定／サマリの2H点: 計測なし(B1より前のコード)"); return
    rep.say(f"== 単位2 (B1): 確定とサマリ（代表断面 #{c['strip'] + 1}） ==")
    last, pts = c["last"], {p["side"]: p for p in c["pts"]}
    ok_pts = sorted(pts) == ["down", "up"] and len(c["pts"]) == 2 and sum(1 for p in c["pts"] if p["strong"]) == 1
    rep.check("確定した崖の地図に2H点が崖下側・崖上側の2つ（強調1つ）", 1, [] if ok_pts else ["点の数・側が不正"])
    ends = {"down": last.get("endDown"), "up": last.get("endUp")}
    T = d["mul"] * last["H"]
    ok_end = ok_pts and all(ends[s] and hv(pts[s], ends[s]) < 1e-3 and abs(hv(last["bottom"], pts[s]) - T) < 0.05 for s in ends)
    rep.check("確定データ(endDown/endUp)が地図の点と一致し、崖下端から 倍率×H の距離", 1, [] if ok_end else ["不一致"])
    f7 = lambda p: f"lat:{p['lat']:.7f} lon:{p['lon']:.7f}"
    line = f"2H到達点 崖下側 {f7(ends['down'])} ／ 崖上側 {f7(ends['up'])}" if (ends["down"] and ends["up"]) else None
    rep.check("サマリに『2H到達点 崖下側 …／崖上側 …』が出る（確定前の今の崖・確定後とも）", 1,
              [] if (line and line in c["summary"] and line in c["summaryCur"]) else ["サマリに2H到達点の行が無い／値が違う"])


def check_b1_unit(rep, d):
    """B1 の純関数（twoHBoth / emphasizedTwoHSide）の自己テスト。"""
    rep.say("== 単位2 (B1): 純関数の自己テスト ==")
    u = d.get("unitTests") or {}
    if "b1R" not in u:
        rep.say("  関数が無い(B1より前のコード)ため対象外"); return
    R, L_, E = u["b1R"], u["b1L"], u["b1Emph"]
    near = lambda a, b, t=0.01: abs(a - b) < t
    cases = [
        ("稜線が dist の大きい側(東): up=崖下端+2H(70m)・down=崖下端−2H(30m)・地図は up が東・down が西",
         near(R["upDist"], 70) and near(R["downDist"], 30) and R["upLon"] == 1 and R["downLon"] == -1 and near(R["twoH"], 20)),
        ("鏡像（稜線が dist の小さい側）: up=30m・down=70m・地図は up が西・down が東",
         near(L_["upDist"], 30) and near(L_["downDist"], 70) and L_["upLon"] == -1 and L_["downLon"] == 1),
        ("2点とも崖下端から 倍率×H(20m)", all(near(x, 20, 0.05) for x in (R["downM"], R["upM"], L_["downM"], L_["upM"]))),
        ("down は従来の twoHSign/twoHDir の点と一致（崖下側の実装は変えていない）", R["legacy"] < 1e-6 and L_["legacy"] < 1e-6),
        ("強調: 赤→崖下側・シアン→崖上側・赤とシアン両方の断面→赤を優先して崖下側", E["red"] == "down" and E["cyan"] == "up" and E["both"] == "down"),
        ("強調しない: 手動指定／帯の崖でない(runAuto)／自動判定なし／帯の断面でない／別の断面線のSAMPLES(generateSection後)／崖の座標なし",
         all(E[k] is None for k in ("manual", "notFromBand", "noAutoDet", "noStrip", "otherSamples", "noCoords"))),
    ]
    rep.check("twoHBoth / emphasizedTwoHSide の自己テスト", len(cases), [name for name, ok in cases if not ok])


def check_unit2(rep, d):
    """単位2（B1）: 生成直後・保存呼び出し後の全断面、確定とサマリ、純関数。"""
    mul = d["mul"]
    check_b1_rows(rep, "生成直後(fresh)", [{"key": f["i"], "chart": f["chart"], "strip": f["strip"]} for f in d["fresh"]], mul)
    if d.get("restored"):
        check_b1_rows(rep, "保存呼び出し後(restored)", [{"key": r["j"], "chart": r["chart"], "strip": r["strip"]} for r in d["restored"]], mul, restored_orig(d))
    check_b1_confirm(rep, d)
    check_b1_unit(rep, d)


def check_static_twoh(rep, root):
    """B1 の漏れ検出（恒久化の片割れ）: 2H点の向きを決める twoHSign() を呼ぶのは twoHDir / twoHBoth だけ、twoHDir() を呼ぶのは twoHBoth だけ。
    片側だけの2H点（敷地が崖の上にある物件で逆を向く＝向き・符号の4件目の型）を新しく作る経路が増えたら落ちる。
    あわせて、2H点を求める既知の経路（断面図・チャート窓・地図プレビュー・確定・サマリ）が twoHBoth() を通っていること。"""
    rep.say("== 静的検査(B1): 2H点の向きは twoHBoth() だけが決める ==")
    s, dd, b = scan_calls(root, "twoHSign"), scan_calls(root, "twoHDir"), scan_calls(root, "twoHBoth")
    fmt = lambda hits, ok: [f"{f or '(関数外)'}:{n}行" for n, f in hits if f not in ok]
    rep.check("twoHSign() を呼ぶ関数が twoHDir / twoHBoth だけ", max(1, len(s)), fmt(s, ("twoHDir", "twoHBoth")), f"検出 {[(f, n) for n, f in s]}")
    rep.check("twoHDir() を呼ぶ関数が twoHBoth だけ", max(1, len(dd)), fmt(dd, ("twoHBoth",)), f"検出 {[(f, n) for n, f in dd]}")
    need = ("drawPicks", "chartWindow", "drawCliff", "confirmCliff", "buildSummary")
    rep.check("2H点を求める既知の経路が twoHBoth() を通る", len(need), [f for f in need if f not in {f for _, f in b}], f"検出 {sorted({f for _, f in b})}")


def run_checks(d, baseline, rep, units, pre=None):
    rep.say(f"##### 物件 {d['site']}: 帯{len(d['strips'])}断面中 赤{sum(1 for s in d['strips'] if s.get('red'))}本・シアン{sum(1 for s in d['strips'] if s.get('cyan'))}本"
            f"（生成 {d.get('genSec', 0):.0f}秒）  {d.get('bandProg')}")
    if "0" in units:
        check_b4(rep, d, baseline)
    if "1" in units:
        check_unit1(rep, d)
    if "2a" in units:
        check_b5(rep, d, pre)
        check_b5_unit(rep, d)
    if "2" in units:
        check_unit2(rep, d)


def restored_orig(d):
    """復元後の並び（赤の検出済み(生成順)→シアンの検出済み(生成順)）に直した、生成時の側(foot/crest/reach)。{復元後の位置: side}。
    保存されるのは各色2本以上のときだけ（saved の本数が0の色は復元側に存在しない）。"""
    saved0 = d.get("saved") or {}
    orig = []
    if saved0.get("nL"):
        orig += [f["strip"]["red"] for f in d["fresh"] if f["strip"].get("red")]
    if saved0.get("nL2"):
        orig += [f["strip"]["cyan"] for f in d["fresh"] if f["strip"].get("cyan")]
    return {j: sd for j, sd in enumerate(orig) if sd.get("foot") and sd.get("crest")}


def check_unit1(rep, d):
    """単位1（B2・B3）: 帯の断面を開いたチャートが帯の崖をそのまま見せる／共有URL互換／操作／純関数の自己テスト。"""
    # ---- 生成直後(fresh) ----
    rows = []
    for f in d["fresh"]:
        st = f["strip"]
        # 両崖モード（赤＋シアン）は showStripSection が赤を優先するので赤の foot/crest と突合する
        side = st.get("red") or st.get("cyan")
        rows.append({"key": f["i"], "chart": f["chart"], "side": side})
    check_b2_b3(rep, "生成直後(fresh)", rows)
    # ---- 復元(restored) ----
    if d.get("restored"):
        orig_by_pos = restored_orig(d)
        rrows = []
        for r in d["restored"]:
            st = r["strip"]
            side = st.get("red") or st.get("cyan")
            rrows.append({"key": r["j"], "chart": r["chart"], "side": side})
        saved = d.get("saved") or {}
        rep.say(f"  保存データ: L={saved.get('nL')}本(要素数{saved.get('elemLensL')}) L2={saved.get('nL2')}本(要素数{saved.get('elemLensL2')})")
        check_b2_b3(rep, "保存呼び出し後(restored)", rrows, orig_by_pos)
    elif d.get("saved") is None:
        rep.say("  ※ 帯が保存されなかった(検出2本未満)ので復元経路の検査は対象外")
    check_url_compat(rep, d)
    check_url_synthetic(rep, d)
    check_ui_flows(rep, d)
    check_unit_tests(rep, d)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT, help="index.html のあるフォルダ（既定: このスクリプトの親）")
    ap.add_argument("--site", action="append", help="物件ID（複数可。既定 hannan）")
    ap.add_argument("--dump-dir", help="計測値を <dir>/<site>.json に保存")
    ap.add_argument("--baseline-dir", help="B4より前の dump (<dir>/<site>.json) と比べる（単位0）")
    ap.add_argument("--pre-b5-dir", help="B5より前のコードの dump (<dir>/<site>.json) と比べる（単位2a。--baseline-dir とは別物）")
    ap.add_argument("--from-dump-dir", help="ブラウザを使わず <dir>/<site>.json を再検査")
    ap.add_argument("--units", default="0,1", help="検査する作業単位（カンマ区切り。既定 0,1。例: 0,1,2a,2）")
    args = ap.parse_args()
    sites = args.site or ["hannan"]
    units = set(u.strip() for u in args.units.split(","))
    rep = Report()
    srv = None
    try:
        port = None
        if not args.from_dump_dir:
            port = free_port()
            srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=args.root,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)
        for site in sites:
            if args.from_dump_dir:
                d = json.load(open(os.path.join(args.from_dump_dir, f"{site}.json"), encoding="utf-8"))
            else:
                t0 = time.time()
                d = collect(args.root, site, port)
                d["elapsedSec"] = round(time.time() - t0, 1)
                if args.dump_dir:
                    os.makedirs(args.dump_dir, exist_ok=True)
                    json.dump(d, open(os.path.join(args.dump_dir, f"{site}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            base = None
            if args.baseline_dir:
                bp = os.path.join(args.baseline_dir, f"{site}.json")
                if os.path.exists(bp): base = json.load(open(bp, encoding="utf-8"))
                else: rep.say(f"(baseline なし: {bp})")
            if d.get("console") or d.get("dialogs"):
                rep.say(f"  console/dialog: {d.get('console')} {d.get('dialogs')}")
            pre = None
            if args.pre_b5_dir:
                pp = os.path.join(args.pre_b5_dir, f"{site}.json")
                if os.path.exists(pp): pre = json.load(open(pp, encoding="utf-8"))
                else: rep.say(f"(pre-b5 なし: {pp})")
            run_checks(d, base, rep, units, pre)
            rep.say()
        if "1" in units:
            check_static_single_owner(rep, args.root)
        if "2a" in units:
            check_static_detectcore(rep, args.root)
        if "2" in units:
            check_static_twoh(rep, args.root)
    finally:
        if srv: srv.kill()
    if rep.fails:
        print("\n" + "=" * 60 + f"\n落ちた検査 {len(rep.fails)} 種:")
        for name, cnt, ids in rep.fails:
            print(f"  - {name}: {cnt}件 断面={ids}")
        sys.exit(1)
    print("すべての検査に合格")


if __name__ == "__main__":
    main()
