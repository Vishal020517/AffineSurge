import pdfplumber
import re
import hashlib
from typing import List, Dict, Any, Tuple

def get_content_hash(heading: str, body_text: str, level: int) -> str:
    """Computes a SHA-256 hash of the node's heading, level, and body text."""
    payload = f"{heading.strip()}|{level}|{body_text.strip()}"
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()

def format_table_as_markdown(table: List[List[Any]]) -> str:
    """Formats a list of list representation of a table into a clean markdown table."""
    if not table:
        return ""
    # Filter out empty or None rows
    valid_rows = [row for row in table if any(cell is not None for cell in row)]
    if not valid_rows:
        return ""
    
    # Determine max columns
    max_cols = max(len(row) for row in valid_rows)
    
    padded_rows = []
    for row in valid_rows:
        padded_row = [str(cell or "").replace("\n", " ").strip() for cell in row]
        if len(padded_row) < max_cols:
            padded_row += [""] * (max_cols - len(padded_row))
        padded_rows.append(padded_row)
        
    headers = padded_rows[0]
    md = "| " + " | ".join(headers) + " |\n"
    md += "| " + " | ".join(["---"] * max_cols) + " |\n"
    for row in padded_rows[1:]:
        md += "| " + " | ".join(row) + " |\n"
    return md

def parse_pdf_manual(pdf_path: str) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Parses the CardioTrack CT-200 PDF manual using pdfplumber.
    Reconstructs the hierarchical tree, extracts tables, and resolves parents.
    """
    with pdfplumber.open(pdf_path) as pdf:
        pages = []
        for idx, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            tables = page.extract_tables() or []
            
            # Identify and replace major tables
            if idx == 1:  # Page 2 (0-indexed)
                main_table = next((t for t in tables if t and t[0] and t[0][0] == 'Parameter'), None)
                if main_table:
                    md_table = format_table_as_markdown(main_table)
                    # Replace specifications table in text
                    text = re.sub(
                        r"(2\.1\s+General\s+Specifications\s+)(.*?)(2\.1\.1\.1\s+Battery)",
                        rf"\1\n{md_table}\n\3",
                        text,
                        flags=re.DOTALL
                    )
            elif idx == 3:  # Page 4 (0-indexed)
                main_table = next((t for t in tables if t and t[0] and t[0][0] == 'Code'), None)
                if main_table:
                    md_table = format_table_as_markdown(main_table)
                    # Replace error codes table in text
                    text = re.sub(
                        r"(4\.2\s+Error\s+Codes\s+)(.*?)(4\.3\s+Alarm\s+Thresholds)",
                        rf"\1\n{md_table}\n\3",
                        text,
                        flags=re.DOTALL
                    )
            pages.append(text)
            
    full_text = "\n".join(pages)
    lines = full_text.split("\n")
    
    headings = []
    last_top_level = 0
    
    level1_pat = re.compile(r"^(\d+)\.\s+(.+)$")
    sub_pat = re.compile(r"^(\d+(?:\.\d+)+)\s+(.+)$")
    
    for line_idx, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
            
        m1 = level1_pat.match(line)
        if m1:
            num_str, title = m1.groups()
            # Strict exclusions: ignore list items under 3.3 that contain comparisons or colons
            if ":" in title or "<" in title or ">" in title or "≥" in title or "≤" in title:
                continue
            num = int(num_str)
            if num == last_top_level + 1:
                headings.append({
                    "line_idx": line_idx,
                    "section_number": num_str,
                    "title": title.strip(),
                    "level": 1
                })
                last_top_level = num
                continue
                
        m2 = sub_pat.match(line)
        if m2:
            num_str, title = m2.groups()
            if ":" in title or "<" in title or ">" in title or "≥" in title or "≤" in title:
                continue
            parts = num_str.split(".")
            first_num = int(parts[0])
            # Only accept subheadings if they belong to the current top-level section
            if first_num == last_top_level:
                headings.append({
                    "line_idx": line_idx,
                    "section_number": num_str,
                    "title": title.strip(),
                    "level": len(parts)
                })
                
    # Build sections
    sections = []
    # Extract document title (everything before the first heading)
    title_lines = lines[:headings[0]["line_idx"]] if headings else lines
    doc_title = " ".join([l.strip() for l in title_lines if l.strip()]).strip()
    
    for i in range(len(headings)):
        curr_h = headings[i]
        start_line = curr_h["line_idx"] + 1
        end_line = headings[i+1]["line_idx"] if i + 1 < len(headings) else len(lines)
        
        section_lines = lines[start_line:end_line]
        
        # Format body lines: preserve table rows starting and ending with |, separate list items
        body_parts = []
        for l in section_lines:
            l_str = l.strip()
            if not l_str:
                continue
            if l_str.startswith("|") and l_str.endswith("|"):
                body_parts.append("\n" + l_str)
            else:
                if body_parts and body_parts[-1].startswith("\n|"):
                    body_parts.append("\n" + l_str)
                else:
                    body_parts.append(l_str)
                    
        body_text = ""
        for part in body_parts:
            if part.startswith("\n|") or (body_text and body_text.endswith("\n|")):
                body_text += "\n" + part.strip()
            elif re.match(r"^\d+\.\s+", part):  # list items inside body text
                body_text += "\n" + part
            else:
                if body_text and not body_text.endswith("\n") and not body_text.endswith(" "):
                    body_text += " "
                body_text += part
                
        body_text = body_text.strip()
        
        sections.append({
            "section_number": curr_h["section_number"],
            "heading": curr_h["title"],
            "level": curr_h["level"],
            "body_text": body_text,
            "node_order": i + 1
        })
        
    # Resolve parents for each section based on their section number prefixes
    section_map = {s["section_number"]: s for s in sections}
    for s in sections:
        num_str = s["section_number"]
        parts = num_str.split(".")
        if len(parts) == 1:
            s["parent_id"] = None
        else:
            # Find the closest matching ancestor in the sections list
            parent_id = None
            for p_len in range(len(parts) - 1, 0, -1):
                ancestor_num = ".".join(parts[:p_len])
                if ancestor_num in section_map:
                    parent_id = ancestor_num
                    break
            s["parent_id"] = parent_id
            
    return doc_title, sections
