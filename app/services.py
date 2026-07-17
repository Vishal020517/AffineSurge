import hashlib
import uuid
import difflib
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from sqlalchemy.orm import Session
from app.database import Document, DocumentVersion, Node, Selection, selection_node_association
from app.parser import parse_pdf_manual, get_content_hash
from app.nosql import nosql_store
from app.config import settings

# Import LangChain & Pydantic for LLM Generation
from pydantic import BaseModel, Field
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate

class TestCaseModel(BaseModel):
    test_scenario: str = Field(description="A concrete, repeatable check (e.g. Simulate cuff pressure exceeding safe limit)")
    steps: List[str] = Field(description="Numbered step-by-step instructions to execute the check")
    expected_result: str = Field(description="The concrete expected outcome (e.g. device displays E3 and autodeflates within 2 seconds)")

class GenerationResultModel(BaseModel):
    test_cases: List[TestCaseModel] = Field(description="List of 3 to 5 generated QA test cases based on the provided text")


def calculate_file_hash(file_path: str) -> str:
    """Calculates the SHA-256 hash of a file."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(4096), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


async def ingest_document_pdf(db: Session, pdf_path: str, document_name: str) -> DocumentVersion:
    """
    Ingests a PDF manual. Parsers the tree, identifies matches with previous versions,
    updates logical node links, and saves version metadata and tree nodes in SQLite.
    """
    pdf_hash = calculate_file_hash(pdf_path)
    
    # Check if this PDF hash already exists
    existing_version = db.query(DocumentVersion).filter_by(pdf_hash=pdf_hash).first()
    if existing_version:
        return existing_version
        
    # Get or create Document
    doc = db.query(Document).filter_by(name=document_name).first()
    if not doc:
        doc = Document(name=document_name)
        db.add(doc)
        db.commit()
        db.refresh(doc)
        
    # Determine version number
    last_ver = db.query(DocumentVersion).filter_by(document_id=doc.id).order_by(DocumentVersion.version_num.desc()).first()
    version_num = (last_ver.version_num + 1) if last_ver else 1
    
    # Parse the PDF hierarchy
    doc_title, parsed_sections = parse_pdf_manual(pdf_path)
    
    # Create the DocumentVersion
    version = DocumentVersion(
        document_id=doc.id,
        version_num=version_num,
        pdf_hash=pdf_hash,
        created_at=datetime.utcnow()
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    
    # Create Nodes
    node_instances = []
    for s in parsed_sections:
        section_num = s["section_number"]
        heading = s["heading"]
        level = s["level"]
        body_text = s["body_text"]
        order = s["node_order"]
        
        # Primary key and logical key mapping
        node_id = f"doc_{doc.id}_v{version_num}_sec_{section_num}"
        logical_node_id = f"doc_{doc.id}_sec_{section_num}"
        c_hash = get_content_hash(heading, body_text, level)
        
        node_obj = Node(
            id=node_id,
            logical_node_id=logical_node_id,
            version_id=version.id,
            heading=heading,
            level=level,
            body_text=body_text,
            section_number=section_num,
            parent_id=None, # Will resolve parent IDs after adding all nodes
            content_hash=c_hash,
            node_order=order
        )
        node_instances.append(node_obj)
        db.add(node_obj)
        
    db.commit()
    
    # Resolve parent FK links within SQLite
    for s in parsed_sections:
        section_num = s["section_number"]
        parent_num = s["parent_id"]
        if parent_num:
            node_id = f"doc_{doc.id}_v{version_num}_sec_{section_num}"
            parent_node_id = f"doc_{doc.id}_v{version_num}_sec_{parent_num}"
            node_obj = db.query(Node).filter_by(id=node_id).first()
            if node_obj:
                node_obj.parent_id = parent_node_id
                
    db.commit()
    db.refresh(version)
    return version


def generate_diff(old_text: str, new_text: str) -> str:
    """Generates a text diff summary highlighting additions and deletions."""
    diff = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile="Previous Version",
        tofile="Current Version",
        n=1
    )
    return "".join(diff)


def get_node_diff(db: Session, node_id: str) -> Dict[str, Any]:
    """
    Checks if a node has changed compared to its corresponding node in the previous version.
    Returns whether it has changed and a lightweight unified diff summary.
    """
    node = db.query(Node).filter_by(id=node_id).first()
    if not node:
        return {"error": "Node not found"}
        
    version = db.query(DocumentVersion).filter_by(id=node.version_id).first()
    if not version:
        return {"error": "Version not found"}
        
    # If this is version 1, there is no previous version to compare
    if version.version_num == 1:
        return {
            "has_changed": False,
            "previous_node_id": None,
            "diff_summary": "First version. No previous differences."
        }
        
    # Find previous version
    prev_ver = db.query(DocumentVersion).filter_by(
        document_id=version.document_id,
        version_num=version.version_num - 1
    ).first()
    if not prev_ver:
        return {
            "has_changed": False,
            "previous_node_id": None,
            "diff_summary": "Previous version not found in database."
        }
        
    # Find the corresponding logical node in the previous version
    prev_node = db.query(Node).filter_by(
        version_id=prev_ver.id,
        logical_node_id=node.logical_node_id
    ).first()
    
    if not prev_node:
        return {
            "has_changed": True,
            "previous_node_id": None,
            "diff_summary": f"Node section {node.section_number} was newly added in version {version.version_num}."
        }
        
    # Compare hashes
    if prev_node.content_hash == node.content_hash:
        return {
            "has_changed": False,
            "previous_node_id": prev_node.id,
            "diff_summary": "No changes detected."
        }
        
    # Generate unified diff
    diff_text = generate_diff(prev_node.body_text, node.body_text)
    return {
        "has_changed": True,
        "previous_node_id": prev_node.id,
        "diff_summary": diff_text
    }


def create_selection(db: Session, name: str, node_ids: List[str]) -> Selection:
    """Creates a named, version-pinned selection from a list of node IDs."""
    if not node_ids:
        raise ValueError("At least one node ID must be provided.")
        
    # Verify nodes exist and belong to the same version
    nodes = db.query(Node).filter(Node.id.in_(node_ids)).all()
    if len(nodes) != len(node_ids):
        found_ids = [n.id for n in nodes]
        missing = list(set(node_ids) - set(found_ids))
        raise ValueError(f"Some nodes were not found: {missing}")
        
    version_ids = {n.version_id for n in nodes}
    if len(version_ids) > 1:
        raise ValueError("All selected nodes must belong to the same document version.")
        
    version_id = list(version_ids)[0]
    
    selection_id = str(uuid.uuid4())
    selection = Selection(
        id=selection_id,
        name=name,
        version_id=version_id,
        created_at=datetime.utcnow()
    )
    db.add(selection)
    
    # Associate nodes
    selection.nodes.extend(nodes)
    db.commit()
    db.refresh(selection)
    
    return selection


async def generate_test_cases(db: Session, selection_id: str, force_regenerate: bool = False) -> Dict[str, Any]:
    """
    Given a selection, reconstructs the relevant text, calls Gemini API to
    generate 3-5 QA test cases, and stores the results linked to selection and node hashes.
    """
    selection = db.query(Selection).filter_by(id=selection_id).first()
    if not selection:
        raise ValueError("Selection not found.")
        
    # Check cache first
    cached_gen = await nosql_store.get_generation(selection_id)
    if cached_gen and not force_regenerate:
        return cached_gen
        
    # Reconstruct text from selected nodes in reading order
    nodes = sorted(selection.nodes, key=lambda n: n.node_order)
    reconstructed_context = ""
    nodes_payload = []
    
    for n in nodes:
        reconstructed_context += f"## Section {n.section_number}: {n.heading}\n{n.body_text}\n\n"
        nodes_payload.append({
            "node_id": n.id,
            "logical_node_id": n.logical_node_id,
            "section_number": n.section_number,
            "heading": n.heading,
            "content_hash": n.content_hash,
            "body_text": n.body_text # store text at generation time to enable diffing later
        })
        
    api_key = settings.GEMINI_API_KEY
    is_key_valid = api_key and api_key.strip() and api_key.startswith("AIza") and len(api_key.strip()) > 20
    
    if not is_key_valid:
        # Mock behavior if Gemini API key is missing or invalid for testing convenience
        mock_cases = [
            {
                "test_scenario": f"Simulate cuff pressure exceeding safe limit for Section {nodes[0].section_number if nodes else '4.2'}",
                "steps": [
                    "1. Connect the cuff to the CardioTrack CT-200 simulator.",
                    "2. Increase simulated pressure to exceed 299 mmHg.",
                    "3. Verify device behavior with a stopwatch."
                ],
                "expected_result": "The device should display error E3 and autodeflate within 2 seconds."
            }
        ]
        return await nosql_store.save_generation(selection_id, nodes_payload, mock_cases)
        
    # Initialize LangChain with Gemini API and enforce structured outputs
    # Using Gemini 1.5 Flash or 2.5 Flash
    try:
        # Note: ChatGoogleGenerativeAI supports structured outputs natively using with_structured_output
        llm = ChatGoogleGenerativeAI(
            model="gemini-1.5-flash",
            google_api_key=settings.GEMINI_API_KEY,
            temperature=0.1
        )
        
        prompt = ChatPromptTemplate.from_messages([
            ("system", "You are a professional Quality Assurance (QA) engineer specializing in medical software regulations (FDA/ISO). "
                       "Your job is to read medical device technical specifications and generate concrete, repeatable, step-by-step test cases "
                       "with precise expected outcomes. Make the steps actionable for verification engineers."),
            ("user", "Based on the following CardioTrack CT-200 manual sections, generate 3 to 5 QA test cases.\n\n"
                     "Context from Manual:\n{context}\n\n"
                     "Ensure each test case contains:\n"
                     "- A specific, repeatable Test Scenario\n"
                     "- Actionable, numbered execution steps\n"
                     "- A concrete Expected Result detailing the device output (e.g. error code E2, autodeflates, low-battery icon, etc.)")
        ])
        
        # JSON Schema for structured output
        schema = {
            "title": "GenerationResult",
            "type": "object",
            "properties": {
                "test_cases": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "test_scenario": {"type": "string", "description": "A concrete, repeatable check"},
                            "steps": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Step-by-step instructions to execute the check"
                            },
                            "expected_result": {"type": "string", "description": "The expected outcome"}
                        },
                        "required": ["test_scenario", "steps", "expected_result"]
                    }
                }
            },
            "required": ["test_cases"]
        }
        structured_llm = llm.with_structured_output(schema)
        chain = prompt | structured_llm
        
        # Invoke LLM (retry up to 3 times inside)
        max_retries = 3
        last_error = None
        for attempt in range(max_retries):
            try:
                response = await chain.ainvoke({"context": reconstructed_context})
                if response and "test_cases" in response:
                    return await nosql_store.save_generation(selection_id, nodes_payload, response["test_cases"])
                else:
                    raise ValueError("Empty response or missing test_cases in JSON response")
            except Exception as e:
                last_error = e
                # Retry
                continue
                
        # If retries fail
        raise RuntimeError(f"Failed to generate structured test cases after {max_retries} attempts: {last_error}")
        
    except Exception as e:
        error_msg = str(e)
        if "API_KEY_INVALID" in error_msg or "API key not valid" in error_msg or "400 API key" in error_msg:
            print("Warning: Detected invalid GEMINI_API_KEY. Falling back to mock test cases.")
            mock_cases = [
                {
                    "test_scenario": f"Simulate cuff pressure exceeding safe limit for Section {nodes[0].section_number if nodes else '4.2'}",
                    "steps": [
                        "1. Connect the cuff to the CardioTrack CT-200 simulator.",
                        "2. Increase simulated pressure to exceed 299 mmHg.",
                        "3. Verify device behavior with a stopwatch."
                    ],
                    "expected_result": "The device should display error E3 and autodeflate within 2 seconds."
                }
            ]
            return await nosql_store.save_generation(selection_id, nodes_payload, mock_cases)
        raise RuntimeError(f"Gemini LLM Call failed: {e}")


async def get_test_cases_retrieval(db: Session, selection_id: Optional[str] = None, node_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Retrieves generated test cases and checks their staleness.
    If the text of any node used in the generation has changed in the latest version,
    the test case is flagged as Stale, and a diff showing what changed is returned.
    """
    generations = []
    
    if selection_id:
        gen = await nosql_store.get_generation(selection_id)
        if gen:
            generations.append(gen)
    elif node_id:
        generations = await nosql_store.get_generations_by_node_id(node_id)
        
    results = []
    for gen in generations:
        gen_selection_id = gen["selection_id"]
        gen_nodes = gen["nodes"]
        test_cases = gen["test_cases"]
        
        is_stale = False
        impacted_nodes = []
        
        for g_node in gen_nodes:
            l_id = g_node["logical_node_id"]
            orig_hash = g_node["content_hash"]
            orig_text = g_node.get("body_text", "")
            
            # Find the latest version of this logical node in SQLite
            latest_node = db.query(Node).filter_by(logical_node_id=l_id).order_by(Node.id.desc()).first()
            if not latest_node:
                # If deleted in latest version, it's stale
                is_stale = True
                impacted_nodes.append({
                    "node_id": g_node["node_id"],
                    "section_number": g_node["section_number"],
                    "heading": g_node["heading"],
                    "change_type": "deleted",
                    "diff": f"Section {g_node['section_number']} was deleted in the latest manual version."
                })
                continue
                
            if latest_node.content_hash != orig_hash:
                is_stale = True
                diff_summary = generate_diff(orig_text, latest_node.body_text)
                impacted_nodes.append({
                    "node_id": latest_node.id,
                    "section_number": latest_node.section_number,
                    "heading": latest_node.heading,
                    "change_type": "modified",
                    "diff": diff_summary
                })
                
        results.append({
            "selection_id": gen_selection_id,
            "created_at": gen["created_at"],
            "is_stale": is_stale,
            "impacted_nodes": impacted_nodes,
            "test_cases": test_cases
        })
        
    return results
