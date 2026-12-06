"""
Vehicle Damage & Repair Tracking on MongoDB Atlas.

Connects to MongoDB Atlas (database `cloud_adb_m1`, collection
`vehicle_inspections`), resets and seeds the collection from
`data/inspections_dataset.json`, ensures an index on `inspection_id`,
and executes reproducible CRUD + aggregation operations with per-step
latency measurements (in milliseconds).
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.errors import PyMongoError

T = TypeVar("T")

# Project paths and target Atlas namespace
BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / "env" / "atlas-credentials.env"
DATASET_FILE = BASE_DIR / "data" / "inspections_dataset.json"

DATABASE_NAME = "cloud_adb_m1"
COLLECTION_NAME = "vehicle_inspections"


def load_mongodb_uri() -> str:
    """Load MONGODB_URI from env/atlas-credentials.env without exposing secrets."""
    if not ENV_FILE.exists():
        raise FileNotFoundError(
            f"Credentials file not found at {ENV_FILE}. "
            "Create it with MONGODB_URI before running this script."
        )

    load_dotenv(dotenv_path=ENV_FILE, override=True)
    uri = os.getenv("MONGODB_URI", "").strip()
    if not uri:
        raise ValueError(f"MONGODB_URI is missing or empty in {ENV_FILE}.")
    return uri


def parse_dataset(path: Path) -> list[dict[str, Any]]:
    """Load inspection JSON documents and convert ISO timestamps to UTC datetimes."""
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found at {path}.")

    with path.open("r", encoding="utf-8") as fh:
        records: list[dict[str, Any]] = json.load(fh)

    for doc in records:
        if isinstance(doc.get("created_at"), str):
            doc["created_at"] = datetime.fromisoformat(
                doc["created_at"].replace("Z", "+00:00")
            )
    return records


def timed_step(
    timings: list[tuple[str, float]],
    step_name: str,
    action: Callable[[], T],
) -> T:
    """Execute a step, record its elapsed time in ms, and print a section header."""
    print(f"\n=== {step_name} ===")
    start = time.perf_counter()
    result = action()
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    timings.append((step_name, elapsed_ms))
    print(f"[Timing] {step_name}: {elapsed_ms:.2f} ms")
    return result


def seed_collection(collection: Collection, dataset_path: Path) -> int:
    """Drop collection, create unique index on inspection_id, and insert dataset."""
    collection.drop()
    index_name = collection.create_index(
        [("inspection_id", ASCENDING)],
        unique=True,
        name="idx_inspection_id",
    )
    documents = parse_dataset(dataset_path)
    insert_res = collection.insert_many(documents)
    inserted_count = len(insert_res.inserted_ids)
    print(f"Created unique index: {index_name}")
    print(f"Loaded {inserted_count} documents into {DATABASE_NAME}.{COLLECTION_NAME}")
    return inserted_count


def op_insert_inspection(collection: Collection) -> str:
    """Operation 1 (Create): Insert a new vehicle damage inspection document."""
    new_doc = {
        "inspection_id": "INSP-2026-011",
        "vehicle": {
            "plate": "09105-124-16",
            "brand": "Volkswagen",
            "model": "Polo",
            "year": 2024,
        },
        "workshop": {
            "name": "Atelier Hydra Auto",
            "city": "Algiers",
        },
        "damages": [
            {
                "part": "rear_bumper",
                "type": "dent",
                "severity": "moderate",
                "cost": 290.0,
                "status": "pending",
            },
            {
                "part": "right_headlight",
                "type": "crack",
                "severity": "minor",
                "cost": 175.0,
                "status": "completed",
            },
        ],
        "status": "pending",
        "created_at": datetime.now(timezone.utc),
    }
    res = collection.insert_one(new_doc)
    print(f"Inserted inspection_id='INSP-2026-011' (_id={res.inserted_id})")
    return new_doc["inspection_id"]


def op_find_high_cost_algiers(collection: Collection) -> list[dict[str, Any]]:
    """Operation 2 (Read): Find Algiers inspections with at least one damage >= 300."""
    query = {
        "workshop.city": "Algiers",
        "damages.cost": {"$gte": 300.0},
    }
    projection = {
        "_id": 0,
        "inspection_id": 1,
        "vehicle.plate": 1,
        "vehicle.brand": 1,
        "vehicle.model": 1,
        "workshop.name": 1,
        "damages": 1,
    }
    docs = list(collection.find(query, projection).sort("inspection_id", ASCENDING))
    print(f"Matched {len(docs)} inspection(s) in Algiers with damage cost >= 300.0:")
    for doc in docs:
        vehicle = doc["vehicle"]
        total_doc_cost = sum(item["cost"] for item in doc["damages"])
        print(
            f"  - {doc['inspection_id']} | {vehicle['brand']} {vehicle['model']} "
            f"({vehicle['plate']}) | Workshop: {doc['workshop']['name']} | "
            f"Damages: {len(doc['damages'])} | Total cost: {total_doc_cost:.2f}"
        )
    return docs


def op_update_inspection(collection: Collection, inspection_id: str) -> None:
    """Operation 3 (Update): Mark the first damage as completed and update its cost."""
    update_res = collection.update_one(
        {"inspection_id": inspection_id, "damages.part": "rear_bumper"},
        {
            "$set": {
                "status": "completed",
                "damages.$.status": "completed",
                "damages.$.cost": 310.0,
            }
        },
    )
    print(
        f"Updated {inspection_id}: matched={update_res.matched_count}, "
        f"modified={update_res.modified_count}"
    )
    updated = collection.find_one(
        {"inspection_id": inspection_id},
        {"_id": 0, "inspection_id": 1, "damages": 1},
    )
    if updated:
        print(f"Updated damages for {inspection_id}: {updated['damages']}")


def op_aggregate_completed_by_city_and_type(
    collection: Collection,
) -> list[dict[str, Any]]:
    """
    Operation 4 (Aggregate): Compute total cost, average cost, and damage count
    grouped by workshop city and damage type for completed damage repairs.
    """
    pipeline = [
        # Pre-filter inspections that contain at least one completed damage
        {"$match": {"damages.status": "completed"}},
        # Flatten the embedded damages array to aggregate individual damage items
        {"$unwind": "$damages"},
        # Keep only completed damage repairs (excludes pending/in_progress items)
        {"$match": {"damages.status": "completed"}},
        # Aggregate repair metrics by city and damage type
        {
            "$group": {
                "_id": {
                    "city": "$workshop.city",
                    "damage_type": "$damages.type",
                },
                "total_repair_cost": {"$sum": "$damages.cost"},
                "avg_repair_cost": {"$avg": "$damages.cost"},
                "damage_count": {"$sum": 1},
            }
        },
        # Sort highest total repair cost first, then city and damage type
        {
            "$sort": {
                "total_repair_cost": -1,
                "_id.city": 1,
                "_id.damage_type": 1,
            }
        },
    ]

    results = list(collection.aggregate(pipeline))
    print(
        f"{'City':<14} {'Damage Type':<13} {'Count':>5} "
        f"{'Total Cost':>12} {'Avg Cost':>12}"
    )
    print("-" * 60)
    for row in results:
        city = row["_id"]["city"]
        damage_type = row["_id"]["damage_type"]
        print(
            f"{city:<14} {damage_type:<13} {row['damage_count']:>5d} "
            f"{row['total_repair_cost']:>12.2f} {row['avg_repair_cost']:>12.2f}"
        )
    return results


def op_delete_inspection(collection: Collection, inspection_id: str) -> None:
    """Operation 5 (Delete): Delete the test inspection and confirm document count."""
    delete_res = collection.delete_one({"inspection_id": inspection_id})
    remaining = collection.count_documents({})
    print(
        f"Deleted {inspection_id}: deleted_count={delete_res.deleted_count}, "
        f"remaining_documents={remaining}"
    )


def print_summary(timings: list[tuple[str, float]]) -> None:
    """Print an execution latency summary table for reporting."""
    print("\n=== Execution Time Summary ===")
    print(f"{'Step':<55} {'Duration (ms)':>14}")
    print("-" * 70)
    total_ms = 0.0
    for name, ms in timings:
        total_ms += ms
        print(f"{name:<55} {ms:>14.2f}")
    print("-" * 70)
    print(f"{'TOTAL':<55} {total_ms:>14.2f}")


def main() -> None:
    """Entry point for MongoDB Atlas Vehicle Damage & Repair Tracking demo."""
    timings: list[tuple[str, float]] = []
    client: MongoClient | None = None

    try:
        mongodb_uri = load_mongodb_uri()
        client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=10000)

        # Verify connectivity to MongoDB Atlas
        timed_step(
            timings,
            "Step 0: Connect & Ping MongoDB Atlas",
            lambda: print("Ping response:", client.admin.command("ping")),
        )

        db = client[DATABASE_NAME]
        collection = db[COLLECTION_NAME]

        # Idempotent reset, index creation, and dataset load
        timed_step(
            timings,
            "Step 1: Reset Collection, Create Index & Seed Dataset",
            lambda: seed_collection(collection, DATASET_FILE),
        )

        # Execute 5 CRUD + Aggregation operations
        created_id = timed_step(
            timings,
            "Op 1 (insert_one): Insert New Inspection INSP-2026-011",
            lambda: op_insert_inspection(collection),
        )

        timed_step(
            timings,
            "Op 2 (find): Query High-Cost Algiers Inspections (>= 300)",
            lambda: op_find_high_cost_algiers(collection),
        )

        timed_step(
            timings,
            "Op 3 (update_one): Complete Damage Repair on INSP-2026-011",
            lambda: op_update_inspection(collection, created_id),
        )

        timed_step(
            timings,
            "Op 4 (aggregate): Completed Repairs by City & Damage Type",
            lambda: op_aggregate_completed_by_city_and_type(collection),
        )

        timed_step(
            timings,
            "Op 5 (delete_one): Remove Temporary Inspection INSP-2026-011",
            lambda: op_delete_inspection(collection, created_id),
        )

        print_summary(timings)

    except (FileNotFoundError, ValueError, PyMongoError) as exc:
        print(f"\n[ERROR] Execution failed: {exc}")
        if "TLSV1_ALERT_INTERNAL_ERROR" in str(exc):
            print(
                "[Hint] MongoDB Atlas rejected the TLS handshake. Check Atlas "
                "'Network Access' (add your current public IP address) and verify "
                "that the cluster is active (not paused)."
            )
        raise SystemExit(1) from exc
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
