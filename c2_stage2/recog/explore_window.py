import json, glob, os
import numpy as np
CAP="c2/e1_dev2/capture_v1"
def iou(a,b):
    x0,y0,x1,y1=max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3]); i=max(0,x1-x0)*max(0,y1-y0)
    u=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-i; return i/u if u>0 else 0
def rel(p):
    sh=np.mean([p["l_sh"][:2],p["r_sh"][:2]],0); hip=np.mean([p["l_hip"][:2],p["r_hip"][:2]],0)
    T=max(np.linalg.norm(hip-sh),1.0); return [(np.array(p[k][:2])-sh)/T for k in ("l_wr","r_wr")]
rows=[]
for f in sorted(glob.glob("c2_stage2/recog/pose/DEV-2/*.jsonl")):
    ep=os.path.basename(f)[:-6]; cell="_".join(ep.split("_")[2:4])
    pj=glob.glob(f"{CAP}/DEV-2/*/{ep}/projections.jsonl")[0]
    truth={os.path.basename(json.loads(l)["frame_path"]):json.loads(l) for l in open(pj)}
    hist={}
    for l in open(f):
        r=json.loads(l); t=truth.get(r["frame_file"])
        for k in r["tracks"]:
            if k["pose"]: hist.setdefault(k["track_id"],[]).append((r["i"],rel(k["pose"])))
        if not t: continue
        d=[o for o in t["objects"] if o["kind"]=="director" and o["in_image"] and o["role"]=="officer"]
        if not d or t["sim_time"]<2.0: continue
        d=d[0]; best=max(r["tracks"],key=lambda k:iou(k["box"],d["clipped_box"]),default=None)
        if best is None or iou(best["box"],d["clipped_box"])<0.3: continue
        w=[x for x in hist.get(best["track_id"],[]) if r["i"]-20<x[0]<=r["i"]]
        if len(w)<8: continue
        A=np.array([x[1] for x in w])  # n,2arms,2
        sd=A.std(0); mn=A.mean(0)
        rows.append((cell,d["gesture"],d["pixel_height"],sd[:,0].max(),sd[:,1].max(),mn[:,1].min(),np.abs(mn[:,0]).max()))
import collections
for cell in sorted({r[0] for r in rows}):
    for hb in [(0,70),(70,120),(120,1e9)]:
        s=np.array([r[3:] for r in rows if r[0]==cell and hb[0]<=r[2]<hb[1]])
        if len(s)==0: continue
        q=np.percentile(s,[10,50,90],axis=0)
        print(cell,hb,len(s)," sdx p10/50/90 %.2f %.2f %.2f | sdy %.2f %.2f %.2f | minmeanY %.2f %.2f %.2f | max|meanX| %.2f %.2f %.2f"%tuple(q.T.ravel()))
