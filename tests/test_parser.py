import os
import pytest
from app.parser import parse_pdf_manual

PDF_PATH = r"c:\Users\visha\OneDrive\Desktop\surgene\data\ct200_manual.pdf"

@pytest.fixture
def parsed_manual():
    if not os.path.exists(PDF_PATH):
        pytest.skip("ct200_manual.pdf not found in data directory")
    title, sections = parse_pdf_manual(PDF_PATH)
    return title, sections

def test_document_title(parsed_manual):
    title, sections = parsed_manual
    assert "CardioTrack CT-200" in title
    assert len(sections) > 0

def test_hierarchy_gaps(parsed_manual):
    """
    Test that gaps in hierarchy (e.g. 2.1.1.1 immediately following 2.1)
    are resolved correctly, and 2.1.1.1 becomes a child of 2.1.
    """
    title, sections = parsed_manual
    sec_2_1_1_1 = next((s for s in sections if s["section_number"] == "2.1.1.1"), None)
    assert sec_2_1_1_1 is not None, "Section 2.1.1.1 not found"
    assert sec_2_1_1_1["level"] == 4
    assert sec_2_1_1_1["parent_id"] == "2.1", "Parent of 2.1.1.1 should be resolved to 2.1 due to hierarchy gap"

def test_duplicate_headings(parsed_manual):
    """
    Test that duplicate heading titles (e.g., 'Error Codes' in Section 4.2 and Section 7.1)
    are parsed as two distinct nodes with correct parent relationships.
    """
    title, sections = parsed_manual
    error_code_sections = [s for s in sections if s["heading"] == "Error Codes"]
    assert len(error_code_sections) == 2, "Should find exactly two 'Error Codes' headings"
    
    sec_4_2 = next((s for s in error_code_sections if s["section_number"] == "4.2"), None)
    sec_7_1 = next((s for s in error_code_sections if s["section_number"] == "7.1"), None)
    
    assert sec_4_2 is not None
    assert sec_7_1 is not None
    
    assert sec_4_2["parent_id"] == "4", "Parent of 4.2 Error Codes should be Section 4"
    assert sec_7_1["parent_id"] == "7", "Parent of 7.1 Error Codes should be Section 7"

def test_out_of_order_sections(parsed_manual):
    """
    Test that out-of-order section numbers in the manual layout (3.4 appearing before 3.3)
    are parsed as separate level-2 nodes under Section 3, preserving the content.
    """
    title, sections = parsed_manual
    sec_3_3 = next((s for s in sections if s["section_number"] == "3.3"), None)
    sec_3_4 = next((s for s in sections if s["section_number"] == "3.4"), None)
    
    assert sec_3_3 is not None, "Section 3.3 not found"
    assert sec_3_4 is not None, "Section 3.4 not found"
    
    assert sec_3_3["parent_id"] == "3"
    assert sec_3_4["parent_id"] == "3"
    
    # Assert reading order: 3.4 appears before 3.3 in the PDF layout
    assert sec_3_4["node_order"] < sec_3_3["node_order"], "Section 3.4 should appear before 3.3 in reading order"

def test_list_items_not_hijacking_headings(parsed_manual):
    """
    Test that list items in section 3.3 starting with numbers (e.g. '4. Hypertension Stage 2')
    do not hijack level-1 headings, and that Section 4 is correctly mapped to Alarms and Safety Behavior.
    """
    title, sections = parsed_manual
    sec_4 = next((s for s in sections if s["section_number"] == "4"), None)
    assert sec_4 is not None, "Section 4 was not parsed"
    assert sec_4["heading"] == "Alarms and Safety Behavior", "Section 4 heading hijacked by list item!"
    
    # Ensure Section 3.3 body text contains the list items
    sec_3_3 = next((s for s in sections if s["section_number"] == "3.3"), None)
    assert "Hypertension Stage 2" in sec_3_3["body_text"]
    assert "Hypertensive Crisis" in sec_3_3["body_text"]
