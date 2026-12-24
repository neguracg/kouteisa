# -*- coding: utf-8 -*-
# @owns 崖判定（断面図・2H影響帯）と物件の有効化の受入検査（ヘッドレスChrome・実アプリ）
"""指示書 docs/task_20261224_cliff_core.md §4 の受入1〜11を、観点（--part）と物件（--site）に分けて確かめる。

  python tools/check_negura_cliff.py                     # 全部を並列に流して合否をまとめる
  python tools/check_negura_cliff.py --part band --site hirai
  python tools/check_negura_cliff.py --part open --rev 08d9001   # 指定の版を展開して当てる（受入11＝落ちるのが正しい）

  part  open     受入1  ネグラを開き直す・セレクタ・?site= で、2クリック→断面
        sections 受入2  ネグラの全長断面3本（欠測0・0.5m・崖が全部・3秒以内）
        band     受入3・4 全方位の帯（時間・使用可・急斜面の被覆・開始角をずらした差・内訳の合計＝土地面積）
        lines    受入5  全断面線でチャートの崖＝帯の崖、2H＝2×H、下端<上端、地図の札の重なり0、クリックと←→
        adjusted 受入6  敷地を倍率0.86・東へ10m・15度回転しても 1〜5 が動く
        labels   受入7  崖高ラベルの色と大きさ、チャートと地図の文字の重なり0（--viewport）
        chart    縦倍率の表示・横軸の左右・縦横1:1（旧 check_section_display.py から移した項目）
        flat     受入8  平坦度の結果が基準の版（--base-rev）と同じ
        share    受入9  共有URL v2 の往復（生成後に条件を変えて共有した時も）・旧URL・閲覧モードで localStorage 不変
        match    共有URLの送信時の結果と違えば閲覧モードの案内に警告・同じなら『送信時と同じ結果』
        switch   受入10 6物件を行き来して前の物件の状態が残らない・コンソールエラー0
        overlay  向き指定の帯の警告（地図の札・画像）・平坦度タブの重ね表示は常に全方位で断面線なし
        save     帯を残した測線・保存と呼び出し・CSV・画像
        oldsave  旧版の保存（L/L2）が残ったブラウザで、呼び出し・平坦度への重ね表示（--site）

値は国土地理院の実データ（標高タイル。基準の版の平坦度は標高API）。Python の playwright と Chrome が要る。
1件でも落ちたら exit 1。"""
import argparse, concurrent.futures as cf, contextlib, hashlib, io, json, math, os, re, shutil, socket, subprocess, sys, tarfile, tempfile, time
from urllib.parse import quote, unquote

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES = ["negura", "hirai", "mikokai", "hannan", "camp", "furuya"]
FAILS = []


def check(name, ok, detail=""):
    print(f"  [{'OK ' if ok else 'NG '}] {name}" + (f"  … {detail}" if detail != "" else ""), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


@contextlib.contextmanager
def attempt(name):
    """旧版に当てると関数や要素が無くて例外になる。それも『落ちた』として記録して次へ進む。"""
    try:
        yield
    except Exception as e:      # noqa: BLE001
        check(name, False, str(e).split("\n")[0][:160])


# ---------------------------------------------------------------- 版の展開・サーバー・ブラウザ
def extract_rev(rev):
    """指定の版の index.html・js・data を一時フォルダへ展開する。"""
    out = tempfile.mkdtemp(prefix=f"kouteisa_{rev}_")
    names = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", rev], capture_output=True, text=True, check=True).stdout.split()
    blob = subprocess.run(["git", "-C", ROOT, "archive", rev] + [n for n in ("index.html", "js", "data") if n in names],
                          capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as t:
        t.extractall(out, filter="data")
    return out


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@contextlib.contextmanager
def server(root):
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", root],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):      # 並列で流すと起動に時間がかかる。つながるまで待つ
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/index.html"
    finally:
        srv.terminate(); srv.wait(5)


class App:
    """1つのブラウザ文脈。ページごとのダイアログ・エラーを集める。"""
    def __init__(self, browser, base, viewport):
        w, h = viewport
        self.base = base
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, locale="ja-JP", accept_downloads=True)
        self.dialogs, self.errors, self.tile404 = [], [], []
        self.page = self.new_page()

    def new_page(self):
        pg = self.ctx.new_page()
        pg.set_default_timeout(20000)

        def console(m):
            if m.type != "error":
                return
            url = str(m.location.get("url", ""))
            (self.tile404 if "status of 404" in m.text and "/xyz/dem" in url else self.errors).append(m.text[:200] + " " + url[-60:])
        pg.on("console", console)
        pg.on("pageerror", lambda e: self.errors.append("pageerror " + str(e)[:200]))
        pg.on("dialog", lambda d: (self.dialogs.append(d.message), d.accept()))
        return pg

    def open(self, storage=None, query=""):
        """保存状態を空にして storage を入れてから開き直す。"""
        pg = self.page
        pg.goto(self.base, wait_until="load")
        pg.evaluate("s=>{ localStorage.clear(); for(const k in s) localStorage.setItem(k,s[k]); }", storage or {})
        pg.goto(self.base + query, wait_until="load")
        pg.wait_for_timeout(1200)
        return pg


# ---------------------------------------------------------------- 画面の操作と読み取り
def click_map(pg, fx, fy):
    box = pg.locator("#map").bounding_box()
    pg.mouse.click(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
    pg.wait_for_timeout(300)


def make_section(pg):
    pg.locator('button[onclick="generateSection()"]').click()
    pg.wait_for_function("SAMPLES.length>0 && !/取得中/.test(document.getElementById('secProg').textContent)", timeout=15000)
    pg.wait_for_timeout(300)


def two_clicks_section(pg):
    click_map(pg, 0.38, 0.35)
    click_map(pg, 0.62, 0.65)
    make_section(pg)


def wait_band(pg):
    pg.wait_for_function("document.getElementById('bandResult').textContent.length>0 && !document.getElementById('loading').classList.contains('on')", timeout=40000)
    pg.wait_for_timeout(200)


def make_band(pg, mode="all"):
    """帯を生成して、(秒, 結果欄の文面) を返す。旧版のボタンは generateBand()。"""
    sel = f'button[onclick="generateBand(\'{mode}\')"]'
    if pg.locator(sel).count() == 0:
        sel = 'button[onclick="generateBand()"]'
    pg.evaluate("()=>{ const r=document.getElementById('bandResult'); r.style.display='none'; r.textContent=''; }")
    t = time.time()
    pg.locator(sel).click()
    wait_band(pg)
    return time.time() - t - 0.2, pg.evaluate("document.getElementById('bandResult').innerText")


def usable_of(text):
    m = re.search(r"使用可能[^\n]*?約\s*([\d,]+)㎡", text)
    return int(m.group(1).replace(",", "")) if m else None


# 全長断面の両端（敷地の配置からの東・北）。ew=東西(n=0)、ns=南北(東へ60m)、nwse=北西→南東
JS_LINE = """name=>{ const mLat=111320, mLon=111320*Math.cos(rad(siteAdj.lat));
  const E=siteLatLngs.map(p=>(p.lon-siteAdj.lon)*mLon), N=siteLatLngs.map(p=>(p.lat-siteAdj.lat)*mLat);
  const e0=Math.min(...E), e1=Math.max(...E), n0=Math.min(...N), n1=Math.max(...N);
  const L={ew:[e0-10,0,e1+10,0], ns:[60,n1+10,60,n0-10], nwse:[e0,n1,e1,n0]}[name];
  setPoint('top',siteAdj.lat+L[1]/mLat,siteAdj.lon+L[0]/mLon,true); setPoint('bottom',siteAdj.lat+L[3]/mLat,siteAdj.lon+L[2]/mLon,true); }"""
JS_POINT_DIST = "Math.max(...[POINTS.top,POINTS.bottom].map(p=>Math.min(...siteLatLngs.map(s=>haversine(p,s)))))"
# 地図の札（.maplbl と面積の札）どうしの重なりの組数
JS_MAP_OVERLAP = """(()=>{ const r=[...document.querySelectorAll('#map .maplbl, #map .arealbl')].map(e=>e.getBoundingClientRect()).filter(r=>r.width);
  let n=0; for(let i=0;i<r.length;i++) for(let j=i+1;j<r.length;j++)
    if(Math.min(r[i].right,r[j].right)-Math.max(r[i].left,r[j].left)>1 && Math.min(r[i].bottom,r[j].bottom)-Math.max(r[i].top,r[j].top)>1) n++;
  return n; })()"""


# ---------------------------------------------------------------- 受入1
def check_js_versions(root):
    """?v は js の中身の印（改行をLFにした SHA-1 の先頭8字）。中身を変えて ?v が古いままだと、ブラウザに残った古い js と混ざる。"""
    html = open(os.path.join(root, "index.html"), encoding="utf-8").read()
    used = dict(re.findall(r'<script src="js/([^"?]+)\?v=([^"]*)"', html))
    want = {n: hashlib.sha1(open(os.path.join(root, "js", n), "rb").read().replace(b"\r\n", b"\n")).hexdigest()[:8]
            for n in sorted(os.listdir(os.path.join(root, "js"))) if n.endswith(".js")}
    wrong = {n: f"?v={used.get(n)} → {v}" for n, v in want.items() if used.get(n) != v}
    check("index.html の js の ?v が js の中身と合っている", not wrong, wrong or "")


def part_open(app, args):
    with attempt("js の ?v"):
        check_js_versions(args.root)

    def clicks_work(pg, label):
        with attempt(f"{label}: 2クリック→断面図"):
            two_clicks_section(pg)
            r = pg.evaluate("({site:CURRENT_SITE, n:SAMPLES.length, hidden:document.getElementById('section').classList.contains('hidden'), d:%s})" % JS_POINT_DIST)
            check(f"{label}: 2クリック→断面図が出て、測線の点が敷地から100m以内",
                  r["site"] == "negura" and r["n"] > 0 and not r["hidden"] and r["d"] <= 100, f"{r['n']}点・距離{r['d']:.0f}m")

    pg = app.open({"kouteisa_current_site": "negura"})
    with attempt("保存済みネグラ: 開いた直後の状態"):
        r = pg.evaluate("({d:%s, inside:siteLatLngs.every(p=>map.getBounds().contains([p.lat,p.lon]))})" % JS_POINT_DIST)
        check("保存済みネグラ: 開いた直後の測線の仮の点が敷地から100m以内", r["d"] <= 100, f"{r['d']:.0f}m")
        check("保存済みネグラ: 敷地全体が画面に収まる", r["inside"])
    with attempt("未配置で『断面図を作成』"):
        n = len(app.dialogs)
        pg.locator('button[onclick="generateSection()"]').click(); pg.wait_for_timeout(1500)
        msg = app.dialogs[n] if len(app.dialogs) > n else ""
        check("未配置で『断面図を作成』は置き方を案内する（仮の点で作らない）", "2回クリック" in msg and pg.evaluate("SAMPLES.length") == 0, msg[:60])
    clicks_work(pg, "保存済みネグラ")

    pg = app.open({"kouteisa_current_site": "hannan"})
    with attempt("セレクタで切替"):
        pg.select_option("#siteSel", "negura"); pg.wait_for_timeout(600)
        clicks_work(pg, "セレクタ切替")
    pg = app.open({"kouteisa_current_site": "hirai"}, "?site=negura")
    with attempt("?site=negura"):
        check("?site=negura で開くとネグラになり、選択も保存される",
              pg.evaluate("CURRENT_SITE==='negura' && localStorage.getItem('kouteisa_current_site')==='negura'"))
        clicks_work(pg, "?site=negura")
    pg = app.open({})
    with attempt("保存なし"):
        check("保存済みの選択が無ければネグラで開く", pg.evaluate("CURRENT_SITE") == "negura", pg.evaluate("CURRENT_SITE"))


# ---------------------------------------------------------------- 受入2
def part_sections(app, args, storage=None):
    pg = app.open({"kouteisa_current_site": "negura", **(storage or {})})
    for name, label in (("ew", "東西"), ("ns", "南北"), ("nwse", "北西→南東")):
        with attempt(f"{label}の全長断面"):
            pg.evaluate("()=>resetSectionState()")   # 前の断面を閉じる（点列と崖を一緒に消す）
            pg.evaluate(JS_LINE, name); pg.wait_for_timeout(200)
            t = time.time()
            make_section(pg)
            sec = time.time() - t - 0.3
            r = pg.evaluate("""()=>{ const d=SAMPLES.map(p=>p.dist), len=haversine(POINTS.top,POINTS.bottom);
              const gap=Math.max(...d.slice(1).map((v,i)=>v-d[i]));
              const all=typeof CliffCore!=='undefined' ? CliffCore.find(d,SAMPLES.map(p=>p.elev)).length : null;
              return {n:d.length, need:Math.floor(len/0.5)+1, gap, len,
                      shown:typeof CLIFFS!=='undefined' ? CLIFFS.length : (picks.length===2?1:0), all}; }""")
            check(f"{label}: 欠測0・点間隔0.5m", r["n"] >= r["need"] and r["gap"] <= 0.5 + 1e-6, f"{r['n']}点・最大間隔{r['gap']:.2f}m・全長{r['len']:.0f}m")
            check(f"{label}: 断面の崖が全部出る", r["all"] is not None and r["shown"] == r["all"] and r["shown"] >= (2 if name == "ew" else 1),
                  f"表示{r['shown']}本・点列にある崖{r['all']}本")
            check(f"{label}: 3秒以内", sec <= 3.0, f"{sec:.1f}秒")


# ---------------------------------------------------------------- 受入3・4と内訳の合計
JS_COVER = """async off=>{ const r=await BandCalc.compute({...bandArgs('all'), offsetDeg:off});
  const {val,W,H,e0,n0,cell}=r.grid, Z=new Float64Array(W*H);
  for(let y=0;y<H;y++) for(let x=0;x<W;x++){ const p=BandCalc.toLL(r.frame,e0+(x+.5)*cell,n0+(y+.5)*cell); Z[y*W+x]=DEM.smooth(p.lat,p.lon).v; }
  const at=(x,y)=>Z[y*W+x], steep=new Uint8Array(W*H);
  for(let y=0;y<H;y++) for(let x=0;x<W;x++){ if(!val[y*W+x]) continue;
    const gx=(at(Math.min(W-1,x+1),y)-at(Math.max(0,x-1),y))/((Math.min(W-1,x+1)-Math.max(0,x-1))*cell);
    const gy=(at(x,Math.min(H-1,y+1))-at(x,Math.max(0,y-1)))/((Math.min(H-1,y+1)-Math.max(0,y-1))*cell);
    if(Math.atan(Math.hypot(gx,gy))*180/Math.PI>32) steep[y*W+x]=1; }
  // 上下左右でつながる急斜面の塊のうち、落差2mを超えるものを塗りが覆う割合
  let total=0, covered=0;
  for(let s=0;s<W*H;s++){ if(steep[s]!==1) continue;
    const stack=[s], cells=[]; steep[s]=2; let lo=Infinity, hi=-Infinity;
    while(stack.length){ const i=stack.pop(), x=i%W, y=(i-x)/W; cells.push(i); lo=Math.min(lo,Z[i]); hi=Math.max(hi,Z[i]);
      [[x-1,y],[x+1,y],[x,y-1],[x,y+1]].forEach(([a,b])=>{ const j=b*W+a; if(a>=0&&a<W&&b>=0&&b<H&&steep[j]===1){ steep[j]=2; stack.push(j); } }); }
    if(hi-lo>2){ total+=cells.length; covered+=cells.filter(i=>val[i]>1).length; } }
  return {usable:r.areas.usable, land:r.areas.land, total, cover:total?covered/total:null}; }"""
JS_SUM = """()=>{ const a=BAND.areas, one=(p,truth)=>{ const q=roundedParts(p); return {truth, sum:p.usable+p.red+p.cyan+p.both, shown:q.usable+q.red+q.cyan+q.both, land:q.land, need:q.usable+q.need}; };
  const de=deTerrainPolys();
  return [one(a.site, polygonArea(siteLatLngs))].concat(a.neighbor?[one(a.neighbor, de.reduce((t,d)=>t+polygonArea(d.latlngs),0))]:[]); }"""


def part_band(app, args, storage=None, site=None, target=True):
    site = site or args.site or "negura"
    pg = app.open({"kouteisa_current_site": site, **(storage or {})})
    with attempt(f"{site}: 全方位の帯"):
        sec, text = make_band(pg)
        usable = usable_of(text)
        check(f"{site}: 帯が10秒以内に出る", sec <= 10 and usable is not None, f"{sec:.1f}秒・使用可 {usable}㎡")
        if site == "negura" and target:
            check("negura: 使用可が 5,200㎡±3%", usable is not None and 5044 <= usable <= 5356, f"{usable}㎡")
    with attempt(f"{site}: 急斜面の被覆と開始角"):
        a, b = pg.evaluate(JS_COVER, 0), pg.evaluate(JS_COVER, 3.75)
        need = {"negura": 0.97, "hirai": 0.95}.get(site)
        cover = "該当なし" if a["cover"] is None else f"{a['cover'] * 100:.1f}%（急斜面{a['total']}マス）"
        if need:
            check(f"{site}: 急斜面の{need * 100:.0f}%以上を帯が覆う", a["cover"] is not None and a["cover"] >= need, cover)
        else:
            print(f"  [参考] {site}: 急斜面の被覆 {cover}")
        diff = abs(a["usable"] - b["usable"]) / a["land"]
        check(f"{site}: 開始角を3.75度ずらした使用可の差が土地の1%以内", diff <= 0.01, f"{a['usable']:.0f} / {b['usable']:.0f}㎡（{diff * 100:.2f}%）")
    with attempt(f"{site}: 内訳の合計"):
        for i, p in enumerate(pg.evaluate(JS_SUM)):
            check(f"{site}: {'隣接筆' if i else '敷地'}の内訳の合計＝土地面積（表示の整数でも）",
                  abs(p["sum"] - p["truth"]) < 0.01 and p["shown"] == p["land"] == p["need"] == int(p["truth"] + 0.5),
                  f"{p['sum']:.1f} / {p['truth']:.1f}㎡・表示の合計{p['shown']}㎡")


# ---------------------------------------------------------------- 受入5
JS_LINES = """()=>{ const bad=[]; let n=0; const mul=parseFloat(document.getElementById('pMul').value);
  for(let i=0;i<BAND.lines.length;i++){
    showStripSection(i);
    const line=BAND.lines[i];
    if(SAMPLES.asked!==SAMPLES.length) bad.push([i,'欠測']);
    if(CLIFFS.length!==line.row.cliffs.length) bad.push([i,'本数']);
    CLIFFS.forEach((c,k)=>{ const s=line.row.cliffs[k], sh=cliffShape(c), b=twoHBoth(sh); n++;
      if(c.foot!==s.foot||c.crest!==s.crest||c.H!==s.H||Math.abs(sh.H-s.H)>1e-9) bad.push([i,'帯の崖と不一致']);
      if(!(sh.bottom.elev<sh.top.elev)) bad.push([i,'下端<上端でない']);
      ['down','up'].forEach(x=>{ if(Math.abs(Math.abs(b[x].dist-sh.bottom.dist)-mul*s.H)>1e-6) bad.push([i,'2H']); }); });
    if(!(picks.length===2 && picks[0].elev<picks[1].elev)) bad.push([i,'picks']);
    if(line.src && !(CLIFFS[selCliff]&&CLIFFS[selCliff].src)) bad.push([i,'元の崖が選ばれていない']);
    if(!isCliffPair(getCliff(), angleOf(getCliff()))) bad.push([i,'がけ非該当と表示']);
    // 実際に描かれた選択中の2H点: チャートの円と地図の点が、下端から 2H
    const c=getCliff(), want=mul*c.H;
    document.querySelectorAll('#chart circle[data-twoh]').forEach(el=>{ if(el.getAttribute('data-off')!=='0.0') return;
      const d=SCAL.xLo+(+el.getAttribute('cx')-SCAL.ml)/(SCAL.W-SCAL.ml-SCAL.mr)*(SCAL.xHi-SCAL.xLo);
      if(Math.abs(Math.abs(d-c.bottom.dist)-want)>0.3) bad.push([i,'チャートの2H点',d]); });
    cliffLayer.eachLayer(l=>{ if(l.options.twoHSide && Math.abs(haversine({lat:l.getLatLng().lat,lon:l.getLatLng().lng},c.bottom)-want)>0.3) bad.push([i,'地図の2H点']); });
    // 強調する側: 下(down)は崖の上端と反対側・上(up)は上端の側。強調した側の範囲が土地に掛かり、掛かる側は落とさない
    const src=CLIFFS[selCliff], rec=line.row.cliffs[selCliff], e=emphasizedTwoHSide(), tb=twoHBoth(c), up=Math.sign(c.top.dist-c.bottom.dist);
    if(Math.sign(tb.down.dist-c.bottom.dist)!==-up || Math.sign(tb.up.dist-c.bottom.dist)!==up) bad.push([i,'2Hの側が崖の向きと逆']);
    if(e!==(rec.red===rec.cyan?null:(rec.red?'down':'up'))) bad.push([i,'強調する側が帯の計算と違う']);
    const onLand=p=>[siteLatLngs,...deTerrainPolys().map(d=>d.latlngs)].some(q=>pointInLLPoly(p.lat,p.lon,q));
    // 下端から登る向き(ue,un)へ＝up、逆へ＝down。2Hまでの中心線を0.5mごとに見る
    ['down','up'].forEach(x=>{ const s=x==='up'?1:-1; let hit=false;
      for(let d=0;d<=mul*rec.H && !hit;d+=0.5) hit=onLand(BandCalc.toLL(BAND.frame, rec.fe+s*d*rec.ue, rec.fn+s*d*rec.un));
      if(hit && !(x==='down'?rec.red:rec.cyan)) bad.push([i,'土地に掛かる側が落ちている',x]); });
    cliffLayer.eachLayer(l=>{ if(l.options.twoHSide && l.options.twoHStrong!==(e===null||l.options.twoHSide===e)) bad.push([i,'地図の強調が違う']); });
    if(""" + JS_MAP_OVERLAP + """) bad.push([i,'地図の札が重なる']);
  }
  return {lines:BAND.lines.length, n, count:bad.length, bad:bad.slice(0,4)}; }"""


# 手動で2点を指定してから『自動判定に戻す』・判定の入力欄を変える。帯の断面では帯の崖のまま
def check_band_reset(pg, site):
    with attempt(f"{site}: 帯の断面で判定し直しても帯の崖"):
        pg.evaluate("showStripSection(bandLineNear())"); pg.wait_for_timeout(300)
        want = "JSON.stringify([CLIFFS.map(c=>[c.foot,c.crest,c.band]), picks.map(p=>p.dist), cliffMode])"
        before = pg.evaluate(want)
        pg.locator("#chartModeBtnAngle").click()
        box = pg.locator("#chart").bounding_box()
        for f in (0.3, 0.7):
            box = pg.locator("#chart").bounding_box()
            pg.mouse.click(box["x"] + box["width"] * f, box["y"] + box["height"] * 0.5); pg.wait_for_timeout(250)
        manual = pg.evaluate("cliffMode")
        pg.locator('button[onclick="resetToAuto()"]').click(); pg.wait_for_timeout(300)
        back = pg.evaluate(want)
        pg.evaluate("()=>{ const e=document.getElementById('pH'); e.value='3'; e.dispatchEvent(new Event('input')); }"); pg.wait_for_timeout(300)
        changed = pg.evaluate(want)
        pg.evaluate("()=>{ const e=document.getElementById('pH'); e.value='2'; e.dispatchEvent(new Event('input')); }")
        check(f"{site}: 手動2点→自動判定に戻す・判定の欄を変えても帯の崖のまま", manual == "manual" and back == before and changed == before,
              f"手動={manual}")


def part_lines(app, args, storage=None, site=None):
    site = site or args.site or "negura"
    pg = app.open({"kouteisa_current_site": site, **(storage or {})})
    with attempt(f"{site}: 全断面線"):
        make_band(pg)
        r = pg.evaluate(JS_LINES)
        check(f"{site}: 全断面線でチャートの崖＝帯の崖・2H＝2×H・下端<上端・地図の札の重なり0", r["count"] == 0 and r["lines"] > 0,
              f"線{r['lines']}本・崖{r['n']}件・不一致{r['count']} {r['bad']}")
    with attempt(f"{site}: クリックと←→"):
        make_band(pg)
        hit = pg.evaluate("""()=>{ for(let i=0;i<BAND.lines.length;i++){ const e=bandLineEnds(BAND.lines[i]); if(!e) continue;
            const p=map.latLngToContainerPoint([(e[0][0]+e[1][0])/2,(e[0][1]+e[1][1])/2]), r=map.getContainer().getBoundingClientRect();
            const el=document.elementFromPoint(r.left+p.x,r.top+p.y);
            if(el && el.tagName==='path' && el.classList.contains('leaflet-interactive')) return {x:r.left+p.x,y:r.top+p.y}; } return null; }""")
        pg.mouse.click(hit["x"], hit["y"]); pg.wait_for_timeout(500)
        opened = pg.evaluate("SAMPLES===bandSamples")
        pg.evaluate("()=>showStripSection(bandLineNear())"); pg.wait_for_timeout(200)
        a = pg.evaluate("bandLineNo")
        pg.keyboard.press("ArrowRight"); pg.wait_for_timeout(300)
        b = pg.evaluate("bandLineNo")
        pg.keyboard.press("ArrowLeft"); pg.wait_for_timeout(300)
        c = pg.evaluate("bandLineNo")
        check(f"{site}: 地図の線のクリックで断面が開き、←→で隣へ移って戻る", opened and b != a and c == a, f"#{a + 1}→#{b + 1}→#{c + 1}")
    check_band_reset(pg, site)


# ---------------------------------------------------------------- 受入6
def part_adjusted(app, args):
    pg = app.open({"kouteisa_current_site": "negura"})
    with attempt("敷地の調整"):
        adj = pg.evaluate("({lat:siteAdj.lat, lon:siteAdj.lon+10/(111320*Math.cos(rad(siteAdj.lat))), rot:15, scale:0.86})")
        st = {"kouteisa_site_adjust_negura": json.dumps(adj)}
        pg = app.open({"kouteisa_current_site": "negura", **st})
        check("調整（倍率0.86・東へ10m・15度回転）が読まれている", pg.evaluate("siteAdj.scale===0.86 && siteAdj.rot===15"))
        two_clicks_section(pg)
        check("調整後: 2クリック→断面が出て測線の点が敷地から100m以内", pg.evaluate("SAMPLES.length>0 && %s<=100" % JS_POINT_DIST))
        part_sections(app, args, storage=st)
        part_band(app, args, storage=st, site="negura", target=False)
        part_lines(app, args, storage=st, site="negura")


# ---------------------------------------------------------------- 受入7
JS_LABELS = """()=>{ const svg=document.getElementById('chart');
  const T=[...svg.querySelectorAll('text')].map(t=>{ const r=t.getBoundingClientRect(), cs=getComputedStyle(t);
    return {s:t.textContent, k:t.getAttribute('data-lbl'), x:r.left, y:r.top+2, w:r.width, h:Math.max(1,r.height-4), fill:cs.fill, fs:parseFloat(cs.fontSize)}; }).filter(t=>t.w>0);
  const hit=(a,b)=>Math.min(a.x+a.w,b.x+b.w)-Math.max(a.x,b.x)>1 && Math.min(a.y+a.h,b.y+b.h)-Math.max(a.y,b.y)>1;
  const ov=[]; for(let i=0;i<T.length;i++) for(let j=i+1;j<T.length;j++){
    const same=(T[i].k&&T[i].k===T[j].k) || (T[i].s===T[j].s && Math.abs(T[i].x-T[j].x)<1 && Math.abs(T[i].y-T[j].y)<1);
    if(!same && hit(T[i],T[j])) ov.push(T[i].s+' × '+T[j].s); }
  return {H:T.filter(t=>/^H = /.test(t.s)).map(t=>[t.fill,t.fs]), ov:ov.slice(0,3), nov:ov.length, mov:""" + JS_MAP_OVERLAP + """}; }"""


def part_labels(app, args):
    where = f"{args.viewport}"
    pg = app.open({"kouteisa_current_site": "negura"})
    bad_h, bad_ov, bad_map, states = [], [], [], 0

    def measure(tag):
        nonlocal states
        r = pg.evaluate(JS_LABELS)
        states += 1
        if not any(f == "rgb(255, 176, 32)" and s >= 20 for f, s in r["H"]):
            bad_h.append((tag, r["H"][:2]))
        if r["nov"]:
            bad_ov.append((tag, r["ov"]))
        if r["mov"]:
            bad_map.append((tag, r["mov"]))

    with attempt(f"{where}: ラベル"):
        for name in ("ew", "ns", "nwse"):
            pg.evaluate("()=>resetSectionState()")   # 前の断面を閉じる（点列と崖を一緒に消す）
            pg.evaluate(JS_LINE, name); pg.wait_for_timeout(200)
            make_section(pg)
            n = pg.locator(".cliff-list button").count()
            if not n:
                measure(name)
            for i in range(n):
                pg.locator(".cliff-list button").nth(i).click(); pg.wait_for_timeout(150)
                measure(f"{name}{i + 1}")
                pg.locator("#chartFullBtn").click(); pg.wait_for_timeout(150)
                measure(f"{name}{i + 1}拡大")
                pg.locator("#chartFullBtn").click(); pg.wait_for_timeout(150)
        with attempt(f"{where}: 帯の断面のラベル"):
            make_band(pg)
            lines = pg.evaluate("BAND.lines.length")
            for i in range(0, lines, max(1, lines // 12)):
                pg.evaluate("i=>showStripSection(i)", i); pg.wait_for_timeout(120)
                measure(f"帯#{i + 1}")
    check(f"{where}: 選択中の『H = ◯m』がオレンジで20px以上", states > 0 and not bad_h, f"{states}状態・不合格{len(bad_h)} {bad_h[:2]}")
    check(f"{where}: チャートの文字どうしの重なり0", states > 0 and not bad_ov, f"重なる状態{len(bad_ov)} {bad_ov[:2]}")
    check(f"{where}: 地図の札の重なり0", states > 0 and not bad_map, f"重なる状態{len(bad_map)} {bad_map[:3]}")


# ---------------------------------------------------------------- 表示（縦倍率・横軸・縦横1:1）
JS_AXIS = """()=>{ const svg=document.getElementById('chart');
  const T=[...svg.querySelectorAll('text:not([data-mv]):not([transform]):not(.exag):not(.axis-x)')];
  const yt=T.filter(t=>t.getAttribute('text-anchor')==='end').map(t=>[+t.getAttribute('y'),+t.textContent]);
  const xt=T.filter(t=>t.getAttribute('text-anchor')==='middle').map(t=>[+t.getAttribute('x'),+t.textContent]);
  const ratio=Math.abs((yt[yt.length-1][0]-yt[0][0])/(yt[yt.length-1][1]-yt[0][1]))/((xt[xt.length-1][0]-xt[0][0])/(xt[xt.length-1][1]-xt[0][1]));
  return {ratio, top:svg.querySelector('text.exag').textContent, axis:svg.querySelector('text.axis-x').textContent, e0:SCAL.e0, e1:SCAL.e1, state:SCAL.eqState}; }"""


# 横軸の目盛りの画面上の位置へクリックを打って、指した距離が目盛りの値になるか（目盛りを物差しにする）
def click_tick(pg):
    t = pg.evaluate("""()=>{ const T=[...document.querySelectorAll('#chart text[text-anchor="middle"]:not([data-mv]):not([transform]):not(.axis-x)')];
        const el=T[Math.floor(T.length/2)], r=el.getBoundingClientRect(), box=document.getElementById('chart').getBoundingClientRect();
        return {x:r.left+r.width/2, y:box.top+box.height/2, v:+el.textContent}; }""")
    pg.mouse.click(t["x"], t["y"]); pg.wait_for_timeout(150)
    return abs(pg.evaluate("pointPick ? pointPick.dist : -999") - t["v"]) <= 0.6


def part_chart(app, args):
    pg = app.open({"kouteisa_current_site": "negura"})
    bad_ratio, bad_axis, bad_eq, bad_click, bad_note, states = [], [], [], [], [], 0
    with attempt("表示"):
        for name in ("ew", "ns", "nwse"):
            for swap in (False, True):
                pg.evaluate("()=>resetSectionState()")   # 前の断面を閉じる（点列と崖を一緒に消す）
                pg.evaluate(JS_LINE, name)
                if swap:   # 向きを逆にすると左右の高低が入れ替わる
                    pg.evaluate("()=>{ const a={...POINTS.top}; setPoint('top',POINTS.bottom.lat,POINTS.bottom.lon,true); setPoint('bottom',a.lat,a.lon,true); }")
                pg.wait_for_timeout(150)
                make_section(pg)
                r = pg.evaluate(JS_AXIS); states += 1
                m = re.match(r"縦倍率 ×([\d.]+)", r["top"])
                shown = 1.0 if r["top"].startswith("縦横1:1") else (float(m.group(1)) if m else -1)
                if abs(shown - r["ratio"]) > 0.11:
                    bad_ratio.append((name, shown, round(r["ratio"], 2)))
                if abs(r["e0"] - r["e1"]) >= 0.65 and ("左=高い側" in r["axis"]) != (r["e0"] > r["e1"]):
                    bad_axis.append((name, swap, r["axis"]))
                if abs(r["ratio"] - 1) > 0.05 and not pg.evaluate("document.getElementById('chart').textContent.includes('画面上の角度は縦倍率')"):
                    bad_note.append(name)
                if not click_tick(pg):
                    bad_click.append((name, "自動"))
                pg.locator("#chartEqBtn").click(); pg.wait_for_timeout(200)
                if not click_tick(pg):
                    bad_click.append((name, "1:1"))
                q = pg.evaluate(JS_AXIS)
                if q["state"] == "on" and abs(q["ratio"] - 1) > 0.06:
                    bad_eq.append((name, round(q["ratio"], 2)))
                pg.locator("#chartEqBtn").click(); pg.wait_for_timeout(200)
        check("縦倍率の表示が描かれた目盛りの比と合う", states == 6 and not bad_ratio, bad_ratio[:3])
        check("横軸の左右が描いた線の両端の高低と合う（向きを逆にしても）", states == 6 and not bad_axis, bad_axis[:3])
        check("縦横1:1ボタンで縦横の倍率が揃う", states == 6 and not bad_eq, bad_eq[:3])
        check("縦倍率が1でない時は30°基準線の見え方の注記を出す", states == 6 and not bad_note, bad_note[:3])
        check("チャートのクリックが指した距離になる（縦横1:1で描画枠が内側へ寄っても）", states == 6 and not bad_click, bad_click[:3])
        pg.locator("#chartEqBtn").click()
        pg.select_option("#siteSel", "hannan"); pg.wait_for_timeout(500)
        check("縦横1:1は物件を切り替えても保つ（表示の好み）", pg.evaluate("chartEqualScale===true"))


# ---------------------------------------------------------------- 受入8
def flat_result(browser, root, site):
    with server(root) as base:
        app = App(browser, base, (1280, 900))
        pg = app.open({"kouteisa_current_site": site, "kouteisa_tool": "flat"})
        r = pg.evaluate("""async sid=>{ if(CURRENT_SITE!==sid) switchSite(sid);
            await moveFlatRef(SITE.anchor.lat, SITE.anchor.lon); await generateFlat();
            return {elev:FLAT_GRID.cells.map(c=>c.elev), text:document.getElementById('flatResult').innerText}; }""", site)
        app.ctx.close()
        return r


def part_flat(app, args):
    site = args.site or "negura"
    base_dir = extract_rev(args.base_rev)
    try:
        with attempt(f"{site}: 平坦度"):
            old, new = flat_result(app.ctx.browser, base_dir, site), flat_result(app.ctx.browser, args.root, site)
            diff = sum(1 for a, b in zip(old["elev"], new["elev"]) if a != b)
            check(f"{site}: 平坦度の標高と結果の文面が {args.base_rev} と同じ",
                  len(old["elev"]) == len(new["elev"]) and diff == 0 and old["text"] == new["text"],
                  f"{len(new['elev'])}セル・違う標高{diff}・文面一致{old['text'] == new['text']}")
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


# ---------------------------------------------------------------- 受入9
JS_STATE = """()=>({mode:BAND&&BAND.mode, usable:BAND&&Math.round(BAND.areas.usable), line:bandLineNo, n:SAMPLES.length,
  H:CLIFFS[selCliff]&&CLIFFS[selCliff].H, foot:picks[0]&&[picks[0].lat,picks[0].lon], note:document.getElementById('bandResult').textContent.slice(0,30)})"""
JS_DUMP = "JSON.stringify(Object.keys(localStorage).sort().map(k=>[k,localStorage.getItem(k)]))"


def view(app, url, ready):
    """url を別のページ（閲覧モード）で開き、状態と受け手に見える文字を読んで、ひと通り操作して閉じる。"""
    q = app.new_page()
    try:
        q.goto(url, wait_until="load")
        q.wait_for_function(ready, timeout=30000)
        q.wait_for_timeout(500)
        r = q.evaluate(JS_STATE)
        r["view"] = q.evaluate("VIEW")
        # 受け手に実際に見える文字（隠れた欄は入らない）
        r["banner"] = q.locator("#viewBanner").inner_text()
        q.keyboard.press("ArrowRight"); q.wait_for_timeout(200)
        if q.locator(".cliff-list button").count():
            q.locator(".cliff-list button").first.click()
        q.locator("#chartEqBtn").click(); q.locator("#chartFullBtn").click(); q.wait_for_timeout(200)
        return r
    finally:
        q.close()


def part_share(app, args):
    app.ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    pg = app.open({"kouteisa_current_site": "negura"})
    urls = {}
    with attempt("共有URLを作る"):
        for label, mode in (("v2 全方位", "all"), ("v2 向き指定", "line")):
            if mode == "line":
                click_map(pg, 0.45, 0.35); click_map(pg, 0.55, 0.65)
            make_band(pg, mode)
            pg.evaluate("showStripSection(BAND.lines.map((l,i)=>l.src?i:-1).filter(i=>i>=0)[3])"); pg.wait_for_timeout(300)
            sent = pg.evaluate(JS_STATE)
            pg.locator('button[onclick="shareURL()"]').click(); pg.wait_for_timeout(600)
            urls[label] = (pg.evaluate("navigator.clipboard.readText()"), sent)
            pg.evaluate("clearBand()")
        # 帯を作った後で判定の設定を触ってから共有しても、相手には送り手が見ていた帯が出る
        make_band(pg)
        pg.evaluate("document.getElementById('pMul').value='1.5'")
        pg.evaluate("showStripSection(BAND.lines.map((l,i)=>l.src?i:-1).filter(i=>i>=0)[3])"); pg.wait_for_timeout(300)
        sent = pg.evaluate(JS_STATE)
        pg.locator('button[onclick="shareURL()"]').click(); pg.wait_for_timeout(600)
        urls["v2 生成後に条件を変えて共有"] = (pg.evaluate("navigator.clipboard.readText()"), sent)
        pg.evaluate("clearBand()")
    pg.evaluate("s=>{ for(const k in s) localStorage.setItem(k,s[k]); }",
                {"kouteisa_current_site": "hirai", "kouteisa_tool": "flat",
                 "kouteisa_site_adjust_negura": json.dumps({"lat": 35.1, "lon": 139.0, "rot": 5, "scale": 0.9}),
                 "kouteisa_site_adjust_hirai": json.dumps({"lat": 35.0, "lon": 138.9, "rot": 1, "scale": 1.1}),
                 "kouteisa_bandauto_negura": '{"marker":1}', "kouteisa_refline_hirai": json.dumps({"a": {"lat": 35.0939, "lon": 138.9677}, "b": {"lat": 35.0942, "lon": 138.968}})})
    before = pg.evaluate(JS_DUMP)

    for label, (url, sent) in urls.items():
        with attempt(label):
            got = view(app, url, "BAND!==null && SAMPLES.length>0")
            same = all(got[k] == sent[k] for k in ("mode", "usable", "line", "n", "H", "foot"))
            check(f"{label}: 往復で使用可と開いている断面が一致", same, f"使用可 {sent['usable']}→{got['usable']}㎡・断面 #{sent['line']}→#{got['line']}・URL {len(url)}字")
            check(f"{label}: 送信時の結果と同じなら案内に『送信時と同じ結果』だけを出す",
                  "送信時と同じ結果" in got["banner"] and "⚠ 送信時" not in got["banner"], got["banner"][-60:])
    s = [35.0939428, 138.9677039, 0, 1]
    p = ["2", "30", "2", "2", "5", "10", "0.5"]
    four = [[35.0942 + i * 9e-6, 138.9673 + i * 9e-6, 35.09415 + i * 9e-6, 138.96737 + i * 9e-6] for i in range(5)]
    legacy = {"旧URL L(4要素)": {"L": four}, "旧URL L(8要素)": {"L": [x + x for x in four]}, "旧URL L2": {"L": [], "L2": four},
              "旧URL single": {"a": [35.0949169, 138.9672985], "b": [35.0940277, 138.9683852], "single": 1}}
    for label, body in legacy.items():
        with attempt(label):
            st = {"site": "hirai", "s": s, "p": p, "g": 1, **body}
            url = app.base + "#d=" + quote(json.dumps(st, separators=(",", ":")))
            single = "single" in label
            got = view(app, url, "SAMPLES.length>0" if single else "BAND!==null && SAMPLES.length>0")
            ok = got["view"] and got["n"] > 0 and (single or (got["mode"] == "line" and "旧版のURL" in got["banner"]))
            check(f"{label}: 開ける", ok, f"mode={got['mode']}・使用可 {got['usable']}・{got['n']}点")
    check("閲覧モードで開いて操作した前後で localStorage が1文字も変わらない", pg.evaluate(JS_DUMP) == before)


def part_match(app, args):
    """送信時の結果の数字と、開いた側の計算の照合。"""
    app.ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    with attempt("URLの数字の照合"):
        pg = app.open({"kouteisa_current_site": "negura"})
        make_band(pg)
        pg.locator('button[onclick="shareURL()"]').click(); pg.wait_for_timeout(600)
        url = pg.evaluate("navigator.clipboard.readText()")
        base, frag = url.split("#d=")
        st = json.loads(unquote(frag))
        usable, need, day = st["res"]
        date = f"{day // 10000}/{day // 100 % 100}/{day % 100}"
        land = usable + need
        def opened(res):
            body = {k: v for k, v in st.items() if k != "res"}
            if res is not None:
                body["res"] = res
            return view(app, base + "#d=" + quote(json.dumps(body, separators=(",", ":"))), "BAND!==null && SAMPLES.length>0")
        wrong = usable + math.ceil(land * 0.02)
        got = opened([wrong, need, day])
        check("使用可の数字を書き換えたURLは案内に警告（送信時の日付・㎡と今の㎡）を出す",
              f"⚠ 送信時（{date}）は使用可{wrong}㎡、今の計算では{usable}㎡" in got["banner"] and "送信時と同じ結果" not in got["banner"], got["banner"][-90:])
        got = opened([usable, need + math.ceil(land * 0.02), day])
        check("要対策の数字だけが違っても警告を出す", "⚠ 送信時" in got["banner"], got["banner"][-90:])
        got = opened([usable + math.floor(land * 0.005), need, day])
        check("土地面積の1%以内の違いは警告しない", "送信時と同じ結果" in got["banner"] and "⚠ 送信時" not in got["banner"], got["banner"][-60:])
        got = opened(None)
        check("数字を持たない v2 URL は何も足さずに開く", "送信時" not in got["banner"], got["banner"][-60:])

# ---------------------------------------------------------------- 受入10
JS_LEFT = """()=>({n:SAMPLES.length, cliffs:CLIFFS.length, band:!!BAND, placed:POINTS.top.placed||POINTS.bottom.placed,
  layers:[cliffLayer,bandLayer,bandLineLayer,cellLayer,selLayer,confirmedLayer,pointPickLayer,measureLayer].reduce((s,l)=>s+l.getLayers().length,0),
  confirmed:confirmedCliffs.length, section:!document.getElementById('section').classList.contains('hidden'),
  onMap:map.hasLayer(bandLayer)&&map.hasLayer(bandLineLayer), inside:siteLatLngs.every(p=>map.getBounds().contains([p.lat,p.lon]))})"""


def part_switch(app, args):
    pg = app.open({})
    leftovers = []
    with attempt("物件の行き来"):
        for sid in ["negura", "hirai", "mikokai", "hannan", "camp", "furuya", "negura"]:
            pg.select_option("#siteSel", sid); pg.wait_for_timeout(500)
            r = pg.evaluate(JS_LEFT)
            if r["n"] or r["cliffs"] or r["band"] or r["placed"] or r["layers"] or r["confirmed"] or r["section"] or not r["onMap"] or not r["inside"]:
                leftovers.append((sid, r))
            two_clicks_section(pg)
            make_band(pg)
            pg.evaluate("showStripSection(BAND.lines.findIndex(l=>l.src))"); pg.wait_for_timeout(200)
            pg.locator('button[onclick="confirmCliff()"]').click(); pg.wait_for_timeout(200)
        check("切り替えた直後に前の物件の帯・断面・測線が残らず、敷地全体が映る", not leftovers, leftovers[:2])
    check("コンソールエラー0（標高タイルの404の通知を除く）", not app.errors, app.errors[:3])
    print(f"  [参考] 標高タイルの404の通知 {len(app.tile404)}件（上の層に穴がある所で下の層を見に行き、タイルが無い場合）")


# ---------------------------------------------------------------- 向き指定の警告・重ね表示／測線の置き直し・保存・書き出し
JS_OVERLAY = """()=>({mode:BAND&&BAND.mode, usable:BAND&&Math.round(BAND.areas.usable), shown:map.hasLayer(bandLayer), lines:map.hasLayer(bandLineLayer), on:showCliffOnFlat})"""


def part_overlay(app, args):
    pg = app.open({"kouteisa_current_site": "negura"})
    all_usable = None
    with attempt("向き指定"):
        n = len(app.dialogs)
        pg.locator("#bandLineBtn").click(); pg.wait_for_timeout(500)
        check("向きが無ければ『向きを指定して生成』は案内して止める", len(app.dialogs) > n and pg.evaluate("BAND===null"))
        make_band(pg)
        all_usable = pg.evaluate("Math.round(BAND.areas.usable)")
        pg.evaluate("clearBand()")
        click_map(pg, 0.45, 0.35); click_map(pg, 0.55, 0.65)
        _, text = make_band(pg, "line")
        check("向き指定の帯は結果欄に全方位の使用可を併記する", "この向きの断面だけの結果です" in text and "全方位で見ると使用可は" in text)
        label = pg.evaluate("document.querySelector('#map .arealbl').innerText")
        check("向き指定の帯は地図の面積の札にも『この向きだけ・全方位なら使用可』を出す", "この向きだけの結果・全方位なら使用可" in label and str(all_usable) in label, label.split("\n")[0])
        warn = pg.evaluate("async()=>(await buildCliffBandCanvas()).svgString.includes('この向きだけの結果・全方位なら使用可')")
        check("向き指定の帯の画像にも同じ警告が入る", warn)
    with attempt("平坦度タブの重ね表示"):
        for tag, prepare in (("向き指定を出したまま", lambda: None),
                             ("向き指定を保存して開き直した後", lambda: (pg.locator("#tabCliff").click(), pg.reload(), pg.wait_for_timeout(1200))),
                             ("保存が無い時", lambda: (pg.evaluate("localStorage.clear()"), pg.reload(), pg.wait_for_timeout(1200)))):
            if tag == "向き指定を保存して開き直した後":
                pg.locator("#tabCliff").click(); click_map(pg, 0.45, 0.35) if not pg.evaluate("POINTS.top.placed") else None
                click_map(pg, 0.55, 0.65) if not pg.evaluate("POINTS.bottom.placed") else None
                if not pg.evaluate("BAND && BAND.mode==='line'"):
                    make_band(pg, "line")
            prepare()
            if pg.evaluate("TOOL") != "flat":
                pg.locator("#tabFlat").click(); pg.wait_for_timeout(300)
            pg.locator("#cliffOverlayBtn").click(); wait_band(pg)
            r = pg.evaluate(JS_OVERLAY)
            check(f"重ね表示は常に全方位で、断面線を描かない（{tag}）",
                  r["mode"] == "all" and r["usable"] == all_usable and r["shown"] and r["on"] and not r["lines"], r)
        pg.evaluate("rotateSite(10)"); pg.wait_for_timeout(300)
        r = pg.evaluate(JS_BAND_GONE)
        check("重ね表示中に敷地を動かすと帯が消える", band_gone(r) and "非表示" not in pg.locator("#cliffOverlayBtn").inner_text(), r)
        pg.locator("#cliffOverlayBtn").click(); wait_band(pg)
        r = pg.evaluate(JS_OVERLAY)
        check("もう一度押すと新しい位置で計算し直して重ねる", r["mode"] == "all" and r["shown"] and r["on"] and r["usable"] != all_usable, r)
        pg.locator("#tabCliff").click(); pg.wait_for_timeout(300)
        check("がけタブへ戻ると断面線が出る", pg.evaluate("map.hasLayer(bandLineLayer) && bandLineLayer.getLayers().length>0"))


def part_save(app, args):
    pg = app.open({"kouteisa_current_site": "negura"})
    with attempt("帯を残して測線を置く"):
        make_band(pg)
        u = pg.evaluate("BAND.areas.usable")
        click_map(pg, 0.3, 0.2)
        check("帯の表示中の地図クリックは既定で点を置かない", pg.evaluate("!POINTS.top.placed && !POINTS.bottom.placed"))
        pg.locator("#bandFreeBtn").click()
        two_clicks_section(pg)
        r = pg.evaluate("({band:BAND&&BAND.mode, own:SAMPLES!==bandSamples, n:SAMPLES.length})")
        check("帯を残したまま測線の断面が取れる", r["band"] == "all" and r["own"] and r["n"] > 0, r)
        pg.evaluate("setPoint('top',POINTS.top.lat+0.0001,POINTS.top.lon,true)"); pg.wait_for_timeout(300)
        check("測線を動かしても全方位の帯は消えない", pg.evaluate("BAND && BAND.areas.usable") == u)
    with attempt("保存と呼び出し"):
        make_band(pg)
        u = pg.evaluate("BAND.areas.usable")
        pg.evaluate("clearBand()")
        pg.locator("#bandLoadBtn").click(); wait_band(pg)
        check("呼び出しは同じ条件で計算し直して同じ面積", pg.evaluate("BAND.areas.usable") == u)
        pg.evaluate("clearBand(); localStorage.setItem('kouteisa_bandauto_negura', JSON.stringify({L:[[35.111,139.006,35.1111,139.0061]],L2:[],savedAt:'2026-10-01T00:00:00Z'}))")
        pg.locator("#bandLoadBtn").click(); wait_band(pg)
        check("旧形式の保存は全方位で作り直して知らせる",
              pg.evaluate("BAND.mode==='all' && document.getElementById('bandResult').textContent.includes('旧形式の保存')"))
    with attempt("敷地を動かすと帯が消える"):
        pg = app.open({"kouteisa_current_site": "negura"})
        make_band(pg)
        u0 = pg.evaluate("Math.round(BAND.areas.usable)")
        pg.evaluate("showStripSection(BAND.lines.findIndex(l=>l.src)); drawSite()")
        check("敷地が動かない描き直しでは帯は消えない", pg.evaluate("!!BAND"))
        pg.evaluate("siteAdj.lon+=10/(111320*Math.cos(rad(siteAdj.lat))); saveSiteAdj(); drawSite()"); pg.wait_for_timeout(300)
        r = pg.evaluate(JS_BAND_GONE)
        check("敷地を10m動かすと帯・帯の断面が消えて案内が出る",
              band_gone(r) and pg.evaluate("SAMPLES.length===0 && document.getElementById('section').classList.contains('hidden')"), r)
        make_band(pg)
        u1 = pg.evaluate("Math.round(BAND.areas.usable)")
        pg.reload(); pg.wait_for_timeout(1500)
        make_band(pg)
        u2 = pg.evaluate("Math.round(BAND.areas.usable)")
        check("もう一度生成すると新しい位置の値（読み直した後と一致）", u1 == u2 and u1 != u0, f"動かす前{u0}→後{u1}・読み直し後{u2}")
        for label, js in (("回転", "rotateSite(5)"), ("倍率", "scaleSite(1.05)"), ("リセット", "resetSiteAdj()")):
            if not pg.evaluate("!!BAND"):
                make_band(pg)
            pg.evaluate(js); pg.wait_for_timeout(300)
            check(f"敷地の{label}で帯が消える", band_gone(pg.evaluate(JS_BAND_GONE)))
        make_band(pg)
        pg.locator("#siteAdjBtn").evaluate("b=>b.click()"); pg.wait_for_timeout(300)
        box = pg.locator("#map .leaflet-marker-draggable").first.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x + 40, y + 25, steps=8); pg.mouse.up(); pg.wait_for_timeout(300)
        check("地図でドラッグして動かしても帯が消える", band_gone(pg.evaluate(JS_BAND_GONE)))
    with attempt("隣接筆を動かす・測線の断面は残る"):
        pg = app.open({"kouteisa_current_site": "hirai"})
        make_band(pg)
        pg.locator("#bandFreeBtn").click()
        two_clicks_section(pg)
        n = pg.evaluate("SAMPLES.length")
        pg.evaluate("rotateDeRegion('D',10)"); pg.wait_for_timeout(300)
        check("隣接筆を回すと帯が消える", band_gone(pg.evaluate(JS_BAND_GONE)))
        check("測線の断面図は残る", pg.evaluate("SAMPLES.length") == n and not pg.evaluate("document.getElementById('section').classList.contains('hidden')"))
    with attempt("CSVと画像"):
        pg = app.open({"kouteisa_current_site": "negura"})
        make_band(pg)
        with pg.expect_download() as d:
            pg.locator('button[onclick="exportCliffBandCSV()"]').click()
        csv = open(d.value.path(), encoding="utf-8").read()
        sets = {l.split(",")[0].rsplit("_", 1)[0] for l in csv.split("\n") if l and l[0] != "#" and not l.startswith("dataset")}
        check("CSVに敷地・赤・シアン・崖下端の線が入る", {"cliff2h_red", "cliff2h_cyan", "cliff_foot"} <= sets and any(x.startswith("site") for x in sets), sorted(sets))
        with pg.expect_download() as d:
            pg.locator('button[onclick="exportCliffBandImage()"]').click()
        check("画像が書き出せる", os.path.getsize(d.value.path()) > 50000, f"{os.path.getsize(d.value.path())}バイト")


JS_BAND_GONE = """()=>({band:!!BAND, layers:bandLayer.getLayers().length+bandLineLayer.getLayers().length+cellLayer.getLayers().length,
  note:document.getElementById('bandResult').innerText, on:showCliffOnFlat})"""


def band_gone(r):
    return not r["band"] and r["layers"] == 0 and not r["on"] and "敷地を動かしたので2H影響帯を消しました" in r["note"]


def part_oldsave(app, args):
    """旧版（L/L2 の座標列）の保存が残ったブラウザで、呼び出しと平坦度への重ね表示が動く。"""
    site = args.site or "negura"
    line = [35.0942, 138.9673, 35.09415, 138.96737] * 2
    old = json.dumps({"L": [line, line], "L2": [], "dirLabel": "測線 方位0°", "savedAt": "2026-10-01T00:00:00.000Z", "redCount": 2, "cyanCount": 0})
    key = f"kouteisa_bandauto_{site}"
    storage = {"kouteisa_current_site": site, key: old}
    stored = f"localStorage.getItem('{key}')"
    recalled = None
    with attempt(f"{site}: 呼び出し"):
        pg = app.open(storage)
        pg.locator("#bandLoadBtn").click(); wait_band(pg)
        recalled = pg.evaluate("Math.round(BAND.areas.usable)")
        check(f"{site}: 旧形式の保存を呼び出すと全方位で作り直して知らせる",
              pg.evaluate("BAND.mode==='all' && map.hasLayer(bandLayer)") and recalled > 0
              and "旧形式の保存" in pg.locator("#bandResult").inner_text() and not app.dialogs, app.dialogs[:1] or f"使用可 {recalled}㎡")
    with attempt(f"{site}: 平坦度への重ね表示"):
        pg = app.open(storage)
        pg.locator("#tabFlat").click(); pg.wait_for_timeout(300)
        pg.locator("#cliffOverlayBtn").click(); wait_band(pg)
        r = pg.evaluate(JS_OVERLAY)
        check(f"{site}: 旧形式の保存が残っていても平坦度タブに全方位の帯を重ねられる",
              r["mode"] == "all" and r["usable"] == recalled and r["shown"] and r["on"] and not r["lines"] and not app.dialogs, r)
        check(f"{site}: 重ね表示は保存を書き換えない", pg.evaluate(stored) == old)
        pg.locator("#tabCliff").click(); pg.wait_for_timeout(300)
        pg.locator("#bandLoadBtn").click(); wait_band(pg)
        check(f"{site}: 重ね表示の後の呼び出しも動く", pg.evaluate("BAND.mode==='all' && Math.round(BAND.areas.usable)") == recalled and not app.dialogs)
    check(f"{site}: コンソールエラー0（標高タイルの404の通知を除く）", not app.errors, app.errors[:3])


PARTS = {"open": part_open, "sections": part_sections, "band": part_band, "lines": part_lines, "adjusted": part_adjusted,
         "labels": part_labels, "chart": part_chart, "flat": part_flat, "share": part_share, "match": part_match, "switch": part_switch, "overlay": part_overlay, "save": part_save, "oldsave": part_oldsave}
PLAN = ([("open", None, None), ("sections", None, None), ("adjusted", None, None), ("share", None, None), ("match", None, None), ("switch", None, None),
         ("overlay", None, None), ("save", None, None), ("chart", None, None), ("labels", None, "1280x900"), ("labels", None, "960x720"),
         ("oldsave", "negura", None), ("oldsave", "hirai", None)]
        + [(p, s, None) for p in ("band", "lines", "flat") for s in SITES])


def run_all(args):
    """全部を別プロセスで並列に流す。"""
    def one(job):
        part, site, viewport = job
        cmd = [sys.executable, os.path.abspath(__file__), "--part", part, "--root", args.root, "--base-rev", args.base_rev]
        cmd += (["--site", site] if site else []) + (["--viewport", viewport] if viewport else [])
        t = time.time()
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        return job, r.returncode, r.stdout + r.stderr, time.time() - t
    failed = []
    with cf.ThreadPoolExecutor(args.jobs) as ex:
        for job, code, out, sec in ex.map(one, PLAN):
            label = " ".join(str(x) for x in job if x)
            print(f"== {label}  {'PASS' if code == 0 else 'FAIL'}  {sec:.0f}秒\n{out.rstrip()}", flush=True)
            if code:
                failed.append(label)
    print("\n" + ("すべて合格" if not failed else "落ちた検査: " + " / ".join(failed)))
    sys.exit(1 if failed else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--part", choices=sorted(PARTS))
    ap.add_argument("--site", choices=SITES)
    ap.add_argument("--viewport", default="1280x900")
    ap.add_argument("--root", default=ROOT, help="index.html のあるフォルダ")
    ap.add_argument("--rev", help="この版を展開して当てる（受入11の確認用）")
    ap.add_argument("--base-rev", default="08d9001", help="平坦度の比較の基準にする版")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    if not args.part:
        run_all(args)
    tmp = extract_rev(args.rev) if args.rev else None
    args.root = tmp or args.root
    from playwright.sync_api import sync_playwright
    started = time.time()
    try:
        with server(args.root) as base, sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            try:
                app = App(browser, base, tuple(int(v) for v in args.viewport.split("x")))
                with attempt(f"part {args.part}"):
                    PARTS[args.part](app, args)
                if args.part != "switch":
                    pe = [e for e in app.errors if e.startswith("pageerror")]
                    check("画面の例外（pageerror）が無い", not pe, pe[:2])
            finally:
                browser.close()
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"  {time.time() - started:.0f}秒・{'合格' if not FAILS else f'不合格 {len(FAILS)}件'}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
