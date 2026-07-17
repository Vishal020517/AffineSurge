import os
import shutil
from typing import List, Optional, Dict, Any
from fastapi import FastAPI, Depends, UploadFile, File, Form, HTTPException, Query, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from app.database import init_db, get_db, Document, DocumentVersion, Node, Selection
from app.services import ingest_document_pdf, get_node_diff, create_selection, generate_test_cases, get_test_cases_retrieval
from pydantic import BaseModel, Field

# Initialize FastAPI App
app = FastAPI(
    title="CardioTrack CT-200 Document Hierarchy & QA Generation API",
    description="Backend API to parse medical device manuals, manage versions, build node trees, and generate QA test cases.",
    version="1.0.0"
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# SQLite database setup on startup
@app.on_event("startup")
def on_startup():
    init_db()

# Pydantic schemas for requests/responses
class SelectionCreateRequest(BaseModel):
    name: str = Field(description="Name of the selection", example="Cuff Safety Limit Check")
    node_ids: List[str] = Field(description="List of SQLite node IDs to pin", example=["doc_1_v1_sec_4.1", "doc_1_v1_sec_4.2"])

class SelectionResponse(BaseModel):
    id: str
    name: str
    version_id: int
    created_at: str
    nodes: List[Dict[str, Any]]

class GenerateRequest(BaseModel):
    selection_id: str = Field(description="ID of the selection to generate test cases for")
    force_regenerate: bool = Field(default=False, description="Set True to bypass cache and call LLM again")

# --- Root endpoint ---
@app.get("/")
def read_root():
    return {
        "message": "Welcome to CardioTrack CT-200 Document API. Refer to /docs for Swagger UI.",
        "status": "active"
    }

# --- 1. Ingestion Endpoint ---
@app.post("/api/documents/ingest")
async def ingest_document(
    document_name: str = Form(..., description="Name of the manual e.g. CardioTrack CT-200 Manual"),
    file: UploadFile = File(...)
):
    """
    Upload and parse the CardioTrack CT-200 PDF manual.
    Correctly extracts paragraphs, tables, lists, and hierarchy.
    """
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
        
    # Save the file temporarily
    os.makedirs("./data", exist_ok=True)
    temp_path = f"./data/temp_{uuid_name(file.filename)}"
    try:
        with open(temp_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
            
        db = next(get_db())
        version = await ingest_document_pdf(db, temp_path, document_name)
        
        # Move temp file to permanent storage
        permanent_path = f"./data/ingested_manual_v{version.version_num}.pdf"
        if os.path.exists(permanent_path):
            os.remove(permanent_path)
        shutil.move(temp_path, permanent_path)
        
        return {
            "message": "Document successfully ingested and parsed.",
            "document_id": version.document_id,
            "version_id": version.id,
            "version_num": version.version_num,
            "pdf_hash": version.pdf_hash,
            "nodes_count": len(version.nodes)
        }
    except Exception as e:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {e}")

def uuid_name(name: str) -> str:
    import uuid
    ext = os.path.splitext(name)[1]
    return f"{uuid.uuid4()}{ext}"

# --- 2. Browse API ---
@app.get("/api/browse/sections")
def get_sections(
    document_id: Optional[int] = Query(None, description="Document ID"),
    version_num: Optional[int] = Query(None, description="Version number of the document"),
    version_id: Optional[int] = Query(None, description="Direct Database Version ID"),
    db: Session = Depends(get_db)
):
    """Lists top-level (Level 1) sections of the document tree."""
    # Find version
    version = None
    if version_id:
        version = db.query(DocumentVersion).filter_by(id=version_id).first()
    else:
        # Default to first document if not specified
        doc = None
        if document_id:
            doc = db.query(Document).filter_by(id=document_id).first()
        else:
            doc = db.query(Document).first()
            
        if not doc:
            raise HTTPException(status_code=404, detail="No documents found in database. Ingest a document first.")
            
        if version_num:
            version = db.query(DocumentVersion).filter_by(document_id=doc.id, version_num=version_num).first()
        else:
            # Default to latest version
            version = db.query(DocumentVersion).filter_by(document_id=doc.id).order_by(DocumentVersion.version_num.desc()).first()
            
    if not version:
        raise HTTPException(status_code=404, detail="Requested version not found.")
        
    # Get level 1 nodes
    nodes = db.query(Node).filter_by(version_id=version.id, level=1).order_by(Node.node_order).all()
    return {
        "document_name": version.document.name,
        "version_num": version.version_num,
        "version_id": version.id,
        "top_level_sections": [n.to_dict() for n in nodes]
    }

@app.get("/api/browse/node/{node_id}")
def get_node_by_id(node_id: str, db: Session = Depends(get_db)):
    """Retrieves a specific node by ID, including its body text, child nodes, and content hash."""
    node = db.query(Node).filter_by(id=node_id).first()
    if not node:
        raise HTTPException(status_code=404, detail="Node not found.")
        
    # Children nodes
    children = db.query(Node).filter_by(parent_id=node.id).order_by(Node.node_order).all()
    
    # Parent details
    parent = None
    if node.parent_id:
        p_node = db.query(Node).filter_by(id=node.parent_id).first()
        if p_node:
            parent = {
                "id": p_node.id,
                "section_number": p_node.section_number,
                "heading": p_node.heading
            }
            
    return {
        "node": node.to_dict(),
        "parent": parent,
        "children": [c.to_dict() for c in children]
    }

@app.get("/api/browse/search")
def search_nodes(
    query: str = Query(..., min_length=1, description="Term to search in headings or body text"),
    version_id: Optional[int] = Query(None, description="Limit search to a specific version ID"),
    db: Session = Depends(get_db)
):
    """Search/filter nodes across headings or body text."""
    q = db.query(Node)
    if version_id:
        q = q.filter_by(version_id=version_id)
        
    # Case insensitive search
    matches = q.filter(
        (Node.heading.ilike(f"%{query}%")) | 
        (Node.body_text.ilike(f"%{query}%"))
    ).order_by(Node.node_order).all()
    
    return {
        "query": query,
        "results_count": len(matches),
        "results": [m.to_dict() for m in matches]
    }

@app.get("/api/browse/node/{node_id}/diff")
def get_node_diff_summary(node_id: str, db: Session = Depends(get_db)):
    """Given a node ID, returns whether it has changed across versions, and if so, a lightweight diff summary."""
    diff_res = get_node_diff(db, node_id)
    if "error" in diff_res:
        raise HTTPException(status_code=404, detail=diff_res["error"])
    return diff_res

# --- 3. Selection API ---
@app.post("/api/selections/create", response_model=SelectionResponse)
def create_new_selection(req: SelectionCreateRequest, db: Session = Depends(get_db)):
    """
    Submits a set of node IDs as a named selection.
    Selections are version-pinned and resolve to the exact text at creation time.
    """
    try:
        selection = create_selection(db, req.name, req.node_ids)
        return {
            "id": selection.id,
            "name": selection.name,
            "version_id": selection.version_id,
            "created_at": selection.created_at.isoformat(),
            "nodes": [n.to_dict() for n in selection.nodes]
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/selections/{selection_id}", response_model=SelectionResponse)
def get_selection_details(selection_id: str, db: Session = Depends(get_db)):
    """Retrieves selection details and the version-pinned nodes associated with it."""
    selection = db.query(Selection).filter_by(id=selection_id).first()
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found.")
    return {
        "id": selection.id,
        "name": selection.name,
        "version_id": selection.version_id,
        "created_at": selection.created_at.isoformat(),
        "nodes": [n.to_dict() for n in selection.nodes]
    }

# --- 4. LLM Generation API ---
@app.post("/api/generations/generate")
async def generate_test_cases_from_selection(req: GenerateRequest, db: Session = Depends(get_db)):
    """
    Generates 3-5 QA test cases from the selected nodes.
    Supports structured output validation, retry loop, caching, and explicit force-regeneration.
    """
    try:
        result = await generate_test_cases(db, req.selection_id, req.force_regenerate)
        return result
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# --- 5. Retrieval & Staleness API ---
@app.get("/api/generations/retrieval")
async def retrieve_test_cases(
    selection_id: Optional[str] = Query(None, description="Retrieve by selection ID"),
    node_id: Optional[str] = Query(None, description="Retrieve by Node ID"),
    db: Session = Depends(get_db)
):
    """
    Fetches generated test cases and checks their staleness.
    If the source text has changed in a subsequent version, returns is_stale=true and a text diff.
    """
    if not selection_id and not node_id:
        raise HTTPException(status_code=400, detail="Must provide either selection_id or node_id.")
        
    try:
        results = await get_test_cases_retrieval(db, selection_id, node_id)
        return {
            "query": {"selection_id": selection_id, "node_id": node_id},
            "generations_count": len(results),
            "generations": results
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
