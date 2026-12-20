# Start the mmWave viewer when Windows application control blocks a scikit-learn DLL (sklearn.manifold._quad_tree).
# Only the viewer's Gemini tab uses sklearn.mixture; the viewer already catches errors from that tab, so a stub that
# raises on use keeps recording, tracks, people IDs and fall checks working. The viewer files are not changed.
import os
import runpy
import sys
import types

stub = types.ModuleType("sklearn.mixture")


class GaussianMixture:
    def __init__(self, *a, **k):
        raise RuntimeError("scikit-learn GaussianMixture blocked by Windows application control on this PC")


stub.GaussianMixture = GaussianMixture
sys.modules["sklearn.mixture"] = stub

viewer = os.path.join(os.environ["USERPROFILE"], "Downloads", "mmw_viewer")
os.chdir(viewer)
sys.path.insert(0, viewer)
# The viewer's default reader path (D:\Majubom-mmw) does not exist on this PC: use this repo's reader and its folder.
mmwave = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mmWave")
sys.path.insert(0, mmwave)
extra = sys.argv[1:]
if "--reader" not in extra:
    extra = ["--reader", os.path.join(mmwave, "send_mmw.py")] + extra
sys.argv = [os.path.join(viewer, "viewer_server.py")] + extra
runpy.run_path(sys.argv[0], run_name="__main__")
