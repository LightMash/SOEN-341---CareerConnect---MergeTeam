import { useEffect, useRef, useState } from "react";
import type { DragEvent, KeyboardEvent } from "react";
import type { CoverLetterTemplate } from "../coverLetterApi";
import {
  deleteTemplate,
  downloadTemplate,
  listMyTemplates,
  renameTemplate,
  replaceTemplate,
  setPrimaryTemplate,
  uploadTemplate,
} from "../coverLetterApi";
import "../styles/coverLetter.css";

// US-15: the job seeker's cover letter templates, on the Profile tab below
// the resumes. Built like ResumeManager (same upload checks, primary badge,
// replace / download / delete with confirmation, same cards), plus Rename.
// When they apply to a job, the AI fills in one of these for that job.

const MAX_SIZE_MB = 2;
// Word only: the letter the recruiter gets is a copy of this document, with
// its logo, fonts and layout. Older PDF/TXT templates stay listed until replaced.
const ALLOWED_TYPES = ["docx"];

interface CoverLetterTemplateManagerProps {
  // The user's JWT. Every template endpoint is protected.
  token: string;
}

function fileType(filename: string) {
  return filename.split(".").pop()?.toUpperCase() || "FILE";
}

function formatDate(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

// Same placeholder as the resume cards, shaped a bit more like a letter.
function LetterSketch() {
  return (
    <div className="cc-sketch" aria-hidden="true">
      <span className="cc-sketch-role" />
      <span className="cc-sketch-line is-gap" />
      <span className="cc-sketch-line" />
      <span className="cc-sketch-line" />
      <span className="cc-sketch-line is-short" />
      <span className="cc-sketch-line is-gap" />
      <span className="cc-sketch-line is-shorter" />
    </div>
  );
}

// Fast client-side checks before any upload. The backend enforces the same
// rules (plus "the file must contain text") on its own.
function validateFile(file: File): string {
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!ALLOWED_TYPES.includes(ext)) return "Cover letter templates must be Word (.docx) files.";
  if (file.size > MAX_SIZE_MB * 1024 * 1024) {
    return `That file is over ${MAX_SIZE_MB} MB. Try a smaller version.`;
  }
  return "";
}

export default function CoverLetterTemplateManager({ token }: CoverLetterTemplateManagerProps) {
  // A cache of what the backend has, kept in sync with the rows it returns.
  const [templates, setTemplates] = useState<CoverLetterTemplate[]>([]);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);

  // Inline rename: which card is being edited, and the text in its input.
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draftName, setDraftName] = useState("");
  const [savingName, setSavingName] = useState(false);
  // A ref too, so pressing Enter twice quickly can't send two requests.
  const savingNameRef = useRef(false);

  const inputRef = useRef<HTMLInputElement>(null);
  const replaceInputRef = useRef<HTMLInputElement>(null);
  const replaceTargetRef = useRef<number | null>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    listMyTemplates(token)
      .then(setTemplates)
      .catch(() => setError("Couldn't load your cover letter templates. Try refreshing the page."));
  }, [token]);

  // Put the cursor in the rename box as soon as it appears.
  useEffect(() => {
    if (editingId !== null) renameInputRef.current?.select();
  }, [editingId]);

  function openPicker() {
    inputRef.current?.click();
  }

  function openReplacePicker(id: number) {
    replaceTargetRef.current = id;
    replaceInputRef.current?.click();
  }

  async function addFile(file: File | undefined) {
    if (!file) return;

    const problem = validateFile(file);
    if (problem) {
      setError(problem);
      return;
    }

    setError("");
    setUploading(true);
    try {
      // The real row from the backend (is_primary=true if it's the first one).
      const { template } = await uploadTemplate(file, token);
      setTemplates((prev) => [template, ...prev]);
    } catch (err) {
      // e.g. "We couldn't find any text in this file..." for a scanned PDF.
      setError(err instanceof Error ? err.message : "Upload failed. Please try again.");
    } finally {
      setUploading(false);
    }
  }

  async function replaceFile(id: number, file: File | undefined) {
    if (!file) return;

    const problem = validateFile(file);
    if (problem) {
      setError(problem);
      return;
    }

    setError("");
    setUploading(true);
    try {
      const { template } = await replaceTemplate(id, file, token);
      setTemplates((prev) => prev.map((t) => (t.id === id ? template : t)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't replace that template.");
    } finally {
      setUploading(false);
    }
  }

  function startRename(template: CoverLetterTemplate) {
    setError("");
    setEditingId(template.id);
    setDraftName(template.name);
  }

  function cancelRename() {
    setEditingId(null);
    setDraftName("");
  }

  async function saveRename(id: number) {
    if (savingNameRef.current) return;
    const name = draftName.trim();
    if (!name) {
      setError("A template name can't be empty.");
      return;
    }
    if (name === templates.find((t) => t.id === id)?.name) {
      cancelRename(); // nothing changed, no need to ask the server
      return;
    }

    savingNameRef.current = true;
    setSavingName(true);
    setError("");
    try {
      const updated = await renameTemplate(id, name, token);
      setTemplates((prev) => prev.map((t) => (t.id === id ? updated : t)));
      cancelRename();
    } catch (err) {
      // Keep the input open so the user can fix the name.
      setError(err instanceof Error ? err.message : "Couldn't rename that template.");
    } finally {
      savingNameRef.current = false;
      setSavingName(false);
    }
  }

  function handleRenameKeyDown(e: KeyboardEvent<HTMLInputElement>, id: number) {
    if (e.key === "Enter") {
      e.preventDefault();
      void saveRename(id);
    } else if (e.key === "Escape") {
      e.preventDefault();
      cancelRename();
    }
  }

  async function handleSetPrimary(id: number) {
    try {
      await setPrimaryTemplate(id, token);
      setTemplates((prev) => prev.map((t) => ({ ...t, is_primary: t.id === id })));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't set that template as primary.");
    }
  }

  async function handleDelete(id: number) {
    if (!window.confirm("Delete this cover letter template? This can't be undone.")) return;

    try {
      await deleteTemplate(id, token);
      // Re-fetch: if it was the primary, the backend promoted another one.
      setTemplates(await listMyTemplates(token));
      if (editingId === id) cancelRename();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't delete that template.");
    }
  }

  async function handleDownload(id: number, filename: string) {
    try {
      await downloadTemplate(id, filename, token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't download that template.");
    }
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    addFile(e.dataTransfer.files[0]);
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
      setDragging(false);
    }
  }

  return (
    <section className="cc-section" aria-label="Cover letter templates">
      <div className="cc-section-head">
        <div>
          <h2 className="cc-section-title">Cover letter templates</h2>
          <p className="cc-subtitle">Word (.docx) only, up to {MAX_SIZE_MB} MB</p>
        </div>

        <button type="button" className="cc-upload-btn" onClick={openPicker} disabled={uploading}>
          {uploading ? "Uploading..." : "Upload template"}
        </button>
      </div>

      <p className="cc-muted cc-cl-hint">
        Upload your cover letter as a Word (.docx) file. Your logo, header, fonts and layout stay exactly as
        they are; only the text is written for each job. Use placeholders like {"{{company}}"},{" "}
        {"{{job_title}}"} or [a paragraph on my most relevant project]. Sentences you write normally are kept
        as they are.
      </p>

      <input
        ref={inputRef}
        type="file"
        accept=".docx"
        className="cc-visually-hidden"
        tabIndex={-1}
        aria-label="Cover letter template file"
        onChange={(e) => {
          addFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />

      <input
        ref={replaceInputRef}
        type="file"
        accept=".docx"
        className="cc-visually-hidden"
        tabIndex={-1}
        aria-label="Replacement template file"
        onChange={(e) => {
          const id = replaceTargetRef.current;
          const file = e.target.files?.[0];
          e.target.value = "";
          replaceTargetRef.current = null;
          if (id !== null) replaceFile(id, file);
        }}
      />

      <div
        className={`cc-drop ${dragging ? "is-dragging" : ""} ${uploading ? "is-uploading" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          if (!uploading) setDragging(true);
        }}
        onDragLeave={handleDragLeave}
        onDrop={uploading ? (e) => e.preventDefault() : handleDrop}
      >
        {uploading ? (
          "Uploading..."
        ) : (
          <>
            Drop a template here or{" "}
            <button type="button" className="cc-link" onClick={openPicker}>
              browse your files
            </button>
          </>
        )}
      </div>

      {error && (
        <p className="cc-error" role="alert">
          {error}
        </p>
      )}

      {templates.length === 0 && (
        <p className="cc-muted">No templates yet. Upload one to add AI cover letters to your applications.</p>
      )}

      <ul className="cc-grid">
        {templates.map((t) => (
          <li key={t.id} className="cc-card">
            <div className="cc-thumb">
              <LetterSketch />
              {t.is_primary && <span className="cc-badge">Primary</span>}
            </div>

            {editingId === t.id ? (
              <div className="cc-cl-rename">
                <input
                  ref={renameInputRef}
                  className="cc-input"
                  value={draftName}
                  maxLength={100}
                  aria-label={`New name for ${t.name}`}
                  disabled={savingName}
                  onChange={(e) => setDraftName(e.target.value)}
                  onKeyDown={(e) => handleRenameKeyDown(e, t.id)}
                />
                <div className="cc-card-actions">
                  <button type="button" className="cc-link" disabled={savingName} onClick={() => saveRename(t.id)}>
                    {savingName ? "Saving..." : "Save"}
                  </button>
                  <button type="button" className="cc-link" disabled={savingName} onClick={cancelRename}>
                    Cancel
                  </button>
                </div>
              </div>
            ) : (
              <p className="cc-card-name" title={t.name}>
                {t.name}
              </p>
            )}

            <p className="cc-card-meta" title={t.filename}>
              {fileType(t.filename)}, added {formatDate(t.uploaded_at)}
            </p>
            {!t.is_docx && <p className="cc-cl-old">Old format: replace with a .docx</p>}
            <div className="cc-card-actions">
              <button type="button" className="cc-link" onClick={() => startRename(t)}>
                Rename
              </button>
              <button
                type="button"
                className="cc-link"
                onClick={() => openReplacePicker(t.id)}
                disabled={uploading}
              >
                Replace
              </button>
              <button type="button" className="cc-link" onClick={() => handleDownload(t.id, t.filename)}>
                Download
              </button>
              {!t.is_primary && (
                <button type="button" className="cc-link" onClick={() => handleSetPrimary(t.id)}>
                  Set primary
                </button>
              )}
              <button type="button" className="cc-link cc-link-danger" onClick={() => handleDelete(t.id)}>
                Delete
              </button>
            </div>
          </li>
        ))}

        <li>
          <button type="button" className="cc-add" onClick={openPicker} aria-label="Upload a cover letter template">
            <span aria-hidden="true">+</span>
          </button>
        </li>
      </ul>
    </section>
  );
}
