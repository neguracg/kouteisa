# -*- coding: utf-8 -*-
# @owns 断面図チャートと2H影響帯の整合性の実機検証（監査用の使い捨て）
"""ヘッドレスChrome(Playwright)で index.html を開き、2H影響帯を生成した後、
各断面(strip)を showStripSection(i) で開いた時のチャート側の崖判定(picks/H/2H点)が、
帯がその断面で使った崖(base/reach/H)と一致するかを全数突合する。
さらに「保存済みの帯を呼び出す」(loadBandAuto→再サンプリング)経路でも同じ突合を行う。
縦横の表示倍率(SCAL)も断面ごとに記録する。"""
import json, os, socket, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from playwright.sync_api import sync_playwright

ROOT = sys.argv[1]
SITE = sys.argv[2] if len(sys.argv) > 2 else "hirai"
OUT = sys.argv[3] if len(sys.argv) > 3 else "band_vs_chart.json"

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

JS_COLLECT = r"""
async (site) => {
  const hv=(a,b)=>haversine(a,b);
  const out={site, strips:[], fresh:[], restored:[]};
  switchSite(site);
  await new Promise(r=>setTimeout(r,300));
  await generateBand();
  out.bandProg=document.getElementById('bandProg').textContent;
  out.nStrips=BAND_STRIPS.length;
  const idx=BAND_STRIPS.map((s,i)=>i).filter(i=>BAND_STRIPS[i].base||BAND_STRIPS[i].cyan);
  const chartState=()=>{
    const c=getCliff(); if(!c) return {ok:false,status:autoDet&&autoDet.status};
    const mul=parseFloat(document.getElementById('pMul').value)||2;
    const twoH=mul*c.H; const brng=twoHDir(c); const endP=destination(c.bottom,brng,twoH);
    const d2=c.bottom.dist+twoHSign(c.bottom,c.top)*twoH;
    const pxX=SCAL?Math.abs(SCAL.X(SCAL.xLo+1)-SCAL.X(SCAL.xLo)):null;
    const pxY=SCAL?Math.abs(SCAL.Y(0)-SCAL.Y(1)):null;
    return {ok:true,status:autoDet&&autoDet.status,H:c.H,foot:{lat:c.bottom.lat,lon:c.bottom.lon,dist:c.bottom.dist,elev:c.bottom.elev},
            crest:{lat:c.top.lat,lon:c.top.lon,dist:c.top.dist,elev:c.top.elev},end2H:endP,d2,
            isCliff:isCliffPair(c,angleOf(c)),gapRatio,hsrc:SECTION_HSRC,n:SAMPLES.length,
            step:(SAMPLES[SAMPLES.length-1].dist-SAMPLES[0].dist)/(SAMPLES.length-1),pxPerM_x:pxX,pxPerM_y:pxY,
            exag:(pxX&&pxY)?pxY/pxX:null,xLo:SCAL&&SCAL.xLo,xHi:SCAL&&SCAL.xHi};
  };
  const cmp=(st,cs)=>{
    const r={};
    if(!cs.ok){ r.chartNone=true; return r; }
    if(st.base){ // 赤: 帯のbase=崖下端(foot)
      r.red={bandH:st.H, chartH:cs.H, dH:+(cs.H-st.H).toFixed(2),
             footGap:+hv(st.base,cs.foot).toFixed(1), reachGap:+hv(st.reach,cs.end2H).toFixed(1),
             // 帯のreach方向と、チャート2H点の方向が同じ側か（baseから見た内積）
             sameSide: ((st.reach.lat-st.base.lat)*(cs.end2H.lat-cs.foot.lat)+(st.reach.lon-st.base.lon)*(cs.end2H.lon-cs.foot.lon))>0};
    }
    if(st.cyan){ // シアン: 帯のbase=崖上端(crest)
      const cy=st.cyan;
      r.cyan={bandH:cy.H, chartH:cs.H, dH:+(cs.H-cy.H).toFixed(2),
              crestGap:+hv(cy.base,cs.crest).toFixed(1), reachGap:+hv(cy.reach,cs.end2H).toFixed(1),
              sameSide: ((cy.reach.lat-cy.base.lat)*(cs.end2H.lat-cs.foot.lat)+(cy.reach.lon-cy.base.lon)*(cs.end2H.lon-cs.foot.lon))>0};
    }
    return r;
  };
  for(const i of idx){
    const st=BAND_STRIPS[i];
    out.strips.push({i, red:st.base?{H:st.H,base:st.base,reach:st.reach}:null, cyan:st.cyan||null, n:st.samples.length});
    await showStripSection(i);
    const cs=chartState();
    out.fresh.push({i, chart:cs, cmp:cmp(st,cs)});
  }
  // 復元経路（共有URL/保存呼び出しと同じ buildSharedBand → 再サンプリング）
  const saved=JSON.parse(localStorage.getItem(bandAutoKey()));
  clearBand();
  const okLoad=loadBandAuto();
  out.restored_ok=okLoad; out.restored_nStrips=BAND_STRIPS.length;
  if(okLoad){
    const nRed=(saved.L||[]).length;
    for(let i=0;i<BAND_STRIPS.length;i++){
      const st=BAND_STRIPS[i];
      await showStripSection(i);
      const cs=chartState();
      const rec={i, kind: st.base?'red':'cyan', chart:cs};
      const ref = st.base ? {H:null,base:st.base,reach:st.reach} : null;
      rec.cmp = cmp(st.base?{base:st.base,reach:st.reach,H:NaN}:{cyan:{base:st.cyan.base,reach:st.cyan.reach,H:NaN}}, cs);
      rec.startLL=st.startLL; rec.endLL=st.endLL; rec.sampleN=st.samples?st.samples.length:0;
      out.restored.push(rec);
    }
  }
  return out;
}
"""

def main():
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.0)
        with sync_playwright() as p:
            br = p.chromium.launch(headless=True, channel="chrome")
            ctx = br.new_context(viewport={"width":1280,"height":900})
            page = ctx.new_page()
            logs=[]
            page.on("console", lambda m: logs.append(f"[{m.type}] {m.text}") if m.type in ("error","warning") else None)
            page.on("dialog", lambda d: d.accept())
            page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load")
            page.wait_for_timeout(1500)
            page.evaluate("()=>{ try{localStorage.clear();}catch(e){} }")
            page.reload(wait_until="load"); page.wait_for_timeout(1500)
            t0=time.time()
            res = page.evaluate(JS_COLLECT, SITE)
            res["elapsed_s"]=round(time.time()-t0,1)
            res["console"]=logs[:30]
            json.dump(res, open(OUT,"w",encoding="utf-8"), ensure_ascii=False, indent=1)
            # 要約
            print("site", SITE, "strips", res["nStrips"], res["bandProg"], "elapsed", res["elapsed_s"], "s")
            def summarize(label, rows):
                print(f"--- {label}: {len(rows)} 断面")
                none=sum(1 for r in rows if r["cmp"].get("chartNone"))
                print(f"  チャート側で崖が出ない: {none}")
                for kind in ("red","cyan"):
                    rs=[r for r in rows if kind in r["cmp"]]
                    if not rs: continue
                    bad_side=[r["i"] for r in rs if not r["cmp"][kind]["sameSide"]]
                    gapkey='footGap' if kind=='red' else 'crestGap'
                    big_gap=[(r["i"],r["cmp"][kind][gapkey]) for r in rs if r["cmp"][kind][gapkey]>3]
                    dH=[(r["i"],r["cmp"][kind]["dH"]) for r in rs if abs(r["cmp"][kind]["dH"])>0.5]
                    reach=[(r["i"],r["cmp"][kind]["reachGap"]) for r in rs if r["cmp"][kind]["reachGap"]>3]
                    print(f"  [{kind}] {len(rs)}本: 2H方向が帯と逆側={len(bad_side)} {bad_side[:12]}")
                    print(f"      崖ヘリ点のズレ>3m={len(big_gap)} {big_gap[:8]}")
                    print(f"      H差>0.5m={len(dH)} {dH[:8]}")
                    print(f"      2H到達点のズレ>3m={len(reach)} {reach[:8]}")
                ex=[r["chart"].get("exag") for r in rows if r["chart"].get("ok")]
                ex=[e for e in ex if e]
                if ex: print(f"  縦横の表示倍率(縦/横): min {min(ex):.2f} max {max(ex):.2f}")
                hs=set(r["chart"].get("hsrc") for r in rows if r["chart"].get("ok"))
                print("  hsrc:", hs, " gapRatio>0:", sum(1 for r in rows if r["chart"].get("ok") and r["chart"]["gapRatio"]>0))
            summarize("生成直後(fresh)", res["fresh"])
            if res.get("restored_ok"): summarize("保存呼び出し(restored)", res["restored"])
            print("console:", logs[:10])
            br.close()
    finally:
        srv.kill()

if __name__ == "__main__":
    main()
