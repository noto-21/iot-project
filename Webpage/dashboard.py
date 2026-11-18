import random
from datetime import datetime, timezone
from dash import Dash, html, dcc, Input, Output, State, ctx
import dash_svg as svg

app = Dash(__name__)

# Thresholds for Hot / Cold Warnings (°C)
COLD_THRESHOLD = 19.0
HOT_THRESHOLD = 24.5

# Room definitions mapped to your device_id convention
INITIAL_ROOMS = {
    "temp-sensor-001": {
        "name": "Living Room",
        "temp": 22.0,
        "target": 22.0,
        "status": "active",
        "rect": {"x": 20, "y": 20, "w": 310, "h": 210},
    },
    "temp-sensor-002": {
        "name": "Master Bedroom",
        "temp": 23.4,
        "target": 21.5,
        "status": "active",
        "rect": {"x": 340, "y": 20, "w": 240, "h": 210},
    },
    "temp-sensor-003": {
        "name": "Kitchen",
        "temp": 18.6,
        "target": 20.5,
        "status": "active",
        "rect": {"x": 20, "y": 240, "w": 210, "h": 190},
    },
    "temp-sensor-004": {
        "name": "Basement",
        "temp": 20.1,
        "target": 20.0,
        "status": "active",
        "rect": {"x": 360, "y": 240, "w": 220, "h": 190},
    },
    "temp-sensor-005": {
            "name": "Bathroom",
            "temp": 24.1,
            "target": 21.0,
            "status": "active",
            "rect": {"x": 240, "y": 240, "w": 110, "h": 190},
        },
}


def get_thermal_style(temp: float):
    """Return fill color, border color, and status label based on temperature."""
    if temp >= HOT_THRESHOLD:
        return "#b62929", "#ef4444", "HOT WARNING"
    elif temp <= COLD_THRESHOLD:
        return "#2A86A1", "#3b82f6", "COLD WARNING"
    return "#0f2922", "#10b981", "OPTIMAL"


def build_room_svg(device_id: str, room: dict, is_selected: bool):
    """Builds an interactive SVG group (<g>) for a single room."""
    x, y, w, h = room["rect"]["x"], room["rect"]["y"], room["rect"]["w"], room["rect"]["h"]
    fill, stroke, badge = get_thermal_style(room["temp"])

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
                f"{room['temp']:.1f}°C",
                x=x + 18,
                y=y + h - 42,
                fill="#ffffff",
                fontSize="28",
                fontWeight="bold",
                fontFamily="system-ui, sans-serif",
            ),
            # Target Setpoint
            svg.Text(
                f"Target: {room['target']:.1f}°C",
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


app.layout = html.Div(
    style={
        "backgroundColor": "#0C0B11",
        "color": "#f8fafc",
        "minHeight": "100vh",
        "padding": "28px",
        "fontFamily": "system-ui, -apple-system, sans-serif",
    },
    children=[
        # Stores live room state & currently selected room
        dcc.Store(id="rooms-store", data=INITIAL_ROOMS),
        dcc.Store(id="selected-room-store", data="temp-sensor-001"),
        # 2-second interval matching ds_config.json ("reading_interval": 2)
        dcc.Interval(id="sim-interval", interval=2000, n_intervals=0),
        # Header
        html.Div(
            style={"maxWidth": "1100px", "margin": "0 auto 20px auto"},
            children=[
                html.H1("Smart Home Temperature System", style={"margin": "0 0 6px 0", "fontSize": "26px"}),
                html.P(
                    f"Click any room to inspect. Cold Warning < {COLD_THRESHOLD}°C | Hot Warning > {HOT_THRESHOLD}°C",
                    style={"margin": 0, "color": "#2e333b", "fontSize": "14px"},
                ),
            ],
        ),
        # Main Grid: SVG Floorplan (Left) + Inspector Panel (Right)
        html.Div(
            style={
                "maxWidth": "1100px",
                "margin": "0 auto",
                "display": "grid",
                "gridTemplateColumns": "1.6fr 1fr",
                "gap": "24px",
                "alignItems": "start",
            },
            children=[
                # SVG House Floorplan Container
                html.Div(
                    style={
                        "backgroundColor": "#0C0B11",
                        "border": "1px solid #1e293b",
                        "borderRadius": "16px",
                        "padding": "20px",
                    },
                    children=[
                        svg.Svg(
                            id="house-svg",
                            viewBox="0 0 600 450",
                            style={"width": "100%", "height": "auto", "display": "block"},
                        )
                    ],
                ),
                # Selected Room Quick Inspector & Test Controls
                html.Div(
                    style={
                        "backgroundColor": "#0C0B11",
                        "border": "1px solid #1e293b",
                        "borderRadius": "16px",
                        "padding": "22px",
                    },
                    children=[
                        html.Div(id="selected-room-details"),
                        html.Hr(style={"borderColor": "#f1f1f1", "margin": "20px 0"}),
                        html.P(
                            "Demo Alert Triggers (Selected Room):",
                            style={"fontSize": "13px", "color": "#94a3b8", "marginBottom": "10px"},
                        ),
                        html.Div(
                            style={"display": "flex", "gap": "10px", "flexWrap": "wrap"},
                            children=[
                                html.Button(
                                    "Heat Spike (+4°C)",
                                    id="btn-heat",
                                    n_clicks=0,
                                    style={
                                        "backgroundColor": "#f30808",
                                        "color": "white",
                                        "border": "none",
                                        "padding": "9px 14px",
                                        "borderRadius": "8px",
                                        "cursor": "pointer",
                                        "fontWeight": "600",
                                    },
                                ),
                                html.Button(
                                    "Cold Drop (-4°C)",
                                    id="btn-cold",
                                    n_clicks=0,
                                    style={
                                        "backgroundColor": "#3347f7",
                                        "color": "white",
                                        "border": "none",
                                        "padding": "9px 14px",
                                        "borderRadius": "8px",
                                        "cursor": "pointer",
                                        "fontWeight": "600",
                                    },
                                ),
                                html.Button(
                                    "Reset (22°C)",
                                    id="btn-reset",
                                    n_clicks=0,
                                    style={
                                        "backgroundColor": "#334155",
                                        "color": "white",
                                        "border": "none",
                                        "padding": "9px 14px",
                                        "borderRadius": "8px",
                                        "cursor": "pointer",
                                    },
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    ],
)


# 1. Update selected room when user clicks an SVG room
@app.callback(
    Output("selected-room-store", "data"),
    [Input(f"room-{dev_id}", "n_clicks") for dev_id in INITIAL_ROOMS],
    State("selected-room-store", "data"),
    prevent_initial_call=True,
)
def select_room(*args):
    triggered = ctx.triggered_id
    if triggered and triggered.startswith("room-"):
        return triggered.replace("room-", "")
    return args[-1]


# 2. Update room temperatures every 2s or on demo button click
@app.callback(
    Output("rooms-store", "data"),
    Input("sim-interval", "n_intervals"),
    Input("btn-heat", "n_clicks"),
    Input("btn-cold", "n_clicks"),
    Input("btn-reset", "n_clicks"),
    State("selected-room-store", "data"),
    State("rooms-store", "data"),
)
def update_temperatures(_, __, ___, ____, selected_id, rooms):
    triggered = ctx.triggered_id

    if triggered == "btn-heat":
        rooms[selected_id]["temp"] = round(rooms[selected_id]["temp"] + 4.0, 2)
        return rooms
    elif triggered == "btn-cold":
        rooms[selected_id]["temp"] = round(rooms[selected_id]["temp"] - 4.0, 2)
        return rooms
    elif triggered == "btn-reset":
        rooms[selected_id]["temp"] = 22.0
        return rooms

    # Regular 2-second random walk matching your Python script (variance = 0.5)
    for dev_id, room in rooms.items():
        fluctuation = random.uniform(-0.5, 0.5)
        room["temp"] = round(room["temp"] + fluctuation, 2)

    return rooms


# 3. Render SVG floorplan and right-hand inspector
@app.callback(
    Output("house-svg", "children"),
    Output("selected-room-details", "children"),
    Input("rooms-store", "data"),
    Input("selected-room-store", "data"),
)
def render_dashboard(rooms, selected_id):
    # Outer house shell + rooms
    svg_elements = [
        svg.Rect(x=8, y=8, width=584, height=434, rx=18, fill="#000000", stroke="#334155", strokeWidth=3),
    ]
    for dev_id, room in rooms.items():
        svg_elements.append(build_room_svg(dev_id, room, is_selected=(dev_id == selected_id)))

    # Inspector details for the clicked room
    sel = rooms[selected_id]
    _, badge_color, badge_text = get_thermal_style(sel["temp"])

    inspector = html.Div(
        children=[
            html.Span(
                badge_text,
                style={
                    "backgroundColor": badge_color,
                    "padding": "4px 10px",
                    "borderRadius": "6px",
                    "fontSize": "12px",
                    "fontWeight": "bold",
                },
            ),
            html.H2(sel["name"], style={"margin": "12px 0 4px 0", "fontSize": "22px"}),
            html.Div(f"Topic: iot/sensors/{selected_id}/temperature", style={"color": "#94a3b8", "fontSize": "12px", "fontFamily": "monospace"}),
            html.Div(
                f"{sel['temp']:.2f} °C",
                style={"fontSize": "42px", "fontWeight": "bold", "margin": "16px 0"},
            ),
            html.Div(
                f"Last updated: {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')}",
                style={"color": "#64748b", "fontSize": "12px"},
            ),
        ]
    )

    return svg_elements, inspector


if __name__ == "__main__":
    app.run(debug=True, port=8050)