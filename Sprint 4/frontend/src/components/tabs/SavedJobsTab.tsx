import { useEffect, useRef, useState } from "react";
import { listSavedJobs, unsaveJob, type SavedJob } from "../../savedJobsApi";
import "../../styles/savedJobs.css";

export default function SavedJobsTab({ token }: { token: string }) {
  const [jobs, setJobs] = useState<SavedJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [removeErrors, setRemoveErrors] = useState<Record<number, string>>({});
  const [removingIds, setRemovingIds] = useState<Set<number>>(new Set());
  const removingRef = useRef(new Set<number>());
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    listSavedJobs(token)
      .then((data) => {
        if (!cancelled) {
          setJobs([...data].sort((a, b) =>
            Date.parse(b.saved_at) - Date.parse(a.saved_at) || b.id - a.id
          ));
        }
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => { cancelled = true; };
  }, [token, reloadKey]);

  async function remove(id: number) {
    if (removingRef.current.has(id)) return;
    removingRef.current.add(id);
    setRemovingIds((prev) => new Set(prev).add(id));
    setRemoveErrors((prev) => ({ ...prev, [id]: "" }));
    try {
      await unsaveJob(id, token);
      setJobs((prev) => prev.filter((job) => job.id !== id));
    } catch (err) {
      setRemoveErrors((prev) => ({ ...prev, [id]: err instanceof Error ? err.message : "Couldn't remove job." }));
    } finally {
      removingRef.current.delete(id);
      setRemovingIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  }

  return (
    <>
      <header className="cc-main-head">
        <div>
          <h1 className="cc-title">Saved jobs</h1>
          <p className="cc-subtitle">Jobs you've bookmarked for later.</p>
        </div>
      </header>
      <section className="cc-section cc-saved-section">
        <h2 className="cc-section-title">Your saved jobs</h2>
        {loading && <p className="cc-muted" role="status">Loading saved jobs…</p>}
        {!loading && error && (
          <div>
            <p className="cc-error" role="alert">{error}</p>
            <button type="button" className="cc-job-button" onClick={() => setReloadKey((n) => n + 1)}>Retry</button>
          </div>
        )}
        {!loading && !error && jobs.length === 0 && (
          <p className="cc-muted">You haven't saved any jobs yet.</p>
        )}
        {!loading && !error && jobs.length > 0 && (
          <ul className="cc-saved-list">
            {jobs.map((job) => (
              <li className="cc-saved-card" key={job.id}>
                <div className="cc-saved-card-head">
                  <h3>{job.title}</h3>
                  {!job.is_open && <span className="cc-saved-closed">Closed</span>}
                </div>
                <p className="cc-card-meta">{job.company} | {job.location}</p>
                <p className="cc-muted cc-saved-date">Saved {new Date(job.saved_at).toLocaleDateString("en-CA", { year: "numeric", month: "short", day: "numeric" })}</p>
                <button type="button" className="cc-job-button" disabled={removingIds.has(job.id)} onClick={() => void remove(job.id)}>
                  {removingIds.has(job.id) ? "Removing…" : "Remove"}
                </button>
                {removeErrors[job.id] && <p role="alert" className="cc-error">{removeErrors[job.id]}</p>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
