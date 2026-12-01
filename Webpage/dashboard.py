"""sami's floor-plan dashboard connected to the authenticated backend api.


run from the project root: python -B -m Webpage.dashboard
all sensor values, predictions and alerts come from supabase through the api.
"""


# file flow:
# poll the api -> render rooms, temperatures, history and alerts.


from datetime import datetime, timezone
from statistics import mean
from threading import Lock

import httpx


import dash_svg as svg
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update


from Webpage.data_client import snapshot
from scripts.pi_mode import request_mode


import os
import ssl
import paho.mqtt.publish as publish

#imports for switching simulated script with raspberry pi
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)

app = Dash(__name__, title="home temperature")
POLL_LOCK = Lock()
COLD_THRESHOLD = 19.0
HOT_THRESHOLD = 30.5
INITIAL_ROOMS = {
    "temp-sensor-001": dict(name="Living room", rect=dict(x=20, y=20, w=310, h=210)),
    "temp-sensor-002": dict(name="Bedroom", rect=dict(x=340, y=20, w=240, h=210)),
    "temp-sensor-003": dict(name="Kitchen", rect=dict(x=20, y=240, w=210, h=190)),
    "temp-sensor-004": dict(name="Basement", rect=dict(x=240, y=240, w=340, h=190)),
}




def get_thermal_style(temp: float):
    """choose room colors from the temperature thresholds."""
    if temp >= HOT_THRESHOLD:
        return "#b62929", "#ef4444", "hot"
    if temp <= COLD_THRESHOLD:
        return "#2A86A1", "#3b82f6", "cold"
    return "#0f2922", "#10b981", "normal"


def format_signed(value: float | None, unit: str = "°c") -> str:
    """format positive/negative deltas clearly (e.g., +2.40°c or -1.15°c)."""
    if value is None:
        return "n/a"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}{unit}"




def explain_anomaly(row: dict, temp: float | None) -> tuple[str, str]:
    """return (headline, explanation) describing why this room is normal, warming up, or anomalous."""
    pred_status = row.get("prediction_status", "not_ready")
    is_anomaly = row.get("is_anomaly") is True
    reason = row.get("alert_reason")
    dev_base = row.get("deviation_from_baseline_c")
    dev_house = row.get("deviation_from_house_average_c")
    score = row.get("anomaly_score")
    threshold = row.get("score_threshold")


    if pred_status != "scored" and not is_anomaly:
        return (
            "model warming up",
            "collecting enough clean readings to learn this room's normal temperature baseline "
            "before isolation forest scoring begins.",
        )


    if is_anomaly:
        details = []
        if reason:
            details.append(f"trigger: {reason}.")
        if dev_base is not None:
            direction = "above" if dev_base >= 0 else "below"
            details.append(f"reading is {abs(dev_base):.2f}°c {direction} this room's learned baseline.")
        if dev_house is not None:
            direction = "warmer" if dev_house >= 0 else "cooler"
            details.append(f"room is {abs(dev_house):.2f}°c {direction} than the rest of the house.")
        if score is not None and threshold is not None:
            details.append(f"isolation forest score ({score:.3f}) crossed threshold ({threshold:.3f}).")
        if not details:
            details.append(
                "isolation forest flagged this reading as an unusual pattern compared to recent household trends."
            )
        return ("unusual thermal pattern detected", " ".join(details))


    if temp is not None and temp >= HOT_THRESHOLD:
        return (
            "high temperature warning",
            f"temperature exceeded the {HOT_THRESHOLD:.1f}°c comfort limit, though the ml pattern remains consistent.",
        )
    if temp is not None and temp <= COLD_THRESHOLD:
        return (
            "low temperature warning",
            f"temperature dropped below the {COLD_THRESHOLD:.1f}°c comfort limit, though the ml pattern remains consistent.",
        )


    return (
        "behaving normally",
        "temperature aligns with this room's learned baseline and the rest of the house.",
    )




def build_room_svg(device_id: str, room: dict, is_selected: bool):
    """draw one clickable room."""
    x, y, w, h = room["rect"]["x"], room["rect"]["y"], room["rect"]["w"], room["rect"]["h"]
    value = room.get("temp")


    if value is None:
        fill, stroke, badge = "#17212d", "#64748b", "waiting"
    elif not room.get("fresh", False):
        fill, stroke, badge = "#17212d", "#64748b", "stale"
    elif value >= HOT_THRESHOLD or value <= COLD_THRESHOLD:
        fill, stroke, badge = get_thermal_style(value)
    elif room.get("is_anomaly") is True:
        fill, stroke, badge = "#401b35", "#f472b6", "anomaly"
    else:
        fill, stroke, badge = get_thermal_style(value)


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
        dcc.Store(id="selected-room-store", data="temp-sensor-004", storage_type="session"),
        dcc.Interval(id="live-interval", interval=2000, n_intervals=0),
        dcc.Store(id="pi-mode-store", data=None, storage_type="session"),
     html.Header(
         [
             html.Div(
                 [
                     html.H1("Smart Home Temperature System"),
                     html.Div("connecting to the backend…", id="connection-status", role="status"),
                     html.Div(
                         [
                             html.Button(
                                 "Temperature Source Detected: Switch to Raspberry Pi",
                                 id="toggle-pi-btn", n_clicks=0,
                                 style={"padding": "10px 16px", "borderRadius": "8px",
                                        "border": "1px solid #38bdf8", "backgroundColor": "#0f172a",
                                        "color": "#f8fafc", "fontWeight": "600", "cursor": "pointer"},
                             ),
                             html.Div("select a living-room source", id="pi-control-status", role="status"),
                             html.Div(id="pi-observed-source", role="status"),
                         ],
                         style={"display": "flex", "gap": "12px", "flexWrap": "wrap"},
                     ),
                 ]
             ),
             
         ],
         style={"display": "flex", "justifyContent": "space-between", "alignItems": "center", "gap": "16px"},
         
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


        panel(
            [
                html.H2("recent anomaly & threshold alerts"),
                html.Div(id="alerts-list"),
            ]
        ),
    ],
)


def send_pi_request(mode):
    """keep broker errors visible without claiming hardware has already switched."""
    try:
        request_mode(mode)
    except Exception:
        return "mqtt command failed; check broker credentials, tls and control-topic permissions"
    return f"{mode} requested; waiting for a new reading to confirm the source"


@app.callback(
    Output("pi-mode-store", "data"),
    Output("toggle-pi-btn", "children"),
    Output("toggle-pi-btn", "style"),
    Output("pi-control-status", "children"),
    Input("toggle-pi-btn", "n_clicks"),
    State("pi-mode-store", "data"),
    State("rooms-store", "data"),
    prevent_initial_call=True,
    running=[(Output("toggle-pi-btn", "disabled"), True, False)],
)
def toggle_pi_source(n_clicks, current_mode, data=None):
    # prefer the last requested mode; on first click use the actual received source.
    current_mode = {"pi": "hardware", "sim": "simulation"}.get(current_mode, current_mode)
    if current_mode is None:
        room = next((r for r in (data or {}).get("rooms", [])
                     if r["device_id"] == "temp-sensor-001"), {})
        current_mode = "hardware" if room.get("source") == "hardware" and room.get("fresh") else "simulation"
    mode = "simulation" if current_mode == "hardware" else "hardware"
    status = send_pi_request(mode)
    if status.startswith("mqtt command failed"):
        return no_update, no_update, no_update, status
    hardware = mode == "hardware"
    style = {"padding": "10px 16px", "borderRadius": "8px",
             "border": "1px solid " + ("#10b981" if hardware else "#38bdf8"),
             "backgroundColor": "#064e3b" if hardware else "#0f172a",
             "color": "#ffffff", "fontWeight": "600", "cursor": "pointer"}
    label = "hardware requested: switch to simulation" if hardware else "Temperature Source Detected: Switch to Raspberry Pi"
    return mode, label, style, status


@app.callback(Output("pi-observed-source", "children"), Input("rooms-store", "data"))
def observed_pi_source(data):
    row = next((r for r in (data or {}).get("rooms", [])
                if r["device_id"] == "temp-sensor-001"), None)
    if not row:
        return "living-room source: waiting for readings"
    source = {"hardware": "real hardware", "fake": "simulated"}.get(row.get("source"), "unknown")
    freshness = "fresh" if row.get("fresh") else "stale"
    return f"living-room source: {source} ({freshness}; {row.get('age_seconds', '?')}s old)"


@app.callback(
    Output("rooms-store", "data"),
    Output("connection-status", "children"),
    Input("live-interval", "n_intervals"),
    State("rooms-store", "data"),
    running=[(Output("live-interval", "disabled"), True, False)],
)
def refresh_data(_, previous=None):
    """keep the last snapshot on failure; share one active poll across browser tabs."""

    if not POLL_LOCK.acquire(blocking=False):
        return no_update, "refresh in progress; keeping previous readings"

    try:
        data = snapshot()

    except (httpx.HTTPError, KeyError, ValueError):
        stamp = (previous or {}).get("generated_at")

        if stamp:
            age = max(
                0, int((datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds())
            )

            return (
                no_update,
                f"backend unavailable · last successful refresh {age}s ago; readings may be stale",
            )

        return no_update, "backend unavailable · waiting for the first successful refresh"

    finally:
        POLL_LOCK.release()

    if data.get("live_available") and data.get("stale"):
        return data, "live mqtt connected · historical storage delayed"
    if data.get("stale"):
        return (
            data,
            f"showing cached readings · last refresh {data.get('cache_age_seconds', 0)}s ago",
        )
    return data, "connected · refreshed " + data["generated_at"][11:19] + " utc"




@app.callback(
    Output("selected-room-store", "data"),
    [Input(f"room-{device}", "n_clicks") for device in INITIAL_ROOMS],
    State("selected-room-store", "data"),
    prevent_initial_call=True,
)


def select_room(*args):
    if not ctx.triggered or not ctx.triggered[0].get("value"):
        return no_update
    triggered = ctx.triggered_id
    return triggered.removeprefix("room-") if triggered else no_update




@app.callback(
    Output("house-svg", "children"),
    Output("selected-room-details", "children"),
    Output("summary-cards", "children"),
    Output("history-chart", "figure"),
    Output("alerts-list", "children"),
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
    is_anomaly = row.get("is_anomaly") is True
    prediction = (
        ("anomaly" if is_anomaly else "normal")
        if row.get("prediction_status") == "scored"
        else "warming up"
    )
    values = [
        point["temperature_c"]
        for point in row.get("history", [])
        if point.get("temperature_c") is not None
    ]


    # to explain anomalies
    headline, explanation = explain_anomaly(row, value)
    baseline_c = row.get("baseline_c")
    dev_base = row.get("deviation_from_baseline_c")
    dev_house = row.get("deviation_from_house_average_c")
    score = row.get("anomaly_score")
    score_thresh = row.get("score_threshold")


    # keep the room inspector focused on temperature, alerts and sensor freshness.
    inspector = [
        html.H2(selected["name"]),
        html.Div(f"{value:.1f}°c" if value is not None else "waiting", className="temperature"),
        html.Div(
            "alert: " + prediction, className="badge anomaly" if is_anomaly else "badge"
        ),
        # Plain-English Anomaly Explanation Box
        html.Div(
            style={
                "marginTop": "12px",
                "padding": "12px",
                "borderRadius": "10px",
                "backgroundColor": "#2a1224" if is_anomaly else "#111827",
                "border": f"1px solid {'#f472b6' if is_anomaly else '#1e293b'}",
            },
            children=[
                html.Strong(headline, style={"display": "block", "marginBottom": "4px"}),
                html.P(explanation, className="muted", style={"margin": 0, "fontSize": "13px"}),
            ],
        ),
        # Diagnostic metrics explaining how the ML model evaluated this room
        html.Div(
            style={"marginTop": "12px", "fontSize": "13px", "lineHeight": "1.6"},
            children=[
                html.P(
                    f"sensor: {'fresh' if row.get('fresh') else 'stale / unavailable'}"
                    + (" (baseline frozen during alert)" if row.get("baseline_frozen") else ""),
                    style={"margin": "2px 0"},
                ),
                html.P(
                    f"room baseline: {baseline_c:.2f}°c (drift: {format_signed(dev_base)})"
                    if baseline_c is not None
                    else "room baseline: learning…",
                    style={"margin": "2px 0"},
                ),
                html.P(
                    f"vs. house average: {format_signed(dev_house)}",
                    style={"margin": "2px 0"},
                ),
                html.P(
                    f"isolation forest score: {score:.3f} (alert > {score_thresh:.3f})"
                    if score is not None and score_thresh is not None
                    else "isolation forest score: awaiting window",
                    style={"margin": "2px 0"},
                ),
                html.P(
                    f"recent average: {mean(values):.2f}°c ({len(values)} readings)"
                    if values
                    else "recent average: unavailable",
                    style={"margin": "2px 0"},
                ),
            ],
        ),
    ]


    # house averages and alert counts use fresh stored readings only.
    fresh = [r for r in available.values() if r.get("fresh") and r.get("temperature_c") is not None]
    average = mean(r["temperature_c"] for r in fresh) if fresh else None
    cards = [
        ("house average", f"{average:.2f}°c" if average is not None else "unavailable"),
        ("fresh sensors", f"{len(fresh)} / 4"),
        ("current anomaly alerts", str(sum(r.get("is_anomaly") is True for r in fresh))),
        ("ml model", (data or {}).get("model_name", "warming up")),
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
    # add horizontal lines for the comfort thresholds.
    figure.add_hline(
        y=HOT_THRESHOLD,
        line_dash="dot",
        line_color="#ef4444",
        annotation_text=f"hot ({HOT_THRESHOLD}°c)",
        annotation_position="top left",
    )
    figure.add_hline(
        y=COLD_THRESHOLD,
        line_dash="dot",
        line_color="#3b82f6",
        annotation_text=f"cold ({COLD_THRESHOLD}°c)",
        annotation_position="bottom left",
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


    # render recent alerts from supabase so the user sees what triggered and when.
    alerts = (data or {}).get("alerts", [])
    if alerts:
        alerts_ui = [
            html.Div(
                style={
                    "display": "flex",
                    "justifyContent": "space-between",
                    "gap": "12px",
                    "padding": "8px 10px",
                    "borderBottom": "1px solid #1e293b",
                    "fontSize": "13px",
                },
                children=[
                    html.Span(f"[{a.get('time', '--:--:--')}] {a.get('room', 'unknown')}", style={"fontWeight": "600"}),
                    html.Span(a.get("message", ""), className="muted"),
                    html.Span(a.get("type", "alert"), className="badge anomaly"),
                ],
            )
            for a in alerts[:8]
        ]
    else:
        alerts_ui = [html.P("no recent alerts recorded — all rooms within expected patterns.", className="muted")]


    return floor, inspector, summary, figure, alerts_ui


if __name__ == "__main__":
    app.run(host="127.0.0.1", debug=False, port=8053)
