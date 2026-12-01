import { useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../api";
import type { CoverLetterDraft } from "../coverLetterApi";
import { getDraftFile, saveFile, uploadCoverLetterDraft } from "../coverLetterApi";
import CoverLetterPreview from "./CoverLetterPreview";
import "../styles/coverLetter.css";

// US-15, the second cover letter pop-up (ApplyControls opens it after
// "Continue"). Shows the real Word file the recruiter will get
// (CoverLetterPreview renders it), so the user sees their logo, fonts and
// layout. From here they can zoom, download it, upload their own version
// instead, go back to the text, or confirm and send.

const MAX_SIZE_MB = 2;

export interface PreviewDraft extends CoverLetterDraft {
  source: "generated" | "uploaded";
}

interface CoverLetterPreviewDialogProps {
  open: boolean;
  draft: PreviewDraft | null;
  jobId: number;
  company: string;
  token: string;
  sending: boolean;
  error: string; // a failed send, shown inside the dialog
  onUploaded: (draft: PreviewDraft) => void;
  onBack: () => void; // back to the text (only offered for the generated draft)
  onConfirm: () => void;
  onCancel: () => void;
}

export default function CoverLetterPreviewDialog({
  open,
  draft,
  jobId,
  company,
  token,
  sending,
  error,
  onUploaded,
  onBack,
  onConfirm,
  onCancel,
}: CoverLetterPreviewDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadingRef = useRef(false);

  // The draft's .docx, with the id it belongs to (so an older file is never
  // shown for a newer draft). Kept for the preview and for Download.
  const [file, setFile] = useState<{ draftId: number; blob: Blob } | null>(null);
  const [loadError, setLoadError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");

  const uid = useId();
  const titleId = `${uid}-title`;

  // Same pattern as the other dialogs: showModal() gives the focus trap,
  // backdrop and Esc for free.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  // Fetch the draft whenever a new one is shown.
  const draftId = draft?.draft_id;
  useEffect(() => {
    if (!open || draftId === undefined) return;
    let active = true;
    setLoadError("");
    getDraftFile(draftId, token)
      .then((blob) => {
        if (active) setFile({ draftId, blob });
      })
      .catch((err) => {
        if (active) setLoadError(err instanceof Error ? err.message : "Couldn't show your cover letter.");
      });
    return () => {
      active = false;
    };
  }, [open, draftId, token]);

  const blob = file && file.draftId === draftId ? file.blob : null;
  const loading = open && draftId !== undefined && !blob && !loadError;

  function handleDownload() {
    if (blob) saveFile(blob, `Cover letter - ${company}.docx`);
  }

  async function handleUpload(picked: File | undefined) {
    if (!picked || uploadingRef.current) return;
    if (!picked.name.toLowerCase().endsWith(".docx")) {
      setUploadError("Cover letters must be Word (.docx) files.");
      return;
    }
    if (picked.size > MAX_SIZE_MB * 1024 * 1024) {
      setUploadError(`That file is over ${MAX_SIZE_MB} MB. Try a smaller version.`);
      return;
    }

    uploadingRef.current = true;
    setUploading(true);
    setUploadError("");
    try {
      const uploaded = await uploadCoverLetterDraft(jobId, picked, token);
      onUploaded({ ...uploaded, source: "uploaded" });
    } catch (err) {
      setUploadError(err instanceof ApiError ? err.message : "Couldn't upload that file. Please try again.");
    } finally {
      uploadingRef.current = false;
      setUploading(false);
    }
  }

  const busy = sending || uploading;

  return (
    <dialog
      ref={dialogRef}
      className="cc-apply__dialog cc-cl-preview"
      aria-labelledby={titleId}
      // Esc: same as the Cancel button, and never in the middle of sending.
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      // If the browser closes it anyway (e.g. a second Esc), treat that as Cancel too.
      onClose={() => {
        if (open) onCancel();
      }}
    >
      <h3 className="cc-apply__dialog-title" id={titleId}>
        Review your cover letter
      </h3>
      {draft?.source === "uploaded" && (
        <p className="cc-cl-preview__note" role="status">
          Using your uploaded file
        </p>
      )}

      <div className="cc-cl-preview__files">
        <button type="button" className="cc-small-btn" disabled={!blob} onClick={handleDownload}>
          Download
        </button>
        <button type="button" className="cc-small-btn" disabled={busy} onClick={() => fileInputRef.current?.click()}>
          {uploading ? "Uploading…" : "Upload"}
        </button>
        <input
          ref={fileInputRef}
          type="file"
          accept=".docx"
          className="cc-visually-hidden"
          tabIndex={-1}
          aria-label="Your own cover letter file"
          onChange={(e) => {
            const picked = e.target.files?.[0];
            e.target.value = "";
            void handleUpload(picked);
          }}
        />
      </div>

      {uploadError && (
        <p className="cc-error" role="alert">
          {uploadError}
        </p>
      )}

      {loading && (
        <p className="cc-apply__note" role="status">
          Loading your cover letter…
        </p>
      )}
      {loadError && (
        <p className="cc-error" role="alert">
          {loadError}
        </p>
      )}
      {/* Keyed by draft so a new letter starts again at 100%. */}
      {blob && <CoverLetterPreview key={draftId} file={blob} label="Cover letter preview" />}

      <p className="cc-apply__msg cc-error" role="alert">
        {error}
      </p>

      <div className="cc-apply__dialog-actions">
        {draft?.source === "generated" && (
          <button type="button" className="cc-apply__btn cc-apply__btn--cancel" disabled={busy} onClick={onBack}>
            Back to text
          </button>
        )}
        <button type="button" className="cc-apply__btn cc-apply__btn--cancel" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="cc-apply__btn cc-apply__btn--apply"
          disabled={busy || !blob}
          onClick={onConfirm}
        >
          {sending ? "Sending…" : "Confirm and send"}
        </button>
      </div>
    </dialog>
  );
}
