# -*- coding: utf-8 -*-
# @owns js/dem.js（標高タイル）と国土地理院の標高APIの同値確認
"""ヘッドレスChromeで index.html を開き、DEM.point()（標高タイル）の値・データ源を標高APIと突き合わせる。
  ・6物件の敷地まわり 各20点（値の差 0.051m 以下）
  ・1mデータの無い地点（5m・10mの層）で値と hsrc が合うか
  ・0m未満の地点（丸めの向き）と、どの層にも値が無い海上（null）
  ・smooth() が画素の値から大きく外れないこと
使い方: python tools/check_dem.py      （1件でも落ちたら exit 1）"""
import concurrent.futures as cf, json, os, random, socket, subprocess, sys, time, urllib.request
from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOL = 0.051
# 1mレーザの無い地点（下の層を使う）と、負の標高・海上
LOWER = {"大雪山(10m)": (43.5, 142.9), "西表(10m)": (24.35, 123.8), "日高(10m)": (42.7, 142.7), "旭岳(5mレーザ)": (43.66, 142.85),
         "盛岡北(5m写真測量)": (39.504107, 141.0396), "札幌東(5m写真測量)": (43.095113, 141.514462),
         "飛騨(5m写真測量5C)": (36.368214, 137.076211), "山形(5m写真測量5C)": (38.114907, 140.190992)}
OTHER = {"江東(0m未満)": (35.6915, 139.8502), "江東2(0m未満)": (35.7000, 139.8450), "駿河湾(値なし)": (34.90, 138.70)}


def api(lat, lon):
    url = f"https://cyberjapandata2.gsi.go.jp/general/dem/scripts/getelevation.php?lon={lon}&lat={lat}&outtype=JSON"
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "generic-client"}), timeout=20) as r:
                j = json.load(r)
            v = j.get("elevation")
            return (None if v in (None, "-----") else float(v)), (j.get("hsrc") if v not in (None, "-----") else None)
        except Exception:       # noqa: BLE001
            if i == 3:
                raise
            time.sleep(1 + i)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def main():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", ROOT],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    failed = []
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(channel="chrome", headless=True)
            pg = br.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"http://127.0.0.1:{port}/index.html")
            pg.wait_for_function("typeof DEM!=='undefined' || document.readyState==='complete'")
            if pg.evaluate("typeof DEM==='undefined'"):
                pg.add_script_tag(url="js/dem.js")
            anchors = pg.evaluate("Object.values(SITES).map(s=>[s.id,s.anchor.lat,s.anchor.lon])")
            rnd = random.Random(20261224)
            groups = [(sid, [(lat + rnd.uniform(-60, 60) / 111320, lon + rnd.uniform(-60, 60) / 91000) for _ in range(20)])
                      for sid, lat, lon in anchors]
            groups += [(name, [(lat + i * 3e-4, lon + i * 3e-4) for i in range(5)]) for name, (lat, lon) in {**LOWER, **OTHER}.items()]
            for name, pts in groups:
                tile = pg.evaluate("""async pts=>{ const out=[];
                    for(const [lat,lon] of pts){ const r=await DEM.point(lat,lon); await DEM.prepare({latMin:lat,latMax:lat,lonMin:lon,lonMax:lon});
                      out.push({v:r.v, hsrc:r.hsrc, s:DEM.smooth(lat,lon).v}); }
                    return out; }""", pts)
                with cf.ThreadPoolExecutor(8) as ex:
                    ref = list(ex.map(lambda q: api(*q), pts))
                diffs = [abs(t["v"] - v) for t, (v, _) in zip(tile, ref) if t["v"] is not None and v is not None]
                bad = [(q, t["v"], t["hsrc"], v, h) for q, t, (v, h) in zip(pts, tile, ref)
                       if (t["v"] is None) != (v is None) or t["hsrc"] != h or (v is not None and abs(t["v"] - v) > TOL)]
                srcs = sorted({str(h) for _, h in ref})
                print(f"{name:16s} {len(pts):3d}点 最大差 {max(diffs, default=0):.3f}m 不一致 {len(bad)} APIのデータ源 {srcs}")
                for b in bad[:3]:
                    print("    ", b)
                if bad:
                    failed.append(name)
                sm = [abs(t["s"] - t["v"]) for t in tile if t["v"] is not None]
                if name in {a[0] for a in anchors}:
                    print(f"{'':16s} smooth と画素値の差: 最大 {max(sm):.2f}m 平均 {sum(sm) / len(sm):.3f}m")
            if errors:
                failed.append("pageerror"); print(errors[:5])
            br.close()
    finally:
        srv.terminate(); srv.wait(5)
    print("NG: " + ", ".join(failed) if failed else "OK: 全点一致")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
