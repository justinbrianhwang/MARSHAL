"""Development-only: learned pose-temporal classifier (gradient boosting on window features), 4-fold CV by episode
index on DEV-2. Reports per-band recall. Scoring-side (truth labels used for training/eval only)."""
import sys, collections, numpy as np
import gesture_temporal as g
from sklearn.ensemble import HistGradientBoostingClassifier
KEYS=["h","valid","sdx","sdy","ext","ext_sd","ext_y","rise","fwd"]
def X_of(f): return [f.get(k, np.nan) for k in KEYS]
S=g.samples("pose/DEV-2","../../c2/e1_dev2/capture_v1/DEV-2")
S=[s for s in S if s[1] in ("STOP","PROCEED","DETOUR_RIGHT","NONE")]
X=np.array([X_of(s[0]) for s in S],float); y=np.array([s[1] for s in S]); fold=np.array([int(s[3].split("_")[-2]) for s in S])
pred=np.empty(len(y),object)
for k in range(4):
    m=HistGradientBoostingClassifier(max_iter=200,learning_rate=0.08,class_weight="balanced").fit(X[fold!=k],y[fold!=k])
    pred[fold==k]=m.predict(X[fold==k])
bands=[(0,60),(60,80),(80,100),(100,150),(150,1e9)]
for gt in ("STOP","PROCEED","DETOUR_RIGHT","NONE"):
    for b in bands:
        idx=[i for i in range(len(y)) if y[i]==gt and b[0]<=X[i,0]<b[1]]
        if not idx: continue
        c=collections.Counter(pred[idx]); print(gt,b,len(idx),{k:round(v/len(idx),2) for k,v in sorted(c.items())})
