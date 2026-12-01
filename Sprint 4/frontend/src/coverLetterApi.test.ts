import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { downloadApplicationCoverLetter } from "./coverLetterApi";

// The Download buttons (recruiter and My Applications) share this helper:
// fetch the file with the auth header, then save it under the given name.

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("downloadApplicationCoverLetter", () => {
  it("fetches the application's cover letter file and saves it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(["docx bytes"]), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const createUrl = vi.fn().mockReturnValue("blob:letter");
    vi.stubGlobal("URL", { ...URL, createObjectURL: createUrl, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.download).toBe("Cover letter - Acme.docx");
      expect(this.href).toBe("blob:letter");
    });

    await downloadApplicationCoverLetter(42, "Cover letter - Acme.docx", "test-token");

    expect(fetchMock).toHaveBeenCalledWith("http://localhost:5000/api/applications/42/cover-letter/file", {
      headers: { Authorization: "Bearer test-token" },
    });
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
  });

  it("throws the backend's message when there is no file", async () => {
    const body = JSON.stringify({ detail: "No cover letter file was sent with this application." });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 404 })));

    const error = await downloadApplicationCoverLetter(42, "x.docx", "test-token").catch((err) => err);

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(404);
    expect(error.message).toBe("No cover letter file was sent with this application.");
  });
});
