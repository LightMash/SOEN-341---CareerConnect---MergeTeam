// US-10: job seeker's saved jobs. Kept separate from the shared api.ts.
import type { Job } from "./api";

const API_BASE = "http://localhost:5000/api";

export interface SavedJob extends Job {
  saved_at: string;
}

function errorMessage(status: number, data: { detail?: unknown }): string {
  if (status === 401) return "Your session expired. Log in again.";
  if (typeof data.detail === "string") return data.detail;
  return "Something went wrong. Try again.";
}

async function send<T>(path: string, token: string, method = "GET"): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: { Authorization: `Bearer ${token}` },
    });
  } catch {
    throw new Error("Couldn't reach the server. Check that the backend is running.");
  }

  const data: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(errorMessage(response.status, data as { detail?: unknown }));
  }
  return data as T;
}

export function listSavedJobs(token: string): Promise<SavedJob[]> {
  return send<SavedJob[]>("/saved-jobs", token);
}

export function saveJob(id: number, token: string): Promise<SavedJob> {
  return send<SavedJob>(`/jobs/${id}/save`, token, "POST");
}

export function unsaveJob(id: number, token: string): Promise<{ message: string }> {
  return send<{ message: string }>(`/jobs/${id}/save`, token, "DELETE");
}