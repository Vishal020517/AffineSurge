import os
import shutil
import json
import httpx
import time

URL = "http://127.0.0.1:8000"

def cleanup():
    """Clean up old databases and stores to ensure a clean run."""
    print("Cleaning up old database files and mock NoSQL store...")
    if os.path.exists("./data/cardiotrack.db"):
        try:
            os.remove("./data/cardiotrack.db")
            print("Removed cardiotrack.db")
        except Exception as e:
            print(f"Warning: could not remove database file: {e}")
    if os.path.exists("./data/nosql_store.json"):
        try:
            os.remove("./data/nosql_store.json")
            print("Removed nosql_store.json")
        except Exception as e:
            print(f"Warning: could not remove nosql_store.json: {e}")
    for f in os.listdir("./data"):
        if f.startswith("ct200_manual_v") and f.endswith(".pdf") and f != "ct200_manual_v2.pdf":
            try:
                os.remove(os.path.join("./data", f))
            except Exception:
                pass

def print_banner(title):
    print("\n" + "=" * 60)
    print(f" {title} ")
    print("=" * 60)

def wait_for_server():
    print("Waiting for uvicorn server to start...")
    for _ in range(10):
        try:
            response = httpx.get(f"{URL}/")
            if response.status_code == 200:
                print("Server is up and running!")
                return True
        except Exception:
            pass
        time.sleep(1)
    print("Server failed to respond in time.")
    return False

def main():
    # Note: We run cleanup BEFORE starting uvicorn, so the database file is unlocked
    cleanup()
    
    # Check paths
    pdf_v1 = "./data/ct200_manual.pdf"
    pdf_v2 = "./data/ct200_manual_v2.pdf"
    
    if not os.path.exists(pdf_v1) or not os.path.exists(pdf_v2):
        print("Error: Manual files are missing in ./data/ directory.")
        return

    # Wait for the background uvicorn server
    if not wait_for_server():
        return

    with httpx.Client(timeout=30.0) as client:
        # 1. Ingest Version 1
        print_banner("STEP 1: Ingesting CT-200 Manual Version 1")
        with open(pdf_v1, "rb") as f:
            pdf_v1_data = f.read()
        response = client.post(
            f"{URL}/api/documents/ingest",
            data={"document_name": "CardioTrack CT-200 Manual"},
            files={"file": ("ct200_manual.pdf", pdf_v1_data, "application/pdf")}
        )
        print(f"Status Code: {response.status_code}")
        ingest_v1 = response.json()
        print("Response JSON:")
        print(json.dumps(ingest_v1, indent=2))
        
        version_1_id = ingest_v1["version_id"]

        # 2. Browse Sections
        print_banner("STEP 2: Browsing Top-Level Sections for Version 1")
        response = client.get(f"{URL}/api/browse/sections?version_id={version_1_id}")
        sections_res = response.json()
        print(f"Found {len(sections_res['top_level_sections'])} top-level sections:")
        for s in sections_res["top_level_sections"]:
            print(f"  Section {s['section_number']}: {s['heading']}")

        # 3. Search and select Node for Section 4.2 Error Codes
        print_banner("STEP 3: Searching and Retrieving Section 4.2 (Error Codes)")
        response = client.get(f"{URL}/api/browse/search?query=Error Codes&version_id={version_1_id}")
        search_res = response.json()
        
        # Find the node matching 4.2 Error Codes specifically
        node_4_2 = None
        for item in search_res["results"]:
            if item["section_number"] == "4.2":
                node_4_2 = item
                break
                
        if not node_4_2:
            print("Error: Section 4.2 node not found in search results.")
            return
            
        print(f"Found node ID: {node_4_2['id']}")
        print(f"Heading: {node_4_2['heading']}")
        print("Body text snippet:")
        print("\n".join(node_4_2["body_text"].splitlines()[:5])) # first 5 lines

        # 4. Create Selection (Version-Pinned)
        print_banner("STEP 4: Creating a Named Selection (Pinned to V1)")
        selection_req = {
            "name": "Cuff Error Codes Selection",
            "node_ids": [node_4_2["id"]]
        }
        response = client.post(f"{URL}/api/selections/create", json=selection_req)
        selection_res = response.json()
        print(json.dumps(selection_res, indent=2))
        
        selection_id = selection_res["id"]

        # 5. Generate QA Test Cases
        print_banner("STEP 5: Generating QA Test Cases from Selection")
        # This will check for GEMINI_API_KEY, if missing it will use mock generation
        response = client.post(
            f"{URL}/api/generations/generate",
            json={"selection_id": selection_id, "force_regenerate": True}
        )
        gen_res = response.json()
        print("Generated QA Test Cases:")
        print(json.dumps(gen_res, indent=2))

        # 6. Ingest Version 2
        print_banner("STEP 6: Ingesting CT-200 Manual Version 2 (Modified)")
        with open(pdf_v2, "rb") as f:
            pdf_v2_data = f.read()
        response = client.post(
            f"{URL}/api/documents/ingest",
            data={"document_name": "CardioTrack CT-200 Manual"},
            files={"file": ("ct200_manual_v2.pdf", pdf_v2_data, "application/pdf")}
        )
        print(f"Status Code: {response.status_code}")
        ingest_v2 = response.json()
        print("Response JSON:")
        print(json.dumps(ingest_v2, indent=2))
        
        version_2_id = ingest_v2["version_id"]

        # 7. Compare Differences (Diff)
        print_banner("STEP 7: Checking Differences in Section 4.2 across Versions")
        # Fetch Section 4.2 node ID in Version 2
        response = client.get(f"{URL}/api/browse/search?query=Error Codes&version_id={version_2_id}")
        search_v2_res = response.json()
        
        node_4_2_v2 = None
        for item in search_v2_res["results"]:
            if item["section_number"] == "4.2":
                node_4_2_v2 = item
                break
                
        if not node_4_2_v2:
            print("Error: Section 4.2 node not found in version 2.")
            return
            
        response = client.get(f"{URL}/api/browse/node/{node_4_2_v2['id']}/diff")
        diff_res = response.json()
        print("Diff Summary:")
        print(diff_res["diff_summary"])

        # 8. Retrieve Selection Test Cases & Check Staleness
        print_banner("STEP 8: Retrieving Generated Test Cases and Checking Staleness")
        response = client.get(f"{URL}/api/generations/retrieval?selection_id={selection_id}")
        retrieval_res = response.json()
        print(json.dumps(retrieval_res, indent=2))
        
        # Assert staleness
        generation = retrieval_res["generations"][0]
        print("\n--- FINAL VERIFICATION RESULTS ---")
        print(f"Selection ID: {generation['selection_id']}")
        print(f"Is Stale: {generation['is_stale']}")
        if generation['is_stale']:
            print("Impacted Nodes and their Diffs:")
            for node in generation['impacted_nodes']:
                print(f"  - Node {node['node_id']} (Section {node['section_number']}): {node['heading']}")
                print("    Diff:")
                print(node['diff'])

if __name__ == "__main__":
    main()
