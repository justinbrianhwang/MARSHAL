import json, glob, os, collections, numpy as np, sys
sys.path.insert(0,".")
import gesture_temporal as g
CAP="../../c2/e1_dev2/capture_v1/DEV-2"
res=collections.defaultdict(list)
for pj in sorted(glob.glob("pose/DEV-2/*.jsonl")):
    ep=os.path.basename(pj)[:-6]; epd=glob.glob(f"{CAP}/*/{ep}")[0]
    truth={os.path.basename(json.loads(l)["frame_path"]):json.loads(l) for l in open(epd+"/projections.jsonl")}
    for l in open(pj):
        r=json.loads(l); t=truth.get(r["frame_file"])
        if not t or t["sim_time"]<1.5: continue
        for d in t["objects"]:
            if d["kind"]!="director" or not d["in_image"]: continue
            b=max(r["tracks"],key=lambda k:g._iou(k["box"],d["clipped_box"]),default=None)
            if not b or g._iou(b["box"],d["clipped_box"])<0.3: continue
            x0,y0,x1,y1=b["box"]; h=y1-y0; w=x1-x0
            P=b["pose"]
            hr=(P["nose"][1]-y0)/h if P else None   # head room above the nose as fraction of box height
            band=0 if h<60 else 1 if h<100 else 2
            res[(d["gesture"],band)].append((w/h, hr))
for k in sorted(res):
    a=np.array([x[0] for x in res[k]]); b=np.array([x[1] for x in res[k] if x[1] is not None])
    print(k,len(a),"w/h p10/50/90",np.round(np.percentile(a,[10,50,90]),3),"headroom",np.round(np.percentile(b,[10,50,90]),3) if len(b) else "")
