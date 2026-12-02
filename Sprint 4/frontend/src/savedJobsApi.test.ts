import { afterEach, describe, expect, it, vi } from "vitest";
import { listSavedJobs, saveJob, unsaveJob } from "./savedJobsApi";

const TOKEN = "test-token";
const job = {
  id: 12,
  recruiter_id: 4,
  title: "Developer",
  company: "Acme",
  location: "Montreal",
  job_type: "Full-time",
  work_from: "Hybrid",
  category: "Software",
  description: "Build software",
  salary_min: null,
  salary_max: null,
  is_open: false,
  created_at: "2026-11-01T10:00:00",
  updated_at: "2026-11-02T10:00:00",
  saved_at: "2026-12-01T10:00:00",
};

afterEach(() => vi.unstubAllGlobals());

function mockResponse(body: unknown, status = 200) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("savedJobsApi (US-10)", () => {
  it("lists saved jobs with the bearer token", async () => {
    const fetchMock = mockResponse([job]);
    expect(await listSavedJobs(TOKEN)).toEqual([job]);
    expect(fetchMock).toHaveBeenCalledWith("http://localhost:5000/api/saved-jobs", {
      method: "GET",
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  });

  it("saves a job using POST and returns the saved job", async () => {
    const fetchMock = mockResponse(job);
    expect(await saveJob(12, TOKEN)).toEqual(job);
    expect(fetchMock).toHaveBeenCalledWith("http://localhost:5000/api/jobs/12/save", {
      method: "POST",
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  });

  it("unsaves a job using DELETE", async () => {
    const fetchMock = mockResponse({ message: "Job removed from saved jobs." });
    await unsaveJob(12, TOKEN);
    expect(fetchMock).toHaveBeenCalledWith("http://localhost:5000/api/jobs/12/save", {
      method: "DELETE",
      headers: { Authorization: `Bearer ${TOKEN}` },
    });
  });

  it("displays the backend's error message", async () => {
    mockResponse({ detail: "Closed jobs cannot be newly saved." }, 400);
    await expect(saveJob(12, TOKEN)).rejects.toThrow("Closed jobs cannot be newly saved.");
  });

  it("explains authentication failure", async () => {
    mockResponse({ detail: "Not authenticated" }, 401);
    await expect(listSavedJobs(TOKEN)).rejects.toThrow("Your session expired. Log in again.");
  });
});