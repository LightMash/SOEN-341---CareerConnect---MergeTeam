"""
Owner: AI Cover Letters (US-15)

Reads and writes the user's Word (.docx) cover letter template, so the
letter the recruiter gets looks exactly like the user's own document (logo,
header, fonts, margins, spacing, links). Only the text of the body
paragraphs changes. No AI and no database code here.

The document BODY is seen as a list of "slots": every paragraph in order,
including the paragraphs inside table cells. Headers, footers and text
boxes are never read or changed (the logo usually lives in the header).

    read_slots(path)              -> [Slot(0, "Jane Doe"), Slot(1, ""), Slot(2, "Dear ..."), ...]
    write_letter(path, {2: "..."}) -> the bytes of a new .docx
    letter_text(slots or texts)   -> the plain-text view of the letter
"""

import copy
import io
from dataclasses import dataclass
from typing import IO

from docx import Document
from docx.document import Document as DocumentObject
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph


class DocxError(Exception):
    """The file isn't a Word document python-docx can open."""


@dataclass
class Slot:
    id: int
    text: str  # a line break inside the paragraph is "\n"
    paragraph: Paragraph


def open_document(source: str | IO[bytes]) -> DocumentObject:
    """Opens a .docx from a path or a file-like object. Raises DocxError for anything else."""
    try:
        return Document(source)
    except Exception as exc:  # python-docx raises several kinds (bad zip, missing parts, bad XML)
        raise DocxError("This file isn't a Word (.docx) document.") from exc


def _paragraphs_in(container) -> list[Paragraph]:
    """Body paragraphs in reading order, going into tables (and tables inside tables)."""
    paragraphs = []
    for item in container.iter_inner_content():
        if isinstance(item, Table):
            for row in item.rows:
                # Merged cells show up once per grid column, so skip repeats.
                seen = set()
                for cell in row.cells:
                    if id(cell._tc) in seen:
                        continue
                    seen.add(id(cell._tc))
                    paragraphs.extend(_paragraphs_in(cell))
        else:
            paragraphs.append(item)
    return paragraphs


def _slots(document: DocumentObject) -> list[Slot]:
    return [Slot(i, p.text, p) for i, p in enumerate(_paragraphs_in(document))]


def read_slots(source: str | IO[bytes]) -> list[Slot]:
    """Every paragraph of the document body, in order. Raises DocxError if it can't be opened."""
    return _slots(open_document(source))


def letter_text(slots_or_texts) -> str:
    """Paragraphs joined by a blank line, empty ones skipped."""
    texts = [s.text if isinstance(s, Slot) else s for s in slots_or_texts]
    return "\n\n".join(t.strip() for t in texts if t and t.strip())


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------
def _has_drawing(run) -> bool:
    """True for a run holding an image (or an old-style picture). Those are never removed."""
    return run.find(qn("w:drawing")) is not None or run.find(qn("w:pict")) is not None


def _first_text_format(p):
    """A copy of the character formatting (rPr) of the first run with text, minus highlighting."""
    for run in p.iter(qn("w:r")):  # includes runs inside hyperlinks
        has_text = any((t.text or "").strip() for t in run.iter(qn("w:t")))
        if not has_text:
            continue
        rpr = run.find(qn("w:rPr"))
        if rpr is None:
            return None
        rpr = copy.deepcopy(rpr)
        # Templates often highlight the parts to fill in. The finished letter shouldn't be.
        for tag in ("w:highlight", "w:shd"):
            for child in rpr.findall(qn(tag)):
                rpr.remove(child)
        return rpr
    return None


def _new_run(text: str, rpr):
    """One run with `text`, where "\n" becomes a line break and "\t" a tab."""
    run = OxmlElement("w:r")
    if rpr is not None:
        run.append(rpr)
    for line_number, line in enumerate(text.split("\n")):
        if line_number > 0:
            run.append(OxmlElement("w:br"))
        for part_number, part in enumerate(line.split("\t")):
            if part_number > 0:
                run.append(OxmlElement("w:tab"))
            if part:
                t = OxmlElement("w:t")
                t.text = part
                # Keep leading/trailing spaces (Word drops them otherwise).
                t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                run.append(t)
    return run


# Kept when a paragraph is emptied: its properties, and bookmark/comment
# markers whose other half may sit in a different paragraph.
_KEEP_TAGS = {qn(tag) for tag in ("w:pPr", "w:bookmarkStart", "w:bookmarkEnd",
                                  "w:commentRangeStart", "w:commentRangeEnd")}


def _clear(p) -> None:
    """Removes the paragraph's content but keeps its properties (pPr) and any images."""
    for child in list(p):
        if child.tag in _KEEP_TAGS:
            continue
        if child.tag == qn("w:r") and _has_drawing(child):
            continue
        p.remove(child)


def _rewrite(p, text: str) -> None:
    rpr = _first_text_format(p)
    _clear(p)
    p.append(_new_run(text, rpr))


def _remove(p) -> None:
    parent = p.getparent()
    if parent is None:
        return
    ppr = p.find(qn("w:pPr"))
    # A section break lives in the pPr of the section's last paragraph:
    # deleting that paragraph would change the page layout, so only empty it.
    has_section = ppr is not None and ppr.find(qn("w:sectPr")) is not None
    # A table cell must keep at least one paragraph.
    last_in_cell = parent.tag == qn("w:tc") and len(parent.findall(qn("w:p"))) == 1
    if has_section or last_in_cell:
        _clear(p)
    else:
        parent.remove(p)


def write_letter(template_path: str, new_texts: dict[int, str]) -> bytes:
    """
    A fresh copy of the template with some body paragraphs changed. For each
    slot id in `new_texts`:
      - the same text as before (ignoring surrounding spaces): left completely
        untouched, so its hyperlinks and mixed formatting survive
      - "": the paragraph is removed
      - anything else: the paragraph keeps its style, alignment and spacing,
        and its text becomes one run formatted like its first run of text
    Headers, footers, sections, styles and images are never touched.
    """
    document = open_document(template_path)
    slots = {slot.id: slot for slot in _slots(document)}  # read everything before changing anything

    for slot_id, new_text in new_texts.items():
        slot = slots.get(slot_id)
        if slot is None:
            continue
        new_text = new_text.replace("\r\n", "\n").strip()
        if new_text == slot.text.strip():
            continue
        if new_text == "":
            _remove(slot.paragraph._p)
        else:
            _rewrite(slot.paragraph._p, new_text)

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
