def grid_caption(index, grid):
    return f"{index}. {grid['name']} · {grid['nx']} × {grid['ny']}"


def grid_evidence(grid):
    x, y = grid["origin_xy_mm"]
    dx, dy = grid["pitch_xy_mm"]
    lo, hi = grid["z_range_mm"]
    datum = grid["z_datum_mm"]
    basis = "来源未确认" if datum is None else f"{datum} mm"
    return (f"网格 ID：{grid['id']}\n"
            f"图纸原点 ({x}, {y}) · 间距 ({dx}, {dy}) mm\n"
            f"原高度 {lo} 至 {hi} mm · 设计 Z 基准：{basis}")
