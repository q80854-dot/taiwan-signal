/*lazy:start mkt*/
/* 2026-12-29 公告頁「新公布營收財報」：哪些公司有新一期月營收或季報，依本站取得日（/api/news/filed）。
   官方彙總檔沒有每家公司的公布日期，所以只寫「取得」，不寫成公布日。沒有基期的寫「—」。 */
var _nf={kind:'revenue',day:'',sort:'yoy',n:60,d:null,err:false,run:0,t:0};
const NF_S={revenue:[['yoy','年增率'],['revenue','營收'],['code','代號']],quarter:[['diff','比去年同期'],['eps','EPS'],['code','代號']]};
function nfLoad(force){
  if(!force&&_nf.d&&Date.now()-_nf.t<12e4){nfDraw();return;}
  const id=++_nf.run,g=_sessGen;_nf.err=false;_nf.d=null;nfDraw();
  rsJson('/api/news/filed?kind='+_nf.kind+(_nf.day?'&day='+_nf.day:'')).then(d=>{if(!d||!Array.isArray(d.items))throw 0;if(id!==_nf.run||g!==_sessGen)return;_nf.d=d;_nf.t=Date.now();nfDraw();})
    .catch(()=>{if(id===_nf.run&&g===_sessGen){_nf.err=true;nfDraw();}});}
function nfSet(k,v){if(_nf[k]===v)return;_nf[k]=v;_nf.n=60;if(k==='sort'){nfDraw();return;}if(k==='kind'){_nf.day='';_nf.sort=NF_S[v][0][0];}nfLoad(1);}
const nfDiff=r=>r.eps==null||r.eps_ly==null?null:Math.round((r.eps-r.eps_ly)*100)/100;
function nfVal(r,k){return k==='diff'?nfDiff(r):v5Num(r[k]);}
/* 沒有數字的一律排最後，不當成 0 */
function nfSorted(L,k){return L.slice().sort((a,b)=>{if(k==='code')return String(a.code).localeCompare(String(b.code));const x=nfVal(a,k),y=nfVal(b,k);return x==null?(y==null?0:1):y==null?-1:y-x;});}
const nfYi=v=>v==null?'—':Math.abs(v)>=1e8?v5F(v/1e8,2)+' 億':v5F(v/1e4,0)+' 萬';
const nfPer=(k,p)=>k==='revenue'?`${+p.slice(0,4)} 年 ${+p.slice(5)} 月`:`${p.slice(0,4)} 年第 ${p.slice(5)} 季`;
function nfRow(r,k){
  const c=k==='revenue'?[['當月營收',nfYi(v5Num(r.revenue)),''],['年增率',v5SP(r.yoy,1),v5C(r.yoy)],['月增率',v5SP(r.mom,1),v5C(r.mom)],['連續年增',r.streak>=2?r.streak+' 個月':'—','']]
    :[[r.period.slice(5)==='1'?'EPS':`前 ${r.period.slice(5)} 季 EPS`,r.eps==null?'—':v5F(r.eps,2)+' 元',''],['去年同期',r.eps_ly==null?'—':v5F(r.eps_ly,2)+' 元',''],['增減',nfDiff(r)==null?'—':v5S(nfDiff(r),2)+' 元',v5C(nfDiff(r))]];
  return `<button type="button" class="nf-r" onclick="goToInstrument('${jsA(r.code)}')"><b>${v5E(r.name||r.code)} <small>${r.name?v5E(r.code):''}${r.sector?' '+v5E(secS(r.sector)):''}</small></b>${c.map(([l,v,s])=>`<span><i>${l}</i><em class="${s}">${v}</em></span>`).join('')}</button>`;}
function nfDraw(){
  const el=document.getElementById('news-filed');if(!el||el.hidden)return;const a=document.activeElement,foc=a&&el.contains(a)?a.id:'';
  const d=_nf.d,k=_nf.kind,w=k==='revenue'?'月營收':'季報',D=(d&&d.days)||[],L=d?nfSorted(d.items,_nf.sort):[],P=[...new Set(L.map(r=>r.period))].sort();
  const up=k==='revenue'?L.filter(r=>r.yoy>0).length:L.filter(r=>nfDiff(r)>0).length,cmp=L.filter(r=>nfVal(r,k==='revenue'?'yoy':'diff')!=null).length,tab=(id,on,fn,t)=>`<button type="button" id="${id}" class="tab${on?' on':''}" aria-pressed="${on}" onclick="${fn}">${t}</button>`;
  el.innerHTML=`<div class="nm-f"><div class="o-tabs" role="group" aria-label="種類">${tab('nf-k0',k==='revenue',"nfSet('kind','revenue')",'月營收')}${tab('nf-k1',k==='quarter',"nfSet('kind','quarter')",'季報')}</div>
    ${D.length?`<div class="nm-c" role="group" aria-label="取得日">${D.map((x,i)=>`<button type="button" id="nf-d${i}" aria-pressed="${x.day===d.day}" onclick="nfSet('day','${jsA(x.day)}')">${+x.day.slice(5,7)}/${+x.day.slice(8)} <b>${v5F(x.n,0)}</b></button>`).join('')}</div>`:''}</div>
    ${_nf.err?failBox('清單暫時無法讀取','連線或伺服器這次沒有回應，不代表沒有新公布。','nfLoad(1)'):!d?'<div class="empty">載入中…</div>':!L.length?v5Empty(`${d.since?`${v5E(d.since.replace(/-/g,'/'))} 開始記錄後，還`:'最近'}沒有新的${w}`,k==='revenue'?'公司每月 10 日前公布上個月營收，取得後會列在這裡。':'年報與各季財報公布後會列在這裡。')
      :`<div class="nf-h"><p>${P.map(p=>nfPer(k,p)).join('、')}${k==='revenue'?'營收':'財報'}，${v5F(L.length,0)} 家；可以比較的 ${v5F(cmp,0)} 家裡，${v5F(up,0)} 家比去年同期${k==='revenue'?'成長':'增加'}。</p><div class="o-tabs" role="group" aria-label="排序">${NF_S[k].map(([s,l],i)=>tab('nf-s'+i,_nf.sort===s,`nfSet('sort','${s}')`,l)).join('')}</div></div>
      <div class="nf-l ${k==='quarter'?'q':''}">${L.slice(0,_nf.n).map(r=>nfRow(r,k)).join('')}</div>${L.length>_nf.n?`<p class="nm-m"><button type="button" class="btn" id="nf-more" onclick="_nf.n+=60;nfDraw()">再看 60 家</button><span>已列 ${_nf.n}／${v5F(L.length,0)} 家</span></p>`:''}`}
    <p class="rs-no">來源：證交所、櫃買中心的${k==='revenue'?'每月營業收入彙總':'綜合損益表彙總'}。日期是本站取得的日子，官方彙總檔沒有每家公司的公布時間。${d&&d.since?`本站從 ${v5E(d.since.replace(/-/g,'/'))} 開始逐日記錄，更早公布的不在這份清單，最多往回列 45 天。`:''}沒有去年同期或上個月可比的寫「—」。</p>`;
  const f=foc&&document.getElementById(foc);if(f)f.focus({preventScroll:true});
  pgSay('news',d&&L.length?`${ovWd(d.day)}取得 <b>${v5F(L.length,0)}</b> 家公司的新${w}。`:'');
}
/*lazy:end*/
