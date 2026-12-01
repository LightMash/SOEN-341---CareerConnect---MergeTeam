import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CoverLetterTemplateManager from "./CoverLetterTemplateManager";
import type { CoverLetterTemplate } from "../coverLetterApi";
import { listMyTemplates, renameTemplate, uploadTemplate } from "../coverLetterApi";

// Only the network calls are replaced; the component itself runs for real.
vi.mock("../coverLetterApi", () => ({
  listMyTemplates: vi.fn(),
  uploadTemplate: vi.fn(),
  replaceTemplate: vi.fn(),
  renameTemplate: vi.fn(),
  setPrimaryTemplate: vi.fn(),
  deleteTemplate: vi.fn(),
  downloadTemplate: vi.fn(),
}));

const mockedList = vi.mocked(listMyTemplates);
const mockedUpload = vi.mocked(uploadTemplate);
const mockedRename = vi.mocked(renameTemplate);

const TOKEN = "test-token";

function template(id: number, name: string, isPrimary = false, isDocx = true): CoverLetterTemplate {
  return {
    id,
    name,
    filename: isDocx ? `${name}.docx` : `${name}.txt`,
    is_primary: isPrimary,
    uploaded_at: "2026-11-20T10:00:00",
    is_docx: isDocx,
  };
}

const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

function pickFile(file: File) {
  fireEvent.change(screen.getByLabelText("Cover letter template file"), { target: { files: [file] } });
}

beforeEach(() => {
  mockedList.mockResolvedValue([template(2, "Startups"), template(1, "Software roles", true)]);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("CoverLetterTemplateManager", () => {
  it("lists the templates with a Primary badge on the primary one", async () => {
    render(<CoverLetterTemplateManager token={TOKEN} />);

    const primaryCard = (await screen.findByText("Software roles")).closest("li")!;
    const otherCard = screen.getByText("Startups").closest("li")!;

    expect(primaryCard.textContent).toContain("Primary");
    expect(otherCard.textContent).not.toContain("Primary");
    // The primary card doesn't need a "Set primary" button.
    expect(primaryCard.textContent).not.toContain("Set primary");
    expect(otherCard.textContent).toContain("Set primary");
    expect(screen.getByText(/Use placeholders like \{\{company\}\}/)).toBeTruthy();
  });

  it("uploads a template and shows it first", async () => {
    mockedUpload.mockResolvedValue({ message: "ok", template: template(3, "Research") });
    render(<CoverLetterTemplateManager token={TOKEN} />);
    await screen.findByText("Startups");

    const file = new File(["Dear {{company}}"], "Research.docx", { type: DOCX });
    pickFile(file);

    expect(await screen.findByText("Research")).toBeTruthy();
    expect(mockedUpload).toHaveBeenCalledWith(file, TOKEN);
    const names = screen.getAllByRole("listitem").map((li) => li.querySelector(".cc-card-name")?.textContent);
    expect(names[0]).toBe("Research");
  });

  it.each(["photo.png", "letter.pdf", "letter.txt"])("rejects %s without calling the server", async (name) => {
    render(<CoverLetterTemplateManager token={TOKEN} />);
    await screen.findByText("Startups");

    pickFile(new File(["x"], name));

    expect((await screen.findByRole("alert")).textContent).toBe("Cover letter templates must be Word (.docx) files.");
    expect(mockedUpload).not.toHaveBeenCalled();
  });

  it("only offers .docx in the file picker and says so", async () => {
    render(<CoverLetterTemplateManager token={TOKEN} />);
    await screen.findByText("Startups");

    expect(screen.getByLabelText("Cover letter template file").getAttribute("accept")).toBe(".docx");
    expect(screen.getByText(/Word \(\.docx\) only/)).toBeTruthy();
  });

  it("labels older PDF/TXT templates as an old format", async () => {
    mockedList.mockResolvedValue([template(5, "From last year", true, false), template(2, "Startups")]);
    render(<CoverLetterTemplateManager token={TOKEN} />);

    const oldCard = (await screen.findByText("From last year")).closest("li")!;
    const newCard = screen.getByText("Startups").closest("li")!;

    expect(oldCard.textContent).toContain("Old format: replace with a .docx");
    expect(newCard.textContent).not.toContain("Old format");
  });

  it("rejects files over 2 MB without calling the server", async () => {
    render(<CoverLetterTemplateManager token={TOKEN} />);
    await screen.findByText("Startups");

    pickFile(new File([new Uint8Array(2 * 1024 * 1024 + 1)], "big.docx", { type: DOCX }));

    expect((await screen.findByRole("alert")).textContent).toContain("over 2 MB");
    expect(mockedUpload).not.toHaveBeenCalled();
  });

  it("renames inline: Enter saves the trimmed name", async () => {
    mockedRename.mockResolvedValue(template(2, "Early-stage startups"));
    render(<CoverLetterTemplateManager token={TOKEN} />);
    const card = (await screen.findByText("Startups")).closest("li")!;

    fireEvent.click(card.querySelector("button")!); // "Rename" is the first action
    const input = screen.getByLabelText("New name for Startups");
    fireEvent.change(input, { target: { value: "  Early-stage startups  " } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(await screen.findByText("Early-stage startups")).toBeTruthy();
    expect(mockedRename).toHaveBeenCalledWith(2, "Early-stage startups", TOKEN);
    expect(screen.queryByLabelText("New name for Startups")).toBeNull();
  });

  it("renames inline: Esc cancels without saving", async () => {
    render(<CoverLetterTemplateManager token={TOKEN} />);
    const card = (await screen.findByText("Startups")).closest("li")!;

    fireEvent.click(card.querySelector("button")!);
    const input = screen.getByLabelText("New name for Startups");
    fireEvent.change(input, { target: { value: "Something else" } });
    fireEvent.keyDown(input, { key: "Escape" });

    await waitFor(() => expect(screen.queryByLabelText("New name for Startups")).toBeNull());
    expect(screen.getByText("Startups")).toBeTruthy();
    expect(mockedRename).not.toHaveBeenCalled();
  });
});
