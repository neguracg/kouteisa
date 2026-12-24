// @owns 標高の取得＝国土地理院の標高タイル（DEM PNG）の読み込みと復号
/* 「その点を含む画素」の値は標高API(getelevation.php)と同じ測量成果。APIを1点ずつ叩く代わりにタイルを読むことで、
   断面や帯の何万点でも点間隔を粗くせずに取れる（以前はAPIの総点数の頭打ちで、広い物件の点間隔が黙って8mになっていた）。
   層は上から順に使い、上の層が無い(404)・無効値の点だけ下の層を見る。
   ・nearest … 画素の値を標高APIと同じ桁に丸めた値（1m・5mの層は0.1m、10mの層は1m）＝標高APIと同じ値（平坦度・基準点・測点）
   ・smooth  … 画素中心の4点の双線形補間・0.01m（断面・帯。1m格子を0.5m間隔で読んだ時の階段が出ない）
   nearest/smooth は同期で、先に prepare() した範囲だけを読める（未読込は例外。黙って下の層や欠測にしない）。 */
const DEM=(()=>{
  // hsrc は標高APIが返すデータ源の名前と同じ。step は nearest の丸め単位(cm)＝APIの桁（10mの層だけ1m単位で返る。実測）
  const LAYERS=[
    {id:'dem1a_png', z:17, step:10,  hsrc:'1m（レーザ）'},
    {id:'dem5a_png', z:15, step:10,  hsrc:'5m（レーザ）'},
    {id:'dem5b_png', z:15, step:10,  hsrc:'5m（写真測量）'},
    {id:'dem5c_png', z:15, step:10,  hsrc:'5m（写真測量5C）'},
    {id:'dem_png',   z:14, step:100, hsrc:'10m'},
  ];
  const INVALID=8388608;               // タイルの「値なし」(RGB=128,0,0)
  const RETRY_MS=[300,1000,3000];      // 通信失敗・5xx の再試行の間隔
  const Z0=LAYERS[0].z;
  const loading=LAYERS.map(()=>new Map());   // タイル番号 → 読み込みの Promise
  const ready=LAYERS.map(()=>new Map());     // タイル番号 → Int32Array(cm) ｜ null(データ無し)。読み込み済みだけが入る
  const tileNo=(tx,ty)=>tx*262144+ty;        // 262144=2^18 > z17 のタイル数

  // 緯度経度 → その zoom の画素座標（Webメルカトル）
  function pixel(lat,lon,z){
    const n=256*2**z, la=lat*Math.PI/180;
    return [(lon+180)/360*n, (1-Math.log(Math.tan(la)+1/Math.cos(la))/Math.PI)/2*n];
  }

  // PNG → cm単位の整数。色変換とアルファの前乗算を切らないと画素値（＝標高）が化ける
  async function decode(blob){
    const bm=await createImageBitmap(blob,{colorSpaceConversion:'none',premultiplyAlpha:'none'});
    const cv=document.createElement('canvas'); cv.width=cv.height=256;
    const g=cv.getContext('2d',{willReadFrequently:true});
    g.drawImage(bm,0,0); bm.close();
    const d=g.getImageData(0,0,256,256).data, out=new Int32Array(65536);
    for(let i=0;i<65536;i++){
      const v=d[i*4]*65536+d[i*4+1]*256+d[i*4+2];
      out[i]=v>INVALID ? v-16777216 : v;
    }
    return out;
  }

  async function fetchTile(path){
    for(let i=0;;i++){
      try{
        const r=await fetch(`https://cyberjapandata.gsi.go.jp/xyz/${path}.png`);
        if(r.status===404) return null;      // その層にデータが無い範囲
        if(!r.ok) throw new Error('HTTP '+r.status);
        return await decode(await r.blob());
      }catch(e){
        if(i>=RETRY_MS.length) throw new Error(`標高タイルを読み込めません（${path}: ${e.message}）`);
        await new Promise(res=>setTimeout(res,RETRY_MS[i]));
      }
    }
  }

  function load(li,tx,ty){
    const no=tileNo(tx,ty);
    if(!loading[li].has(no)){
      const L=LAYERS[li];
      loading[li].set(no, fetchTile(`${L.id}/${L.z}/${tx}/${ty}`).then(
        t=>{ ready[li].set(no,t); return t; },
        e=>{ loading[li].delete(no); throw e; }));   // 失敗は覚えない＝次の呼び出しで取り直せる
    }
    return loading[li].get(no);
  }

  // 範囲 r（1m層の画素座標）を層 li で読む。値の無い画素が範囲内にあるタイルは、その部分を下の層でも読む
  async function need(li,r){
    const k=2**(LAYERS[li].z-Z0);
    // 前後1画素の余白: smooth が隣の画素を引くため
    const x0=Math.floor(r.x0*k)-1, x1=Math.floor(r.x1*k)+1, y0=Math.floor(r.y0*k)-1, y1=Math.floor(r.y1*k)+1;
    const jobs=[];
    for(let tx=x0>>8; tx<=x1>>8; tx++) for(let ty=y0>>8; ty<=y1>>8; ty++){
      jobs.push(load(li,tx,ty).then(t=>{
        if(li+1>=LAYERS.length) return;
        const ax=Math.max(x0,tx*256), bx=Math.min(x1,tx*256+255), ay=Math.max(y0,ty*256), by=Math.min(y1,ty*256+255);
        let hole=!t;
        for(let y=ay; !hole && y<=by; y++) for(let x=ax; x<=bx; x++){ if(t[(y&255)*256+(x&255)]===INVALID){ hole=true; break; } }
        if(hole) return need(li+1,{x0:ax/k, x1:(bx+1)/k, y0:ay/k, y1:(by+1)/k});
      }));
    }
    await Promise.all(jobs);
  }

  async function prepare({latMin,latMax,lonMin,lonMax}){
    const [x0,y0]=pixel(latMax,lonMin,Z0), [x1,y1]=pixel(latMin,lonMax,Z0);
    await need(0,{x0,x1,y0,y1});
  }

  function raw(li,X,Y){
    const t=ready[li].get(tileNo(X>>8,Y>>8));
    if(t===undefined) throw new Error('DEM: prepare() していない範囲です');
    return t===null ? INVALID : t[(Y&255)*256+(X&255)];
  }

  // cm → m（step cm 単位）。端数の半分は0から遠い側へ（標高APIの丸めと同じ。実測: 21.45→21.5、-0.35→-0.4。Math.roundは負の値でずれる）
  const rounded=(c,step)=>Math.sign(c)*Math.floor((Math.abs(c)+step/2)/step)*step/100 || 0;

  // その点を含む画素に値がある、いちばん上の層
  function locate(lat,lon){
    for(let li=0;li<LAYERS.length;li++){
      const [x,y]=pixel(lat,lon,LAYERS[li].z), c=raw(li,Math.floor(x),Math.floor(y));
      if(c!==INVALID) return {li,x,y,c};
    }
    return null;
  }

  function nearest(lat,lon){
    const p=locate(lat,lon);
    return p ? {v:rounded(p.c,LAYERS[p.li].step), hsrc:LAYERS[p.li].hsrc} : {v:null, hsrc:null};
  }

  function smooth(lat,lon){
    const p=locate(lat,lon);
    if(!p) return {v:null, hsrc:null};
    const {hsrc,step}=LAYERS[p.li];
    const X=Math.floor(p.x-0.5), Y=Math.floor(p.y-0.5), a=p.x-0.5-X, b=p.y-0.5-Y;
    const q00=raw(p.li,X,Y), q10=raw(p.li,X+1,Y), q01=raw(p.li,X,Y+1), q11=raw(p.li,X+1,Y+1);
    if(q00===INVALID||q10===INVALID||q01===INVALID||q11===INVALID) return {v:rounded(p.c,step), hsrc};
    return {v:Math.round((q00*(1-a)+q10*a)*(1-b)+(q01*(1-a)+q11*a)*b)/100, hsrc};
  }

  async function point(lat,lon){
    await prepare({latMin:+lat, latMax:+lat, lonMin:+lon, lonMax:+lon});
    return nearest(+lat,+lon);
  }

  return {prepare, nearest, smooth, point};
})();
