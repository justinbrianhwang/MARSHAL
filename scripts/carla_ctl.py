"""Start or stop one CARLA 1.0 server on Windows and make sure Town03 is loaded.

    python scripts/carla_ctl.py start [port]     (default port 2000; needs CARLA_ROOT)
    python scripts/carla_ctl.py stop  [port]     (stops only the processes this script started)

The process ids are kept in outputs/_carla/carla_<port>.json. On Linux start CarlaUnreal.sh by hand with the same
arguments and call `start` afterwards only to load the map (set CARLA_CTL_NO_SPAWN=1).
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.environ.get("CARLA_ROOT", "")
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "outputs", "_carla")


def pids():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return {int(l.split('","')[1]) for l in out.splitlines() if l.startswith('"CarlaUnreal')}


def main():
    cmd = sys.argv[1]
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    os.makedirs(STATE, exist_ok=True)
    pidf = os.path.join(STATE, f"carla_{port}.json")
    if cmd == "stop":
        if os.path.exists(pidf):
            for pid in json.load(open(pidf))["pids"]:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            os.remove(pidf)
        print("stopped", port)
        return
    if not os.environ.get("CARLA_CTL_NO_SPAWN"):
        if not os.path.isfile(os.path.join(ROOT, "CarlaUnreal.exe")):
            raise SystemExit("set CARLA_ROOT to the CARLA 1.0 directory that contains CarlaUnreal.exe")
        before = pids()
        subprocess.Popen([os.path.join(ROOT, "CarlaUnreal.exe"), f"-carla-rpc-port={port}",
                          f"-carla-streaming-port={port + 1}", "-RenderOffScreen"],
                         cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(45)
        json.dump(dict(pids=sorted(pids() - before), started=time.strftime("%Y-%m-%d %H:%M:%S")), open(pidf, "w"))
    import carla
    client = carla.Client("127.0.0.1", port)
    client.set_timeout(180.0)
    world = client.get_world()
    if "Town03" not in world.get_map().name:
        world = client.load_world("Town03_Opt")
    print("ready", port, world.get_map().name)


if __name__ == "__main__":
    main()
