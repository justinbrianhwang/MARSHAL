"""Fetch the NEAT driving system (needed only for path C; paths A and B do not use it).

    $PY c2_stage4/handoff/fetch_neat.py [--zip <already downloaded models.zip>] [--dest-parent <folder>]

Into <parent>/Models/NEAT/ (the location the runner expects, c2_stage4/runner/run_s4.py):
  src/   git clone of https://github.com/autonomousvision/neat at commit 349878952bca75970f1f7ab36f27995ba352aa6f
         (the commit of the copy used in every run; that copy has no local modification)
  neat/  best_encoder.pth and best_decoder.pth from the official archive
         https://s3.eu-central-1.amazonaws.com/avg-projects/neat/models.zip (818,775,753 bytes, SHA-256 below)
Every file is checked against the SHA-256 of the copy used in the runs; nothing is overwritten.
"""
import argparse
import hashlib
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO, COMMIT = "https://github.com/autonomousvision/neat", "349878952bca75970f1f7ab36f27995ba352aa6f"
URL = "https://s3.eu-central-1.amazonaws.com/avg-projects/neat/models.zip"
ZIP_SHA = "57d9caaea3c4007eafba62f4d975ea092971b59f6532bfd59c920dc858c60e3c"
FILES = {"neat/best_encoder.pth": "49def3c7605306e736d2ca99c3b6e49314801734c0737042d0319e849fd51cb3",
         "neat/best_decoder.pth": "2c7edfa3547f0a228641577b8edf29c2f82a8c204fd034867f263650814a35f1"}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", help="models.zip already downloaded")
    ap.add_argument("--dest-parent", default=str(Path(__file__).resolve().parents[3]))
    a = ap.parse_args()
    root = Path(a.dest_parent) / "Models" / "NEAT"
    src = root / "src"
    if src.exists():
        print(f"exists, not touched: {src}")
    else:
        subprocess.run(["git", "clone", "--quiet", REPO, str(src)], check=True)
        subprocess.run(["git", "-C", str(src), "checkout", "--quiet", COMMIT], check=True)
    head = subprocess.run(["git", "-C", str(src), "-c", "safe.directory=*", "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(src), "-c", "safe.directory=*", "status", "--porcelain"],
                           capture_output=True, text=True).stdout.strip()
    print(f"NEAT source HEAD {head}; local changes: {'yes' if dirty else 'none'}")
    ok = head == COMMIT and not dirty
    z = Path(a.zip) if a.zip else root / "models.zip"
    if not z.exists():
        print(f"downloading {URL} (819 MB) -> {z}")
        z.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL, z)
    zs = sha(z)
    print(f"archive SHA-256 {zs} ({'ok' if zs == ZIP_SHA else 'MISMATCH'})")
    ok &= zs == ZIP_SHA
    with zipfile.ZipFile(z) as zf:
        for name, want in FILES.items():
            out = root / name
            if not out.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(zf.read(name))
            got = sha(out)
            print(f"{out}: {got} ({'ok' if got == want else 'MISMATCH'})")
            ok &= got == want
    print("NEAT ready" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
