#!/usr/bin/env python3
"""
spy-geoint
Developed by SPYDIRBYTE

a GEOINT analyst workspace - upload a photo, pull its EXIF/GPS if any,
run environmental clue extraction through a vision model (bring your own
key), measure a shadow angle to narrow candidate latitudes, get reverse
image search links, log your own reasoning. keeps a human making the
actual location call throughout - nothing here outputs a final answer
on its own.
"""

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, render_template, send_file, g

from modules import exif_extract, vision_analysis, sun_calculator, reverse_image

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "data" / "geoint.db"
UPLOAD_DIR = BASE_DIR / "data" / "uploads"
DB_PATH.parent.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL,
            created_at TEXT,
            image_filename TEXT,
            hypothesis TEXT DEFAULT '',
            last_sun_calc TEXT
        );

        CREATE TABLE IF NOT EXISTS clues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER,
            source TEXT,
            category TEXT,
            detail TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS map_pins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_id INTEGER,
            lat REAL,
            lng REAL,
            note TEXT,
            created_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_clues_case ON clues(case_id);
        CREATE INDEX IF NOT EXISTS idx_pins_case ON map_pins(case_id);
        """
    )
    # last_sun_calc didn't exist on cases before - add it if missing rather
    # than forcing a fresh db on anyone who already has one
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(cases)")}
    if "last_sun_calc" not in existing_cols:
        conn.execute("ALTER TABLE cases ADD COLUMN last_sun_calc TEXT")
    conn.commit()
    conn.close()


def add_clue(db, case_id, source, category, detail):
    db.execute(
        "INSERT INTO clues (case_id, source, category, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (case_id, source, category, detail, datetime.utcnow().isoformat()),
    )


@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# Case management
# ---------------------------------------------------------------------------
@app.route("/api/cases", methods=["GET"])
def api_list_cases():
    db = get_db()
    rows = db.execute("SELECT * FROM cases ORDER BY id DESC").fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/cases", methods=["POST"])
def api_create_case():
    label = (request.json or {}).get("label", "").strip()
    if not label:
        return jsonify({"ok": False, "error": "Case label required."}), 400
    db = get_db()
    cur = db.execute(
        "INSERT INTO cases (label, created_at) VALUES (?, ?)", (label, datetime.utcnow().isoformat())
    )
    db.commit()
    case = db.execute("SELECT * FROM cases WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify({"ok": True, "case": dict(case)})


@app.route("/api/cases/<int:case_id>", methods=["DELETE"])
def api_delete_case(case_id):
    db = get_db()
    case = db.execute("SELECT image_filename FROM cases WHERE id = ?", (case_id,)).fetchone()
    if case and case["image_filename"]:
        image_path = UPLOAD_DIR / case["image_filename"]
        if image_path.exists():
            image_path.unlink()
    db.execute("DELETE FROM clues WHERE case_id = ?", (case_id,))
    db.execute("DELETE FROM cases WHERE id = ?", (case_id,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/cases/<int:case_id>/hypothesis", methods=["POST"])
def api_save_hypothesis(case_id):
    text = (request.json or {}).get("hypothesis", "")
    db = get_db()
    db.execute("UPDATE cases SET hypothesis = ? WHERE id = ?", (text, case_id))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Image upload + EXIF
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/upload", methods=["POST"])
def api_upload_image(case_id):
    if "file" not in request.files or not request.files["file"].filename:
        return jsonify({"ok": False, "error": "No file uploaded."}), 400
    uploaded = request.files["file"]
    ext = uploaded.filename.rsplit(".", 1)[-1].lower() if "." in uploaded.filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"ok": False, "error": f"Unsupported file type. Use: {', '.join(ALLOWED_EXTENSIONS)}"}), 400

    file_bytes = uploaded.read()
    stored_filename = f"case_{case_id}.{ext}"
    with open(UPLOAD_DIR / stored_filename, "wb") as f:
        f.write(file_bytes)

    db = get_db()
    db.execute("UPDATE cases SET image_filename = ? WHERE id = ?", (stored_filename, case_id))

    exif_result = exif_extract.extract_exif(file_bytes)
    if exif_result.get("has_gps"):
        add_clue(db, case_id, "exif", "GPS", f"{exif_result['gps']['lat']}, {exif_result['gps']['lon']}")
    if exif_result.get("camera"):
        add_clue(db, case_id, "exif", "CAMERA", json.dumps(exif_result["camera"]))
    if exif_result.get("timestamp"):
        add_clue(db, case_id, "exif", "TIMESTAMP", exif_result["timestamp"])
    db.commit()

    return jsonify({"ok": True, "exif": exif_result, "filename": stored_filename})


@app.route("/api/cases/<int:case_id>/image")
def api_get_image(case_id):
    db = get_db()
    case = db.execute("SELECT image_filename FROM cases WHERE id = ?", (case_id,)).fetchone()
    if not case or not case["image_filename"]:
        return jsonify({"ok": False, "error": "No image uploaded for this case."}), 404
    return send_file(UPLOAD_DIR / case["image_filename"])


# ---------------------------------------------------------------------------
# Vision-assisted clue extraction
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/vision", methods=["POST"])
def api_run_vision(case_id):
    db = get_db()
    case = db.execute("SELECT image_filename FROM cases WHERE id = ?", (case_id,)).fetchone()
    if not case or not case["image_filename"]:
        return jsonify({"ok": False, "error": "Upload an image to this case first."}), 400

    payload = request.json or {}
    provider = payload.get("provider", "anthropic")
    api_key = payload.get("api_key", "").strip()
    model = payload.get("model", "").strip() or None
    include_hypothesis = bool(payload.get("include_hypothesis"))

    image_path = UPLOAD_DIR / case["image_filename"]
    with open(image_path, "rb") as f:
        file_bytes = f.read()

    result = vision_analysis.analyze_image(
        file_bytes, case["image_filename"], provider, api_key, model=model, include_hypothesis=include_hypothesis
    )
    if result.get("ok"):
        for clue in result["clues"]:
            add_clue(db, case_id, "vision_ai", clue["category"], clue["detail"])
        if result.get("ai_hypothesis"):
            # tagged distinctly from observed clues - this is the model's own
            # inference, not something it directly observed, and the clue
            # log should make that distinction visible, not blend it in
            add_clue(db, case_id, "vision_ai_hypothesis", "AI HYPOTHESIS (unverified)", result["ai_hypothesis"])
        db.commit()

    return jsonify(result)


# ---------------------------------------------------------------------------
# Sun/shadow calculator
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/sun-calc", methods=["POST"])
def api_run_sun_calc(case_id):
    payload = request.json or {}
    try:
        day_of_year = int(payload["day_of_year"])
        elevation_deg = float(payload["elevation_deg"])
        hour_angle_deg = float(payload.get("hour_angle_deg", 0))
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "day_of_year and elevation_deg are required numeric fields."}), 400

    candidates = sun_calculator.candidate_latitudes(elevation_deg, day_of_year, hour_angle_deg)
    declination = sun_calculator.solar_declination(day_of_year)

    db = get_db()
    if candidates:
        add_clue(db, case_id, "sun_calc", "CANDIDATE LATITUDES",
                  f"{candidates} (elevation {elevation_deg}°, day {day_of_year}, hour angle {hour_angle_deg}°)")
        db.execute("UPDATE cases SET last_sun_calc = ? WHERE id = ?",
                   (json.dumps({"candidates": candidates, "declination": round(declination, 2)}), case_id))
        db.commit()

    return jsonify({"ok": True, "candidate_latitudes": candidates, "declination": round(declination, 2)})


# ---------------------------------------------------------------------------
# Map data - pulls together everything the map needs into one call: the
# exact EXIF pin if there is one, the last sun-calc band if there is one,
# and every manually-dropped candidate pin.
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/map-data")
def api_map_data(case_id):
    db = get_db()
    case = db.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    if not case:
        return jsonify({"ok": False, "error": "Case not found."}), 404

    exif_gps = None
    gps_row = db.execute(
        "SELECT detail FROM clues WHERE case_id = ? AND source = 'exif' AND category = 'GPS' ORDER BY id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if gps_row:
        try:
            lat_str, lon_str = gps_row["detail"].split(",")
            exif_gps = {"lat": float(lat_str.strip()), "lon": float(lon_str.strip())}
        except (ValueError, AttributeError):
            pass

    sun_calc = json.loads(case["last_sun_calc"]) if case["last_sun_calc"] else None

    pins = db.execute("SELECT * FROM map_pins WHERE case_id = ? ORDER BY id ASC", (case_id,)).fetchall()

    return jsonify({
        "ok": True,
        "exif_gps": exif_gps,
        "sun_calc": sun_calc,
        "pins": [dict(p) for p in pins],
    })


@app.route("/api/cases/<int:case_id>/pins", methods=["POST"])
def api_add_pin(case_id):
    payload = request.json or {}
    try:
        lat = float(payload["lat"])
        lng = float(payload["lng"])
    except (KeyError, ValueError, TypeError):
        return jsonify({"ok": False, "error": "lat and lng are required."}), 400
    note = payload.get("note", "").strip() or "(no note)"

    db = get_db()
    db.execute(
        "INSERT INTO map_pins (case_id, lat, lng, note, created_at) VALUES (?, ?, ?, ?, ?)",
        (case_id, lat, lng, note, datetime.utcnow().isoformat()),
    )
    add_clue(db, case_id, "map_pin", "CANDIDATE LOCATION", f"{lat:.4f}, {lng:.4f} — {note}")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/cases/<int:case_id>/pins/<int:pin_id>", methods=["DELETE"])
def api_delete_pin(case_id, pin_id):
    db = get_db()
    db.execute("DELETE FROM map_pins WHERE id = ? AND case_id = ?", (pin_id, case_id))
    db.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Reverse image search links
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/reverse-image", methods=["POST"])
def api_reverse_image(case_id):
    image_url = (request.json or {}).get("image_url", "").strip()
    if not image_url:
        return jsonify({"ok": False, "error": "An image URL is required (this only works for images already hosted somewhere public)."}), 400
    links = reverse_image.build_reverse_image_links(image_url)
    return jsonify({"ok": True, "links": links})


# ---------------------------------------------------------------------------
# Clue log
# ---------------------------------------------------------------------------
@app.route("/api/cases/<int:case_id>/clues", methods=["GET"])
def api_list_clues(case_id):
    db = get_db()
    rows = db.execute("SELECT * FROM clues WHERE case_id = ? ORDER BY id ASC", (case_id,)).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/cases/<int:case_id>/clues", methods=["POST"])
def api_add_manual_clue(case_id):
    payload = request.json or {}
    category = payload.get("category", "NOTE").strip() or "NOTE"
    detail = payload.get("detail", "").strip()
    if not detail:
        return jsonify({"ok": False, "error": "Clue detail required."}), 400
    db = get_db()
    add_clue(db, case_id, "manual", category.upper(), detail)
    db.commit()
    return jsonify({"ok": True})


if __name__ == "__main__":
    init_db()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 8060))
    print("=" * 60)
    print(" spy-geoint — starting local dashboard")
    print(f" http://{host}:{port}")
    print("=" * 60)
    app.run(host=host, port=port, debug=os.environ.get("DEBUG", "1") == "1")
else:
    init_db()
