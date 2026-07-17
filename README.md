# CardioTrack CT-200 Document Hierarchy & QA Generation Pipeline

This backend application parses medical device manuals, constructs versioned hierarchical section trees, manages version diffs, and generates QA test-case ideas from section selections, tracking staleness status across updates.

---

## Prerequisites
- **Python**: version 3.10 or 3.11 recommended.
- **Dependencies**: install using pip (detailed below).
- **Manual Files**: placed under `data/` directory:
  - `data/ct200_manual.pdf` (Version 1)
  - `data/ct200_manual_v2.pdf` (Version 2)

---

## Installation & Setup

1. **Clone or Open project directory**:
   Ensure you are in the project root (where `run_demo_flow.py` and `app/` are located).

2. **Install Python Packages**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables**:
   Create a `.env` file in the root directory (a template is provided in the workspace):
   ```ini
   # SQLite Configuration
   DATABASE_URL=sqlite:///./data/cardiotrack.db

   # MongoDB Configuration (Optional)
   # If commented or left blank, the app automatically falls back to data/nosql_store.json
   # MONGO_URI=mongodb://localhost:27017/tri9t_ai

   # Google Gemini API Key (Required for live LLM generation, starts with AIza...)
   GEMINI_API_KEY=your-gemini-api-key-here
   ```
   *Note: If the `GEMINI_API_KEY` is invalid or missing, the system runs in self-healing mode and returns high-quality mock test cases rather than crashing.*

---

## How to Run

### 1. Start the Live Uvicorn Server
To launch the backend API:
```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```
The interactive Swagger API documentation will be available at: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

### 2. Run the End-to-End Lifecycle Demonstration Flow
To run the automated script demonstrating ingestion, browsing, selections, LLM generation, re-ingestion (v1 -> v2), diffing, and staleness detection:
```bash
python run_demo_flow.py
```
This script acts as the verification runner. It clears previous test database files, hosts client calls to the live server on `http://127.0.0.1:8000`, and prints output summaries at each step.

### 3. Run Parser Unit Tests
To run unit tests verifying table extraction, hierarchy gaps, layout ordering, and list-item filtering:
```bash
python -m pytest tests/test_parser.py
```

---

## Triggering the V1 -> V2 Re-Ingestion Flow

### Automated Trigger (Test Script)
The `run_demo_flow.py` script triggers this automatically:
1. It sends `ct200_manual.pdf` to the `/api/documents/ingest` endpoint which registers it as **Version 1**.
2. It creates a selection pinning the Error Codes node.
3. It sends `ct200_manual_v2.pdf` to the `/api/documents/ingest` endpoint which registers it as **Version 2** of the same document.
4. It compares Section 4.2 across versions and highlights the updated E3 row and new E6 row.
5. It queries the retrieval API for the selection, verifying it is flagged as **Stale** and displays the diff.

### Manual Trigger (cURL)
You can trigger these API calls manually using standard curl commands:

1. **Ingest Version 1**:
   ```bash
   curl -X POST "http://127.0.0.1:8000/api/documents/ingest" \
     -F "document_name=CardioTrack CT-200 Manual" \
     -F "file=@./data/ct200_manual.pdf"
   ```

2. **Create Selection** (use node ID returned by browse/search):
   ```bash
   curl -X POST "http://127.0.0.1:8000/api/selections/create" \
     -H "Content-Type: application/json" \
     -d '{
       "name": "Cuff Overpressure Safety",
       "node_ids": ["doc_1_v1_sec_4.2"]
     }'
   ```

3. **Generate QA Test Cases** (use selection ID returned from step 2):
   ```bash
   curl -X POST "http://127.0.0.1:8000/api/generations/generate" \
     -H "Content-Type: application/json" \
     -d '{
       "selection_id": "your-selection-uuid",
       "force_regenerate": true
     }'
   ```

4. **Ingest Version 2**:
   ```bash
   curl -X POST "http://127.0.0.1:8000/api/documents/ingest" \
     -F "document_name=CardioTrack CT-200 Manual" \
     -F "file=@./data/ct200_manual_v2.pdf"
   ```

5. **Retrieve Test Cases and Staleness**:
   ```bash
   curl "http://127.0.0.1:8000/api/generations/retrieval?selection_id=your-selection-uuid"
   ```
