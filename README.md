# Vehicle Damage & Repair Tracking (MongoDB Atlas)

Reproducible Python CLI + Flask web demo of the **Vehicle Damage & Repair Tracking** document-database use case running on **MongoDB Atlas** (`cloud_adb_m1.vehicle_inspections`).

## Project Structure

- `data/inspections_dataset.json` — Sample vehicle inspection documents (`inspection_id`, `vehicle`, `workshop`, `damages[]`, `status`, `created_at`).
- `env/atlas-credentials.env` — Local credentials file containing `MONGODB_URI` (ignored by Git via `.gitignore`).
- `run_cloud_adb.py` — Idempotent CLI script that resets/seeds the collection, ensures the `idx_inspection_id` unique index, runs 5 CRUD + aggregation operations, and prints step timings (`ms`).
- `app.py` & `templates/index.html` — Lightweight Flask web application for a live demo (list/filter by city, aggregation summary table, add inspection, inline status update, delete).
- `requirements.txt` & `Procfile` — Production dependencies (`gunicorn`) and start command for cloud PaaS deployment (Render, Railway, etc.).

## Setup

1. Install the required Python packages:

   ```bash
   pip install -r requirements.txt
   ```

2. Ensure `env/atlas-credentials.env` defines `MONGODB_URI` (do not commit this file to Git):

   ```env
   MONGODB_URI="mongodb+srv://<username>:<password>@<cluster-url>"
   ```

## Deploying to the Cloud (e.g., Render)

1. Push the `project` folder to a GitHub repository (`.gitignore` already excludes `env/atlas-credentials.env`).
2. Create a new **Web Service** on [Render](https://render.com/) connected to your repository:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT`
3. Under **Environment Variables**, add:
   - `MONGODB_URI` = your Atlas connection string
   - `FLASK_SECRET_KEY` = a random secret string
4. In **MongoDB Atlas → Security → Network Access**, allow `0.0.0.0/0` (or your cloud provider's outbound IPs) so the cloud server can reach Atlas.

## Running the Live Flask Web Demo

Start the Flask server:

```bash
python app.py
```

Then open **http://127.0.0.1:5000** in your browser to:
- View database/collection metadata and live query/render latency (`ms`).
- Inspect the `completed` repairs aggregation table by city and damage type.
- Filter inspections by `workshop.city`, insert new inspections, update inspection `status` inline, and delete records.

## Running the CLI Benchmark Script

```bash
python run_cloud_adb.py
```

Every run drops `cloud_adb_m1.vehicle_inspections`, recreates `idx_inspection_id`, reloads the 10 documents from `data/inspections_dataset.json`, runs 5 operations (`insert_one`, `find`, `update_one`, `aggregate`, `delete_one`), and prints per-step execution times in milliseconds.

## Verifying Documents in MongoDB Atlas

1. Log in to **MongoDB Atlas** and open your cluster.
2. Click **Browse Collections** (or connect via **MongoDB Compass** using your `MONGODB_URI`).
3. Navigate to database **`cloud_adb_m1`** → collection **`vehicle_inspections`**.
4. Confirm the stored documents and verify the **`idx_inspection_id`** unique index under the **Indexes** tab.
