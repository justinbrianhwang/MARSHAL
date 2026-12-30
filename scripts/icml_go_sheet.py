"""Contact sheet of the pose probe: per gesture, close-up front and side views at four instants and the driver view
(1280x720, FOV 90) cropped around the person at 20 m and 10 m.   python scripts/icml_go_sheet.py <render dir> <out png>"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

src, out = Path(sys.argv[1]), sys.argv[2]
G = [g for g in ("IDLE", "STOP", "GO-original", "GO-revised-A", "GO-revised-B") if (src / g).is_dir()]
T = (12, 22, 32, 42)                 # ticks after the onset (0.05 s each)
H = 320


def pick(d, cam, k):
    fs = sorted(d.glob(f"{cam}_0*.png"), key=lambda p: abs(int(p.stem.split("_")[1]) - k))
    return Image.open(fs[0]).convert("RGB") if fs else Image.new("RGB", (10, 10))


def fit(im):
    return im.resize((int(im.width * H / im.height), H), Image.LANCZOS)


rows = []
for g in G:
    d = src / g
    cells = [fit(pick(d, "front", k)) for k in T] + [fit(pick(d, "side", k)) for k in T[1:3]]
    for cam, box in (("drv20", (480, 280, 800, 440)), ("drv10", (400, 200, 880, 480))):
        cells.append(fit(pick(d, cam, T[2]).crop(box).resize((box[2] - box[0], box[3] - box[1]))))
    row = Image.new("RGB", (sum(c.width for c in cells) + 4 * len(cells), H + 22), "white")
    x = 0
    for c in cells:
        row.paste(c, (x, 22)); x += c.width + 4
    ImageDraw.Draw(row).text((4, 4), f"{g}   front +0.6 +1.1 +1.6 +2.1 s | side +1.1 +1.6 s | driver view 20 m, 10 m (native pixels, enlarged)", fill="black")
    rows.append(row)
sheet = Image.new("RGB", (max(r.width for r in rows), sum(r.height for r in rows)), "white")
y = 0
for r in rows:
    sheet.paste(r, (0, y)); y += r.height
sheet.save(out)
print(sheet.size)
