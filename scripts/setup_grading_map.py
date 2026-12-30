"""Put the Town03 OpenDRIVE file where the area evaluator looks for it, for machines without a CARLA 0.9.16 install.

    python scripts/setup_grading_map.py <MARSHAL_ROOT dir> [<Town03.xodr>]

The evaluator reads <MARSHAL_ROOT>/CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr. Without the second
argument the file is taken from the CARLA 1.0 AdditionalMaps pack under CARLA_ROOT (Town03_Opt.xodr, the same
bytes as the 0.9.16 Town03.xodr: SHA-256 abf177bc...). Prints the SHA-256 of the file.
"""
import hashlib
import os
import shutil
import sys
from pathlib import Path

REL = Path("CARLA_0.9.16/CarlaUE4/Content/Carla/Maps/OpenDrive/Town03.xodr")


def main():
    root = Path(sys.argv[1])
    if len(sys.argv) > 2:
        src = Path(sys.argv[2])
    else:
        base = Path(os.environ["CARLA_ROOT"])
        found = sorted(base.rglob("OpenDrive/Town03.xodr")) + sorted(base.rglob("OpenDrive/Town03_Opt.xodr"))
        if not found:
            raise SystemExit(f"no Town03 OpenDRIVE file under {base}; pass the file as the second argument")
        src = found[0]
    dst = root / REL
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copyfile(src, dst)
    print(dst.as_posix(), hashlib.sha256(dst.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
