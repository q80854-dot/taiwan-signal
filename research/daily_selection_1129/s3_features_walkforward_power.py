import sys
import pandas as pd, numpy as np, warnings
from scipy import stats
from statsmodels.stats.multitest import multipletests
warnings.filterwarnings("ignore")
rng=np.random.default_rng(42)
df=pd.read_csv(sys.argv[1],low_memory=False).copy()
buy=df[df.direction=="buy"]
EL=buy[(buy.kind=="candidate")&(buy.score>=75)&(buy.f_weekly_bias=="bullish")].copy()
y="r_multiple"; S=EL[EL[y].notna()].copy()
days=sorted(S.bar_date.unique()); half=days[:len(days)//2]; half2=days[len(days)//2:]
feats=[c for c in S.columns if c.startswith("f_") and pd.api.types.is_numeric_dtype(S[c]) and S[c].notna().mean()>0.8 and S[c].nunique()>5]
feats=["score"]+feats
def daily_ic(s,f):
    v=[]
    for d,g in s.groupby("bar_date"):
        g=g[[f,y]].dropna()
        if len(g)>=8 and g[f].nunique()>2: v.append(stats.spearmanr(g[f],g[y]).statistic)
    return np.array(v)
rows=[]
for f in feats:
    a=daily_ic(S,f)
    if len(a)<8: continue
    t=a.mean()/(a.std(ddof=1)/np.sqrt(len(a))); p=2*stats.t.sf(abs(t),len(a)-1)
    a1=daily_ic(S[S.bar_date.isin(half)],f); a2=daily_ic(S[S.bar_date.isin(half2)],f)
    rows.append((f,len(a),a.mean(),t,p,a1.mean() if len(a1) else np.nan,a2.mean() if len(a2) else np.nan))
R=pd.DataFrame(rows,columns=["feature","days","IC","t","p","IC_前半","IC_後半"])
R["q_BH"]=multipletests(R.p,method="fdr_bh")[1]; R["p_Bonf"]=np.minimum(1,R.p*len(R))
R["同號"]=np.sign(R.IC_前半)==np.sign(R.IC_後半)
print("檢驗特徵數",len(R),"｜單次出場淨 R、合格池、每日 Spearman IC")
print(R.sort_values("p").head(15).round(3).to_string(index=False))
print("FDR q<0.10 的特徵數:",(R.q_BH<0.10).sum(),"；Bonferroni p<0.05:",(R.p_Bonf<0.05).sum())

print("\n===== G. Walk-forward 樣本外（擴張視窗，至少 8 個訓練日）")
def wf(k, mode):
    res=[]
    for i,d in enumerate(days):
        if i<8: continue
        tr=S[S.bar_date.isin(days[:i])]; te=S[S.bar_date==d]
        if len(te)<=k: continue
        if mode=="score": key,sign="score",1
        elif mode=="best1":
            best=None
            for f in feats:
                a=daily_ic(tr,f)
                if len(a)>=5:
                    m=a.mean()
                    if best is None or abs(m)>abs(best[1]): best=(f,m)
            key,sign=best[0],np.sign(best[1])
        elif mode=="composite":
            ics={f:daily_ic(tr,f) for f in feats}
            use={f:np.sign(v.mean()) for f,v in ics.items() if len(v)>=5 and abs(v.mean()/(v.std(ddof=1)/np.sqrt(len(v))))>1.5}
            if not use: key,sign="score",1
            else:
                z=sum(sg*((te[f]-tr[f].mean())/tr[f].std()).fillna(0) for f,sg in use.items())
                te=te.assign(_c=z); key,sign="_c",1
        top=te.assign(_k=sign*te[key]).sort_values("_k",ascending=False).head(k)[y].mean()
        res.append((d,top,te[y].mean(),key))
    return pd.DataFrame(res,columns=["d","top","all","key"])
for mode in ["score","best1","composite"]:
    for k in (2,4):
        w=wf(k,mode); diff=(w.top-w["all"]).values
        bs=[rng.choice(diff,len(diff)).mean() for _ in range(5000)]
        keys=w.key.value_counts().head(3).to_dict()
        print(f"{mode:10s} k={k} 測試日={len(w):2d} 前k平均 {w.top.mean():+.3f} 當日全體 {w['all'].mean():+.3f} 差 {diff.mean():+.3f} 95%CI[{np.percentile(bs,2.5):+.3f},{np.percentile(bs,97.5):+.3f}] 選到的特徵{keys}")

print("\n===== H. 檢定力：要多少交易日才能偵測到")
a=daily_ic(S,"score"); sd=a.std(ddof=1)
for ic in (0.03,0.05,0.08,0.10):
    n=((1.96+0.84)*sd/ic)**2
    print(f"  每日 IC={ic:.2f}（每日 IC 標準差 {sd:.3f}）→ 需要約 {int(np.ceil(n))} 個交易日（α=0.05 雙尾、檢定力 80%）")
dd=[]
for d,g in S.groupby("bar_date"):
    if len(g)>4: dd.append(g.sort_values("score",ascending=False).head(4)[y].mean()-g[y].mean())
sd2=np.std(dd,ddof=1)
for eff in (0.1,0.2,0.3):
    print(f"  每天取前 4 檔比全體多 {eff:.1f}R（每日差異標準差 {sd2:.3f}）→ 約 {int(np.ceil(((1.96+0.84)*sd2/eff)**2))} 個交易日")

print("\n===== I. 實際推出的訊號（sent=1）")
snt=buy[buy.sent==1]
print("筆數",len(snt),"有單次出場結果",snt[y].notna().sum(),"平均",round(snt[y].mean(),3),"；champion_r",snt.champion_r.notna().sum(),round(snt.champion_r.mean(),3))
print(snt[["bar_date","code","name","score",y,"champion_r","result"]].sort_values("bar_date").to_string(index=False))
