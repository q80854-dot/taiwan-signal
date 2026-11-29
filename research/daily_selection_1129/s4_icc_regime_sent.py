import sys
import pandas as pd, numpy as np, warnings
from scipy import stats
warnings.filterwarnings("ignore")
rng=np.random.default_rng(3)
df=pd.read_csv(sys.argv[1],low_memory=False).copy()
buy=df[df.direction=="buy"]
EL=buy[(buy.kind=="candidate")&(buy.score>=75)&(buy.f_weekly_bias=="bullish")].copy()
y="r_multiple"; S=EL[EL[y].notna()]
# ICC (one-way ANOVA)
g=S.groupby("bar_date")[y]; k=g.size(); n0=(len(S)-(k**2).sum()/len(S))/(len(k)-1)
msb=(k*(g.mean()-S[y].mean())**2).sum()/(len(k)-1); msw=((S[y]-g.transform("mean"))**2).sum()/(len(S)-len(k))
icc=(msb-msw)/(msb+(n0-1)*msw); m=k.mean(); deff=1+(m-1)*icc
print(f"J. 同日相關 ICC={icc:.3f}，平均每日 {m:.1f} 檔 → 設計效應 {deff:.1f}，{len(S)} 筆的有效樣本數約 {len(S)/deff:.0f}")
# K: day-level regime
day=S.groupby("bar_date").agg(R=(y,"mean"),n=(y,"size"),sent=("f_mkt_sentiment_score","median"),reg=("f_regime_bear","mean"))
r=stats.spearmanr(day.sent,day.R); print(f"K. 每日平均 R 與大盤情緒分數 Spearman={r.statistic:+.2f} p={r.pvalue:.3f}（{len(day)} 天）")
day["bucket"]=pd.cut(day.sent,[0,40,50,101],labels=["<40","40-49","≥50"],right=False)
print(day.groupby("bucket",observed=True).agg(天數=("R","size"),平均R=("R","mean"),合格檔數=("n","sum")).round(3).to_string())
# all controls same
C=buy[(buy.kind=="control")&buy[y].notna()].groupby("bar_date")[y].mean()
both=day.join(C.rename("ctrl"),how="inner")
print(f"   同日隨機對照平均 R 與情緒相關 Spearman={stats.spearmanr(both.sent,both.ctrl).statistic:+.2f}")
# cumulative sent
snt=buy[(buy.sent==1)&buy[y].notna()]
print(f"L. 實際推出 {len(snt)} 筆：平均 {snt[y].mean():+.3f}R，勝率 {(snt[y]>0).mean():.2f}，累計 {snt[y].sum():+.1f}R；同期合格池 {S[y].mean():+.3f}R、隨機對照 {buy[(buy.kind=='control')&buy[y].notna()][y].mean():+.3f}R")
# sent vs same-day eligible mean (paired)
d=[]
for dd,gg in snt.groupby("bar_date"):
    e=S[S.bar_date==dd][y]
    if len(e): d.append(gg[y].mean()-e.mean())
d=np.array(d); bs=[rng.choice(d,len(d)).mean() for _ in range(5000)]
print(f"   實際推出 − 同日合格池：{d.mean():+.3f}R（{len(d)} 天）95%CI[{np.percentile(bs,2.5):+.3f},{np.percentile(bs,97.5):+.3f}]")
# exits breakdown eligible
print("M. 合格池出場分布：",S.result.value_counts(normalize=True).round(3).to_dict())
print("   停損出場平均持有日",round(S[S.result=='sl'].bars_held.mean(),1),"；MFE 中位數",round(S.mfe_r.median(),2),"R；MAE 中位數",round(S.mae_r.median(),2),"R")

# ── 補充：只看符合現行規則（≥75、週線偏多）的實際推出訊號 vs 同日合格池（報告第三節第 6 點）──
snt2=S[S.sent==1]
d2=np.array([g[y].mean()-S[S.bar_date==dd][y].mean() for dd,g in snt2.groupby("bar_date")])
bs2=[rng.choice(d2,len(d2)).mean() for _ in range(5000)]
print(f"N. 符合現行規則且推出 {len(snt2)} 筆／{snt2.bar_date.nunique()} 天，平均 {snt2[y].mean():+.3f}R；"
      f"− 同日合格池 {d2.mean():+.3f}R 95%CI[{np.percentile(bs2,2.5):+.3f},{np.percentile(bs2,97.5):+.3f}]")
pools={dd:S[S.bar_date==dd][y].values for dd in snt2.bar_date.unique()}
cnt={dd:len(g) for dd,g in snt2.groupby("bar_date")}
sims=np.array([sum(rng.choice(pools[dd],cnt[dd],replace=False).sum() for dd in cnt)/len(snt2) for _ in range(5000)])
print(f"   同日隨機抽同樣檔數，平均 ≤ 實際的機率 p = {np.mean(sims<=snt2[y].mean()):.3f}")
