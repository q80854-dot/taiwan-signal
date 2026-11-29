import sys
import pandas as pd, numpy as np, warnings; warnings.filterwarnings("ignore")
rng=np.random.default_rng(11)
df=pd.read_csv(sys.argv[1],low_memory=False)
b=df[(df.direction=="buy")].copy()
def paired(a,c,y,label):
    A=a[a[y].notna()].groupby("bar_date")[y].mean(); C=c[c[y].notna()].groupby("bar_date")[y].mean()
    d=(A-C).dropna()
    if len(d)<3: print(label,"too few days"); return
    bs=[rng.choice(d.values,len(d)).mean() for _ in range(5000)]
    print(f"{label:45s} {y:10s} days={len(d):2d} diff={d.mean():+.3f} CI=[{np.percentile(bs,2.5):+.3f},{np.percentile(bs,97.5):+.3f}] days_pos={(d>0).mean():.2f}")
cand=b[b.kind=="candidate"]
el=cand[(cand.score>=75)&(cand.f_weekly_bias=="bullish")]
for y in ["r_multiple","r20","r10"]:
    paired(el, cand[(cand.score<75)], y, "eligible vs cand score65-74")
    paired(el, cand[(cand.score>=75)&(cand.f_weekly_bias!="bullish")], y, "eligible vs cand>=75 weekly not bullish")
    paired(el, b[b.kind=="rejected"], y, "eligible vs rejected(long)")
    paired(el, b[b.kind=="control"], y, "eligible vs random control")
    print()
r=b[(b.kind=="rejected")&b.r_multiple.notna()]
print(r.groupby("reject_reason").r_multiple.agg(["count","mean"]).sort_values("count",ascending=False).head(12).round(3))
