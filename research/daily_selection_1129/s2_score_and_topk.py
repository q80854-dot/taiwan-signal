import sys
import pandas as pd, numpy as np, warnings, json
from scipy import stats
import statsmodels.api as sm
warnings.filterwarnings("ignore")
rng=np.random.default_rng(20261129)
df=pd.read_csv(sys.argv[1],low_memory=False).copy()
OUT={}
def mbb(series_by_day, B=5000, block=5):
    """moving-block bootstrap of the mean of a day-ordered series"""
    x=np.asarray(series_by_day,float); n=len(x)
    if n<3: return (np.nan,np.nan)
    block=min(block,n); starts=np.arange(n-block+1); m=[]
    for _ in range(B):
        idx=np.concatenate([np.arange(s,s+block) for s in rng.choice(starts,int(np.ceil(n/block)))])[:n]
        m.append(x[idx].mean())
    return np.percentile(m,2.5),np.percentile(m,97.5)
def wilson(k,n,z=1.96):
    if n==0: return (np.nan,np.nan)
    p=k/n; d=1+z*z/n; c=p+z*z/(2*n); h=z*np.sqrt(p*(1-p)/n+z*z/(4*n*n)); return ((c-h)/d,(c+h)/d)

buy=df[df.direction=="buy"]
EL=buy[(buy.kind=="candidate")&(buy.score>=75)&(buy.f_weekly_bias=="bullish")].copy()
YS=["r_multiple","champion_r","r10"]

print("="*20,"A. 資料",flush=True)
print("全部列",len(df),"交易日",df.bar_date.nunique(),df.bar_date.min(),"~",df.bar_date.max())
print("合格池（做多、≥75、週線偏多）",len(EL),"檔次，",EL.bar_date.nunique(),"天；每天檔數",EL.groupby("bar_date").size().describe().round(1).to_dict())
for y in YS: print(f"  {y}: 有結果 {EL[y].notna().sum()} 筆／{EL[EL[y].notna()].bar_date.nunique()} 天")
print("  status:",EL.status.value_counts().to_dict()," result:",EL.result.value_counts().to_dict())

print("="*20,"D. 分數排序力",flush=True)
for y in YS:
    s=EL[EL[y].notna()]
    ics=s.groupby("bar_date").apply(lambda g: stats.spearmanr(g.score,g[y]).statistic if len(g)>=5 and g.score.nunique()>1 else np.nan).dropna()
    lo,hi=mbb(ics.sort_index().values)
    print(f"{y:10s} 每日 Spearman IC 平均 {ics.mean():+.3f}（{len(ics)} 天）95%CI[{lo:+.3f},{hi:+.3f}]  IC>0 的天數比 {(ics>0).mean():.2f}")
    # logistic win ~ score, day-clustered
    s2=s.assign(win=(s[y]>0).astype(int))
    X=sm.add_constant(s2.score); 
    try:
        m=sm.GLM(s2.win,X,family=sm.families.Binomial()).fit(cov_type="cluster",cov_kwds={"groups":pd.factorize(s2.bar_date)[0]})
        print(f"           Logit 勝率~分數：每 +10 分 勝算比 {np.exp(10*m.params.score):.2f}，p={m.pvalues.score:.3f}（以日期分群穩健標準誤）")
    except Exception as e: print("logit fail",e)
    # OLS R ~ score + day FE, cluster
    Xd=pd.get_dummies(s.bar_date,drop_first=True,dtype=float); Xd["score"]=s.score.values; Xd=sm.add_constant(Xd)
    m2=sm.OLS(s[y].values,Xd).fit(cov_type="cluster",cov_kwds={"groups":pd.factorize(s.bar_date)[0]})
    print(f"           OLS R~分數（日固定效果）：每 +10 分 {10*m2.params['score']:+.3f}R，95%CI[{10*m2.conf_int().loc['score',0]:+.3f},{10*m2.conf_int().loc['score',1]:+.3f}]，p={m2.pvalues['score']:.3f}")
    for lo_,hi_,lab in [(75,80,"75-79"),(80,85,"80-84"),(85,90,"85-89"),(90,101,"90+")]:
        g=s[(s.score>=lo_)&(s.score<hi_)]; k=(g[y]>0).sum(); w=wilson(k,len(g))
        print(f"             {lab}: n={len(g):4d} 天={g.bar_date.nunique():2d} 平均R {g[y].mean():+.3f} 勝率 {k/max(1,len(g)):.2f} [{w[0]:.2f},{w[1]:.2f}]")

print("="*20,"E. 每天取前 k 檔：依分數 vs 隨機",flush=True)
def topk_eval(s,y,k,key="score",asc=False,R=4000):
    days=[g for _,g in s.groupby("bar_date") if len(g)>k]
    if len(days)<3: return None
    top=np.array([g.sort_values(key,ascending=asc).head(k)[y].mean() for g in days])
    allm=np.array([g[y].mean() for g in days])
    # permutation: random k per day
    sims=np.array([[rng.choice(g[y].values,k,replace=False).mean() for g in days] for _ in range(R)]).mean(axis=1)
    p=(np.sum(sims>=top.mean())+1)/(R+1)
    lo,hi=mbb(top-allm)
    return len(days),top.mean(),allm.mean(),top.mean()-allm.mean(),lo,hi,p
for y in YS:
    s=EL[EL[y].notna()]
    for k in (1,2,3,4,6,10):
        r=topk_eval(s,y,k)
        if r: print(f"{y:10s} k={k:2d} 天={r[0]:2d} 前k平均 {r[1]:+.3f} 全體平均 {r[2]:+.3f} 差 {r[3]:+.3f} CI[{r[4]:+.3f},{r[5]:+.3f}] 隨機取k的單尾p={r[6]:.3f}")
