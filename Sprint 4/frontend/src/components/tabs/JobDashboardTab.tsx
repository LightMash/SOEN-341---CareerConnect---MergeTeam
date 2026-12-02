import { useEffect, useRef, useState } from "react";
import type { User, Job, JobFilters } from "../../api";
import { listJobs, listMyApplications } from "../../api";
import ApplyControls from "../ApplyControls";
import ListingMatchDetails from "../../features/matching/ListingMatchDetails";
import QualifiedOnlyToggle from "../../features/matching/QualifiedOnlyToggle";
import StudyPartnerPanel from "../StudyPartnerPanel";
import { RefreshIcon } from "../icons";
import { listSavedJobs, saveJob, unsaveJob } from "../../savedJobsApi";
import "../../styles/savedJobs.css";

// CSS style
import "../../styles/jobs.css";

// Empty filter state, also used by the Clear button
const EMPTY_FILTERS: JobFilters = {
  q: "",
  location: "",
  category: "",
  job_type: "",
  work_from: "",
};

// How long to wait after the last keystroke before refetching (ms)
const DEBOUNCE_MS = 350;

// Formats the optional salary range, e.g. "$50,000 – $65,000"
function formatSalary(min: number | null, max: number | null): string | null {
  const fmt = (n: number) =>
    n.toLocaleString("en-CA", { style: "currency", currency: "CAD", maximumFractionDigits: 0 });
  if (min !== null && max !== null) return `${fmt(min)} – ${fmt(max)}`;
  if (min !== null) return `From ${fmt(min)}`;
  if (max !== null) return `Up to ${fmt(max)}`;
  return null;
}

// The default tab. Job seekers see the job listings (Sprint 2 job-search feature).
// Recruiters will see their tools here as well.
export default function JobDashboardTab({ user, token }: { user: User; token: string }) {
  const isSeeker = user.role === "job_seeker";

  // What the inputs show right now (updates on every keystroke)
  const [filters, setFilters] = useState<JobFilters>(EMPTY_FILTERS);
  // The filters actually sent to the API, lagging behind `filters` by DEBOUNCE_MS
  const [debouncedFilters, setDebouncedFilters] = useState<JobFilters>(EMPTY_FILTERS);

  const [jobs, setJobs] = useState<Job[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  // Id of the card whose details are expanded (only one at a time)
  const [openId, setOpenId] = useState<number | null>(null);
  // The job whose Study partner panel is open (one at a time, like the details)
  const [studyJob, setStudyJob] = useState<Job | null>(null);

  // Ids of the jobs this user already applied to, so those cards show
  // "Applied" instead of the Apply controls (also after a page refresh).
  const [appliedIds, setAppliedIds] = useState<Set<number>>(new Set());
  // Apply controls wait for this, so a card never offers "Apply" for a job
  // that is about to turn out to be already applied. It becomes true even if
  // the request fails: the backend rejects a duplicate with a 409 anyway, and
  // ApplyControls turns that into "Applied".
  const [applicationsLoaded, setApplicationsLoaded] = useState(false);

  // US-10: load favourites once when this tab mounts; never request per card.
  const [savedIds, setSavedIds] = useState<Set<number>>(new Set());
  const [savedLoaded, setSavedLoaded] = useState(false);
  const [savedLoadError, setSavedLoadError] = useState("");
  const [savingIds, setSavingIds] = useState<Set<number>>(new Set());
  const [saveErrors, setSaveErrors] = useState<Record<number, string>>({});
  const savingRef = useRef(new Set<number>());

  useEffect(() => {
    if (!isSeeker) return;
    let cancelled = false;
    setSavedLoaded(false);
    setSavedLoadError("");
    listSavedJobs(token)
      .then((saved) => {
        if (!cancelled) setSavedIds(new Set(saved.map((job) => job.id)));
      })
      .catch((err: Error) => {
        if (!cancelled) setSavedLoadError(err.message);
      })
      .finally(() => {
        if (!cancelled) setSavedLoaded(true);
      });
    return () => { cancelled = true; };
  }, [token, isSeeker]);

  async function toggleSaved(jobId: number) {
    if (!savedLoaded || savedLoadError || savingRef.current.has(jobId)) return;
    savingRef.current.add(jobId); // synchronous: blocks double-clicks before a re-render
    setSavingIds((prev) => new Set(prev).add(jobId));
    setSaveErrors((prev) => ({ ...prev, [jobId]: "" }));
    const alreadySaved = savedIds.has(jobId);
    try {
      if (alreadySaved) await unsaveJob(jobId, token);
      else await saveJob(jobId, token);
      setSavedIds((prev) => {
        const next = new Set(prev);
        if (alreadySaved) next.delete(jobId);
        else next.add(jobId);
        return next;
      });
    } catch (err) {
      setSaveErrors((prev) => ({
        ...prev,
        [jobId]: err instanceof Error ? err.message : "Couldn't update saved job.",
      }));
    } finally {
      savingRef.current.delete(jobId);
      setSavingIds((prev) => {
        const next = new Set(prev);
        next.delete(jobId);
        return next;
      });
    }
  }


  // "Only show jobs I qualify for": ids to keep, or null to show every loaded job.
  const [qualifiedIds, setQualifiedIds] = useState<Set<number> | null>(null);
  const shownJobs = qualifiedIds ? jobs.filter((job) => qualifiedIds.has(job.id)) : jobs;

  const [reloadKey, setReloadKey] = useState(0);
  // Debounce: each change restarts the timer, so only the last value
  // after the user stops typing makes it through.
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedFilters(filters), DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [filters]);

  // Fetch whenever the debounced filters change. `cancelled` drops responses
  // from older requests that finish after a newer one started.
  useEffect(() => {
    if (!isSeeker) return;
    let cancelled = false;
    setLoading(true);
    setError("");

    listJobs(debouncedFilters, token)
      .then((data) => {
        if (!cancelled) setJobs(data);
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [debouncedFilters, token, isSeeker, reloadKey]);

  // Load the user's applications ONCE for the whole listing (never once per
  // card) and keep just the job ids.
  useEffect(() => {
    if (!isSeeker) return;
    let cancelled = false;
    listMyApplications(token)
      .then((applications) => {
        if (!cancelled) setAppliedIds(new Set(applications.map((a) => a.job_id)));
      })
      .catch(() => {
        /* see applicationsLoaded above: the 409 on a duplicate is the safety net */
      })
      .finally(() => {
        if (!cancelled) setApplicationsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [token, isSeeker, reloadKey]);

  // One handler for every input/select, keyed by the filter name
  function updateFilter(key: keyof JobFilters, value: string) {
    setFilters((prev) => ({ ...prev, [key]: value }));
  }

  // Clear skips the debounce since there's nothing to wait for
  function clearFilters() {
    setFilters(EMPTY_FILTERS);
    setDebouncedFilters(EMPTY_FILTERS);
  }

  function reload() {
    setDebouncedFilters(filters);
    setReloadKey((n) => n + 1);
  }

  const hasFilters = Object.values(filters).some((v) => v && v.trim());

  // Fragment (<>) instead of a wrapper <div>: the parent <main className="cc-main">
  // is a flex column with a gap, and fragments let this tab's header and
  // sections be its direct children so that spacing applies to them.
  return (
    <>
      <header className="cc-main-head">
        <div>
          <h1 className="cc-title">Job Dashboard</h1>
          <p className="cc-subtitle">
            {isSeeker
              ? "Browse and track opportunities."
              : "Your recruiter tools will live here."}
          </p>
        </div>
      </header>

      {isSeeker ? (
        <section className="cc-section cc-jobs-section">
          <div className="cc-section-head cc-jobs-head">
            <div>
              <h2 className="cc-section-title">Job Listings</h2>
              {/* Result count gives the header something useful on the left */}
              {!error && (
                <p className="cc-subtitle">
                  {jobs.length} {jobs.length === 1 ? "job" : "jobs"}
                </p>
              )}
            </div>
            <button
              type="button"
              className={`cc-job-button cc-refresh-btn${loading ? " is-loading" : ""}`}
              onClick={reload}
              disabled={loading}
            >
              <RefreshIcon size={16} />
              Refresh
            </button>
          </div>

          {savedLoadError && <p className="cc-error" role="alert">Couldn't load saved jobs: {savedLoadError}</p>}

          {/* Search bar + filters */}
          <div className="cc-job-filters">
            <input
              className="cc-input cc-job-search"
              type="search"
              placeholder="Search title, company, keywords…"
              aria-label="Search jobs"
              value={filters.q}
              onChange={(e) => updateFilter("q", e.target.value)}
            />
            <input
              className="cc-input"
              placeholder="Location"
              aria-label="Location"
              value={filters.location}
              onChange={(e) => updateFilter("location", e.target.value)}
            />
            <input
              className="cc-input"
              placeholder="Category"
              aria-label="Category"
              value={filters.category}
              onChange={(e) => updateFilter("category", e.target.value)}
            />
            <select
              className="cc-input"
              aria-label="Job type"
              value={filters.job_type}
              onChange={(e) => updateFilter("job_type", e.target.value)}
            >
              <option value="">Any type</option>
              <option value="Full-time">Full-time</option>
              <option value="Part-time">Part-time</option>
              <option value="Internship">Internship</option>
              <option value="Contract">Contract</option>
            </select>
            <select
              className="cc-input"
              aria-label="Work from"
              value={filters.work_from}
              onChange={(e) => updateFilter("work_from", e.target.value)}
            >
              <option value="">Any setting</option>
              <option value="On-site">On-site</option>
              <option value="Remote">Remote</option>
              <option value="Hybrid">Hybrid</option>
            </select>
            <button
              type="button"
              className="cc-link cc-job-clear"
              onClick={clearFilters}
              disabled={!hasFilters}
            >
              Clear filters
            </button>
          </div>

          <QualifiedOnlyToggle jobIds={jobs.map((job) => job.id)} token={token} onChange={setQualifiedIds} />

          {/* Status: loading, error, or empty results */}
          {/* Only show the text loader on the very first load */}
          {loading && jobs.length === 0 && <p className="cc-muted">Loading jobs…</p>}
          {!loading && error && (
            <p className="cc-error" role="alert">
              {error}
            </p>
          )}
          {!loading && !error && jobs.length === 0 && (
            <p className="cc-muted">
              {hasFilters ? "No jobs match your filters." : "No jobs posted yet."}
            </p>
          )}

          {!loading && !error && jobs.length > 0 && shownJobs.length === 0 && (
            <p className="cc-muted">None of these jobs match your qualifications yet.</p>
          )}

          {/* AI study partner for the chosen job (opened from its card) */}
          {studyJob && (
            <StudyPartnerPanel
              key={studyJob.id}
              job={studyJob}
              token={token}
              onClose={() => setStudyJob(null)}
            />
          )}

          {/* Listings: clicking "View details" expands the card in place */}
          {!error && shownJobs.length > 0 && (
            <ul className={`cc-jobs-list${loading ? " is-stale" : ""}`} aria-busy={loading}>
              {shownJobs.map((job) => {
                const isOpen = openId === job.id;
                const salary = formatSalary(job.salary_min, job.salary_max);
                return (
                  <li key={job.id} className="cc-job-card">
                    <h3>{job.title}</h3>
                    <p className="cc-card-meta">{job.company} | {job.location}</p>
                    <ul className="cc-chips">
                      <li className="cc-chip">{job.category}</li>
                      <li className="cc-chip">{job.job_type}</li>
                      <li className="cc-chip">{job.work_from}</li>
                    </ul>

                    {isOpen && (
                      <div className="cc-job-details" id={`job-details-${job.id}`}>
                        {salary && <p><strong>Salary:</strong> {salary}</p>}
                        <p className="cc-muted">
                          Posted {new Date(job.created_at).toLocaleDateString("en-CA")}
                        </p>
                        {/* cc-prewrap keeps the recruiter's line breaks */}
                        <p className="cc-prewrap">{job.description}</p>
                        <ListingMatchDetails jobId={job.id} token={token} />
                      </div>
                    )}

                    <div className="cc-job-actions">
                      <button
                        type="button"
                        className="cc-job-button"
                        aria-expanded={isOpen}
                        aria-controls={`job-details-${job.id}`}
                        onClick={() => setOpenId(isOpen ? null : job.id)}
                      >
                        {isOpen ? "Hide details" : "View details"}
                      </button>
                      <button
                        type="button"
                        className="cc-job-button"
                        aria-expanded={studyJob?.id === job.id}
                        aria-controls={`study-partner-${job.id}`}
                        onClick={() => setStudyJob(studyJob?.id === job.id ? null : job)}
                      >
                        Study with AI
                      </button>
                      {isSeeker && (
                        <button
                          type="button"
                          className="cc-job-button cc-job-save"
                          aria-pressed={savedIds.has(job.id)}
                          disabled={!savedLoaded || Boolean(savedLoadError) || savingIds.has(job.id)}
                          onClick={() => void toggleSaved(job.id)}
                        >
                          {savingIds.has(job.id) ? "Saving…" : savedIds.has(job.id) ? "★ Saved" : "☆ Save"}
                        </button>
                      )}
                    </div>
                    {saveErrors[job.id] && <p className="cc-job-save-error" role="alert">{saveErrors[job.id]}</p>}

                    {/* Search only returns open jobs, so every card here can
                        take an application. The controls handle picking a
                        resume, the confirmation and the error messages. */}
                    {applicationsLoaded && (
                      <ApplyControls
                        job={job}
                        token={token}
                        alreadyApplied={appliedIds.has(job.id)}
                        onApplied={(application) =>
                          setAppliedIds((prev) => new Set(prev).add(application.job_id))
                        }
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      ) : (
        <section className="cc-section">
          <h2 className="cc-section-title">Recruiter Tools</h2>
          <div className="cc-soon">
            <p>Posting and managing jobs is coming soon.</p>
          </div>
        </section>
      )}
    </>
  );
}