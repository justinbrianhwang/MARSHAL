"""Scoring-side exploration: join per-track poses to director truth (projections.jsonl) and print wrist statistics."""
import json, glob, os, sys, math
import numpy as np
CAP = "c2/e1_dev2/capture_v1"
def iou(a,b):
    x0,y0,x1,y1=max(a[0],b[0]),max(a[1],b[1]),min(a[2],b[2]),min(a[3],b[3]); i=max(0,x1-x0)*max(0,y1-y0)
    u=(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-i; return i/u if u>0 else 0
def rel(p):
    sh=np.mean([p["l_sh"][:2],p["r_sh"][:2]],0); hip=np.mean([p["l_hip"][:2],p["r_hip"][:2]],0)
    T=max(np.linalg.norm(hip-sh),1.0)
    return {k:((np.array(p[k][:2])-sh)/T) for k in ("l_wr","r_wr","l_el","r_el")}, T
out={}
for f in sorted(glob.glob("c2_stage2/recog/pose/DEV-2/*.jsonl")):
    ep=os.path.basename(f)[:-6]; cell=ep.split("_")[2]+"_"+ep.split("_")[3]
    pj=glob.glob(f"{CAP}/DEV-2/*/{ep}/projections.jsonl")[0]
    truth={os.path.basename(json.loads(l)["frame_path"]):json.loads(l) for l in open(pj)}
    for l in open(f):
        r=json.loads(l); t=truth.get(r["frame_file"])
        if not t: continue
        dirs=[o for o in t["objects"] if o["kind"]=="director" and o["in_image"] and o["role"]=="officer"]
        if not dirs: continue
        d=dirs[0]; best=max(r["tracks"],key=lambda k:iou(k["box"],d["clipped_box"]),default=None)
        if best is None or iou(best["box"],d["clipped_box"])<0.3 or best["pose"] is None:
            out.setdefault((cell,d["gesture"]),[]).append(None); continue
        R,T=rel(best["pose"])
        out.setdefault((cell,d["gesture"]),[]).append((t["sim_time"],d["pixel_height"],R["l_wr"],R["r_wr"],best["track_id"],ep))
for k,v in sorted(out.items()):
    ok=[x for x in v if x]; print(k,"frames",len(v),"pose_ok",len(ok))
    if not ok: continue
    for hb in [(0,60),(60,100),(100,1e9)]:
        s=[x for x in ok if hb[0]<=x[1]<hb[1] and x[0]>1.2]
        if not s: continue
        lw=np.array([x[2] for x in s]); rw=np.array([x[3] for x in s])
        print("   h%s n=%d  l_wr mean(%.2f,%.2f) sd(%.2f,%.2f)  r_wr mean(%.2f,%.2f) sd(%.2f,%.2f)"%(hb,len(s),*lw.mean(0),*lw.std(0),*rw.mean(0),*rw.std(0)))
