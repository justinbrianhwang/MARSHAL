"""Restore the one code file the package does not carry: marshal_bench/utils/carla_api_compat.py.

    $PY c2_stage4/handoff/restore_compat_module.py                      # download from the public repository
    $PY c2_stage4/handoff/restore_compat_module.py --git <local clone>  # or take it from a local clone

Why it is not shipped: the package builder excludes every file whose name contains "api" or "key" so that no
credential file can leak; this ordinary code file matches the name rule. It is restored here from the public commit
the workspace was copied from, and accepted only if its SHA-256 matches:
  - as stored in the repository (LF line endings):         ad06c88a...19edd0 (LF)
  - as stored in the experiment workspace (CRLF endings):   92e434f9...97c0ec (CRLF), the file used in every run
The file is written with CRLF endings, i.e. byte-identical to the workspace copy, into
<parent>/MARSHAL_c2_exp_wt/marshal_bench/utils/ and <parent>/MARSHAL_pilot_wt/marshal_bench/utils/.
Before writing, the text is scanned for credential-like patterns; only the number of hits is printed.
Exit 0 on success, 1 on hash mismatch, credential-like content or a fetch error.
"""
import argparse
import hashlib
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

COMMIT = "6a4c1686289e10605eff19ec5046728fdc459b93"
REL = "marshal_bench/utils/carla_api_compat.py"
URL = f"https://raw.githubusercontent.com/justinbrianhwang/MARSHAL/{COMMIT}/{REL}"
SHA_LF = "ad06c88a4d41d84ad0d7f3587e2e4607b2f81de8eaf4586af462c2212919edd0"
SHA_CRLF = "92e434f9f5cddd6db246f28f85b69bb5e9037b61f6302096aca6bb257897c0ec"
PARENT = Path(__file__).resolve().parents[3]
SECRET_PATTERNS = {
    "assignment of a key/token/secret/password literal":
        r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]",
    "hosted-model token prefix": r"\bhf_[A-Za-z0-9]{20,}",
    "secret-key prefix": r"\bsk-[A-Za-z0-9]{20,}",
    "private key block": r"BEGIN [A-Z ]*PRIVATE KEY",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--git", help="local clone of the public repository")
    ap.add_argument("--dest-parent", default=str(PARENT), help="folder holding MARSHAL_c2_exp_wt (default: this package)")
    a = ap.parse_args()
    try:
        if a.git:
            data = subprocess.run(["git", "-C", a.git, "-c", "safe.directory=*", "show", f"{COMMIT}:{REL}"],
                                  capture_output=True, check=True).stdout
        else:
            with urllib.request.urlopen(URL, timeout=60) as r:
                data = r.read()
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: could not fetch {REL} at {COMMIT}: {exc}")
        return 1
    lf = data.replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    h_lf, h_crlf = hashlib.sha256(lf).hexdigest(), hashlib.sha256(crlf).hexdigest()
    print(f"fetched {len(data)} bytes; SHA-256 LF {h_lf}; CRLF {h_crlf}")
    if h_lf != SHA_LF or h_crlf != SHA_CRLF:
        print("FAIL: hash differs from the recorded file")
        return 1
    text = lf.decode("utf-8", errors="replace")
    hits = {k: len(re.findall(p, text)) for k, p in SECRET_PATTERNS.items()}
    print("credential-pattern hits:", hits)
    if any(hits.values()):
        print("FAIL: credential-like content; not written")
        return 1
    parent = Path(a.dest_parent)
    for t in [parent / "MARSHAL_c2_exp_wt" / REL, parent / "MARSHAL_pilot_wt" / REL]:
        if not t.parent.is_dir():
            print(f"FAIL: target folder missing: {t.parent}")
            return 1
        if t.exists() and hashlib.sha256(t.read_bytes()).hexdigest() != SHA_CRLF:
            print(f"FAIL: a different file already exists at {t}; not overwritten")
            return 1
        t.write_bytes(crlf)
        assert hashlib.sha256(t.read_bytes()).hexdigest() == SHA_CRLF
        print(f"written and verified: {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
