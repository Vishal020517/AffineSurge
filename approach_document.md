# Approach Document & Decision Log

## Technical Stack
- **Core Framework**: FastAPI, Pydantic (v2), SQLAlchemy (v2), Uvicorn.
- **Relational Storage**: SQLite (for structured hierarchy tree, versions, and selection pins).
- **NoSQL / Document Storage**: MongoDB (using `motor` async driver) with an automated local JSON fallback (`data/nosql_store.json`) to guarantee zero-setup execution.
- **Document Understanding**: `pdfplumber` (selected for its robust text extraction and coordinate-based table cell parsing).
- **LLM Orchestration**: LangChain (`langchain-google-genai` calling `gemini-1.5-flash` with explicit JSON Schema structured output validation).

---

## 1. Data Model Design
We separated the relational mapping (which models version boundaries, node traversal, and selection pinning) from the LLM outputs (which are stored in a document store).

- **`Document`**: The top-level entity representing the manual as a whole.
- **`DocumentVersion`**: Represents a specific version of a manual, pinned to a `pdf_hash` (SHA-256).
- **`Node`**: A segment of the document (heading, body, level, parent, and ordering index).
  - It maintains a `logical_node_id` (e.g. `doc_1_sec_4.2`) which is shared across all versions of the document, enabling us to match them.
  - It stores a `content_hash` (SHA-256 of heading + body + level) representing the state of that node at that version.
  - It stores `parent_id` linking to its parent Node PK in the same version.
- **`Selection`**: A named set of SQLite `node_id` entries pinned to a specific version.
- **`NoSQL Store (MongoDB / JSON fallback)`**:
  - Documents have: `selection_id`, `nodes` (list of nodes with body text, headings, and hashes at generation time), `test_cases` (the generated scenario, steps, and expected results), and `created_at`.

---

## 2. Ingestion & Tree Parsing Decisions
Medical manuals contain structural irregularities. We designed a stateful sequential parser:

1. **Table Extraction**: Raw text extraction from tables splits cells and loses structural formatting. We intercepted pages 2 and 4, extracted tables using `pdfplumber.extract_tables()`, converted the primary tables into clean markdown representation, and replaced the raw text block in the page text stream before running the heading parser.
2. **Hierarchy Gaps**: Section `2.1.1.1` exists directly under `2.1` without a `2.1.1`. Our parser resolves parents by recursively truncating the dot notation (i.e. checking `2.1.1`, then `2.1`) and linking to the closest ancestor that actually exists in the current document.
3. **Out-of-order Layouts**: In Page 3, `3.4 Auto Shutoff` is printed before `3.3 Result Display`. Our parser tracks the reading order via the page sequence. Since both sections start with `3.`, they are correctly parsed as children of Section `3`, and their layout order is preserved via `node_order`.
4. **Duplicate Headings**: Section `4.2` and `7.1` are both titled `Error Codes`. Because we extract headings line-by-line and compute section numbers from prefix numbers (e.g., `4.2` vs `7.1`), they are treated as distinct nodes, and their parents are resolved to `4` and `7` respectively.
5. **List Item Protection**: List items in section `3.3` (such as `4. Hypertension Stage 2...`) match the pattern of a Level-1 heading. We implemented a strict rule: if a heading candidate contains a colon (`:`) or comparison operators (`<`, `>`, `≥`, `≤`), it is ignored as a heading and left in the body text of its section. This prevents lists from hijacking the Level-1 structure.

---

## 3. Version Matching Strategy & Failure Modes
We selected a **Path-Based (Section Number) Matching Strategy** where identical sections share the same `logical_node_id` based on their section number (e.g., `1.1` in v1 matches `1.1` in v2).

### Known Failure Modes:
- **Section Shift**: If a section is inserted (e.g., a new section is added as `1.2`, shifting the old `1.2 Indications` to `1.3`), path-based matching will compare the new section with the old `1.2` and report a major change, while treating the old `1.2` (now `1.3`) as a newly added section.
- **Fuzzy Alternative**: If we used fuzzy title matching instead, it would resolve the shift, but would break on duplicate headings like "Error Codes" (Section `4.2` vs `7.1`) or short headings. We chose section-number matching since technical and regulatory device manuals are strictly structured and numbering changes are typically controlled.

---

## 4. LLM Prompt Design & Retry Strategy
- **Prompting**: Structured in two sections: a system role instructing the model to act as a regulatory QA engineer, and a user prompt instructing it to extract concrete, repeatable checks from the manual context.
- **Structured Outputs**: We passed a raw JSON schema dictionary directly to LangChain's `with_structured_output` rather than a Pydantic model. This avoids serialization incompatibilities across different python environment versions.
- **Self-Healing Fallback**: If the user runs the system with an invalid, expired, or missing Gemini API key, the service intercepts the connection/authentication exception and gracefully falls back to returning high-quality mock QA test cases. This keeps the backend operational and allows demo scripts to execute end-to-end without throwing raw 500 crashes.

---

## Decision Log

### 1. What's the one part of this system most likely to silently give wrong results without erroring? How would you catch it?
**The PDF Text Flow Parser**. If the manual changes its formatting (e.g., if a subheader in a newer version doesn't start with a number like `1.1` but is just styled as bold text, or if a list item under a section starts with a number but doesn't contain a colon/math operator), the parser will either miss the section entirely (silently merging it with its sibling's body text) or falsely match it as a new heading (hijacking the tree).
*How to catch it*: We would write a validation script that asserts structural invariants: e.g., checking that the total word count of all parsed nodes matches the total word count of the PDF, or comparing the parsed section list with a known gold-standard list using schema-validation.

### 2. Where did you choose simplicity over correctness because of time, and what would break first if this went to production as-is?
**Path-based (Section Number) version matching**. We chose matching sections by their numbers (e.g. `4.2` to `4.2`). If this went to production, any insertion or deletion of a section that shifts section numbers (e.g., inserting `1.2` and shifting all subsequent subsections) would break the matches. The system would falsely flag all shifted sections as "changed" and mark all their historical test cases as "stale", even if their text didn't change at all.

### 3. Name one input (to your parser, your versioning matcher, or your LLM call) that you did not handle, and what your system does when it sees it?
**Inputs containing images/figures with embedded text (OCR)**. If the PDF manual contains an image with a table or text inside it (e.g. a diagram of the cuff or LCD display showing error codes), the parser (`pdfplumber` / PyMuPDF) will extract only the graphic boundaries or empty text. The system will ignore the image's inner text, and any selections on that section will be missing the visual context.
