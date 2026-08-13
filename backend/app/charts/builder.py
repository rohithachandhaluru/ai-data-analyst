from __future__ import annotations

from typing import Any

SUPPORTED = {"bar", "line", "scatter", "pie", "area"}
MAX_POINTS = 200
PALETTE = ["#0E6E62", "#B4690E", "#2F5D8A", "#8C4A6B", "#4F6D2E", "#A3413C"]


class ChartError(Exception):
    pass


def build_chart(
    result: dict, chart_type: str, x: str, y: str, series: str | None = None, title: str = ""
) -> dict:
    """Turn a stored result set into a Plotly figure spec. The caller supplies encodings only."""
    chart_type = (chart_type or "").lower().strip()
    if chart_type not in SUPPORTED:
        raise ChartError(f"Unsupported chart type '{chart_type}'. Use one of: {', '.join(sorted(SUPPORTED))}.")

    columns: list[str] = result["columns"]
    if x not in columns:
        raise ChartError(f"Column '{x}' is not in result {result['result_id']}. Columns: {', '.join(columns)}.")
    if y not in columns:
        raise ChartError(f"Column '{y}' is not in result {result['result_id']}. Columns: {', '.join(columns)}.")
    if series and series not in columns:
        raise ChartError(f"Column '{series}' is not in result {result['result_id']}.")

    x_index, y_index = columns.index(x), columns.index(y)
    rows: list[list[Any]] = result["rows"][:MAX_POINTS]
    truncated = len(result["rows"]) > MAX_POINTS

    if series:
        series_index = columns.index(series)
        groups: dict[Any, tuple[list, list]] = {}
        for row in rows:
            xs, ys = groups.setdefault(row[series_index], ([], []))
            xs.append(row[x_index])
            ys.append(row[y_index])
        traces = [
            _trace(chart_type, xs, ys, str(name), PALETTE[i % len(PALETTE)])
            for i, (name, (xs, ys)) in enumerate(groups.items())
        ]
    else:
        xs = [row[x_index] for row in rows]
        ys = [row[y_index] for row in rows]
        traces = [_trace(chart_type, xs, ys, y, PALETTE[0])]

    layout = {
        "title": {"text": title or f"{y} by {x}"},
        "margin": {"l": 60, "r": 20, "t": 50, "b": 60},
        "xaxis": {"title": {"text": x}, "automargin": True},
        "yaxis": {"title": {"text": y}, "automargin": True},
        "showlegend": bool(series) or chart_type == "pie",
        "colorway": PALETTE,
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
    }
    if chart_type == "pie":
        layout.pop("xaxis")
        layout.pop("yaxis")

    return {
        "result_id": result["result_id"],
        "type": chart_type,
        "x": x,
        "y": y,
        "series": series,
        "truncated": truncated,
        "spec": {"data": traces, "layout": layout},
    }


def _trace(chart_type: str, xs: list, ys: list, name: str, color: str) -> dict:
    if chart_type == "pie":
        return {"type": "pie", "labels": [str(v) for v in xs], "values": ys, "name": name}
    if chart_type == "bar":
        return {"type": "bar", "x": xs, "y": ys, "name": name, "marker": {"color": color}}
    if chart_type == "area":
        return {
            "type": "scatter",
            "mode": "lines",
            "fill": "tozeroy",
            "x": xs,
            "y": ys,
            "name": name,
            "line": {"color": color},
        }
    if chart_type == "scatter":
        return {"type": "scatter", "mode": "markers", "x": xs, "y": ys, "name": name, "marker": {"color": color}}
    return {
        "type": "scatter",
        "mode": "lines+markers",
        "x": xs,
        "y": ys,
        "name": name,
        "line": {"color": color},
    }
