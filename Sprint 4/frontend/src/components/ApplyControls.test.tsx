import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAsync } from "docx-preview";
import ApplyControls from "./ApplyControls";
import type { ApplicationOut, Resume } from "../api";
import { ApiError, listMyResumes, submitApplication } from "../api";
import type { CoverLetterTemplate, GeneratedCoverLetter } from "../coverLetterApi";
import {
  buildCoverLetter,
  generateCoverLetter,
  getDraftFile,
  getTemplatesShared,
  saveFile,
  uploadCoverLetterDraft,
} from "../coverLetterApi";

// Keep the real ApiError (the component checks `instanceof ApiError`) and
// replace only the network calls.
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api")>()),
  listMyResumes: vi.fn(),
  submitApplication: vi.fn(),
}));

vi.mock("../coverLetterApi", () => ({
  getTemplatesShared: vi.fn(),
  generateCoverLetter: vi.fn(),
  buildCoverLetter: vi.fn(),
  uploadCoverLetterDraft: vi.fn(),
  getDraftFile: vi.fn(),
  saveFile: vi.fn(),
}));

// docx-preview needs a real browser layout; here it just writes a marker
// saying which file it was given.
vi.mock("docx-preview", () => ({
  renderAsync: vi.fn(async (blob: Blob, container: HTMLElement) => {
    container.innerHTML = `<section class="docx">Rendered ${await blob.text()}</section>`;
  }),
}));

const mockedResumes = vi.mocked(listMyResumes);
const mockedSubmit = vi.mocked(submitApplication);
const mockedTemplates = vi.mocked(getTemplatesShared);
const mockedGenerate = vi.mocked(generateCoverLetter);
const mockedBuild = vi.mocked(buildCoverLetter);
const mockedUploadDraft = vi.mocked(uploadCoverLetterDraft);
const mockedDraftFile = vi.mocked(getDraftFile);
const mockedSaveFile = vi.mocked(saveFile);
const mockedRender = vi.mocked(renderAsync);

const TOKEN = "test-token";
const JOB = { id: 7, title: "Junior Developer", company: "Acme" };

const RESUME: Resume = { id: 11, user_id: 1, filename: "cv.pdf", uploaded_at: "2026-11-01T10:00:00", is_primary: true };

const TEMPLATES: CoverLetterTemplate[] = [
  { id: 4, name: "Startups", filename: "startups.docx", is_primary: false, uploaded_at: "2026-11-02T10:00:00", is_docx: true },
  { id: 3, name: "Software roles", filename: "software.docx", is_primary: true, uploaded_at: "2026-11-01T10:00:00", is_docx: true },
];

const DRAFT: GeneratedCoverLetter = {
  template_id: 3,
  paragraphs: [
    { id: 0, text: "Dear [hiring manager's name]," },
    { id: 2, text: "I am applying to Acme." },
  ],
  text: "Dear [hiring manager's name],\n\nI am applying to Acme.",
  missing_info: ["The hiring manager's name"],
};

const EDITED = "Dear Ms. Smith,\n\nI am applying to Acme.";

const APPLICATION = { id: 99, job_id: JOB.id } as ApplicationOut;

// jsdom doesn't fully support <dialog> yet, so give it the two methods the
// components use. Enough for the tests: open/close and the "close" event.
beforeAll(() => {
  const proto = HTMLDialogElement.prototype;
  proto.showModal = function showModal(this: HTMLDialogElement) {
    this.setAttribute("open", "");
  };
  proto.close = function close(this: HTMLDialogElement) {
    if (!this.hasAttribute("open")) return;
    this.removeAttribute("open");
    this.dispatchEvent(new Event("close"));
  };
});

beforeEach(() => {
  mockedResumes.mockResolvedValue([RESUME]);
  mockedTemplates.mockResolvedValue(TEMPLATES);
  mockedGenerate.mockResolvedValue(DRAFT);
  mockedBuild.mockResolvedValue({ draft_id: 21, filename: "Cover letter - Acme.docx" });
  mockedDraftFile.mockImplementation(async (draftId: number) => new Blob([`draft ${draftId}`]));
  mockedSubmit.mockResolvedValue({ message: "ok", application: APPLICATION });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

function renderControls() {
  return render(<ApplyControls job={JOB} token={TOKEN} />);
}

async function selectResume() {
  fireEvent.click(screen.getByRole("button", { name: "Select a resume" }));
  fireEvent.click(await screen.findByRole("option", { name: /cv\.pdf/ }));
}

function textDialog() {
  return screen.getByRole("dialog", { name: "Edit your cover letter" });
}

function previewDialog() {
  return screen.getByRole("dialog", { name: "Review your cover letter" });
}

// Apply -> the AI text -> (optionally edit) -> Continue -> the preview.
async function openPreview(text = EDITED) {
  renderControls();
  await screen.findByText("Cover letter: Software roles (primary)");
  await selectResume();
  fireEvent.click(screen.getByRole("button", { name: "Apply" }));
  const first = await waitFor(textDialog);
  fireEvent.change(within(first).getByRole("textbox"), { target: { value: text } });
  fireEvent.click(within(first).getByRole("button", { name: "Continue" }));
  const preview = await waitFor(previewDialog);
  await within(preview).findByText("Rendered draft 21");
  return preview;
}

describe("ApplyControls with cover letters", () => {
  it("uses the primary template by default and says so on the button", async () => {
    renderControls();

    expect(await screen.findByText("Cover letter: Software roles (primary)")).toBeTruthy();
  });

  it("lists every template plus 'No cover letter' in its menu", async () => {
    renderControls();
    fireEvent.click(await screen.findByRole("button", { name: /Cover letter: Software roles/ }));

    const options = screen.getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Startups", "Software rolesPrimary", "No cover letter"]);
  });

  it("writes the letter and shows it for editing first", async () => {
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    const dialog = await waitFor(textDialog);
    expect(mockedGenerate).toHaveBeenCalledWith(JOB.id, RESUME.id, 3, TOKEN);
    expect(within(dialog).getByText("Fill in before sending")).toBeTruthy();
    expect(within(dialog).getByText("The hiring manager's name")).toBeTruthy();
    expect(within(dialog).getByText(/still has \[placeholders\]/)).toBeTruthy();

    const textarea = within(dialog).getByLabelText(/Cover letter \(written with Gemini/);
    fireEvent.change(textarea, { target: { value: EDITED } });
    expect(within(dialog).queryByText(/still has \[placeholders\]/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Continue" })).toBeTruthy();
    expect(mockedSubmit).not.toHaveBeenCalled();
  });

  it("Continue builds the Word file from the edited text and shows the preview", async () => {
    const preview = await openPreview();

    expect(mockedBuild).toHaveBeenCalledWith(JOB.id, 3, DRAFT.paragraphs, EDITED, TOKEN);
    expect(mockedDraftFile).toHaveBeenCalledWith(21, TOKEN);
    expect(mockedRender).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("dialog", { name: "Edit your cover letter" })).toBeNull();
    expect(within(preview).queryByText("Using your uploaded file")).toBeNull();
    expect(mockedSubmit).not.toHaveBeenCalled();
  });

  it("Confirm and send applies with the draft_id", async () => {
    const preview = await openPreview();

    fireEvent.click(within(preview).getByRole("button", { name: "Confirm and send" }));

    await screen.findByText("Application sent to Acme.");
    expect(mockedSubmit).toHaveBeenCalledWith(JOB.id, RESUME.id, TOKEN, { draft_id: 21 });
    expect(screen.getByText("Applied")).toBeTruthy();
    expect(preview.hasAttribute("open")).toBe(false);
  });

  it("the zoom buttons change the scale, between 50% and 200%", async () => {
    const preview = await openPreview();
    const page = within(preview).getByTestId("cover-letter-page");
    const zoomIn = within(preview).getByRole("button", { name: "Zoom in" });
    const zoomOut = within(preview).getByRole("button", { name: "Zoom out" });

    expect(within(preview).getByText("100%")).toBeTruthy();
    expect(page.style.transform).toBe("scale(1)");

    fireEvent.click(zoomIn);
    expect(within(preview).getByText("125%")).toBeTruthy();
    expect(page.style.transform).toBe("scale(1.25)");

    for (let i = 0; i < 6; i++) fireEvent.click(zoomOut);
    expect(within(preview).getByText("50%")).toBeTruthy();
    expect(page.style.transform).toBe("scale(0.5)");
    expect(zoomOut).toHaveProperty("disabled", true);
  });

  it("Download saves the draft as 'Cover letter - {company}.docx'", async () => {
    const preview = await openPreview();

    fireEvent.click(within(preview).getByRole("button", { name: "Download" }));

    expect(mockedSaveFile).toHaveBeenCalledWith(expect.any(Blob), "Cover letter - Acme.docx");
  });

  it("uploading a file swaps the draft that will be sent", async () => {
    mockedUploadDraft.mockResolvedValue({ draft_id: 30, filename: "Mine.docx" });
    const preview = await openPreview();
    const file = new File(["my letter"], "Mine.docx");

    fireEvent.change(within(preview).getByLabelText("Your own cover letter file"), { target: { files: [file] } });

    expect(await within(preview).findByText("Rendered draft 30")).toBeTruthy();
    expect(mockedUploadDraft).toHaveBeenCalledWith(JOB.id, file, TOKEN);
    expect(within(preview).getByText("Using your uploaded file")).toBeTruthy();
    expect(within(preview).queryByRole("button", { name: "Back to text" })).toBeNull();

    fireEvent.click(within(preview).getByRole("button", { name: "Confirm and send" }));
    await screen.findByText("Application sent to Acme.");
    expect(mockedSubmit).toHaveBeenCalledWith(JOB.id, RESUME.id, TOKEN, { draft_id: 30 });
  });

  it("rejects a non-Word upload without calling the server", async () => {
    const preview = await openPreview();

    fireEvent.change(within(preview).getByLabelText("Your own cover letter file"), {
      target: { files: [new File(["x"], "letter.pdf")] },
    });

    expect(within(preview).getByText("Cover letters must be Word (.docx) files.")).toBeTruthy();
    expect(mockedUploadDraft).not.toHaveBeenCalled();
  });

  it("Back to text returns to the first pop-up with the edits kept", async () => {
    const preview = await openPreview();

    fireEvent.click(within(preview).getByRole("button", { name: "Back to text" }));

    const first = await waitFor(textDialog);
    expect(within(first).getByRole("textbox")).toHaveProperty("value", EDITED);
    expect(preview.hasAttribute("open")).toBe(false);
    expect(mockedSubmit).not.toHaveBeenCalled();
  });

  it("Cancel in the preview sends nothing", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const preview = await openPreview();

    fireEvent.click(within(preview).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(preview.hasAttribute("open")).toBe(false));
    expect(mockedSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Apply" })).toBeTruthy();
  });

  it("a failed build keeps the text in the first pop-up to retry", async () => {
    mockedBuild.mockRejectedValueOnce(new ApiError(400, "This template isn't a Word file. Replace it with a .docx to use it."));
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    const first = await waitFor(textDialog);
    fireEvent.change(within(first).getByRole("textbox"), { target: { value: EDITED } });

    fireEvent.click(within(first).getByRole("button", { name: "Continue" }));

    expect(await within(first).findByText(/isn't a Word file/)).toBeTruthy();
    expect(within(first).getByRole("textbox")).toHaveProperty("value", EDITED);
    expect(screen.queryByRole("dialog", { name: "Review your cover letter" })).toBeNull();

    fireEvent.click(within(first).getByRole("button", { name: "Continue" }));
    await waitFor(previewDialog);
    expect(mockedBuild).toHaveBeenCalledTimes(2);
  });

  it("uses the template picked in the menu", async () => {
    renderControls();
    fireEvent.click(await screen.findByRole("button", { name: /Cover letter: Software roles/ }));
    fireEvent.click(screen.getByRole("option", { name: "Startups" }));
    expect(screen.getByText("Cover letter: Startups")).toBeTruthy();
    await selectResume();

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    await waitFor(textDialog);
    expect(mockedGenerate).toHaveBeenCalledWith(JOB.id, RESUME.id, 4, TOKEN);
  });

  it("disables Continue while the letter is blank", async () => {
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    const dialog = await waitFor(textDialog);

    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "   " } });

    expect(within(dialog).getByRole("button", { name: "Continue" })).toHaveProperty("disabled", true);
  });

  it("Cancel sends nothing, and asks first when the letter was edited", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    const dialog = await waitFor(textDialog);

    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: "Edited" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    // The user said "no, keep it": the dialog stays open with their text.
    expect(confirmSpy).toHaveBeenCalledWith("Discard this cover letter?");
    expect(dialog.hasAttribute("open")).toBe(true);

    confirmSpy.mockReturnValue(true);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(dialog.hasAttribute("open")).toBe(false));
    expect(mockedSubmit).not.toHaveBeenCalled();
    expect(mockedBuild).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Apply" })).toBeTruthy();
  });

  it("Cancel without edits closes right away", async () => {
    const confirmSpy = vi.spyOn(window, "confirm");
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    const dialog = await waitFor(textDialog);

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(dialog.hasAttribute("open")).toBe(false));
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(mockedSubmit).not.toHaveBeenCalled();
  });

  it("shows the error with Try again / Apply without cover letter when writing fails", async () => {
    mockedGenerate.mockRejectedValueOnce(new ApiError(503, "The AI service is busy right now."));
    renderControls();
    await screen.findByText("Cover letter: Software roles (primary)");
    await selectResume();

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    expect(await screen.findByText("The AI service is busy right now.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply without cover letter" }));

    const confirm = await waitFor(() => screen.getByRole("dialog", { name: "Confirm application" }));
    fireEvent.click(within(confirm).getByRole("button", { name: "Confirm" }));

    await screen.findByText("Application sent to Acme.");
    expect(mockedSubmit).toHaveBeenCalledWith(JOB.id, RESUME.id, TOKEN, undefined);
  });

  it("with no templates, the button says so and applying works like before", async () => {
    mockedTemplates.mockResolvedValue([]);
    renderControls();

    expect(await screen.findByText("No cover letter template")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /No cover letter template/ }));
    expect(screen.getByText(/Add one in your Profile tab/)).toBeTruthy();

    await selectResume();
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    const confirm = await waitFor(() => screen.getByRole("dialog", { name: "Confirm application" }));
    fireEvent.click(within(confirm).getByRole("button", { name: "Confirm" }));

    await screen.findByText("Application sent to Acme.");
    expect(mockedGenerate).not.toHaveBeenCalled();
    expect(mockedSubmit).toHaveBeenCalledWith(JOB.id, RESUME.id, TOKEN, undefined);
  });

  it("'No cover letter' keeps the old confirm dialog", async () => {
    renderControls();
    fireEvent.click(await screen.findByRole("button", { name: /Cover letter: Software roles/ }));
    fireEvent.click(screen.getByRole("option", { name: "No cover letter" }));
    await selectResume();

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    await waitFor(() => screen.getByRole("dialog", { name: "Confirm application" }));
    expect(mockedGenerate).not.toHaveBeenCalled();
  });

  it("marks older templates in the menu", async () => {
    mockedTemplates.mockResolvedValue([
      { ...TEMPLATES[1], is_docx: false, filename: "software.pdf" },
    ]);
    renderControls();
    fireEvent.click(await screen.findByRole("button", { name: /Cover letter: Software roles/ }));

    expect(screen.getByRole("option", { name: /Software roles/ }).textContent).toContain("Old format");
  });
});
