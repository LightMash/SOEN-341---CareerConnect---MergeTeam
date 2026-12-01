import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAsync } from "docx-preview";
import MyApplicationsTab from "./MyApplicationsTab";
import type { ApplicationOut } from "../../api";
import { getMyApplicationStats, listMyApplications } from "../../api";
import {
  downloadApplicationCoverLetter,
  getApplicationCoverLetter,
  getApplicationCoverLetterFile,
} from "../../coverLetterApi";

// Only the network calls are replaced; the tab itself runs for real.
vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  listMyApplications: vi.fn(),
  getMyApplicationStats: vi.fn(),
}));

vi.mock("../../applicantsApi", () => ({
  getApplicationHistory: vi.fn().mockResolvedValue([]),
}));

vi.mock("../../coverLetterApi", () => ({
  getApplicationCoverLetter: vi.fn(),
  getApplicationCoverLetterFile: vi.fn(),
  downloadApplicationCoverLetter: vi.fn(),
}));

// docx-preview needs a real browser layout; here it just writes a marker
// saying which file it was given.
vi.mock("docx-preview", () => ({
  renderAsync: vi.fn(async (blob: Blob, container: HTMLElement) => {
    container.innerHTML = `<section class="docx">Rendered ${await blob.text()}</section>`;
  }),
}));

const mockedList = vi.mocked(listMyApplications);
const mockedStats = vi.mocked(getMyApplicationStats);
const mockedLetter = vi.mocked(getApplicationCoverLetter);
const mockedLetterFile = vi.mocked(getApplicationCoverLetterFile);
const mockedDownload = vi.mocked(downloadApplicationCoverLetter);
const mockedRender = vi.mocked(renderAsync);

const TOKEN = "test-token";

function application(id: number, company: string, letter: "file" | "text" | "none"): ApplicationOut {
  return {
    id,
    job_id: id + 100,
    job_title: "Junior Developer",
    company,
    location: "Montreal",
    job_type: "Full-time",
    work_from: "Hybrid",
    resume_id: 1,
    resume_filename: "cv.pdf",
    status: "Applied",
    applied_at: `2026-11-2${id}T10:00:00`,
    updated_at: `2026-11-2${id}T10:00:00`,
    has_cover_letter: letter !== "none",
    has_cover_letter_file: letter === "file",
  };
}

const WITH_FILE = application(3, "Acme", "file");
const TEXT_ONLY = application(2, "Initech", "text");
const NO_LETTER = application(1, "Globex", "none");

beforeEach(() => {
  mockedList.mockResolvedValue([WITH_FILE, TEXT_ONLY, NO_LETTER]);
  mockedStats.mockResolvedValue({ total: 3, by_status: { Applied: 3 }, weekly: [], monthly: [] });
  mockedLetterFile.mockResolvedValue(new Blob(["Acme letter"]));
  mockedLetter.mockResolvedValue({
    application_id: TEXT_ONLY.id,
    template_id: null,
    text: "Dear Initech,\n\nI would love to join.",
    created_at: "2026-11-22T10:00:00",
  });
  mockedDownload.mockResolvedValue();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

// The <li> card for one company.
async function card(company: string) {
  return (await screen.findByText(company)).closest("li")!;
}

describe("MyApplicationsTab cover letters", () => {
  it("shows the cover letter buttons only where a letter was sent", async () => {
    render(<MyApplicationsTab token={TOKEN} />);

    const withFile = await card("Acme");
    expect(within(withFile).getByRole("button", { name: "View cover letter" })).toBeTruthy();
    expect(within(withFile).getByRole("button", { name: "Download cover letter" })).toBeTruthy();

    const textOnly = await card("Initech");
    expect(within(textOnly).getByRole("button", { name: "View cover letter" })).toBeTruthy();
    expect(within(textOnly).queryByRole("button", { name: "Download cover letter" })).toBeNull();

    const none = await card("Globex");
    expect(within(none).queryByRole("button", { name: "View cover letter" })).toBeNull();
    expect(within(none).queryByRole("button", { name: "Download cover letter" })).toBeNull();
    expect(within(none).getByRole("button", { name: "View history" })).toBeTruthy();

    // Nothing is fetched until a letter is opened.
    expect(mockedLetterFile).not.toHaveBeenCalled();
    expect(mockedLetter).not.toHaveBeenCalled();
  });

  it("opening the view fetches the file once and renders it", async () => {
    render(<MyApplicationsTab token={TOKEN} />);
    const withFile = await card("Acme");
    const toggle = within(withFile).getByRole("button", { name: "View cover letter" });

    fireEvent.click(toggle);

    expect(await within(withFile).findByText("Rendered Acme letter")).toBeTruthy();
    expect(mockedLetterFile).toHaveBeenCalledTimes(1);
    expect(mockedLetterFile).toHaveBeenCalledWith(WITH_FILE.id, TOKEN);
    expect(mockedRender).toHaveBeenCalledTimes(1);
    expect(toggle.textContent).toBe("Hide cover letter");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(toggle.getAttribute("aria-controls")).toBe(`application-letter-${WITH_FILE.id}`);

    // Same zoom controls as the apply flow.
    fireEvent.click(within(withFile).getByRole("button", { name: "Zoom in" }));
    expect(within(withFile).getByText("125%")).toBeTruthy();
    expect(within(withFile).getByTestId("cover-letter-page").style.transform).toBe("scale(1.25)");

    fireEvent.click(toggle);
    expect(within(withFile).queryByText("Rendered Acme letter")).toBeNull();
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("shows an older text-only letter as text, line breaks kept", async () => {
    render(<MyApplicationsTab token={TOKEN} />);
    const textOnly = await card("Initech");

    fireEvent.click(within(textOnly).getByRole("button", { name: "View cover letter" }));

    await within(textOnly).findByText("Cover letter you sent");
    const text = textOnly.querySelector(".cc-app-letter-text")!;
    expect(text.textContent).toBe("Dear Initech,\n\nI would love to join.");
    expect(mockedLetter).toHaveBeenCalledWith(TEXT_ONLY.id, TOKEN);
    expect(mockedLetterFile).not.toHaveBeenCalled();
    expect(mockedRender).not.toHaveBeenCalled();
  });

  it("a failed fetch shows the error, and Try again loads it", async () => {
    mockedLetterFile.mockRejectedValueOnce(new Error("Couldn't load the cover letter."));
    render(<MyApplicationsTab token={TOKEN} />);
    const withFile = await card("Acme");

    fireEvent.click(within(withFile).getByRole("button", { name: "View cover letter" }));

    expect((await within(withFile).findByRole("alert")).textContent).toBe("Couldn't load the cover letter.");
    fireEvent.click(within(withFile).getByRole("button", { name: "Try again" }));

    expect(await within(withFile).findByText("Rendered Acme letter")).toBeTruthy();
    expect(mockedLetterFile).toHaveBeenCalledTimes(2);
  });

  it("Download saves the file as 'Cover letter - {company}.docx'", async () => {
    render(<MyApplicationsTab token={TOKEN} />);
    const withFile = await card("Acme");

    fireEvent.click(within(withFile).getByRole("button", { name: "Download cover letter" }));

    await waitFor(() =>
      expect(mockedDownload).toHaveBeenCalledWith(WITH_FILE.id, "Cover letter - Acme.docx", TOKEN)
    );
  });

  it("a failed download shows the error on that card", async () => {
    mockedDownload.mockRejectedValueOnce(new Error("No cover letter file was sent with this application."));
    render(<MyApplicationsTab token={TOKEN} />);
    const withFile = await card("Acme");

    fireEvent.click(within(withFile).getByRole("button", { name: "Download cover letter" }));

    expect((await within(withFile).findByRole("alert")).textContent).toBe(
      "No cover letter file was sent with this application."
    );
  });
});
