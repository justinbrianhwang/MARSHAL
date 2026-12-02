"""Scoring-side exploration: box-aligned motion energy of the tracked director (upper body), by gesture and size."""
import json, glob, os, sys
import numpy as np, cv2
CAP="c2/e1_dev2/capture_v1"
def iou(a,b):
    x0,y0,x1,y1=max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3]); i=max(0,x1-x0)*max(0,y1-y0)
    u=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-i; return i/u if u>0 else 0
def patch(img,box):
    x0,y0,x1,y1=box; w,h=x1-x0,y1-y0; cx=(x0+x1)/2
    X0,X1=int(max(0,cx-1.1*h*0.5)),int(min(img.shape[1],cx+1.1*h*0.5)); Y0,Y1=int(max(0,y0-0.15*h)),int(min(img.shape[0],y0+0.55*h))
    p=cv2.cvtColor(img[Y0:Y1,X0:X1],cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.resize(p,(48,32),interpolation=cv2.INTER_AREA)
rows=[]
eps=sorted(glob.glob("c2_stage2/recog/pose/DEV-2/*.jsonl"))
for f in eps:
    ep=os.path.basename(f)[:-6]; cell="_".join(ep.split("_")[2:4])
    d_ep=glob.glob(f"{CAP}/DEV-2/*/{ep}")[0]
    truth={os.path.basename(json.loads(l)["frame_path"]):json.loads(l) for l in open(d_ep+"/projections.jsonl")}
    P={}
    for l in open(f):
        r=json.loads(l); t=truth.get(r["frame_file"])
        if not t or t["sim_time"]<1.5: continue
        d=[o for o in t["objects"] if o["kind"]=="director" and o["in_image"] and o["role"]=="officer"]
        if not d: continue
        d=d[0]; best=max(r["tracks"],key=lambda k:iou(k["box"],d["clipped_box"]),default=None)
        if best is None or iou(best["box"],d["clipped_box"])<0.3: continue
        img=cv2.imread(f"{d_ep}/frames_ego/{r['frame_file']}")
        if img is None: continue
        P[r["i"]]=(patch(img,best["box"]),d["gesture"],d["pixel_height"])
    keys=sorted(P)
    for i in keys:
        w=[P[j][0] for j in range(i-19,i+1) if j in P]
        if len(w)<12: continue
        W=np.stack(w); W=(W-W.mean(axis=(1,2),keepdims=True))/(W.std(axis=(1,2),keepdims=True)+1e-3)
        e=np.abs(np.diff(W,axis=0)).mean()            # temporal change
        s=W.std(axis=0).mean()                         # per-pixel temporal sd
        rows.append((cell,P[i][1],P[i][2],e,s))
for cell in sorted({r[0] for r in rows}):
    for hb in [(0,55),(55,70),(70,120),(120,1e9)]:
        s=np.array([r[3:] for r in rows if r[0]==cell and hb[0]<=r[2]<hb[1]])
        if len(s)==0: continue
        q=np.percentile(s,[10,50,90],axis=0)
        print(cell,hb,len(s)," diff p10/50/90 %.3f %.3f %.3f | tsd %.3f %.3f %.3f"%tuple(q.T.ravel()))
