import { ApiError } from "./api";

// API calls for AI cover letters (US-15). Same style as api.ts: one small
// request helper, types that mirror the backend's Pydantic schemas
// (schemas/cover_letter.py and schemas/application.py), keep both in sync.

const API_BASE = "http://localhost:5000/api";

// Matches schemas/cover_letter.py's CoverLetterTemplateOut. The template's
// text is never sent to the browser, only what the list needs.
export interface CoverLetterTemplate {
  id: number;
  name: string; // display name, defaults to the filename without its extension
  filename: string;
  is_primary: boolean; // the template the apply flow uses by default
  uploaded_at: string; // ISO date string over JSON
  is_docx: boolean; // false for older PDF/TXT templates: they must be replaced before use
}

// Matches CoverLetterTemplateUploadResponse
export interface TemplateUploadResponse {
  message: string;
  template: CoverLetterTemplate;
}

// Matches CoverLetterParagraph: one paragraph of the Word template's body.
export interface CoverLetterParagraph {
  id: number;
  text: string; // "" = this paragraph is removed from the letter
}

// Matches CoverLetterGenerateOut (step 1). Nothing is saved yet.
export interface GeneratedCoverLetter {
  template_id: number;
  paragraphs: CoverLetterParagraph[]; // sent back to /build in step 2
  text: string; // the same letter as plain text, for the user to edit
  missing_info: string[]; // things to fill in before sending
}

// Matches CoverLetterDraftOut: a .docx made for one job (built or uploaded).
export interface CoverLetterDraft {
  draft_id: number;
  filename: string;
}

// Matches schemas/application.py's ApplicationCoverLetterOut
export interface ApplicationCoverLetter {
  application_id: number;
  template_id: number | null; // null if the template was deleted afterwards
  text: string;
  created_at: string;
}

// FastAPI sends {"detail": "text"} for HTTPException and {"detail": [...]}
// for 422 validation errors. Same idea as errorMessage() in api.ts.
function errorMessage(data: { detail?: unknown }): string {
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail
      .map((d: { msg?: string }) => (d.msg ?? "Invalid value").replace(/^Value error, /, ""))
      .join(". ");
  }
  return "Something went wrong";
}

// JSON requests. Throws ApiError (from api.ts) so callers can check `status`.
async function send<T>(path: string, token: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, errorMessage(data));
  return data as T;
}

// File uploads. No Content-Type header on purpose: the browser sets it
// (with the multipart boundary) for a FormData body. Key "file" must match
// the backend's UploadFile parameter name.
async function sendFile<T>(path: string, file: File, token: string, method: "POST" | "PUT" = "POST"): Promise<T> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}` },
    body: formData,
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, errorMessage(data));
  return data as T;
}

// --- Shared list for the job cards ----------------------------------------
// Every job card's apply controls needs the template list to show which
// template it will use. Loading it once per card would mean dozens of
// identical requests, so the cards share one request. Anything that changes
// the templates (below) drops it, so the next card render asks again.
let cachedList: { token: string; promise: Promise<CoverLetterTemplate[]> } | null = null;

export function forgetTemplateList() {
  cachedList = null;
}

export function getTemplatesShared(token: string): Promise<CoverLetterTemplate[]> {
  if (!cachedList || cachedList.token !== token) {
    const promise = listMyTemplates(token);
    cachedList = { token, promise };
    // A failed request shouldn't stick around: the next caller tries again.
    promise.catch(() => {
      if (cachedList?.promise === promise) cachedList = null;
    });
  }
  return cachedList.promise;
}

// --- Template manager (Profile tab) ----------------------------------------

export function listMyTemplates(token: string): Promise<CoverLetterTemplate[]> {
  return send<CoverLetterTemplate[]>("/cover-letter-templates/mine", token);
}

export async function uploadTemplate(file: File, token: string): Promise<TemplateUploadResponse> {
  const result = await sendFile<TemplateUploadResponse>("/cover-letter-templates/upload", file, token, "POST");
  forgetTemplateList();
  return result;
}

export async function replaceTemplate(id: number, file: File, token: string): Promise<TemplateUploadResponse> {
  const result = await sendFile<TemplateUploadResponse>(`/cover-letter-templates/${id}`, file, token, "PUT");
  forgetTemplateList();
  return result;
}

export async function renameTemplate(id: number, name: string, token: string): Promise<CoverLetterTemplate> {
  const result = await send<CoverLetterTemplate>(`/cover-letter-templates/${id}`, token, "PATCH", { name });
  forgetTemplateList();
  return result;
}

export async function setPrimaryTemplate(id: number, token: string): Promise<CoverLetterTemplate> {
  const result = await send<CoverLetterTemplate>(`/cover-letter-templates/${id}/primary`, token, "POST");
  forgetTemplateList();
  return result;
}

export async function deleteTemplate(id: number, token: string): Promise<{ message: string }> {
  const result = await send<{ message: string }>(`/cover-letter-templates/${id}`, token, "DELETE");
  forgetTemplateList();
  return result;
}

// A protected file as a Blob (the auth header can't go on a plain link).
async function fetchFile(path: string, token: string): Promise<Blob> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new ApiError(res.status, errorMessage(data));
  }
  return res.blob();
}

// Same trick as downloadResume() in api.ts: click a throwaway <a> to start
// the browser's normal download of a Blob we already have.
export function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export async function downloadTemplate(id: number, filename: string, token: string): Promise<void> {
  saveFile(await fetchFile(`/cover-letter-templates/${id}/download`, token), filename);
}

// --- Writing and reading letters -------------------------------------------

// Today's date on the user's own clock, as YYYY-MM-DD, so the letter is dated
// right. Not toISOString(): that's UTC, which is already tomorrow on a
// Montreal evening.
export function localDate(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

// Step 1, POST /api/jobs/{id}/cover-letter/generate. Leave templateId out to
// use the primary template. Slow (the AI writes the letter), and saves nothing.
export function generateCoverLetter(
  jobId: number,
  resumeId: number,
  templateId: number | null,
  token: string
): Promise<GeneratedCoverLetter> {
  const body: Record<string, number | string> = { resume_id: resumeId, local_date: localDate() };
  if (templateId !== null) body.template_id = templateId;
  return send<GeneratedCoverLetter>(`/jobs/${jobId}/cover-letter/generate`, token, "POST", body);
}

// Step 2, POST /api/jobs/{id}/cover-letter/build: the text the user confirmed
// goes into a copy of their Word template. `paragraphs` is what step 1 returned.
export function buildCoverLetter(
  jobId: number,
  templateId: number,
  paragraphs: CoverLetterParagraph[],
  text: string,
  token: string
): Promise<CoverLetterDraft> {
  return send<CoverLetterDraft>(`/jobs/${jobId}/cover-letter/build`, token, "POST", {
    template_id: templateId,
    paragraphs,
    text,
  });
}

// The user's own .docx, sent instead of the built one.
export function uploadCoverLetterDraft(jobId: number, file: File, token: string): Promise<CoverLetterDraft> {
  return sendFile<CoverLetterDraft>(`/jobs/${jobId}/cover-letter/drafts/upload`, file, token);
}

// A draft's .docx (for the preview and the Download button). Owner only.
export function getDraftFile(draftId: number, token: string): Promise<Blob> {
  return fetchFile(`/cover-letter-drafts/${draftId}/file`, token);
}

// The letter sent with an application (the applicant or the posting's recruiter).
export function getApplicationCoverLetter(applicationId: number, token: string): Promise<ApplicationCoverLetter> {
  return send<ApplicationCoverLetter>(`/applications/${applicationId}/cover-letter`, token);
}

// ...and the Word file that was sent (404 for older text-only letters).
// Same access rule: the applicant or the posting's recruiter.
export function getApplicationCoverLetterFile(applicationId: number, token: string): Promise<Blob> {
  return fetchFile(`/applications/${applicationId}/cover-letter/file`, token);
}

// Downloads that file. The name is up to the caller: the recruiter saves it
// under the applicant's name, the job seeker under the company's.
export async function downloadApplicationCoverLetter(
  applicationId: number,
  filename: string,
  token: string
): Promise<void> {
  saveFile(await getApplicationCoverLetterFile(applicationId, token), filename);
}
