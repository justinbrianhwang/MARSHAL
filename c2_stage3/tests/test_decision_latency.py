"""REV17-1: decision latency is measured from the first observation of the run that triggered the acceptance."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "latency"))
from latency_profile import decision_latency  # noqa: E402


def O(tau, cls, src="A", lag=0.5):
    return dict(tau=tau, rho=tau + lag, cls=cls, source=src)


obs = [O(14.95, "STOP"), O(15.2, "STOP"),                 # first acceptance at 15.70
       O(16.0, "PROCEED"), O(20.0, "NONE_SEEN"),          # cleared
       O(31.45, "STOP"), O(31.95, "STOP"),                # re-accepted at 32.25
       O(31.0, "STOP", src="B")]                          # other source, older, not part of A's run
assert abs(decision_latency(obs, 15.70, "STOP") - (15.70 - 14.95)) < 1e-9
assert abs(decision_latency(obs, 32.25, "STOP") - (32.25 - 31.45)) < 1e-9   # not 32.25 - 14.95
assert decision_latency(obs, 10.0, "STOP") is None
print("decision latency: PASS")
