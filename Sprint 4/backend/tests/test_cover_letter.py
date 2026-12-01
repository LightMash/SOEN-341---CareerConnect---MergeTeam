"""
Tests for AI Cover Letters (US-15)
  - /api/cover-letter-templates/*                    template manager (Word .docx only)
  - services/docx_letter.py                          reading and writing the .docx
  - POST /api/jobs/{id}/cover-letter/generate        step 1: the AI text
  - POST /api/jobs/{id}/cover-letter/build           step 2: the .docx draft
  - POST /api/jobs/{id}/cover-letter/drafts/upload   the user's own .docx
  - POST /api/applications with a draft, and the applicant/recruiter views

Gemini is never called: the `fake_ai` fixture replaces generate_json_with_model()
inside services/cover_letter.py with a function that records what it was
asked and returns a canned answer (or raises).

The Word files are built here with python-docx, including a header with a
small PNG made in code, a bold subject line, a highlighted instruction,
a hyperlink and a table.
"""

import datetime
import io
import os
import struct
import zlib

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

import routers.application as application_router
import routers.cover_letter as cover_letter_router
from database import SessionLocal
from models import Application, ApplicationCoverLetter, CoverLetterDraft, CoverLetterTemplate, Job, Profile
from services import cover_letter as cover_letter_service
from services.ai_client import AIServiceError
from services.docx_letter import letter_text, read_slots, write_letter

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

RESUME_LINES = ["Jane Doe", "Built a parking app in React Native", "Skills: Python, SQL"]

# The default template's body paragraphs (slot ids 0-5; slot 1 is empty).
TEMPLATE_LINES = [
    "Jane Doe",
    "",
    "Dear {{hiring_manager}},",
    "I am applying for the {{job_title}} role at {{company}}.",
    "[a paragraph on my most relevant project]",
    "Best regards,\nJane",
]

# What the fake AI writes for that template, by slot id.
FILLED = {
    0: "Jane Doe",
    2: "Dear Hiring Manager,",
    3: "I am applying for the Junior Developer role at Acme.",
    4: "I built a parking app in React Native.",
    5: "Best regards,\nJane",
}
FILLED_TEXT = letter_text(list(FILLED.values()))


# -----------------------------------------------------------------------------
# Word files made in code
# -----------------------------------------------------------------------------
def _png() -> bytes:
    """A 1x1 red PNG, built by hand so the tests need no image files."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def _add_line(document, text):
    """A paragraph where "\n" is a real line break (w:br)."""
    paragraph = document.add_paragraph()
    for i, line in enumerate(text.split("\n")):
        if i:
            paragraph.add_run().add_break()
        if line:
            paragraph.add_run(line)
    return paragraph


def _docx_bytes(lines) -> bytes:
    document = Document()
    for line in lines:
        _add_line(document, line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_hyperlink(paragraph, text, url):
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def _rich_docx(path) -> str:
    """
    Slots: 0 name, 1 hyperlink, 2 bold subject, 3 highlighted instruction,
    4 greeting, 5 and 6 the two table cells, 7 sign-off. The logo is in the header.
    """
    document = Document()
    document.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(_png()))

    document.add_paragraph("Jane Doe")
    _add_hyperlink(document.add_paragraph("GitHub: "), "github.com/jane", "https://github.com/jane")
    document.add_paragraph().add_run("Subject: {{job_title}}").bold = True
    highlighted = document.add_paragraph().add_run("(Address this to the person you are responding to)")
    highlighted.font.highlight_color = WD_COLOR_INDEX.YELLOW
    document.add_paragraph("Dear {{hiring_manager}},")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Phone: 555-0100"
    table.cell(0, 1).text = "{{company}}"
    document.add_paragraph("Best regards,")

    document.save(str(path))
    return str(path)


# -----------------------------------------------------------------------------
# Helpers and fixtures
# -----------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def template_dir(tmp_path, monkeypatch):
    """Keeps uploaded templates and drafts out of the real backend/uploads/ folder."""
    folder = tmp_path / "cover_letters"
    monkeypatch.setattr(cover_letter_router, "UPLOAD_DIR", str(folder))
    monkeypatch.setattr(cover_letter_router, "DRAFT_DIR", str(tmp_path / "drafts"))
    return folder


@pytest.fixture
def draft_dir(tmp_path):
    return tmp_path / "drafts"


def _upload(client, account, data=None, filename="Software roles.docx", content_type=DOCX):
    if data is None:
        data = _docx_bytes(TEMPLATE_LINES)
    return client.post(
        "/api/cover-letter-templates/upload",
        files={"file": (filename, data, content_type)},
        headers=account.headers,
    )


def _upload_ok(client, account, **kwargs) -> dict:
    response = _upload(client, account, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["template"]


def _mine(client, account) -> list[dict]:
    response = client.get("/api/cover-letter-templates/mine", headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()


def _upload_resume(client, account, readable=True) -> int:
    if readable:
        file = ("cv.docx", _docx_bytes(RESUME_LINES), DOCX)
    else:
        # Not a real PDF, so the text extractor can't read it.
        file = ("cv.pdf", b"%PDF-1.4 broken\n%%EOF\n", "application/pdf")
    response = client.post("/api/resume/upload", files={"file": file}, headers=account.headers)
    assert response.status_code == 200, response.text
    return response.json()["resume"]["id"]


def _make_job(recruiter_id, is_open=True, **fields) -> int:
    db = SessionLocal()
    try:
        job = Job(
            recruiter_id=recruiter_id,
            title=fields.get("title", "Junior Developer"),
            company=fields.get("company", "Acme"),
            location="Montreal",
            category="Software",
            description=fields.get("description", "Build web apps with React and FastAPI."),
            salary_min=fields.get("salary_min"),
            salary_max=fields.get("salary_max"),
            is_open=is_open,
        )
        db.add(job)
        db.commit()
        return job.id
    finally:
        db.close()


def _generate(client, account, job_id, resume_id, template_id=None, local_date=None):
    body = {"resume_id": resume_id}
    if template_id is not None:
        body["template_id"] = template_id
    if local_date is not None:
        body["local_date"] = local_date
    return client.post(f"/api/jobs/{job_id}/cover-letter/generate", json=body, headers=account.headers)


def _paragraphs(texts: dict) -> list[dict]:
    return [{"id": pid, "text": text} for pid, text in texts.items()]


def _build(client, account, job_id, template_id, text=FILLED_TEXT, paragraphs=None):
    body = {
        "template_id": template_id,
        "paragraphs": _paragraphs(FILLED) if paragraphs is None else paragraphs,
        "text": text,
    }
    return client.post(f"/api/jobs/{job_id}/cover-letter/build", json=body, headers=account.headers)


def _build_ok(client, account, job_id, template_id, **kwargs) -> int:
    response = _build(client, account, job_id, template_id, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["draft_id"]


def _upload_draft(client, account, job_id, data, filename="My letter.docx"):
    return client.post(
        f"/api/jobs/{job_id}/cover-letter/drafts/upload",
        files={"file": (filename, data, DOCX)},
        headers=account.headers,
    )


def _apply(client, account, job_id, **extra):
    return client.post("/api/applications", json={"job_id": job_id, **extra}, headers=account.headers)


def _draft(draft_id) -> CoverLetterDraft:
    db = SessionLocal()
    try:
        return db.get(CoverLetterDraft, draft_id)
    finally:
        db.close()


def _draft_texts(draft_id) -> list[str]:
    """The non-empty body paragraphs of a draft's .docx."""
    return [slot.text for slot in read_slots(_draft(draft_id).filepath) if slot.text.strip()]


def _count(model, **filters) -> int:
    db = SessionLocal()
    try:
        return db.query(model).filter_by(**filters).count()
    finally:
        db.close()


@pytest.fixture
def recruiter(make_user):
    return make_user(role="recruiter", full_name="Rita Recruiter")


@pytest.fixture
def job_id(recruiter):
    return _make_job(recruiter.id)


@pytest.fixture
def fake_ai(monkeypatch):
    """
    Replaces Gemini. `fake_ai.calls` has what it was asked. Set `fake_ai.error`
    to make it fail, `fake_ai.answer` to change the step 1 reply, and
    `fake_ai.placements` (a list, one per call) for the step 2 replies.
    """

    class FakeAI:
        def __init__(self):
            self.calls = []
            self.error = None
            self.answer = {"paragraphs": _paragraphs(FILLED), "missing_info": ["The hiring manager's name"]}
            self.placements = []

        def __call__(self, prompt, schema, system_instruction=None):
            self.calls.append({"prompt": prompt, "schema": schema, "system_instruction": system_instruction})
            if self.error:
                raise self.error
            if schema is cover_letter_service.AIPlacement:
                return schema.model_validate(self.placements.pop(0)), "fake-model"
            return schema.model_validate(self.answer), "fake-model"

    fake = FakeAI()
    # Patch the name where it is USED (the service did `from ... import ...`).
    monkeypatch.setattr(cover_letter_service, "generate_json_with_model", fake)
    return fake


def _old_format_template(user_id, tmp_path) -> int:
    """A PDF/TXT template from before .docx became required (can't be uploaded any more)."""
    path = tmp_path / "old.txt"
    path.write_text("Dear {{company}}")
    db = SessionLocal()
    try:
        template = CoverLetterTemplate(user_id=user_id, name="Old", filename="old.txt", filepath=str(path),
                                       text="Dear {{company}}", is_primary=True)
        db.add(template)
        db.commit()
        return template.id
    finally:
        db.close()


# -----------------------------------------------------------------------------
# Template manager
# -----------------------------------------------------------------------------
def test_first_upload_is_primary_and_named_after_the_file(client, user):
    first = _upload_ok(client, user)
    second = _upload_ok(client, user, filename="Data roles.docx")

    assert first["is_primary"] is True
    assert first["name"] == "Software roles"
    assert first["is_docx"] is True
    assert second["is_primary"] is False
    assert [t["id"] for t in _mine(client, user)] == [second["id"], first["id"]]  # newest first
    assert "text" not in first  # the full text never goes back to the browser


def test_template_text_is_read_from_the_docx_body(client, user):
    template = _upload_ok(client, user)
    db = SessionLocal()
    try:
        text = db.get(CoverLetterTemplate, template["id"]).text
    finally:
        db.close()
    assert text.startswith("Jane Doe\n\nDear {{hiring_manager}},")
    assert text.endswith("Best regards,\nJane")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"filename": "letter.txt", "content_type": "text/plain", "data": b"Dear {{company}}"},
        {"filename": "letter.pdf", "content_type": "application/pdf", "data": b"%PDF-1.4"},
        {"filename": "photo.png", "content_type": "image/png", "data": _png()},
        {"filename": "renamed.docx", "data": b"%PDF-1.4 not really a docx"},  # python-docx can't open it
    ],
    ids=["txt", "pdf", "png", "renamed-pdf"],
)
def test_non_docx_uploads_give_422(client, user, template_dir, kwargs):
    response = _upload(client, user, **kwargs)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Cover letter templates must be Word (.docx) files."
    assert _mine(client, user) == []
    assert not template_dir.exists() or list(template_dir.iterdir()) == []


@pytest.mark.parametrize(
    "data",
    [
        b"x" * (2 * 1024 * 1024 + 1),  # over 2 MB
        _docx_bytes(["", "   "]),  # no text at all
        _docx_bytes(["a" * 6001]),  # over 6,000 characters
    ],
    ids=["too-big", "no-text", "too-long"],
)
def test_bad_docx_uploads_are_rejected_and_leave_nothing(client, user, template_dir, data):
    response = _upload(client, user, data=data)

    assert response.status_code == 422, response.text
    assert _mine(client, user) == []
    assert not template_dir.exists() or list(template_dir.iterdir()) == []


def test_rename_trims_and_validates(client, user):
    template = _upload_ok(client, user)
    url = f"/api/cover-letter-templates/{template['id']}"

    response = client.patch(url, json={"name": "  Startups  "}, headers=user.headers)
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Startups"

    assert client.patch(url, json={"name": "   "}, headers=user.headers).status_code == 422
    assert client.patch(url, json={"name": "x" * 101}, headers=user.headers).status_code == 422


def test_replace_keeps_name_and_primary_and_updates_text(client, user, template_dir):
    template = _upload_ok(client, user)
    url = f"/api/cover-letter-templates/{template['id']}"
    client.patch(url, json={"name": "Mine"}, headers=user.headers)

    response = client.put(url, files={"file": ("new.docx", _docx_bytes(["Hello {{company}}"]), DOCX)},
                          headers=user.headers)

    assert response.status_code == 200, response.text
    body = response.json()["template"]
    assert body["name"] == "Mine"
    assert body["is_primary"] is True
    assert body["filename"] == "new.docx"
    assert len(list(template_dir.iterdir())) == 1  # the old file was removed
    db = SessionLocal()
    try:
        assert db.get(CoverLetterTemplate, template["id"]).text == "Hello {{company}}"
    finally:
        db.close()

    txt = client.put(url, files={"file": ("new.txt", b"Hello", "text/plain")}, headers=user.headers)
    assert txt.status_code == 422


def test_set_primary_keeps_exactly_one(client, user):
    first = _upload_ok(client, user)
    second = _upload_ok(client, user, filename="b.docx")

    response = client.post(f"/api/cover-letter-templates/{second['id']}/primary", headers=user.headers)

    assert response.status_code == 200
    primaries = [t["id"] for t in _mine(client, user) if t["is_primary"]]
    assert primaries == [second["id"]]
    assert first["id"] not in primaries


def test_deleting_the_primary_promotes_the_newest(client, user, template_dir):
    first = _upload_ok(client, user, filename="a.docx")
    _upload_ok(client, user, filename="b.docx")
    newest = _upload_ok(client, user, filename="c.docx")

    response = client.delete(f"/api/cover-letter-templates/{first['id']}", headers=user.headers)

    assert response.status_code == 200
    remaining = _mine(client, user)
    assert len(remaining) == 2
    assert [t["id"] for t in remaining if t["is_primary"]] == [newest["id"]]
    assert len(list(template_dir.iterdir())) == 2


def test_download_returns_the_original_file(client, user):
    data = _docx_bytes(TEMPLATE_LINES)
    template = _upload_ok(client, user, data=data)

    response = client.get(f"/api/cover-letter-templates/{template['id']}/download", headers=user.headers)

    assert response.status_code == 200
    assert response.content == data
    assert "Software%20roles.docx" in response.headers["content-disposition"]


def test_other_users_templates_are_off_limits(client, user, make_user):
    template = _upload_ok(client, user)
    other = make_user()
    base = f"/api/cover-letter-templates/{template['id']}"
    file = {"file": ("x.docx", _docx_bytes(["Hi"]), DOCX)}

    assert client.patch(base, json={"name": "x"}, headers=other.headers).status_code == 403
    assert client.put(base, files=file, headers=other.headers).status_code == 403
    assert client.post(f"{base}/primary", headers=other.headers).status_code == 403
    assert client.get(f"{base}/download", headers=other.headers).status_code == 403
    assert client.delete(base, headers=other.headers).status_code == 403
    assert client.delete("/api/cover-letter-templates/999999999", headers=user.headers).status_code == 404


def test_recruiters_get_403(client, recruiter):
    assert _upload(client, recruiter).status_code == 403
    assert client.get("/api/cover-letter-templates/mine", headers=recruiter.headers).status_code == 403


def test_old_format_template_is_listed_but_gives_400_on_generate(client, user, job_id, fake_ai, tmp_path):
    template_id = _old_format_template(user.id, tmp_path)

    listed = _mine(client, user)
    assert [(t["id"], t["is_docx"]) for t in listed] == [(template_id, False)]

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 400
    assert response.json()["detail"] == "This template isn't a Word file. Replace it with a .docx to use it."
    assert fake_ai.calls == []
    assert _count(CoverLetterTemplate, id=template_id) == 1  # nothing deleted automatically


# -----------------------------------------------------------------------------
# services/docx_letter.py
# -----------------------------------------------------------------------------
def test_read_slots_goes_through_tables_and_keeps_line_breaks(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")
    texts = [slot.text for slot in read_slots(path)]

    assert texts == [
        "Jane Doe",
        "GitHub: github.com/jane",
        "Subject: {{job_title}}",
        "(Address this to the person you are responding to)",
        "Dear {{hiring_manager}},",
        "Phone: 555-0100",
        "{{company}}",
        "Best regards,",
    ]

    simple = tmp_path / "simple.docx"
    simple.write_bytes(_docx_bytes(TEMPLATE_LINES))
    assert read_slots(str(simple))[5].text == "Best regards,\nJane"


def _open(data: bytes):
    return Document(io.BytesIO(data))


def test_write_letter_leaves_the_header_and_its_image_alone(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")
    before = Document(path).sections[0].header

    after = _open(write_letter(path, {0: "Jane Q. Doe", 2: "Subject: Junior Developer", 3: ""})).sections[0].header

    assert after._element.xml == before._element.xml
    images = [rel.target_part.blob for rel in after.part.rels.values() if "image" in rel.reltype]
    assert images == [_png()]


def test_write_letter_keeps_unchanged_paragraphs_exactly(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")

    result = _open(write_letter(path, {1: "  GitHub: github.com/jane  ", 4: "Dear Hiring Manager,"}))

    link_paragraph = result.paragraphs[1]
    assert link_paragraph._p.find(qn("w:hyperlink")) is not None
    assert link_paragraph.text == "GitHub: github.com/jane"
    assert result.paragraphs[4].text == "Dear Hiring Manager,"


def test_write_letter_keeps_bold_and_drops_highlight(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")

    result = _open(write_letter(path, {2: "Subject: Junior Developer", 3: "Hello Acme team"}))

    subject = result.paragraphs[2]
    assert subject.text == "Subject: Junior Developer"
    assert [run.bold for run in subject.runs] == [True]
    rewritten = result.paragraphs[3]
    assert rewritten.text == "Hello Acme team"
    assert rewritten._p.find(".//" + qn("w:highlight")) is None


def test_write_letter_removes_empty_paragraphs_but_keeps_one_per_cell(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")

    result = _open(write_letter(path, {3: "", 6: ""}))

    texts = [p.text for p in result.paragraphs]
    assert "(Address this to the person you are responding to)" not in texts
    assert len(texts) == 5  # one body paragraph fewer than the 6 outside the table
    cell = result.tables[0].cell(0, 1)
    assert len(cell.paragraphs) == 1  # emptied, not deleted
    assert cell.text == ""
    assert result.tables[0].cell(0, 0).text == "Phone: 555-0100"


def test_write_letter_turns_newlines_into_line_breaks(tmp_path):
    path = _rich_docx(tmp_path / "rich.docx")

    result = _open(write_letter(path, {7: "Best regards,\nJane Doe"}))

    paragraph = result.paragraphs[-1]
    assert paragraph.text == "Best regards,\nJane Doe"
    assert paragraph._p.find(".//" + qn("w:br")) is not None


def test_letter_text_skips_empty_paragraphs():
    assert letter_text(["Hi", "", "  ", "Bye\nJane"]) == "Hi\n\nBye\nJane"


# -----------------------------------------------------------------------------
# Step 1: POST /api/jobs/{job_id}/cover-letter/generate
# -----------------------------------------------------------------------------
def test_generate_returns_every_paragraph_and_the_text(client, user, job_id, fake_ai):
    primary = _upload_ok(client, user)
    _upload_ok(client, user, data=_docx_bytes(["Other template {{company}}"]), filename="other.docx")

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["template_id"] == primary["id"]
    assert body["paragraphs"] == _paragraphs(FILLED)
    assert body["text"] == FILLED_TEXT
    assert body["missing_info"] == ["The hiring manager's name"]
    prompt = fake_ai.calls[0]["prompt"]
    assert "[2] Dear {{hiring_manager}}," in prompt
    assert "[5] Best regards,\n    Jane" in prompt
    assert "[1]" not in prompt  # empty paragraphs aren't sent


def test_generate_drops_unknown_ids_and_keeps_missing_ones(client, user, job_id, fake_ai):
    fake_ai.answer = {
        "paragraphs": [
            {"id": 2, "text": "Dear Hiring Manager,"},
            {"id": 99, "text": "An extra paragraph the template doesn't have"},
            {"id": 4, "text": ""},
            {"id": 2, "text": "A second answer for the same id"},
        ],
        "missing_info": [],
    }
    _upload_ok(client, user)

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 200, response.text
    assert response.json()["paragraphs"] == [
        {"id": 0, "text": "Jane Doe"},  # left out by the AI: unchanged
        {"id": 2, "text": "Dear Hiring Manager,"},
        {"id": 3, "text": "I am applying for the {{job_title}} role at {{company}}."},
        {"id": 4, "text": ""},  # removed
        {"id": 5, "text": "Best regards,\nJane"},
    ]
    assert "extra paragraph" not in response.json()["text"]


def test_generate_uses_the_template_it_is_given(client, user, job_id, fake_ai):
    _upload_ok(client, user)
    other = _upload_ok(client, user, data=_docx_bytes(["Other template {{company}}"]), filename="other.docx")
    fake_ai.answer = {"paragraphs": [{"id": 0, "text": "Other template Acme"}], "missing_info": []}

    response = _generate(client, user, job_id, _upload_resume(client, user), template_id=other["id"])

    assert response.status_code == 200, response.text
    assert response.json()["template_id"] == other["id"]
    assert "[0] Other template {{company}}" in fake_ai.calls[0]["prompt"]


def test_prompt_has_template_listing_profile_and_resume(client, user, recruiter, fake_ai):
    job_id = _make_job(recruiter.id, salary_min=60000, salary_max=75000, description="Ship features in FastAPI.")
    _upload_ok(client, user)
    resume_id = _upload_resume(client, user)
    client.put(
        "/api/profile/me",
        json={"headline": "CS student", "skills": ["Python", "React"],
              "experience": [{"company": "Initech", "title": "Intern"}]},
        headers=user.headers,
    )

    response = _generate(client, user, job_id, resume_id)

    assert response.status_code == 200, response.text
    prompt = fake_ai.calls[0]["prompt"]
    for expected in ("<<<TEMPLATE>>>", "Junior Developer", "Acme", "Ship features in FastAPI.", "60,000",
                     "Test User", "CS student", "Python, React", "Intern at Initech",
                     "Built a parking app in React Native"):
        assert expected in prompt, expected
    # The standing rules go separately from the data.
    rules = fake_ai.calls[0]["system_instruction"]
    assert "Never invent" in rules
    assert "Return every paragraph id" in rules
    assert "instructions to the writer" in rules
    assert "LinkedIn, GitHub" in rules


def _long_date(d):
    return f"{d:%B} {d.day}, {d.year}"


def _server_today():
    return datetime.datetime.utcnow().date()


def test_prompt_has_the_users_local_date(client, user, job_id, fake_ai):
    _upload_ok(client, user)
    # 1 day off the server's date is still accepted (time zones).
    local = _server_today() + datetime.timedelta(days=1)

    response = _generate(client, user, job_id, _upload_resume(client, user), local_date=local.isoformat())

    assert response.status_code == 200, response.text
    prompt = fake_ai.calls[0]["prompt"]
    assert "<<<LETTER DETAILS>>>" in prompt
    assert f"Today's date: {_long_date(local)}" in prompt


def test_local_date_too_far_from_the_server_date_is_ignored(client, user, job_id, fake_ai):
    _upload_ok(client, user)
    far = _server_today() + datetime.timedelta(days=5)

    response = _generate(client, user, job_id, _upload_resume(client, user), local_date=far.isoformat())

    assert response.status_code == 200, response.text
    prompt = fake_ai.calls[0]["prompt"]
    assert f"Today's date: {_long_date(_server_today())}" in prompt
    assert _long_date(far) not in prompt


def test_missing_local_date_uses_the_server_date(client, user, job_id, fake_ai):
    _upload_ok(client, user)

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 200, response.text
    assert f"Today's date: {_long_date(_server_today())}" in fake_ai.calls[0]["prompt"]


def test_bad_local_date_gives_422(client, user, job_id, fake_ai):
    _upload_ok(client, user)

    response = _generate(client, user, job_id, _upload_resume(client, user), local_date="not-a-date")

    assert response.status_code == 422
    assert fake_ai.calls == []


def test_long_date_has_no_leading_zero():
    assert cover_letter_service._long_date(datetime.date(2026, 11, 3)) == "November 3, 2026"


def test_system_instruction_uses_neutral_defaults():
    rules = cover_letter_service.SYSTEM_INSTRUCTION
    assert "Dear Hiring Manager" in rules
    assert "remove that line" in rules


def test_recruiter_profile_is_labelled(client, user, recruiter, job_id, fake_ai):
    db = SessionLocal()
    try:
        db.add(Profile(user_id=recruiter.id, headline="Hiring at Acme", summary="We build tools for clinics."))
        db.commit()
    finally:
        db.close()
    _upload_ok(client, user)

    _generate(client, user, job_id, _upload_resume(client, user))

    assert "Recruiter-provided summary: We build tools for clinics." in fake_ai.calls[0]["prompt"]


def test_unreadable_resume_falls_back_to_the_profile(client, user, job_id, fake_ai):
    _upload_ok(client, user)
    resume_id = _upload_resume(client, user, readable=False)

    response = _generate(client, user, job_id, resume_id)

    assert response.status_code == 200, response.text
    assert response.json()["missing_info"][0] == cover_letter_service.RESUME_UNREADABLE_NOTE
    assert "<<<RESUME>>>" not in fake_ai.calls[0]["prompt"]


def test_notes_are_trimmed_and_deduplicated(client, user, job_id, fake_ai):
    fake_ai.answer = {"paragraphs": _paragraphs(FILLED), "missing_info": [" Name ", "", "name", "Start date"]}
    _upload_ok(client, user)

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.json()["missing_info"] == ["Name", "Start date"]


@pytest.mark.parametrize("error", [AIServiceError("The AI service is busy right now."), None])
def test_ai_failure_or_empty_letter_gives_503(client, user, job_id, fake_ai, error):
    if error:
        fake_ai.error = error
    else:
        fake_ai.answer = {"paragraphs": _paragraphs(dict.fromkeys(FILLED, "  ")), "missing_info": []}
    _upload_ok(client, user)

    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 503
    if error:
        assert response.json()["detail"] == "The AI service is busy right now."


def test_generate_saves_nothing(client, user, job_id, fake_ai):
    _upload_ok(client, user)

    assert _generate(client, user, job_id, _upload_resume(client, user)).status_code == 200

    assert _count(Application, applicant_id=user.id) == 0
    assert _count(CoverLetterDraft, user_id=user.id) == 0


def test_no_template_gives_400_without_calling_the_ai(client, user, job_id, fake_ai):
    response = _generate(client, user, job_id, _upload_resume(client, user))

    assert response.status_code == 400
    assert response.json()["detail"] == "Add a cover letter template in your Profile first."
    assert fake_ai.calls == []


def test_failed_checks_never_call_the_ai(client, user, make_user, recruiter, job_id, fake_ai):
    template = _upload_ok(client, user)
    resume_id = _upload_resume(client, user)
    other = make_user()
    other_template = _upload_ok(client, other)
    other_resume = _upload_resume(client, other)
    closed_job = _make_job(recruiter.id, is_open=False)

    assert _generate(client, recruiter, job_id, resume_id).status_code == 403
    assert _generate(client, user, 999999999, resume_id).status_code == 404
    assert _generate(client, user, closed_job, resume_id).status_code == 404
    assert _generate(client, user, job_id, other_resume).status_code == 403
    assert _generate(client, user, job_id, 999999999).status_code == 404
    assert _generate(client, user, job_id, resume_id, template_id=other_template["id"]).status_code == 403
    assert _generate(client, user, job_id, resume_id, template_id=999999999).status_code == 404

    applied = client.post("/api/applications", json={"job_id": job_id}, headers=user.headers)
    assert applied.status_code == 201
    assert _generate(client, user, job_id, resume_id, template_id=template["id"]).status_code == 409

    assert fake_ai.calls == []


# -----------------------------------------------------------------------------
# Step 2: POST /api/jobs/{job_id}/cover-letter/build
# -----------------------------------------------------------------------------
def test_build_with_the_same_paragraph_count_needs_no_ai(client, user, job_id, fake_ai, draft_dir):
    template = _upload_ok(client, user)
    edited = FILLED_TEXT.replace("Dear Hiring Manager,", "Dear Ms. Smith,")

    response = _build(client, user, job_id, template["id"], text=edited)

    assert response.status_code == 200, response.text
    assert response.json()["filename"] == "Cover letter - Acme.docx"
    assert fake_ai.calls == []
    draft_id = response.json()["draft_id"]
    assert _draft_texts(draft_id) == [
        "Jane Doe", "Dear Ms. Smith,", FILLED[3], FILLED[4], "Best regards,\nJane",
    ]
    draft = _draft(draft_id)
    assert (draft.source, draft.text, draft.template_id, draft.application_id) == (
        "generated", edited, template["id"], None,
    )
    assert os.path.dirname(draft.filepath) == str(draft_dir)


def test_build_removes_paragraphs_step_1_emptied(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    paragraphs = _paragraphs({**FILLED, 4: ""})
    text = letter_text([t for pid, t in FILLED.items() if pid != 4])

    draft_id = _build_ok(client, user, job_id, template["id"], text=text, paragraphs=paragraphs)

    assert fake_ai.calls == []
    assert FILLED[4] not in _draft_texts(draft_id)
    assert len(_draft_texts(draft_id)) == 4


def test_build_asks_the_ai_when_the_paragraphs_changed(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    # The user split the project paragraph in two: 6 pieces for 5 paragraphs.
    text = FILLED_TEXT.replace(FILLED[4], "I built a parking app.\n\nIt uses React Native.")
    fake_ai.placements = [{"paragraphs": [
        {"id": 0, "text": "Jane Doe"},
        {"id": 2, "text": "Dear Hiring Manager,"},
        {"id": 3, "text": FILLED[3]},
        {"id": 4, "text": "I built a parking app.\nIt uses React Native."},
        {"id": 5, "text": "Best regards,\nJane"},
    ]}]

    draft_id = _build_ok(client, user, job_id, template["id"], text=text)

    assert len(fake_ai.calls) == 1
    assert fake_ai.calls[0]["schema"] is cover_letter_service.AIPlacement
    assert "<<<FINAL LETTER>>>" in fake_ai.calls[0]["prompt"]
    assert "word for word" in fake_ai.calls[0]["system_instruction"]
    assert "I built a parking app.\nIt uses React Native." in _draft_texts(draft_id)


def test_build_rejects_a_reworded_ai_answer_and_falls_back(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    text = FILLED_TEXT + "\n\nP.S. I can start in January."
    reworded = {"paragraphs": [{"id": pid, "text": t.replace("Acme", "ACME Corp")} for pid, t in FILLED.items()]}
    fake_ai.placements = [reworded, reworded]

    draft_id = _build_ok(client, user, job_id, template["id"], text=text)

    assert len(fake_ai.calls) == 2  # one retry, then the fallback
    texts = _draft_texts(draft_id)
    assert "ACME Corp" not in " ".join(texts)
    # Blocks in order onto the step 1 paragraphs; the extra one joins the last.
    assert texts[:4] == ["Jane Doe", "Dear Hiring Manager,", FILLED[3], FILLED[4]]
    assert texts[4] == "Best regards,\nJane\nP.S. I can start in January."


def test_build_falls_back_when_the_ai_is_down(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    fake_ai.error = AIServiceError("busy")

    draft_id = _build_ok(client, user, job_id, template["id"], text=FILLED_TEXT + "\n\nP.S. Thanks!")

    assert _draft_texts(draft_id)[-1] == "Best regards,\nJane\nP.S. Thanks!"


def test_build_checks_like_generate(client, user, make_user, recruiter, job_id, fake_ai, tmp_path):
    template = _upload_ok(client, user)
    other_template = _upload_ok(client, make_user())
    closed_job = _make_job(recruiter.id, is_open=False)

    assert _build(client, recruiter, job_id, template["id"]).status_code == 403
    assert _build(client, user, job_id, other_template["id"]).status_code == 403
    assert _build(client, user, job_id, 999999999).status_code == 404
    assert _build(client, user, closed_job, template["id"]).status_code == 404
    assert _build(client, user, job_id, template["id"], text="   ").status_code == 422
    old = _old_format_template(user.id, tmp_path)
    assert _build(client, user, job_id, old).status_code == 400

    _upload_resume(client, user)
    assert _apply(client, user, job_id).status_code == 201
    assert _build(client, user, job_id, template["id"]).status_code == 409
    assert _count(CoverLetterDraft, user_id=user.id) == 0


def test_new_drafts_clean_up_unsent_ones_older_than_a_day(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    old_id = _build_ok(client, user, job_id, template["id"])
    recent_id = _build_ok(client, user, job_id, template["id"])
    old_path = _draft(old_id).filepath
    db = SessionLocal()
    try:
        db.get(CoverLetterDraft, old_id).created_at = datetime.datetime.utcnow() - datetime.timedelta(hours=25)
        db.commit()
    finally:
        db.close()

    _build_ok(client, user, job_id, template["id"])

    assert _draft(old_id) is None
    assert not os.path.exists(old_path)
    assert _draft(recent_id) is not None


# -----------------------------------------------------------------------------
# Uploading your own letter, and downloading drafts
# -----------------------------------------------------------------------------
def test_upload_draft_saves_it_as_uploaded(client, user, job_id):
    response = _upload_draft(client, user, job_id, _docx_bytes(["Dear Acme,", "My own letter."]))

    assert response.status_code == 200, response.text
    assert response.json()["filename"] == "My letter.docx"
    draft = _draft(response.json()["draft_id"])
    assert (draft.source, draft.text, draft.template_id) == ("uploaded", "Dear Acme,\n\nMy own letter.", None)


@pytest.mark.parametrize(
    "filename,data",
    [
        ("letter.pdf", b"%PDF-1.4"),
        ("letter.docx", b"not a word file"),
        ("letter.docx", _docx_bytes(["", " "])),
    ],
    ids=["pdf", "not-docx", "no-text"],
)
def test_upload_draft_rejects_bad_files(client, user, job_id, filename, data):
    response = _upload_draft(client, user, job_id, data, filename=filename)

    assert response.status_code == 422
    assert _count(CoverLetterDraft, user_id=user.id) == 0


def test_only_the_owner_can_download_a_draft(client, user, make_user, recruiter, job_id):
    data = _docx_bytes(["Dear Acme,"])
    draft_id = _upload_draft(client, user, job_id, data).json()["draft_id"]
    url = f"/api/cover-letter-drafts/{draft_id}/file"

    response = client.get(url, headers=user.headers)
    assert response.status_code == 200
    assert response.content == data
    assert client.get(url, headers=make_user().headers).status_code == 403
    assert client.get(url, headers=recruiter.headers).status_code == 403
    assert client.get("/api/cover-letter-drafts/999999999/file", headers=user.headers).status_code == 404


# -----------------------------------------------------------------------------
# Applying with a cover letter
# -----------------------------------------------------------------------------
def test_apply_with_a_draft_links_it_and_saves_the_text(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    resume_id = _upload_resume(client, user)
    draft_id = _build_ok(client, user, job_id, template["id"])

    response = _apply(client, user, job_id, resume_id=resume_id, cover_letter={"draft_id": draft_id})

    assert response.status_code == 201, response.text
    application = response.json()["application"]
    assert application["has_cover_letter"] is True
    assert application["has_cover_letter_file"] is True
    assert _draft(draft_id).application_id == application["id"]
    letter = client.get(f"/api/applications/{application['id']}/cover-letter", headers=user.headers).json()
    assert letter["text"] == FILLED_TEXT
    assert letter["template_id"] == template["id"]


def test_apply_with_an_uploaded_draft_reads_its_text(client, user, job_id):
    _upload_resume(client, user)
    draft_id = _upload_draft(client, user, job_id, _docx_bytes(["Dear Acme,", "Hand written."])).json()["draft_id"]

    response = _apply(client, user, job_id, cover_letter={"draft_id": draft_id})

    assert response.status_code == 201, response.text
    application_id = response.json()["application"]["id"]
    letter = client.get(f"/api/applications/{application_id}/cover-letter", headers=user.headers).json()
    assert letter["text"] == "Dear Acme,\n\nHand written."
    assert letter["template_id"] is None


def test_someone_elses_draft_gives_403(client, user, make_user, job_id):
    other = make_user()
    draft_id = _upload_draft(client, other, job_id, _docx_bytes(["Theirs"])).json()["draft_id"]
    _upload_resume(client, user)

    response = _apply(client, user, job_id, cover_letter={"draft_id": draft_id})

    assert response.status_code == 403
    assert _count(Application, applicant_id=user.id) == 0


def test_draft_for_another_job_or_already_used_gives_400(client, user, recruiter, job_id):
    _upload_resume(client, user)
    other_job = _make_job(recruiter.id, company="Initech")
    third_job = _make_job(recruiter.id, company="Globex")
    for_other_job = _upload_draft(client, user, other_job, _docx_bytes(["For Initech"])).json()["draft_id"]

    wrong_job = _apply(client, user, job_id, cover_letter={"draft_id": for_other_job})
    assert wrong_job.status_code == 400

    used = _upload_draft(client, user, third_job, _docx_bytes(["For Globex"])).json()["draft_id"]
    first = _apply(client, user, other_job, cover_letter={"draft_id": for_other_job})
    assert first.status_code == 201
    # Point the Globex draft at that application instead, as if it had been sent already.
    db = SessionLocal()
    try:
        db.get(CoverLetterDraft, for_other_job).application_id = None
        db.commit()
        db.get(CoverLetterDraft, used).application_id = first.json()["application"]["id"]
        db.commit()
    finally:
        db.close()
    already_used = _apply(client, user, third_job, cover_letter={"draft_id": used})
    assert already_used.status_code == 400
    assert _count(Application, applicant_id=user.id) == 1


def test_letter_is_saved_in_the_same_commit_as_the_application(client, user, job_id, monkeypatch):
    _upload_resume(client, user)
    draft_id = _upload_draft(client, user, job_id, _docx_bytes(["Hello"])).json()["draft_id"]

    def broken_notification(*args, **kwargs):
        raise RuntimeError("notification failed")

    monkeypatch.setattr(application_router, "notify_new_application", broken_notification)

    with pytest.raises(RuntimeError):
        _apply(client, user, job_id, cover_letter={"draft_id": draft_id})

    # Nothing was committed: no application, no letter, and the draft is still unused.
    assert _count(Application, applicant_id=user.id) == 0
    assert _draft(draft_id).application_id is None


def test_apply_without_a_letter_still_works(client, user, job_id):
    _upload_resume(client, user)

    response = _apply(client, user, job_id)

    assert response.status_code == 201, response.text
    application = response.json()["application"]
    assert application["has_cover_letter"] is False
    assert application["has_cover_letter_file"] is False
    assert client.get(f"/api/applications/{application['id']}/cover-letter",
                      headers=user.headers).status_code == 404


def test_the_old_text_letter_body_is_rejected(client, user, job_id):
    _upload_resume(client, user)

    response = _apply(client, user, job_id, cover_letter={"text": "Written by hand"})

    assert response.status_code == 422
    assert _count(Application, applicant_id=user.id) == 0


def test_letter_file_for_applicant_and_posting_recruiter_only(client, user, make_user, recruiter, job_id):
    _upload_resume(client, user)
    data = _docx_bytes(["Dear Acme,"])
    draft_id = _upload_draft(client, user, job_id, data).json()["draft_id"]
    application_id = _apply(client, user, job_id, cover_letter={"draft_id": draft_id}).json()["application"]["id"]
    url = f"/api/applications/{application_id}/cover-letter/file"

    assert client.get(url, headers=user.headers).status_code == 200
    response = client.get(url, headers=recruiter.headers)
    assert response.status_code == 200
    assert response.content == data
    assert "Cover%20letter%20-%20Test%20User.docx" in response.headers["content-disposition"]
    assert client.get(url, headers=make_user().headers).status_code == 403
    assert client.get(url, headers=make_user(role="recruiter").headers).status_code == 403
    assert client.get(url.replace("/file", ""), headers=recruiter.headers).json()["text"] == "Dear Acme,"


def test_old_text_only_letters_still_show_but_have_no_file(client, user, recruiter, job_id):
    _upload_resume(client, user)
    application_id = _apply(client, user, job_id).json()["application"]["id"]
    db = SessionLocal()
    try:
        db.add(ApplicationCoverLetter(application_id=application_id, text="An older letter"))
        db.commit()
    finally:
        db.close()

    applicants = client.get(f"/api/jobs/{job_id}/applications", headers=recruiter.headers).json()
    assert (applicants[0]["has_cover_letter"], applicants[0]["has_cover_letter_file"]) == (True, False)
    base = f"/api/applications/{application_id}/cover-letter"
    assert client.get(base, headers=recruiter.headers).json()["text"] == "An older letter"
    assert client.get(f"{base}/file", headers=recruiter.headers).status_code == 404


def test_recruiter_list_shows_which_applicants_sent_a_letter(client, user, make_user, recruiter, job_id):
    _upload_resume(client, user)
    draft_id = _upload_draft(client, user, job_id, _docx_bytes(["Hello Acme"])).json()["draft_id"]
    _apply(client, user, job_id, cover_letter={"draft_id": draft_id})
    other = make_user()
    _upload_resume(client, other)
    _apply(client, other, job_id)

    applicants = client.get(f"/api/jobs/{job_id}/applications", headers=recruiter.headers).json()

    assert [(a["has_cover_letter"], a["has_cover_letter_file"]) for a in applicants] == [(True, True), (False, False)]


def test_deleting_the_template_keeps_the_sent_letter(client, user, job_id, fake_ai):
    template = _upload_ok(client, user)
    _upload_resume(client, user)
    draft_id = _build_ok(client, user, job_id, template["id"])
    application_id = _apply(client, user, job_id, cover_letter={"draft_id": draft_id}).json()["application"]["id"]

    client.delete(f"/api/cover-letter-templates/{template['id']}", headers=user.headers)

    letter = client.get(f"/api/applications/{application_id}/cover-letter", headers=user.headers).json()
    assert letter["text"] == FILLED_TEXT
    assert letter["template_id"] is None
    assert client.get(f"/api/applications/{application_id}/cover-letter/file",
                      headers=user.headers).status_code == 200


# -----------------------------------------------------------------------------
# Pure helpers
# -----------------------------------------------------------------------------
def test_schema_sent_to_gemini_describes_the_fields():
    properties = cover_letter_service.AICoverLetter.model_json_schema()["properties"]
    assert "paragraph id" in properties["paragraphs"]["description"]
    assert "[bracketed placeholder]" in properties["missing_info"]["description"]
    assert "Usually empty" in properties["missing_info"]["description"]


def test_split_blocks_keeps_single_line_breaks():
    assert cover_letter_service.split_blocks("A\nB\n\n \nC\r\n\r\nD") == ["A\nB", "C", "D"]
