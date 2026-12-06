"""
Lightweight Flask Web Application for Vehicle Damage & Repair Tracking
on MongoDB Atlas (database `cloud_adb_m1`, collection `vehicle_inspections`).
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from flask import Flask, flash, redirect, render_template, request, url_for
from pymongo import DESCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError, PyMongoError

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / "env" / "atlas-credentials.env"

DATABASE_NAME = "cloud_adb_m1"
COLLECTION_NAME = "vehicle_inspections"
VALID_STATUSES = ("pending", "in_progress", "completed")


def load_mongodb_uri() -> str:
    """
    Load MONGODB_URI from environment variables (cloud deployment) or
    from env/atlas-credentials.env (local execution).
    """
    if ENV_FILE.exists():
        load_dotenv(dotenv_path=ENV_FILE, override=False)

    uri = os.getenv("MONGODB_URI", "").strip()
    if not uri:
        raise ValueError(
            "MONGODB_URI is not set. Define it as an environment variable "
            f"or in {ENV_FILE}."
        )
    return uri


app = Flask(__name__)
# Use FLASK_SECRET_KEY in multi-worker cloud deployments; ephemeral key locally
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(24)

_mongo_client = MongoClient(load_mongodb_uri(), serverSelectionTimeoutMS=10000)


def get_collection() -> Collection:
    """Return the target MongoDB Atlas collection handle."""
    return _mongo_client[DATABASE_NAME][COLLECTION_NAME]


def format_created_at(value: Any) -> str:
    """Format BSON datetime or ISO string into a readable UTC timestamp."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M UTC")
    if isinstance(value, str):
        return value.replace("T", " ").replace("Z", " UTC")
    return "—"


def serialize_inspection(doc: dict[str, Any]) -> dict[str, Any]:
    """Prepare a MongoDB inspection document and total repair cost for Jinja2."""
    damages = doc.get("damages", [])
    total_cost = sum(float(item.get("cost", 0.0)) for item in damages)
    return {
        "id": str(doc["_id"]),
        "inspection_id": doc.get("inspection_id", "—"),
        "vehicle": doc.get("vehicle", {}),
        "workshop": doc.get("workshop", {}),
        "damages": damages,
        "status": doc.get("status", "pending"),
        "created_at": format_created_at(doc.get("created_at")),
        "total_cost": total_cost,
    }


def run_completed_aggregation(collection: Collection) -> list[dict[str, Any]]:
    """
    Aggregate completed inspections by workshop city and damage type:
    $match (status == 'completed') -> $unwind ($damages) -> $group -> $sort.
    """
    pipeline = [
        {"$match": {"status": "completed"}},
        {"$unwind": "$damages"},
        {
            "$group": {
                "_id": {
                    "city": "$workshop.city",
                    "damage_type": "$damages.type",
                },
                "total_cost": {"$sum": "$damages.cost"},
                "avg_cost": {"$avg": "$damages.cost"},
                "count": {"$sum": 1},
            }
        },
        {
            "$sort": {
                "total_cost": -1,
                "_id.city": 1,
                "_id.damage_type": 1,
            }
        },
    ]
    rows = []
    for item in collection.aggregate(pipeline):
        rows.append(
            {
                "city": item["_id"].get("city", "Unknown"),
                "damage_type": item["_id"].get("damage_type", "Unknown"),
                "total_cost": float(item.get("total_cost", 0.0)),
                "avg_cost": float(item.get("avg_cost", 0.0)),
                "count": int(item.get("count", 0)),
            }
        )
    return rows


def build_damages_from_form() -> list[dict[str, Any]]:
    """Extract and validate one or more damage items from the submitted form."""
    parts = request.form.getlist("damage_part[]")
    types = request.form.getlist("damage_type[]")
    severities = request.form.getlist("damage_severity[]")
    costs = request.form.getlist("damage_cost[]")
    statuses = request.form.getlist("damage_status[]")

    damages: list[dict[str, Any]] = []
    for idx, part in enumerate(parts):
        part_clean = part.strip()
        if not part_clean:
            continue
        damage_type = (types[idx] if idx < len(types) else "dent").strip() or "dent"
        severity = (
            severities[idx] if idx < len(severities) else "moderate"
        ).strip() or "moderate"
        raw_cost = (costs[idx] if idx < len(costs) else "0").strip()
        try:
            cost_val = float(raw_cost)
        except ValueError as exc:
            raise ValueError(f"Invalid cost '{raw_cost}' for damage '{part_clean}'.") from exc
        if cost_val < 0:
            raise ValueError(f"Cost cannot be negative for damage '{part_clean}'.")

        dmg_status = (
            statuses[idx] if idx < len(statuses) else "pending"
        ).strip() or "pending"
        if dmg_status not in VALID_STATUSES:
            dmg_status = "pending"

        damages.append(
            {
                "part": part_clean,
                "type": damage_type,
                "severity": severity,
                "cost": round(cost_val, 2),
                "status": dmg_status,
            }
        )

    if not damages:
        raise ValueError("Please provide at least one damage item.")
    return damages


@app.get("/")
def index() -> str:
    """Render dashboard with optional city filter, inspections list, and analytics."""
    start = time.perf_counter()
    selected_city = request.args.get("city", "").strip()
    collection = get_collection()

    try:
        query_filter: dict[str, Any] = (
            {"workshop.city": selected_city} if selected_city else {}
        )
        raw_docs = list(
            collection.find(query_filter).sort("created_at", DESCENDING)
        )
        inspections = [serialize_inspection(doc) for doc in raw_docs]
        cities = sorted(c for c in collection.distinct("workshop.city") if c)
        aggregation_rows = run_completed_aggregation(collection)

        total_portfolio_cost = sum(item["total_cost"] for item in inspections)
        completed_count = sum(
            1 for item in inspections if item["status"] == "completed"
        )
        error_message = None
    except PyMongoError as exc:
        inspections = []
        cities = []
        aggregation_rows = []
        total_portfolio_cost = 0.0
        completed_count = 0
        error_message = f"MongoDB query failed: {exc}"

    elapsed_ms = (time.perf_counter() - start) * 1000.0
    suggested_id = f"INSP-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"

    return render_template(
        "index.html",
        db_name=DATABASE_NAME,
        collection_name=COLLECTION_NAME,
        inspections=inspections,
        cities=cities,
        selected_city=selected_city,
        aggregation_rows=aggregation_rows,
        total_portfolio_cost=total_portfolio_cost,
        completed_count=completed_count,
        elapsed_ms=elapsed_ms,
        valid_statuses=VALID_STATUSES,
        suggested_id=suggested_id,
        error_message=error_message,
    )


@app.post("/add")
def add_inspection():
    """Insert a new vehicle inspection document into MongoDB Atlas."""
    start = time.perf_counter()
    collection = get_collection()
    city_filter = request.form.get("current_city", "").strip()

    try:
        inspection_id = request.form.get("inspection_id", "").strip()
        if not inspection_id:
            raise ValueError("Inspection ID is required.")

        plate = request.form.get("plate", "").strip()
        brand = request.form.get("brand", "").strip()
        model = request.form.get("model", "").strip()
        year_raw = request.form.get("year", "").strip()
        workshop_name = request.form.get("workshop_name", "").strip()
        workshop_city = request.form.get("workshop_city", "").strip()
        status = request.form.get("status", "pending").strip()

        if not all([plate, brand, model, year_raw, workshop_name, workshop_city]):
            raise ValueError("All vehicle and workshop fields are required.")

        year = int(year_raw)
        if year < 1950 or year > 2100:
            raise ValueError("Vehicle year must be between 1950 and 2100.")
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'.")

        damages = build_damages_from_form()

        document = {
            "inspection_id": inspection_id,
            "vehicle": {
                "plate": plate,
                "brand": brand,
                "model": model,
                "year": year,
            },
            "workshop": {
                "name": workshop_name,
                "city": workshop_city,
            },
            "damages": damages,
            "status": status,
            "created_at": datetime.now(timezone.utc),
        }

        collection.insert_one(document)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        flash(
            f"Added inspection {inspection_id} ({len(damages)} damage item(s)) in {elapsed_ms:.2f} ms.",
            "success",
        )
    except DuplicateKeyError:
        flash(
            f"Inspection ID '{request.form.get('inspection_id', '').strip()}' already exists.",
            "error",
        )
    except (ValueError, PyMongoError) as exc:
        flash(f"Could not add inspection: {exc}", "error")

    return redirect(url_for("index", city=city_filter) if city_filter else url_for("index"))


@app.post("/update/<doc_id>")
def update_inspection(doc_id: str):
    """Update an inspection's top-level status by ObjectId."""
    start = time.perf_counter()
    collection = get_collection()
    city_filter = request.form.get("current_city", "").strip()
    new_status = request.form.get("status", "").strip()

    try:
        object_id = ObjectId(doc_id)
        if new_status not in VALID_STATUSES:
            raise ValueError(f"Unsupported status '{new_status}'.")

        res = collection.update_one(
            {"_id": object_id},
            {"$set": {"status": new_status}},
        )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if res.matched_count == 0:
            flash("Inspection document not found.", "error")
        else:
            flash(
                f"Updated inspection status to '{new_status}' in {elapsed_ms:.2f} ms.",
                "success",
            )
    except (InvalidId, ValueError, PyMongoError) as exc:
        flash(f"Could not update inspection: {exc}", "error")

    return redirect(url_for("index", city=city_filter) if city_filter else url_for("index"))


@app.post("/delete/<doc_id>")
def delete_inspection(doc_id: str):
    """Delete an inspection document by ObjectId."""
    start = time.perf_counter()
    collection = get_collection()
    city_filter = request.form.get("current_city", "").strip()

    try:
        object_id = ObjectId(doc_id)
        res = collection.delete_one({"_id": object_id})
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        if res.deleted_count == 0:
            flash("Inspection document not found.", "error")
        else:
            flash(f"Deleted inspection in {elapsed_ms:.2f} ms.", "success")
    except (InvalidId, PyMongoError) as exc:
        flash(f"Could not delete inspection: {exc}", "error")

    return redirect(url_for("index", city=city_filter) if city_filter else url_for("index"))


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host=host, port=port, debug=debug)
