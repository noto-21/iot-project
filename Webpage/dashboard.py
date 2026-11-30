"""sami's floor-plan dashboard connected to the authenticated backend api.

run from the project root: python -B -m Webpage.dashboard
all sensor values, predictions and alerts come from supabase through the api.
"""

# file flow:
# poll the api -> render rooms, temperatures, history and alerts.

from datetime import datetime, timezone
from statistics import mean

import dash_svg as svg
import httpx
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update

from Webpage.data_client import snapshot

app = Dash(__name__, title="home temperature")
COLD_THRESHOLD = 19.0
HOT_THRESHOLD = 24.5
INITIAL_ROOMS = {
    "temp-sensor-001": dict(name="living room", rect=dict(x=20, y=20, w=310, h=210)),
    "temp-sensor-002": dict(name="bedroom", rect=dict(x=340, y=20, w=240, h=210)),
    "temp-sensor-003": dict(name="kitchen", rect=dict(x=20, y=240, w=210, h=190)),
    "temp-sensor-004": dict(name="basement", rect=dict(x=240, y=240, w=340, h=190)),
}


def get_thermal_style(temp: float):
    """choose room colors from the temperature thresholds."""
    if temp >= HOT_THRESHOLD:
        return "#b62929", "#ef4444", "hot"
    if temp <= COLD_THRESHOLD:
        return "#2A86A1", "#3b82f6", "cold"
    return "#0f2922", "#10b981", "normal"


def build_room_svg(device_id: str, room: dict, is_selected: bool):
    """draw one clickable room."""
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
            # room boundary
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
            # room name
            svg.Text(
                room["name"],
                x=x + 18,
                y=y + 34,
                fill="#f8fafc",
                fontSize="18",
                fontWeight="bold",
                fontFamily="system-ui, sans-serif",
            ),
            # current temperature
            svg.Text(
                f"{value:.1f}°c" if value is not None else "waiting",
                x=x + 18,
                y=y + h - 42,
                fill="#ffffff",
                fontSize="28",
                fontWeight="bold",
                fontFamily="system-ui, sans-serif",
            ),
            # temperature or anomaly status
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


def panel(children):
    return html.Div(children, className="panel")


app.layout = html.Div(
    className="shell",
    children=[
        dcc.Store(id="rooms-store"),
        dcc.Store(id="selected-room-store", data="temp-sensor-004"),
        dcc.Interval(id="live-interval", interval=2000, n_intervals=0),
        html.Header(
            [
                html.H1("smart home temperature system"),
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
                    ]
                ),
                panel(html.Div(id="selected-room-details")),
            ],
        ),
        panel(
            [
                html.H2("temperature history"),
                dcc.Graph(id="history-chart", config={"displayModeBar": False}),
            ]
        ),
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


@app.callback(
    Output("house-svg", "children"),
    Output("selected-room-details", "children"),
    Output("summary-cards", "children"),
    Output("history-chart", "figure"),
    Input("rooms-store", "data"),
    Input("selected-room-store", "data"),
)
def render_data(data, selected_id):
    """pure presentation: all calculations here describe stored readings, never predictions."""
    available = {room["device_id"]: room for room in (data or {}).get("rooms", [])}
    # create a fresh view without copying the unchanged floor-plan geometry.
    rooms = {}
    for device, config in INITIAL_ROOMS.items():
        row = available.get(device, {})
        rooms[device] = dict(
            config,
            temp=row.get("temperature_c"),
            fresh=row.get("fresh", False),
            is_anomaly=row.get("is_anomaly"),
        )

    # use the same valid selection for the map and the room inspector.
    selected_id = selected_id if selected_id in rooms else "temp-sensor-004"
    floor = [
        svg.Rect(
            x=8, y=8, width=584, height=434, rx=18, fill="#000000", stroke="#334155", strokeWidth=3
        )
    ]
    floor += [build_room_svg(device, room, device == selected_id) for device, room in rooms.items()]

    row = available.get(selected_id, {})
    selected = rooms[selected_id]
    value = selected["temp"]
    prediction = (
        ("anomaly" if row.get("is_anomaly") else "normal")
        if row.get("prediction_status") == "scored"
        else "warming up"
    )
    values = [point["temperature_c"] for point in row.get("history", [])]

    # keep the room inspector focused on temperature, alerts and sensor freshness.
    inspector = [
        html.H2(selected["name"]),
        html.Div(f"{value:.1f}°c" if value is not None else "waiting", className="temperature"),
        html.Div(
            "alert: " + prediction, className="badge anomaly" if row.get("is_anomaly") else "badge"
        ),
        html.P("sensor: " + ("fresh" if row.get("fresh") else "stale / unavailable")),
        html.P(
            f"recent average: {mean(values):.2f}°c ({len(values)} readings)"
            if values
            else "recent average: unavailable"
        ),
    ]

    # house averages and alert counts use fresh stored readings only.
    fresh = [r for r in available.values() if r.get("fresh")]
    average = mean(r["temperature_c"] for r in fresh) if fresh else None
    cards = [
        ("house average", f"{average:.2f}°c" if average is not None else "unavailable"),
        ("fresh sensors", f"{len(fresh)} / 4"),
        ("current anomaly alerts", str(sum(r.get("is_anomaly") is True for r in fresh))),
        ("rooms", str(len(INITIAL_ROOMS))),
    ]
    summary = [
        panel([html.P(label, className="muted"), html.Strong(value)]) for label, value in cards
    ]

    # show one temperature line per room over time.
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

    return floor, inspector, summary, figure


if __name__ == "__main__":
    app.run(host="127.0.0.1", debug=False, port=8053)
