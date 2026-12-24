// @owns js/cliff-core.js の合成断面による試験（node --test tests/）
const test=require('node:test');
const assert=require('node:assert');
const CliffCore=require('../js/cliff-core.js');

const STEP=0.5;
// parts=[[水平の長さ(m), 高低差(m)], …] を 0.5m 間隔の点列にする
function profile(parts){
  const dist=[0], elev=[10];
  let x=0, z=10;
  for(const [len,rise] of parts){
    const n=Math.round(len/STEP);
    for(let i=1;i<=n;i++){ dist.push(x+i*STEP); elev.push(z+rise*i/n); }
    x+=len; z+=rise;
  }
  return {dist,elev};
}
const find=(p,opt)=>CliffCore.find(p.dist,p.elev,opt);
const mirror=p=>{ const end=p.dist[p.dist.length-1]; return {dist:p.dist.map(d=>end-d).reverse(), elev:[...p.elev].reverse()}; };
const near=(a,b,tol)=>assert.ok(Math.abs(a-b)<=tol, `${a} が ${b}±${tol} でない`);

test('片側の崖（登り）: 1本・向き+1・下端と上端の位置', ()=>{
  const p=profile([[10,0],[5,5],[10,0]]), r=find(p);
  assert.equal(r.length,1);
  assert.equal(r[0].dir,1); near(r[0].H,5,0.05);
  near(p.dist[r[0].foot],10,1.5); near(p.dist[r[0].crest],15,1.5);
  assert.equal(r[0].short,false);
});

test('片側の崖（下り）: 1本・向き-1', ()=>{
  const p=mirror(profile([[10,0],[5,5],[10,0]])), r=find(p);
  assert.equal(r.length,1);
  assert.equal(r[0].dir,-1); near(r[0].H,5,0.05);
  assert.ok(p.elev[r[0].crest]>p.elev[r[0].foot]);
  assert.ok(p.dist[r[0].foot]>p.dist[r[0].crest]);
});

test('崖2段＋広い平場: 2本', ()=>{
  const r=find(profile([[10,0],[3,4],[20,0],[3,4],[10,0]]));
  assert.equal(r.length,2);
  r.forEach(c=>{ assert.equal(c.dir,1); near(c.H,4,0.1); });
});

test('狭いベンチ: 1本に併合', ()=>{
  const r=find(profile([[10,0],[3,4],[1,0],[3,4],[10,0]]));
  assert.equal(r.length,1); near(r[0].H,8,0.1);
});

test('谷（向かい合う2本）', ()=>{
  const r=find(profile([[10,0],[4,-5],[6,0],[4,5],[10,0]]));
  assert.deepEqual(r.map(c=>c.dir),[-1,1]);
  r.forEach(c=>near(c.H,5,0.1));
});

test('丘（背中合わせ2本）', ()=>{
  const r=find(profile([[10,0],[4,5],[8,0],[4,-5],[10,0]]));
  assert.deepEqual(r.map(c=>c.dir),[1,-1]);
  r.forEach(c=>near(c.H,5,0.1));
});

test('平坦＋0.1mのノイズ: 0本', ()=>{
  const p=profile([[60,0]]);
  let s=1;   // 再現できる疑似乱数
  p.elev=p.elev.map(z=>{ s=(s*75+74)%65537; return z+((s%3)-1)*0.1; });
  assert.equal(find(p).length,0);
});

test('29度の斜面: 0本', ()=>{
  assert.equal(find(profile([[10,0],[30,30*Math.tan(29*Math.PI/180)],[10,0]])).length,0);
});

test('H 1.9m: 0本', ()=>{
  assert.equal(find(profile([[10,0],[1,1.9],[10,0]])).length,0);
});

test('高さ2.5m・水平2mの急な段差が1本見つかる（平滑化の窓は全幅smoothM）', ()=>{
  const p=profile([[10,0],[2,2.5],[10,0]]), r=find(p);
  assert.equal(r.length,1); near(r[0].H,2.5,0.05);
  // 旧 detectCore は前後 smoothM ずつ（＝全幅の2倍）でならしていて、この段差が30度を下回り消えていた
  assert.equal(find(p,{smoothM:4}).length,0);
});

test('端まで続く崖は short', ()=>{
  const r=find(profile([[10,0],[8,8]]));
  assert.equal(r.length,1); assert.equal(r[0].short,true);
});

test('左右反転で同じ結果', ()=>{
  const p=profile([[8,0],[3,4],[12,0],[2,-3],[5,0],[6,7],[1,0],[2,3],[15,0],[4,-6],[9,0]]);
  const n=p.dist.length, a=find(p), b=find(mirror(p));
  assert.ok(a.length>=3);
  const key=c=>`${c.foot},${c.crest},${c.dir},${c.H.toFixed(3)}`;
  const flipped=b.map(c=>({foot:n-1-c.foot, crest:n-1-c.crest, dir:-c.dir, H:c.H}));
  assert.deepEqual(flipped.map(key).sort(), a.map(key).sort());
});

test('点が抜けて間隔が不揃いでも見つかる', ()=>{
  const p=profile([[10,0],[5,5],[10,0]]);
  const keep=p.dist.map((_,i)=>i%7!==3);
  const r=CliffCore.find(p.dist.filter((_,i)=>keep[i]), p.elev.filter((_,i)=>keep[i]));
  assert.equal(r.length,1); near(r[0].H,5,0.1);
});

test('結果は下端の距離順', ()=>{
  const p=profile([[10,0],[4,5],[8,0],[4,-5],[20,0],[3,4],[10,0]]), r=find(p);
  const d=r.map(c=>p.dist[c.foot]);
  assert.deepEqual(d,[...d].sort((x,y)=>x-y));
});

test('数値でない値は例外', ()=>{
  assert.throws(()=>CliffCore.find([0,0.5,1,1.5,2],[1,1,NaN,1,1]));
});

test('点が少なければ空', ()=>{
  assert.deepEqual(CliffCore.find([0,0.5,1],[1,2,3]),[]);
});

test('1つの斜面は1本（実データ: ネグラの断面。下の候補の上端が採用済みの崖の領域を少しはみ出す）', ()=>{
  const elev=[354.27,354.26,354.26,354.24,354.19,354.14,354.1,354.07,354.08,354.09,354.1,354.12,354.14,354.17,354.21,354.24,354.26,354.27,354.29,354.3,
    354.32,354.34,354.35,354.37,354.39,354.41,354.44,354.46,354.47,354.48,354.52,354.6,354.76,354.98,355.23,355.51,355.82,356.18,356.57,357.01,
    357.45,357.91,358.36,358.78,359.22,359.68,360.17,360.69,361.21,361.72,362.19,362.62,363.06,363.34,363.63,363.8,363.98,364.1,364.22,364.33,
    364.45,364.57,364.7,364.83,364.97,365.06,365.13,365.21,365.29,365.38,365.46,365.57,365.7,365.86,366.05,366.16,366.22,366.3,366.39,366.5,
    366.62,366.72,366.8,366.89,367.01,367.12,367.27,367.43,367.69,367.92,368.1,368.25,368.35,368.45,368.52,368.59,368.68,368.78,368.9,369.03,
    369.18,369.35,369.53,369.69,369.78,369.81,369.88,369.97,370.11,370.31,370.51,370.73,370.96,371.17,371.36,371.53,371.66,371.76,371.88,372.03,372.19];
  const r=CliffCore.find(elev.map((_,i)=>i*STEP), elev);
  assert.equal(r.length,1, JSON.stringify(r));
});
