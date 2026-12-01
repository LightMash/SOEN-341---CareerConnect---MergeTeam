import { useEffect, useRef, useState } from "react";
import { renderAsync } from "docx-preview";
import "../styles/coverLetter.css";

// US-15: shows a cover letter .docx the way Word would (logo, header, fonts,
// layout), rendered in the browser with docx-preview, with zoom controls.
// Used by the apply flow's review dialog (CoverLetterPreviewDialog.tsx) and
// by My Applications. It only renders the Blob it is given; fetching the
// file is the caller's job.

const MIN_ZOOM = 50;
const MAX_ZOOM = 200;
const ZOOM_STEP = 25;

interface CoverLetterPreviewProps {
  file: Blob;
  // What the preview is, for screen readers (e.g. "Cover letter preview").
  label: string;
}

function clampZoom(value: number) {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value));
}

// The zoom that makes a page `pageWidth` wide fit in the viewport, or null
// when there's nothing to measure yet (or no layout, as in the tests).
function fitPercent(viewport: HTMLDivElement | null, pageWidth: number): number | null {
  if (!viewport || pageWidth === 0 || viewport.clientWidth === 0) return null;
  // Leave a little room (the viewport's padding and a scrollbar) so the page
  // doesn't touch the edges.
  return clampZoom(Math.floor(((viewport.clientWidth - 32) / pageWidth) * 100));
}

export default function CoverLetterPreview({ file, label }: CoverLetterPreviewProps) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const pageRef = useRef<HTMLDivElement>(null);

  const [rendering, setRendering] = useState(true);
  const [renderError, setRenderError] = useState("");
  const [zoom, setZoom] = useState(100); // percent
  // The rendered page's size at 100%, so the scroll area can match the zoom.
  const [pageSize, setPageSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    let active = true;
    const page = pageRef.current;
    if (!page) return;
    setRendering(true);
    setRenderError("");
    page.innerHTML = "";
    renderAsync(file, page, undefined, { inWrapper: true, breakPages: true })
      .then(() => {
        if (!active) return;
        const size = { width: page.scrollWidth, height: page.scrollHeight };
        setPageSize(size);
        // A page wider than the space it has starts at "fit to width", so
        // there's no sideways scrolling. Smaller pages stay at 100%.
        const fit = fitPercent(viewportRef.current, size.width);
        if (fit !== null && fit < 100) setZoom(fit);
      })
      .catch(() => {
        if (active) setRenderError("Couldn't show this cover letter. You can still download it.");
      })
      .finally(() => {
        if (active) setRendering(false);
      });
    return () => {
      active = false;
    };
  }, [file]);

  function fitToWidth() {
    const fit = fitPercent(viewportRef.current, pageSize.width);
    if (fit !== null) setZoom(fit);
  }

  // Zoom in/out snap to the 25% steps (so 87% from "fit" goes to 100% or 75%).
  function zoomIn() {
    setZoom((z) => clampZoom(Math.floor(z / ZOOM_STEP) * ZOOM_STEP + ZOOM_STEP));
  }

  function zoomOut() {
    setZoom((z) => clampZoom(Math.ceil(z / ZOOM_STEP) * ZOOM_STEP - ZOOM_STEP));
  }

  const scale = zoom / 100;

  return (
    <div className="cc-cl-viewer" role="region" aria-label={label}>
      <div className="cc-cl-preview__zoom" role="group" aria-label="Zoom">
        <button type="button" className="cc-small-btn" aria-label="Zoom out" disabled={zoom <= MIN_ZOOM} onClick={zoomOut}>
          −
        </button>
        <span className="cc-cl-preview__percent" aria-live="polite">
          {zoom}%
        </span>
        <button type="button" className="cc-small-btn" aria-label="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={zoomIn}>
          +
        </button>
        <button type="button" className="cc-small-btn" onClick={fitToWidth} disabled={rendering}>
          Fit to width
        </button>
      </div>

      <div className="cc-cl-preview__viewport" ref={viewportRef} data-testid="cover-letter-viewport">
        {rendering && (
          <p className="cc-apply__note" role="status">
            Loading your cover letter…
          </p>
        )}
        {renderError && (
          <p className="cc-error" role="alert">
            {renderError}
          </p>
        )}
        {/* The sizer takes the zoomed size so the scrollbars match; the page
            inside is scaled with a CSS transform. */}
        <div
          className="cc-cl-preview__sizer"
          style={{ width: pageSize.width * scale || undefined, height: pageSize.height * scale || undefined }}
        >
          <div
            ref={pageRef}
            className="cc-cl-preview__page"
            data-testid="cover-letter-page"
            style={{ transform: `scale(${scale})` }}
          />
        </div>
      </div>
    </div>
  );
}
