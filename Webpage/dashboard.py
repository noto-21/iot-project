"""sami's floor-plan dashboard connected to the authenticated backend api.

run from the project root: python -B -m Webpage.dashboard
all sensor values, predictions and alerts come from supabase through the api.
"""

from copy import deepcopy
from datetime import datetime, timezone
from statistics import mean

import dash_svg as svg
import httpx
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update

from Webpage.data_client import snapshot

app = Dash(__name__, title="home temperature", suppress_callback_exceptions=True)
COLD_THRESHOLD = 19.0
HOT_THRESHOLD = 24.5
INITIAL_ROOMS = {
    "temp-sensor-001": dict(name="living room", target=22.0, rect=dict(x=20, y=20, w=310, h=210)),
    "temp-sensor-002": dict(name="bedroom", target=21.5, rect=dict(x=340, y=20, w=240, h=210)),
    "temp-sensor-003": dict(name="kitchen", target=22.0, rect=dict(x=20, y=240, w=210, h=190)),
    "temp-sensor-004": dict(name="basement", target=22.4, rect=dict(x=240, y=240, w=340, h=190)),
}


def get_thermal_style(temp: float):
    """Return fill color, border color, and status label based on temperature."""
    if temp >= HOT_THRESHOLD:
        return "#b62929", "#ef4444", "hot"
    elif temp <= COLD_THRESHOLD:
        return "#2A86A1", "#3b82f6", "cold"
    return "#0f2922", "#10b981", "normal"


def build_room_svg(device_id: str, room: dict, is_selected: bool):
    """Builds an interactive SVG group (<g>) for a single room."""
    x, y, w, h = room["rect"]["x"], room["rect"]["y"], room["rect"]["w"], room["rect"]["h"]
    value = room.get("temp")
    fill, stroke, badge = (
        get_thermal_style(value) if value is not None else ("#17212d", "#64748b", "waiting")
    )
    if room.get("is_anomaly") is True:
        fill, stroke, badge = "#401b35", "#f472b6", "anomaly"
    elif not room.get("fresh", False):
        fill, stroke, badge = "#17212d", "#64748b", "stale"

    return svg.G(
        id=f"room-{device_id}",
        n_clicks=0,
        style={"cursor": "pointer"},
        children=[
            # Room Box
            svg.Rect(
                x=x,
                y=y,
                width=w,
                height=h,
                rx=12,
                fill=fill,
                stroke="#f8fafc" if is_selected else stroke,
                strokeWidth=4 if is_selected else 2,
            ),
            # Room Name
            svg.Text(
                room["name"],
                x=x + 18,
                y=y + 34,
                fill="#f8fafc",
                fontSize="18",
                fontWeight="bold",
                fontFamily="system-ui, sans-serif",
            ),
            # Device ID subtitle
            svg.Text(
                device_id,
                x=x + 10,
                y=y + 54,
                fill="#94a3b8",
                fontSize="10",
                fontFamily="monospace",
            ),
            # Live Temperature Readout
            svg.Text(
                f"{value:.1f}°c" if value is not None else "waiting",
                x=x + 18,
                y=y + h - 42,
                fill="#ffffff",
                fontSize="28",
                fontWeight="bold",
                fontFamily="system-ui, sans-serif",
            ),
            # Target Setpoint
            svg.Text(
                f"reference: {room['target']:.1f}°c",
                x=x + 18,
                y=y + h - 18,
                fill="#cbd5e1",
                fontSize="13",
                fontFamily="system-ui, sans-serif",
            ),
            # Status Badge (OPTIMAL / HOT WARNING / COLD WARNING)
            svg.Rect(
                x=x + w - 105,
                y=y + 60,
                width=100,
                height=24,
                rx=6,
                fill=stroke,
            ),
            svg.Text(
                badge,
                x=x + w - 55,
                y=y + 78,
                fill="#ffffff",
                fontSize="11",
                fontWeight="bold",
                textAnchor="middle",
                fontFamily="system-ui, sans-serif",
            ),
        ],
    )


def panel(children, **kwargs):
    return html.Div(children, className="panel", **kwargs)


app.layout = html.Div(
    className="shell",
    children=[
        dcc.Store(id="rooms-store"),
        dcc.Store(id="selected-room-store", data="temp-sensor-004"),
        dcc.Interval(id="live-interval", interval=2000, n_intervals=0),
        html.Header(
            [
                html.H1("smart home temperature system"),
                html.P("live sensors · cloud mqtt · supabase · experimental anomaly detection"),
                html.Div("connecting to the backend…", id="connection-status", role="status"),
            ]
        ),
        html.Div(id="summary-cards", className="summary-grid"),
        html.Div(
            className="main-grid",
            children=[
                panel(
                    [
                        html.H2("house overview"),
                        svg.Svg(
                            id="house-svg",
                            viewBox="0 0 600 450",
                            style={"width": "100%", "height": "auto"},
                        ),
                        html.P(
                            "select a room to inspect its readings. pink marks a model flag at least 2°c from the room baseline; blue/red mark temperature thresholds.",
                            className="muted",
                        ),
                    ]
                ),
                panel(
                    [
                        html.Div(id="selected-room-details"),
                        html.Hr(),
                        html.H3("live data pipeline"),
                        html.P(
                            "publisher → mqtt → validation → features → model → supabase → dashboard",
                            className="muted",
                        ),
                        html.P(
                            "room cycles: kitchen 25–19°c, bedroom 28–22°c, basement 15°c and recovery; living room stays normal. alerts require both a model flag and a meaningful temperature deviation.",
                            className="muted",
                        ),
                        html.P(
                            "model scores are experimental and are not calibrated probabilities.",
                            className="muted",
                        ),
                    ]
                ),
            ],
        ),
        panel(
            [
                html.H2("temperature history"),
                dcc.Graph(id="history-chart", config={"displayModeBar": False}),
            ]
        ),
        panel([html.H2("stored alerts"), html.Div(id="alert-list")]),
    ],
)


@app.callback(
    Output("rooms-store", "data"),
    Output("connection-status", "children"),
    Input("live-interval", "n_intervals"),
    running=[(Output("live-interval", "disabled"), True, False)],
)
def refresh_data(_):
    """poll the read api; keep secrets on this server and never simulate values in the ui."""
    try:
        data = snapshot()
    except (httpx.HTTPError, KeyError, ValueError):
        return no_update, "backend unavailable — displayed readings may be stale"
    return data, "connected · refreshed " + datetime.now(timezone.utc).strftime("%H:%M:%S utc")


@app.callback(
    Output("selected-room-store", "data"),
    [Input(f"room-{device}", "n_clicks") for device in INITIAL_ROOMS],
    State("selected-room-store", "data"),
    prevent_initial_call=True,
)
def select_room(*args):
    triggered = ctx.triggered_id
    return triggered.removeprefix("room-") if triggered else args[-1]


def render_data(data, selected_id):
    """pure presentation: all calculations here describe stored readings, never predictions."""
    available = {room["device_id"]: room for room in (data or {}).get("rooms", [])}
    rooms = deepcopy(INITIAL_ROOMS)
    for device, room in rooms.items():
        row = available.get(device, {})
        room.update(
            temp=row.get("temperature_c"),
            fresh=row.get("fresh", False),
            is_anomaly=row.get("is_anomaly"),
        )
    floor = [
        svg.Rect(
            x=8, y=8, width=584, height=434, rx=18, fill="#000000", stroke="#334155", strokeWidth=3
        )
    ]
    floor += [build_room_svg(device, room, device == selected_id) for device, room in rooms.items()]
    selected_id = selected_id if selected_id in rooms else "temp-sensor-004"
    row = available.get(selected_id, {})
    selected = rooms[selected_id]
    value = selected["temp"]
    score = row.get("anomaly_score")
    prediction = (
        ("anomaly" if row.get("is_anomaly") else "normal")
        if row.get("prediction_status") == "scored"
        else "warming up"
    )
    history = row.get("history", [])
    values = [point["temperature_c"] for point in history]
    age = row.get("age_seconds")
    inspector = [
        html.H2(selected["name"]),
        html.Code(selected_id),
        html.Div(f"{value:.1f}°c" if value is not None else "waiting", className="temperature"),
        html.Div(
            "alert: " + prediction, className="badge anomaly" if row.get("is_anomaly") else "badge"
        ),
        html.P(
            f"anomaly score: {score:.6f}" if score is not None else "anomaly score: unavailable"
        ),
        html.P(
            "raw model: " + ("unusual" if row.get("model_is_anomaly") else "normal")
            if row.get("model_is_anomaly") is not None
            else "raw model: unavailable"
        ),
        html.P(
            f"room baseline: {row['baseline_c']:.2f}°c · deviation: {row['deviation_from_baseline_c']:+.2f}°c"
            if row.get("baseline_c") is not None
            else "room baseline: warming up"
        ),
        html.P(
            "baseline held during fault"
            if row.get("baseline_frozen")
            else "baseline follows recent normal readings",
            className="muted",
        ),
        html.P(
            f"alert tolerance: at least {row.get('minimum_deviation_c', 2) or 2:.1f}°c from the room baseline"
        ),
        html.P("model: " + (row.get("model_version") or "warming up"), className="muted"),
        html.P(
            f"model score cutoff: {row['score_threshold']:.6f}"
            if row.get("score_threshold") is not None
            else "model score cutoff: unavailable",
            className="muted",
        ),
        html.P("temperature status: " + row.get("status", "unavailable")),
        html.P("sensor: " + ("fresh" if row.get("fresh") else "stale / unavailable")),
        html.P(f"last measured {age}s ago" if age is not None else "no stored measurement"),
        html.P(
            f"recent average: {mean(values):.2f}°c ({len(values)} readings)"
            if values
            else "recent average: unavailable"
        ),
        html.P(f"reference target: {selected['target']:.1f}°c (display only)", className="muted"),
        html.Code(f"iot/sensors/{selected_id}/temperature"),
    ]
    fresh = [r for r in available.values() if r.get("fresh")]
    average = mean(r["temperature_c"] for r in fresh) if fresh else None
    cards = [
        ("house average", f"{average:.2f}°c" if average is not None else "unavailable"),
        ("fresh sensors", f"{len(fresh)} / 4"),
        ("current anomaly alerts", str(sum(r.get("is_anomaly") is True for r in fresh))),
        ("model", (data or {}).get("model_name", "warming up")),
    ]
    summary = [
        panel([html.P(label, className="muted"), html.Strong(value)]) for label, value in cards
    ]
    figure = go.Figure()
    for device, room in rooms.items():
        points = available.get(device, {}).get("history", [])
        figure.add_scatter(
            x=[p["timestamp"] for p in points],
            y=[p["temperature_c"] for p in points],
            name=room["name"],
            mode="lines",
            line={"width": 3 if device == selected_id else 1.5},
        )
        flagged = [p for p in points if p.get("is_anomaly") is True]
        if flagged:
            figure.add_scatter(
                x=[p["timestamp"] for p in flagged],
                y=[p["temperature_c"] for p in flagged],
                name=room["name"] + " anomaly",
                mode="markers",
                marker={"color": "#f472b6", "symbol": "x", "size": 9},
            )
    figure.update_layout(
        template="plotly_dark",
        paper_bgcolor="#0c0b11",
        plot_bgcolor="#0c0b11",
        margin=dict(l=40, r=20, t=10, b=40),
        height=330,
        uirevision="sensor-history",
        xaxis_title="measurement time (utc)",
        yaxis_title="temperature (°c)",
        legend={"orientation": "h"},
    )
    alerts = (data or {}).get("alerts", [])
    table = (
        html.Table(
            [
                html.Thead(
                    html.Tr([html.Th(x) for x in ("time (utc)", "room", "type", "details")])
                ),
                html.Tbody(
                    [
                        html.Tr([html.Td(a[key]) for key in ("time", "room", "type", "message")])
                        for a in alerts
                    ]
                ),
            ]
        )
        if alerts
        else html.P("no stored alerts available")
    )
    return floor, inspector, summary, figure, table


@app.callback(
    Output("house-svg", "children"),
    Output("selected-room-details", "children"),
    Output("summary-cards", "children"),
    Output("history-chart", "figure"),
    Output("alert-list", "children"),
    Input("rooms-store", "data"),
    Input("selected-room-store", "data"),
)
def render_dashboard(data, selected_id):
    return render_data(data, selected_id)


if __name__ == "__main__":
    app.run(host="127.0.0.1", debug=False, port=8053)
