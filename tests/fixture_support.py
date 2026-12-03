from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf


WORKSPACE = Path(__file__).resolve().parents[2]
BAMBOO_DXF = WORKSPACE / "竹.dxf"
NATIVE_BAMBOO_JDP = WORKSPACE / "work" / "jdpaint-native-pilot" / "竹-导入验证.jdp"
NATIVE_JDP_EVIDENCE = WORKSPACE / "work" / "jdpaint-5.21-jdp" / "evidence"


def require_local_fixtures(test, *paths):
    missing = [path.relative_to(WORKSPACE).as_posix() for path in paths if not path.is_file()]
    if missing:
        test.skipTest(f"Local evidence unavailable: {', '.join(missing)}")


def write_sample_dxf(path):
    drawing = ezdxf.new("R2000")
    drawing.units = 0
    drawing.layers.new("CONTOUR", dxfattribs={"color": 3})
    model = drawing.modelspace()
    model.add_lwpolyline([(0, 0, 0.25), (20, 0, 0), (20, 10, 0)], format="xyb",
                         close=True, dxfattribs={"layer": "CONTOUR"})
    model.add_circle((10, 5), 2)
    drawing.saveas(path)
    return path


def bamboo_or_sample_dxf(test):
    if BAMBOO_DXF.is_file():
        return BAMBOO_DXF, 719
    directory = TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    return write_sample_dxf(Path(directory.name) / "sample.dxf"), 2
