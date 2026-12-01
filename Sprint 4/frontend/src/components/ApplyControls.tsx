import { useEffect, useId, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import type { ApplicationOut, CoverLetterSubmit, Resume } from "../api";
import { ApiError, listMyResumes, submitApplication } from "../api";
import type { CoverLetterTemplate, GeneratedCoverLetter } from "../coverLetterApi";
import { buildCoverLetter, generateCoverLetter, getTemplatesShared } from "../coverLetterApi";
import CoverLetterPreviewDialog from "./CoverLetterPreviewDialog";
import type { PreviewDraft } from "./CoverLetterPreviewDialog";
import "../styles/apply.css";

// HOW TO USE (the job listing doesn't exist on main yet, so this is built to
// be dropped into a listing card the moment it lands)
//
//   <ApplyControls
//     job={job}
//     token={token}
//     alreadyApplied={appliedIds.has(job.id)}
//     onApplied={(a) => setAppliedIds((prev) => new Set(prev).add(a.job_id))}
//   />
//
// Render it for job seekers only, and only on jobs that are open. Two wiring
// steps make that work:
//   1. Dashboard.tsx must pass `token={token}` to <JobDashboardTab> (today
//      that tab only receives `user`), and the tab hands it down to each card.
//   2. The tab calls listMyApplications(token) ONCE per listing view (never
//      once per card), builds `appliedIds` (a Set of job_id) from the result
//      and passes it to the cards as shown above.
//
// Everything before "Confirm" lives in this component's state only. Picking
// a resume is NOT saved anywhere (no API call, no storage); the one thing
// that writes to the server is the Confirm button.
//
// US-15 adds a "Cover letter" menu next to the resume one. It defaults to the
// PRIMARY template, so nothing has to be picked. With a template chosen,
// Apply first asks the AI for the letter's text (nothing is saved), and a
// first dialog lets the user edit it. "Continue" puts that text into a copy
// of their Word template, and a second dialog (CoverLetterPreviewDialog) shows the
// real document, where they can download it, upload their own version
// instead, or "Confirm and send". With "No cover letter" (or no templates at
// all), Apply works exactly as before.

const MAX_LETTER_CHARS = 8000; // same limit as the backend

// A [bracketed placeholder] the AI left for the user to fill in.
const PLACEHOLDER = /\[[^\]\n]+\]/;

interface ApplyControlsProps {
  // Just the fields this component displays (confirm text, success message),
  // so it works with whatever the listing's own Job type turns out to be.
  job: { id: number; title: string; company: string };
  // The job seeker's JWT, same as ResumeManager: both endpoints used here
  // (GET /api/resume/mine, POST /api/applications) are protected.
  token: string;
  // The listing says so when this user already applied earlier (from
  // GET /api/applications/mine). Renders only the "Applied" state.
  alreadyApplied?: boolean;
  // Lets the listing add this job to its own "applied" set. It is not called
  // for a 409, because that response carries no application to hand back.
  onApplied?: (application: ApplicationOut) => void;
}

export default function ApplyControls({ job, token, alreadyApplied, onApplied }: ApplyControlsProps) {
  // The resumes are fetched the FIRST time the menu opens (most cards are
  // never touched, so loading them for every card would be wasted requests)
  // and then kept for this component's lifetime. null = not loaded yet.
  const [resumes, setResumes] = useState<Resume[] | null>(null);
  const [resumesLoading, setResumesLoading] = useState(false);
  const [resumesError, setResumesError] = useState("");

  // The explicit choice. There is deliberately no preselection, not even the
  // primary resume, so applying always uses a resume the user picked.
  const [selected, setSelected] = useState<Resume | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0); // highlighted option while the menu is open

  // US-15: cover letter templates. Unlike resumes they are loaded right away,
  // because the button's label shows which template will be used. All the
  // cards on the page share ONE request (getTemplatesShared).
  const [templates, setTemplates] = useState<CoverLetterTemplate[] | null>(null);
  const [templatesError, setTemplatesError] = useState("");
  // undefined = "use my primary template" (the default), null = "No cover
  // letter", a number = that template. Component state only, never saved.
  const [letterChoice, setLetterChoice] = useState<number | null | undefined>(undefined);
  const [letterMenuOpen, setLetterMenuOpen] = useState(false);
  const [letterActiveIndex, setLetterActiveIndex] = useState(0);

  // Writing the letter (the AI call). Ref + state, same reason as submittingRef.
  const [generating, setGenerating] = useState(false);
  const generatingRef = useRef(false);
  const [generateError, setGenerateError] = useState("");

  // The review dialog: the AI's draft, and the text as the user edits it.
  const [draft, setDraft] = useState<GeneratedCoverLetter | null>(null);
  const [letterText, setLetterText] = useState("");
  const [letterOpen, setLetterOpen] = useState(false);
  const [letterError, setLetterError] = useState("");

  // Step 2: building the .docx from the confirmed text, then the preview.
  const [building, setBuilding] = useState(false);
  const buildingRef = useRef(false);
  const [previewDraft, setPreviewDraft] = useState<PreviewDraft | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewError, setPreviewError] = useState("");

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  // A ref as well as state: state only updates on the next render, so a fast
  // double click on Confirm could get past a `submitting` check twice. The
  // ref flips immediately. (Same reason ResumeManager keeps refs for things
  // that must not wait for a re-render.)
  const submittingRef = useRef(false);

  const [justApplied, setJustApplied] = useState(false); // applied during this visit
  const [jobClosed, setJobClosed] = useState(false); // the backend said it stopped accepting applications
  const [error, setError] = useState("");
  const [message, setMessage] = useState(""); // success / "already applied" text

  const applied = alreadyApplied || justApplied;

  const rootRef = useRef<HTMLDivElement>(null);
  const resumeWrapRef = useRef<HTMLDivElement>(null);
  const selectRef = useRef<HTMLButtonElement>(null);
  const applyRef = useRef<HTMLButtonElement>(null);
  const appliedRef = useRef<HTMLSpanElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const hadConfirmRef = useRef(false);

  const letterWrapRef = useRef<HTMLDivElement>(null);
  const letterSelectRef = useRef<HTMLButtonElement>(null);
  const letterMenuRef = useRef<HTMLDivElement>(null);
  const letterListRef = useRef<HTMLUListElement>(null);
  const letterDialogRef = useRef<HTMLDialogElement>(null);

  // useId keeps the ids unique when the listing renders many cards.
  const uid = useId();
  const listId = `${uid}-list`;
  const hintId = `${uid}-hint`;
  const errorId = `${uid}-error`;
  const dialogTitleId = `${uid}-title`;
  const dialogTextId = `${uid}-text`;
  const optionId = (i: number) => `${uid}-opt-${i}`;
  const letterListId = `${uid}-cl-list`;
  const letterTitleId = `${uid}-cl-title`;
  const letterTextId = `${uid}-cl-text`;
  const letterCountId = `${uid}-cl-count`;
  const letterOptionId = (i: number) => `${uid}-cl-opt-${i}`;

  // The template Apply will use right now (null = no cover letter).
  const primaryTemplate = templates?.find((t) => t.is_primary) ?? templates?.[0] ?? null;
  const chosenTemplate =
    letterChoice === null
      ? null
      : letterChoice === undefined
        ? primaryTemplate
        : (templates?.find((t) => t.id === letterChoice) ?? primaryTemplate);
  const templatesLoading = templates === null && !templatesError;
  const noTemplates = templates !== null && templates.length === 0;

  const needsResume = !selected && !jobClosed;
  // Wait for the template list, or a fast click could apply without the
  // letter the label is about to show.
  const applyDisabled = !selected || submitting || generating || jobClosed || templatesLoading;
  const busy = submitting || generating;

  // Load the templates once (shared between all cards, see coverLetterApi.ts).
  useEffect(() => {
    let active = true;
    getTemplatesShared(token)
      .then((list) => {
        if (active) setTemplates(list);
      })
      .catch(() => {
        if (active) setTemplatesError("Couldn't load your cover letter templates.");
      });
    return () => {
      active = false;
    };
  }, [token]);

  // Opens/closes the native <dialog> to match `confirmOpen`. showModal() is
  // what gives us the focus trap, the dimmed backdrop and Esc-to-close for
  // free, with no library. The `.open` checks make it safe to run twice
  // (React StrictMode re-runs effects in development).
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (confirmOpen && !dialog.open) dialog.showModal();
    if (!confirmOpen && dialog.open) dialog.close();
  }, [confirmOpen]);

  // Same for the cover letter review dialog.
  useEffect(() => {
    const dialog = letterDialogRef.current;
    if (!dialog) return;
    if (letterOpen && !dialog.open) dialog.showModal();
    if (!letterOpen && dialog.open) dialog.close();
  }, [letterOpen]);

  // After a dialog closes, put focus back somewhere sensible. This runs in
  // an effect (after React has re-rendered) rather than in the dialog's close
  // handler so it sees the final button states: Apply if it is usable again,
  // the Select button if it isn't, or the "Applied" label after a success
  // (Apply no longer exists then, and focus would otherwise fall to <body>).
  const anyDialogOpen = confirmOpen || letterOpen || previewOpen;
  useEffect(() => {
    if (anyDialogOpen) {
      hadConfirmRef.current = true;
      return;
    }
    if (!hadConfirmRef.current) return;
    hadConfirmRef.current = false;
    const apply = applyRef.current;
    const target = appliedRef.current ?? (apply && !apply.disabled ? apply : selectRef.current);
    target?.focus();
  }, [anyDialogOpen]);

  // While a menu is open, close it when the user clicks or tabs elsewhere.
  // Each menu checks its own wrapper, so opening one closes the other.
  useEffect(() => {
    if (!menuOpen && !letterMenuOpen) return;
    function closeIfOutside(e: Event) {
      const target = e.target as Node;
      if (!resumeWrapRef.current?.contains(target)) setMenuOpen(false);
      if (!letterWrapRef.current?.contains(target)) setLetterMenuOpen(false);
    }
    document.addEventListener("pointerdown", closeIfOutside);
    document.addEventListener("focusin", closeIfOutside);
    return () => {
      document.removeEventListener("pointerdown", closeIfOutside);
      document.removeEventListener("focusin", closeIfOutside);
    };
  }, [menuOpen, letterMenuOpen]);

  // Keyboard focus lives INSIDE the open menu: on the list once there are
  // options, otherwise on the menu box itself (so Esc still works while it
  // shows "Loading…" or an error). Re-runs when the menu's content changes,
  // because the element that had focus (e.g. the Retry button) may be gone.
  useEffect(() => {
    if (!menuOpen) return;
    (listRef.current ?? menuRef.current)?.focus();
  }, [menuOpen, resumes, resumesLoading, resumesError]);

  useEffect(() => {
    if (!letterMenuOpen) return;
    (letterListRef.current ?? letterMenuRef.current)?.focus();
  }, [letterMenuOpen, templates, templatesError]);

  // Keep the highlighted option visible when the list scrolls.
  useEffect(() => {
    if (!menuOpen) return;
    listRef.current?.children[activeIndex]?.scrollIntoView?.({ block: "nearest" });
  }, [menuOpen, activeIndex, resumes]);

  useEffect(() => {
    if (!letterMenuOpen) return;
    letterListRef.current?.children[letterActiveIndex]?.scrollIntoView?.({ block: "nearest" });
  }, [letterMenuOpen, letterActiveIndex, templates]);

  async function loadResumes() {
    setResumesLoading(true);
    setResumesError("");
    try {
      setResumes(await listMyResumes(token));
    } catch {
      setResumesError("Couldn't load your resumes.");
    } finally {
      setResumesLoading(false);
    }
  }

  async function reloadTemplates() {
    setTemplatesError("");
    setTemplates(null);
    try {
      setTemplates(await getTemplatesShared(token));
    } catch {
      setTemplatesError("Couldn't load your cover letter templates.");
    }
  }

  function openMenu() {
    // Start the highlight on the current choice (or the first resume).
    const current = resumes?.findIndex((r) => r.id === selected?.id) ?? -1;
    setActiveIndex(current >= 0 ? current : 0);
    setLetterMenuOpen(false);
    setMenuOpen(true);
    if (resumes === null && !resumesLoading) void loadResumes();
  }

  function closeMenu(returnFocus: boolean) {
    setMenuOpen(false);
    if (returnFocus) selectRef.current?.focus();
  }

  function choose(resume: Resume) {
    setSelected(resume);
    setError(""); // a new choice deserves a fresh try
    setGenerateError("");
    closeMenu(true);
  }

  function handleTriggerKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    // Enter and Space already click the button; arrows are the extra shortcut
    // listbox-style menus are expected to have.
    if (!menuOpen && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      openMenu();
    }
  }

  function handleListKeyDown(e: KeyboardEvent<HTMLUListElement>) {
    if (!resumes || resumes.length === 0) return;
    const last = resumes.length - 1;
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setActiveIndex((i) => Math.min(i + 1, last));
        break;
      case "ArrowUp":
        e.preventDefault();
        setActiveIndex((i) => Math.max(i - 1, 0));
        break;
      case "Home":
        e.preventDefault();
        setActiveIndex(0);
        break;
      case "End":
        e.preventDefault();
        setActiveIndex(last);
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        choose(resumes[Math.min(activeIndex, last)]);
        break;
    }
  }

  // Esc is handled on the menu box (not the list) so it also works while the
  // box only shows "Loading…" or an error.
  function handleMenuKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeMenu(true);
    }
  }

  // ---- Cover letter menu (same keyboard behaviour as the resume menu) ----

  // The options are every template, then "No cover letter" last.
  const letterOptions: (CoverLetterTemplate | null)[] = templates ? [...templates, null] : [];

  function openLetterMenu() {
    const current = letterOptions.findIndex((t) => (t === null ? chosenTemplate === null : t.id === chosenTemplate?.id));
    setLetterActiveIndex(current >= 0 ? current : 0);
    setMenuOpen(false);
    setLetterMenuOpen(true);
    if (templatesError) void reloadTemplates();
  }

  function closeLetterMenu(returnFocus: boolean) {
    setLetterMenuOpen(false);
    if (returnFocus) letterSelectRef.current?.focus();
  }

  function chooseLetter(template: CoverLetterTemplate | null) {
    setLetterChoice(template === null ? null : template.id);
    setGenerateError("");
    closeLetterMenu(true);
  }

  function handleLetterTriggerKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    if (!letterMenuOpen && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      openLetterMenu();
    }
  }

  function handleLetterListKeyDown(e: KeyboardEvent<HTMLUListElement>) {
    if (letterOptions.length === 0) return;
    const last = letterOptions.length - 1;
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setLetterActiveIndex((i) => Math.min(i + 1, last));
        break;
      case "ArrowUp":
        e.preventDefault();
        setLetterActiveIndex((i) => Math.max(i - 1, 0));
        break;
      case "Home":
        e.preventDefault();
        setLetterActiveIndex(0);
        break;
      case "End":
        e.preventDefault();
        setLetterActiveIndex(last);
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        chooseLetter(letterOptions[Math.min(letterActiveIndex, last)]);
        break;
    }
  }

  function handleLetterMenuKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeLetterMenu(true);
    }
  }

  // ---- Submitting ----

  // Sends the application (with the cover letter, if one is given) and
  // updates the card. `showError` decides where a failure message goes: the
  // card's alert, or the cover letter dialog (so edits aren't lost).
  // Returns true when the flow is over (applied, or the job is closed).
  async function submit(coverLetter: CoverLetterSubmit | undefined, showError: (text: string) => void) {
    if (submittingRef.current || !selected) return false;
    submittingRef.current = true;
    setSubmitting(true);
    setError("");
    setLetterError("");
    try {
      // `application` is the real row the backend just created, so the
      // listing can trust it instead of guessing what was saved.
      const { application } = await submitApplication(job.id, selected.id, token, coverLetter);
      setMessage(`Application sent to ${job.company}.`);
      setJustApplied(true);
      onApplied?.(application);
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // Already applied (e.g. from another tab): that is the state the user
        // wanted, so show it as Applied and pass on the backend's wording.
        setMessage(err.message);
        setJustApplied(true);
        return true;
      } else if (err instanceof ApiError) {
        showError(err.message);
        // We always send a resume_id, so a 400 can only be the job-closed
        // check (the backend runs it before it looks at the resume). It
        // won't change by retrying, so keep Apply disabled.
        if (err.status === 400) {
          setJobClosed(true);
          return true;
        }
        // 403/404 can mean the resume was deleted or changed elsewhere: drop
        // the cached list so the next time the menu opens it is fetched fresh.
        if (err.status === 403 || err.status === 404) setResumes(null);
        // Any other status (401 included): the backend's message is shown and
        // the selection is kept. There is no token-refresh flow to try.
      } else {
        // fetch() itself failed (offline, server down): its own message
        // ("Failed to fetch") would mean nothing to the user.
        showError("Couldn't reach the server. Please try again.");
      }
      return false;
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  }

  async function handleConfirm() {
    await submit(undefined, setError);
    setConfirmOpen(false);
  }

  // "Continue" in the first dialog: the confirmed text goes into a copy of
  // the Word template. On failure the text stays in the dialog to retry.
  async function handleContinue() {
    if (!draft || !letterText.trim() || buildingRef.current) return;
    buildingRef.current = true;
    setBuilding(true);
    setLetterError("");
    try {
      const built = await buildCoverLetter(job.id, draft.template_id, draft.paragraphs, letterText, token);
      setPreviewDraft({ ...built, source: "generated" });
      setPreviewError("");
      setLetterOpen(false);
      setPreviewOpen(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setLetterOpen(false);
        setMessage(err.message);
        setJustApplied(true);
      } else {
        setLetterError(err instanceof ApiError ? err.message : "Couldn't reach the server. Please try again.");
      }
    } finally {
      buildingRef.current = false;
      setBuilding(false);
    }
  }

  // "Back to text": the first dialog again, with the text as the user left it.
  function backToText() {
    setPreviewOpen(false);
    setLetterError("");
    setLetterOpen(true);
  }

  async function handleSendDraft() {
    if (!previewDraft) return;
    let failure = "";
    const done = await submit({ draft_id: previewDraft.draft_id }, (text) => {
      failure = text;
      setPreviewError(text);
    });
    if (done) {
      closeLetter();
      // e.g. the job closed meanwhile: the dialog is gone, so show it on the card.
      if (failure) setError(failure);
    }
  }

  // ---- Writing the letter ----

  async function handleApply() {
    setError("");
    setGenerateError("");
    if (!chosenTemplate) {
      // No cover letter: today's confirm dialog, unchanged.
      setConfirmOpen(true);
      return;
    }
    if (generatingRef.current || !selected) return;
    generatingRef.current = true;
    setGenerating(true);
    try {
      const result = await generateCoverLetter(job.id, selected.id, chosenTemplate.id, token);
      setDraft(result);
      setLetterText(result.text);
      setLetterError("");
      setLetterOpen(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setMessage(err.message);
        setJustApplied(true);
      } else if (err instanceof ApiError) {
        setGenerateError(err.message);
      } else {
        setGenerateError("Couldn't reach the server. Please try again.");
      }
    } finally {
      generatingRef.current = false;
      setGenerating(false);
    }
  }

  function applyWithoutLetter() {
    setGenerateError("");
    setConfirmOpen(true);
  }

  function closeLetter() {
    setLetterOpen(false);
    setPreviewOpen(false);
    setDraft(null);
    setLetterText("");
    setLetterError("");
    setPreviewDraft(null);
    setPreviewError("");
  }

  // Cancel (or Esc) in either dialog: nothing is sent. A built draft is just
  // left to expire on the server. If the user changed the letter (or uploaded
  // their own), check first so their work isn't lost by accident.
  function discardLetter() {
    if (submittingRef.current || buildingRef.current) return false;
    const changed = (draft && letterText !== draft.text) || previewDraft?.source === "uploaded";
    if (changed && !window.confirm("Discard this cover letter?")) return false;
    closeLetter();
    return true;
  }

  const describedBy = needsResume ? hintId : jobClosed && error ? errorId : undefined;

  let letterLabel = "Cover letter";
  if (noTemplates) letterLabel = "No cover letter template";
  else if (templates && chosenTemplate === null) letterLabel = "No cover letter";
  else if (chosenTemplate) {
    letterLabel = `Cover letter: ${chosenTemplate.name}${chosenTemplate.is_primary ? " (primary)" : ""}`;
  }

  const placeholdersLeft = PLACEHOLDER.test(letterText);

  return (
    <div className="cc-apply" ref={rootRef}>
      {applied ? (
        // Non-interactive. tabIndex -1 only lets focus land here after a
        // successful apply, since the Apply button that had it just vanished.
        <span className="cc-apply__applied" ref={appliedRef} tabIndex={-1}>
          <span aria-hidden="true">✓ </span>Applied
        </span>
      ) : (
        <>
          <div className="cc-apply__row">
            <div className="cc-apply__select" ref={resumeWrapRef}>
              <button
                type="button"
                ref={selectRef}
                className="cc-apply__btn cc-apply__btn--select"
                aria-haspopup="listbox"
                aria-expanded={menuOpen}
                // The visible label becomes the filename once a resume is
                // chosen, so spell out what the button is for.
                aria-label={selected ? `Selected resume: ${selected.filename}. Change resume` : "Select a resume"}
                disabled={busy}
                onClick={() => (menuOpen ? closeMenu(false) : openMenu())}
                onKeyDown={handleTriggerKeyDown}
              >
                <span className="cc-apply__label" title={selected?.filename}>
                  {selected ? selected.filename : "Select"}
                </span>
                <span className="cc-apply__caret" aria-hidden="true">▾</span>
              </button>

              {menuOpen && (
                <div className="cc-apply__menu" ref={menuRef} tabIndex={-1} onKeyDown={handleMenuKeyDown}>
                  {resumesLoading && <p className="cc-apply__note" role="status">Loading your resumes…</p>}

                  {!resumesLoading && resumesError && (
                    <div className="cc-apply__note">
                      <p className="cc-error" role="alert">{resumesError}</p>
                      <button type="button" className="cc-apply__retry" onClick={() => void loadResumes()}>
                        Try again
                      </button>
                    </div>
                  )}

                  {!resumesLoading && !resumesError && resumes && resumes.length === 0 && (
                    <p className="cc-apply__note">
                      You don't have any resumes yet. Upload one in your Profile tab.
                    </p>
                  )}

                  {!resumesLoading && !resumesError && resumes && resumes.length > 0 && (
                    // Focus stays on the <ul>; aria-activedescendant tells
                    // screen readers which option is highlighted.
                    <ul
                      id={listId}
                      ref={listRef}
                      className="cc-apply__list"
                      role="listbox"
                      tabIndex={-1}
                      aria-label="Your resumes"
                      aria-activedescendant={optionId(activeIndex)}
                      onKeyDown={handleListKeyDown}
                    >
                      {resumes.map((r, i) => (
                        <li
                          key={r.id}
                          id={optionId(i)}
                          role="option"
                          aria-selected={r.id === selected?.id}
                          className={`cc-apply__option ${i === activeIndex ? "is-active" : ""}`}
                          title={r.filename}
                          onClick={() => choose(r)}
                          onMouseEnter={() => setActiveIndex(i)}
                        >
                          <span className="cc-apply__option-name">{r.filename}</span>
                          {r.is_primary && <span className="cc-apply__tag">Primary</span>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>

            {/* US-15: which cover letter template to use (default: primary). */}
            <div className="cc-apply__select" ref={letterWrapRef}>
              <button
                type="button"
                ref={letterSelectRef}
                className="cc-apply__btn cc-apply__btn--letter"
                aria-haspopup="listbox"
                aria-expanded={letterMenuOpen}
                aria-label={`${letterLabel}. Change cover letter`}
                disabled={busy}
                onClick={() => (letterMenuOpen ? closeLetterMenu(false) : openLetterMenu())}
                onKeyDown={handleLetterTriggerKeyDown}
              >
                <span className="cc-apply__label" title={letterLabel}>
                  {letterLabel}
                </span>
                <span className="cc-apply__caret" aria-hidden="true">▾</span>
              </button>

              {letterMenuOpen && (
                <div className="cc-apply__menu" ref={letterMenuRef} tabIndex={-1} onKeyDown={handleLetterMenuKeyDown}>
                  {templatesLoading && (
                    <p className="cc-apply__note" role="status">Loading your templates…</p>
                  )}

                  {templatesError && (
                    <div className="cc-apply__note">
                      <p className="cc-error" role="alert">{templatesError}</p>
                      <button type="button" className="cc-apply__retry" onClick={() => void reloadTemplates()}>
                        Try again
                      </button>
                    </div>
                  )}

                  {noTemplates && (
                    <p className="cc-apply__note">
                      You don't have a cover letter template yet. Add one in your Profile tab to get an AI-written
                      cover letter with your applications.
                    </p>
                  )}

                  {templates && templates.length > 0 && (
                    <ul
                      id={letterListId}
                      ref={letterListRef}
                      className="cc-apply__list"
                      role="listbox"
                      tabIndex={-1}
                      aria-label="Cover letter templates"
                      aria-activedescendant={letterOptionId(letterActiveIndex)}
                      onKeyDown={handleLetterListKeyDown}
                    >
                      {letterOptions.map((t, i) => (
                        <li
                          key={t ? t.id : "none"}
                          id={letterOptionId(i)}
                          role="option"
                          aria-selected={t === null ? chosenTemplate === null : t.id === chosenTemplate?.id}
                          className={`cc-apply__option ${i === letterActiveIndex ? "is-active" : ""}`}
                          title={t ? t.name : undefined}
                          onClick={() => chooseLetter(t)}
                          onMouseEnter={() => setLetterActiveIndex(i)}
                        >
                          <span className="cc-apply__option-name">{t ? t.name : "No cover letter"}</span>
                          {t?.is_primary && <span className="cc-apply__tag">Primary</span>}
                          {t && !t.is_docx && <span className="cc-apply__tag">Old format</span>}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>

            <button
              type="button"
              ref={applyRef}
              className="cc-apply__btn cc-apply__btn--apply"
              // Native `disabled` (not just styling) so it can't be clicked or
              // tabbed to until a resume has been chosen.
              disabled={applyDisabled}
              aria-describedby={describedBy}
              onClick={() => void handleApply()}
            >
              {generating ? "Writing cover letter…" : submitting ? "Applying…" : "Apply"}
            </button>
          </div>

          {needsResume && (
            <p className="cc-apply__hint" id={hintId}>
              Select a resume first
            </p>
          )}

          {generateError && (
            <div className="cc-apply__gen-error">
              <p className="cc-error" role="alert">{generateError}</p>
              <div className="cc-apply__gen-actions">
                <button type="button" className="cc-apply__retry" onClick={() => void handleApply()}>
                  Try again
                </button>
                <button type="button" className="cc-apply__retry" onClick={applyWithoutLetter}>
                  Apply without cover letter
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {/* The live regions stay mounted (empty) in every state: screen readers
          only announce changes to a region that already exists. */}
      <p className="cc-apply__msg cc-success" role="status">{message}</p>
      <p className="cc-apply__msg cc-error" role="alert" id={errorId}>{error}</p>

      <dialog
        ref={dialogRef}
        className="cc-apply__dialog"
        aria-labelledby={dialogTitleId}
        aria-describedby={dialogTextId}
        // Esc fires "cancel" then "close". Don't let it dismiss the dialog
        // while the request is in flight, or its result would appear out of
        // nowhere. (Browsers may still close on a second Esc; that is safe,
        // the result then just shows inline.)
        onCancel={(e) => {
          if (submittingRef.current) e.preventDefault();
        }}
        // Esc and Cancel both end up here, so `confirmOpen` stays in sync
        // with what the browser actually did.
        onClose={() => setConfirmOpen(false)}
      >
        {selected && (
          <>
            <h3 className="cc-apply__dialog-title" id={dialogTitleId}>Confirm application</h3>
            <p className="cc-apply__dialog-text" id={dialogTextId}>
              Apply to {job.title} at {job.company} using {selected.filename}?
            </p>
            <div className="cc-apply__dialog-actions">
              <button
                type="button"
                className="cc-apply__btn cc-apply__btn--cancel"
                disabled={submitting}
                onClick={() => setConfirmOpen(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="cc-apply__btn cc-apply__btn--apply"
                disabled={submitting}
                onClick={handleConfirm}
              >
                {submitting ? "Applying…" : "Confirm"}
              </button>
            </div>
          </>
        )}
      </dialog>

      {/* US-15, step 1: review and edit the AI's text. */}
      <dialog
        ref={letterDialogRef}
        className="cc-apply__dialog cc-apply__dialog--letter"
        aria-labelledby={letterTitleId}
        // Esc: same rules as the Cancel button (ask before losing edits).
        onCancel={(e) => {
          e.preventDefault();
          discardLetter();
        }}
        onClose={() => setLetterOpen(false)}
      >
        {selected && draft && (
          <>
            <h3 className="cc-apply__dialog-title" id={letterTitleId}>Edit your cover letter</h3>
            <p className="cc-apply__dialog-text">
              {job.title} at {job.company}
              <br />
              <span className="cc-apply__dialog-meta">
                Resume: {selected.filename} · Template:{" "}
                {templates?.find((t) => t.id === draft.template_id)?.name ?? "your template"}
              </span>
            </p>

            {draft.missing_info.length > 0 && (
              <div className="cc-apply__missing">
                <p className="cc-apply__missing-title">Fill in before sending</p>
                <ul>
                  {draft.missing_info.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              </div>
            )}

            <label className="cc-apply__letter-label" htmlFor={letterTextId}>
              Cover letter (written with Gemini, edit anything you like)
            </label>
            <textarea
              id={letterTextId}
              className="cc-apply__letter"
              value={letterText}
              maxLength={MAX_LETTER_CHARS}
              rows={14}
              aria-describedby={letterCountId}
              disabled={building}
              onChange={(e) => setLetterText(e.target.value)}
            />
            <p className="cc-apply__letter-count" id={letterCountId}>
              {letterText.length.toLocaleString()} / {MAX_LETTER_CHARS.toLocaleString()} characters
            </p>

            {placeholdersLeft && (
              <p className="cc-apply__letter-warn">
                Your letter still has [placeholders] in it. You can still send it, but check them first.
              </p>
            )}

            <p className="cc-apply__msg cc-error" role="alert">{letterError}</p>

            <div className="cc-apply__dialog-actions">
              <button
                type="button"
                className="cc-apply__btn cc-apply__btn--cancel"
                disabled={building}
                onClick={() => discardLetter()}
              >
                Cancel
              </button>
              <button
                type="button"
                className="cc-apply__btn cc-apply__btn--apply"
                disabled={building || !letterText.trim()}
                onClick={() => void handleContinue()}
              >
                {building ? "Preparing…" : "Continue"}
              </button>
            </div>
          </>
        )}
      </dialog>

      {/* US-15, step 2: the Word file the recruiter will get. */}
      <CoverLetterPreviewDialog
        open={previewOpen}
        draft={previewDraft}
        jobId={job.id}
        company={job.company}
        token={token}
        sending={submitting}
        error={previewError}
        onUploaded={(uploaded) => {
          setPreviewError("");
          setPreviewDraft(uploaded);
        }}
        onBack={backToText}
        onConfirm={() => void handleSendDraft()}
        onCancel={() => discardLetter()}
      />
    </div>
  );
}
