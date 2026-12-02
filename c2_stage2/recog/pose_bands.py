"""Scoring-side: pose-temporal classification by director height band, for a parameter file and a pose set."""
import sys, json, collections
import gesture_temporal as g
S = g.samples(sys.argv[1], sys.argv[2])
p = g.load_params(sys.argv[3]); 
for k,v in (a.split("=") for a in sys.argv[4:]): p[k]=float(v)
bands=[(0,60),(60,80),(80,100),(100,150),(150,1e9)]
c=collections.Counter()
for f,gt,cell,ep,st,role,auth in S:
    b=next(x for x in bands if x[0]<=f.get("h",0)<x[1]); c[(gt,b,g.classify(f,p))]+=1
for gt in ("STOP","PROCEED","DETOUR_RIGHT","NONE"):
    for b in bands:
        n=sum(v for (a,bb,y),v in c.items() if a==gt and bb==b)
        if not n: continue
        row={y:v for (a,bb,y),v in c.items() if a==gt and bb==b}
        print(gt,b,n,{k:round(v/n,2) for k,v in sorted(row.items())})
