import { useState } from "react";
import {
  formatHdfsTemplate,
  HDFS_FEATURE_NAMES,
  isValidHdfsAnalysis
} from "./hdfsAnalysisUtils.js";
import hdfsTemplatesCsv from "../../data/hdfs/preprocessed/HDFS.log_templates.csv?raw";
import "./HdfsAnalysis.css";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";
const MAX_UPLOAD_SIZE_BYTES = 2 * 1024 * 1024;
const emptyState = { file: null, loading: false, error: null, result: null };

function parseCsvRows(csv) {
  const rows = [];
  let row = [];
  let value = "";
  let inQuotes = false;

  for (let index = 0; index < csv.length; index += 1) {
    const character = csv[index];
    if (character === '"') {
      if (inQuotes && csv[index + 1] === '"') {
        value += '"';
        index += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (character === "," && !inQuotes) {
      row.push(value);
      value = "";
    } else if ((character === "\n" || character === "\r") && !inQuotes) {
      if (character === "\r" && csv[index + 1] === "\n") index += 1;
      row.push(value);
      if (row.some((cell) => cell.length > 0)) rows.push(row);
      row = [];
      value = "";
    } else {
      value += character;
    }
  }

  if (inQuotes) {
    throw new Error("The HDFS template catalog contains an unterminated CSV field.");
  }
  if (value.length > 0 || row.length > 0) rows.push([...row, value]);
  return rows;
}

function buildEventTemplateMap(csv) {
  const [headers, ...rows] = parseCsvRows(csv);
  if (headers?.[0]) headers[0] = headers[0].replace(/^\uFEFF/, "");
  const eventIdIndex = headers?.indexOf("EventId") ?? -1;
  const templateIndex = headers?.indexOf("EventTemplate") ?? -1;
  if (eventIdIndex < 0 || templateIndex < 0) {
    throw new Error("The HDFS template catalog is missing required columns.");
  }

  return new Map(
    rows
      .filter((row) => row[eventIdIndex] && row[templateIndex])
      .map((row) => [row[eventIdIndex], row[templateIndex]])
  );
}

const HDFS_EVENT_TEMPLATES = buildEventTemplateMap(hdfsTemplatesCsv);

function getEventDescription(event, candidates = []) {
  const candidate = candidates.find(
    (item) => item.event_id === event.event_id
      && item.line_number === event.line_number
  ) || candidates.find((item) => item.event_id === event.event_id);
  const template = candidate?.template
    || HDFS_EVENT_TEMPLATES.get(event.event_id);

  if (template) return formatHdfsTemplate(template);
  if (event.candidate_event_ids?.length) {
    return `The event could match ${event.candidate_event_ids.join(", ")}.`;
  }
  return "The event description is unavailable.";
}

function getEventLabel(event) {
  if (event.event_id) return `Event ${event.event_id}`;
  if (event.candidate_event_ids?.length) {
    return `Possible event types: ${event.candidate_event_ids.join(", ")}`;
  }
  return "Unidentified event";
}

function HdfsEventTimeline({ events, candidates = [] }) {
  return (
    <ol className="hdfs-event-timeline">
      {events.map((event) => {
        const candidate = candidates.find(
          (item) => item.event_id === event.event_id
            && item.line_number === event.line_number
        ) || candidates.find((item) => item.event_id === event.event_id);

        return (
          <li
            className={candidate ? "possible-cause-event" : ""}
            key={`${event.line_number}-${event.event_id || "unknown"}`}
          >
            <div className="hdfs-event-labels">
              <span className="hdfs-status-badge observed">Observed event</span>
              {candidate && (
                <span className="hdfs-status-badge possible">
                  Possible cause · not confirmed · rank {candidate.rank}
                </span>
              )}
            </div>
            <h4>{getEventDescription(event, candidates)}</h4>
            <p>
              {getEventLabel(event)}
              {event.line_number ? ` · Source line ${event.line_number}` : ""}
            </p>
            <time dateTime={event.timestamp || undefined}>
              {event.timestamp || "Timestamp unavailable"}
            </time>
          </li>
        );
      })}
    </ol>
  );
}

function HdfsBlockCard({ block, index, incidents, isolationForestStatus }) {
  const blockIncidents = incidents.filter(
    (incident) => incident.block_id === block.block_id
  );
  const rootCauseCandidates = blockIncidents.flatMap(
    (incident) => incident.root_cause_candidates
  );
  const prediction = block.random_forest_prediction;
  const predictionState = !block.model_eligible || !prediction
    ? "insufficient"
    : prediction.toLowerCase();
  const predictionExplanation = prediction === "Normal"
    ? "No unusual event-count pattern was identified by the primary model."
    : prediction === "Anomaly"
      ? "The primary model found an unusual event-count pattern to review."
      : "This block has no model-feature events, so it could not be assessed.";
  const investigationState = !block.model_eligible
    ? "insufficient"
    : prediction === "Anomaly"
      ? (blockIncidents.length > 0 ? "possible" : "insufficient")
      : "normal";
  const investigationStatus = !block.model_eligible
    ? "Not assessed: insufficient model features"
    : prediction === "Anomaly" && blockIncidents.length > 0
      ? `${blockIncidents.length} investigation${blockIncidents.length === 1 ? "" : "s"} available`
      : prediction === "Anomaly"
        ? "Flagged for review; no investigation details returned"
        : "No root-cause investigation generated";

  return (
    <article className="hdfs-block-card">
      <header className="hdfs-block-heading">
        <div>
          <span className="hdfs-block-index">BLOCK {index + 1}</span>
          <h3 className="hdfs-block-id">{block.block_id}</h3>
          <p>{block.event_count} observed event{block.event_count === 1 ? "" : "s"}</p>
        </div>
        <span className={`hdfs-status-badge ${predictionState}`}>
          {prediction || "Insufficient features"}
        </span>
      </header>

      <div className="hdfs-block-analysis">
        <section className={`hdfs-block-result ${predictionState}`}>
          <h4>Random Forest result</h4>
          <p>{predictionExplanation}</p>
        </section>
        <section className="hdfs-investigation-status">
          <h4>Investigation status</h4>
          <span className={`hdfs-status-badge ${investigationState}`}>
            {investigationStatus}
          </span>
        </section>
      </div>

      {block.excluded_event_ids.length > 0 && (
        <p className="hdfs-excluded-events">
          Event types not used by the model: {block.excluded_event_ids.join(", ")}
        </p>
      )}

      <details className="hdfs-model-details">
        <summary>Supporting model and agreement</summary>
        <div className="hdfs-supporting-check">
          <div>
            <strong>Isolation Forest</strong>
            <span>
              {block.isolation_forest_prediction
                || (block.model_eligible ? "Not available" : "Not assessed")}
            </span>
          </div>
          <div>
            <strong>Model agreement</strong>
            <span>{block.model_agreement}</span>
          </div>
          {block.isolation_forest_prediction == null && (
            <p>
              {isolationForestStatus === "available"
                ? "No supporting prediction was returned for this block."
                : "This supporting prediction is unavailable for this upload; that is expected, not an error."}
            </p>
          )}
        </div>
      </details>

      <details className="hdfs-features-details">
        <summary>Feature counts used by the model (28)</summary>
        <dl className="hdfs-feature-grid">
          {HDFS_FEATURE_NAMES.map((name) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{block.feature_counts[name]}</dd>
            </div>
          ))}
        </dl>
      </details>

      {block.events.length > 0 && (
        <details className="hdfs-events-details">
          <summary>Observed event timeline ({block.events.length})</summary>
          <HdfsEventTimeline
            events={block.events}
            candidates={rootCauseCandidates}
          />
        </details>
      )}
    </article>
  );
}

function HdfsIncidentCard({ incident, index }) {
  const candidates = incident.root_cause_candidates;
  const hasCandidates = candidates.length > 0;
  const severity = incident.severity.toLowerCase();
  const confidence = incident.confidence.toLowerCase();
  const severityLabel = severity === "high"
    ? "High severity evidence"
    : severity === "undetermined"
      ? "Severity undetermined"
      : incident.severity.replaceAll("_", " ");
  const confidenceLabel = confidence === "insufficient evidence"
    ? "Insufficient evidence"
    : `${incident.confidence.replaceAll("_", " ")} confidence`;
  const severityExplanation = severity === "high"
    ? "A recognized failure-type event was observed. This is severity evidence, not a confirmed cause or impact."
    : severity === "undetermined"
      ? "The observed events did not provide enough recognized failure evidence to assign severity."
      : `Severity reported by the analysis: ${incident.severity.replaceAll("_", " ")}.`;

  return (
    <article className="hdfs-incident-card">
      <header className="hdfs-incident-heading">
        <div>
          <span className="hdfs-block-index">INVESTIGATION {index + 1}</span>
          <h3 className="hdfs-block-id">{incident.block_id}</h3>
          <p>
            {incident.event_count} observed event{incident.event_count === 1 ? "" : "s"}
            {" · "}
            {incident.start_timestamp || "Start time unavailable"}
            {incident.end_timestamp && incident.end_timestamp !== incident.start_timestamp
              ? ` — ${incident.end_timestamp}`
              : ""}
          </p>
        </div>
        <div className="hdfs-incident-badges">
          <span className={`hdfs-status-badge ${hasCandidates ? "possible" : "insufficient"}`}>
            {hasCandidates ? "Possible root cause · not confirmed" : "Insufficient evidence"}
          </span>
          <span className={`hdfs-severity ${severity}`}>
            {severityLabel}
          </span>
          <span className={`hdfs-confidence ${confidence === "insufficient evidence" ? "insufficient" : ""}`}>
            {confidenceLabel}
          </span>
        </div>
      </header>

      <p className="hdfs-incident-explanation">
        These events share block ID {incident.block_id}
        {incident.temporal_correlation_available
          ? " and have usable timestamps for event grouping."
          : ". Time-based grouping is limited because one or more timestamps are unavailable."}
      </p>

      <section className="hdfs-cause-evidence">
        <div className="hdfs-cause-heading">
          <h4>{hasCandidates ? "Possible failure event" : "No possible failure event identified"}</h4>
          <span className={`hdfs-status-badge ${hasCandidates ? "possible" : "insufficient"}`}>
            {hasCandidates ? "Possible cause" : "Insufficient evidence"}
          </span>
        </div>
        {hasCandidates ? (
          <ol>
            {candidates.map((candidate) => (
              <li key={`${candidate.rank}-${candidate.line_number}-${candidate.event_id}`}>
                <div className="hdfs-candidate-heading">
                  <strong>
                    {candidate.rank === 1 ? "Leading possibility" : `Other possibility · rank ${candidate.rank}`}
                  </strong>
                </div>
                <h5>{getEventDescription(candidate, candidates)}</h5>
                <p>{candidate.reason}</p>
                <small>
                  Event {candidate.event_id} · {candidate.evidence_count} observed occurrence{candidate.evidence_count === 1 ? "" : "s"}
                  {" · "}Source line {candidate.line_number}
                  {candidate.timestamp ? ` · ${candidate.timestamp}` : ""}
                </small>
              </li>
            ))}
          </ol>
        ) : (
          <p className="hdfs-insufficient-explanation">
            No recognized failure-event pattern was available to rank among these observed events.
            This means the evidence is insufficient to suggest a cause; it does not prove that no
            failure occurred.
          </p>
        )}
        <div className="hdfs-severity-evidence">
          <strong>Severity evidence</strong>
          <p>{severityExplanation}</p>
        </div>
      </section>

      <details className="hdfs-analysis-details">
        <summary>How the investigation was grouped</summary>
        <p>{incident.explanation}</p>
      </details>

      <details className="hdfs-incident-events">
        <summary>View observed event timeline ({incident.events.length})</summary>
        <p className="hdfs-timeline-key">
          Observed events come from the uploaded log. A “Possible cause” label is an inference, not confirmation.
        </p>
        <HdfsEventTimeline events={incident.events} candidates={candidates} />
      </details>
    </article>
  );
}

const SIMPLE_CAUSE_LABELS = {
  E4: "Exception while serving a block",
  E7: "Write operation exception",
  E10: "Packet response exception",
  E12: "Error writing a block copy",
  E14: "Error receiving a block",
  E17: "Block transfer failure",
  E20: "Unexpected block deletion error",
  E28: "Block-to-file mismatch",
  E29: "Replication timeout"
};

function getSimpleConfidence(confidence) {
  if (confidence === "moderate") {
    return "Some supporting evidence (moderate confidence)";
  }
  if (confidence === "low") {
    return "Limited supporting evidence (low confidence)";
  }
  return "Confidence not available (insufficient evidence)";
}

function HdfsSimpleInvestigation({ incident, index }) {
  const leadingCandidate = incident.root_cause_candidates[0];
  const hasCandidate = Boolean(leadingCandidate);

  return (
    <article className="hdfs-simple-investigation">
      <header>
        <div>
          <span className="hdfs-block-index">INVESTIGATION {index + 1}</span>
          <h3>{incident.block_id}</h3>
          <p>
            {incident.event_count} related log event{incident.event_count === 1 ? "" : "s"}
          </p>
        </div>
        <span className={`hdfs-status-badge ${hasCandidate ? "possible" : "insufficient"}`}>
          {hasCandidate ? "Unusual pattern · cause suspected" : "Unusual pattern"}
        </span>
      </header>

      <div className="hdfs-simple-cause">
        <h4>{hasCandidate ? "Possible root cause" : "Root cause not identified"}</h4>
        {hasCandidate ? (
          <>
            <strong>
              {SIMPLE_CAUSE_LABELS[leadingCandidate.event_id]
                || `HDFS event ${leadingCandidate.event_id}`}
            </strong>
            <p>
              This event was recorded for the same block as the unusual activity, so it is a
              useful lead to review. That link does not prove it caused the pattern.
            </p>
            <p className="hdfs-simple-confidence">
              {getSimpleConfidence(incident.confidence)}. Confidence is a guide, not a probability.
            </p>
            {incident.root_cause_candidates.length > 1 && (
              <p className="hdfs-simple-more">
                Other possible causes are listed in Technical Details.
              </p>
            )}
          </>
        ) : (
          <p>
            The available log events did not provide enough evidence to suggest a cause. This
            does not rule out a problem.
          </p>
        )}
      </div>

      <p className="hdfs-simple-next-step">
        <strong>Recommended next step:</strong>{" "}
        {leadingCandidate?.event_id === "E7"
          ? "Review the log lines around this event and check the HDFS write and replication health."
          : "Review this block's surrounding log events and check its status in your HDFS monitoring tools."}
      </p>
    </article>
  );
}

function HdfsUninvestigatedBlock({ block, index }) {
  return (
    <article className="hdfs-simple-investigation">
      <header>
        <div>
          <span className="hdfs-block-index">BLOCK {index + 1}</span>
          <h3 className="hdfs-block-id">{block.block_id}</h3>
        </div>
        <span className="hdfs-status-badge possible">
          Unusual pattern · flagged for review
        </span>
      </header>
      <div className="hdfs-simple-cause">
        <h4>Root cause not identified</h4>
        <p>
          No possible cause was returned for this block. Review its surrounding log events to
          investigate further.
        </p>
      </div>
      <p className="hdfs-simple-next-step">
        <strong>Recommended next step:</strong> Review this block&apos;s surrounding log events
        and check its status in your HDFS monitoring tools.
      </p>
    </article>
  );
}

function getOverallFinding(result) {
  if (result.model_eligible_blocks === 0) {
    return "No identified block had model-feature events, so the primary model could not assess any blocks.";
  }
  if (result.anomaly_blocks > 0) {
    return `The primary model flagged ${result.anomaly_blocks} of ${result.model_eligible_blocks} assessed blocks for review. A flag is not a confirmed failure.`;
  }
  return `The primary model did not flag any of the ${result.model_eligible_blocks} assessed blocks as unusual.`;
}

export default function HdfsAnalysis() {
  const [state, setState] = useState(emptyState);

  const selectFile = (file) => {
    let error = null;
    if (file && !/\.(log|txt)$/i.test(file.name)) {
      error = "Choose an HDFS .log or .txt file.";
    } else if (file && file.size > MAX_UPLOAD_SIZE_BYTES) {
      error = "The selected file exceeds the 2 MiB limit.";
    }
    setState({ file, loading: false, error, result: null });
  };

  const analyzeFile = async (event) => {
    event.preventDefault();
    if (!state.file) {
      setState((previous) => ({
        ...previous,
        error: "Choose an HDFS .log or .txt file before analyzing."
      }));
      return;
    }
    if (state.error) return;

    setState((previous) => ({ ...previous, loading: true, error: null, result: null }));
    const formData = new FormData();
    formData.append("file", state.file);

    try {
      const response = await fetch(`${API_BASE_URL}/hdfs/analyze-file`, {
        method: "POST",
        body: formData
      });
      let payload;
      try {
        payload = await response.json();
      } catch {
        throw new Error("The HDFS API returned an invalid response.");
      }
      if (!response.ok) {
        throw new Error(
          typeof payload.detail === "string"
            ? payload.detail
            : `HDFS analysis failed with HTTP ${response.status}.`
        );
      }
      if (!isValidHdfsAnalysis(payload)) {
        throw new Error("The HDFS API response is missing required analysis data.");
      }
      setState((previous) => ({ ...previous, loading: false, result: payload }));
    } catch (error) {
      setState((previous) => ({
        ...previous,
        loading: false,
        error: error instanceof Error ? error.message : "HDFS analysis failed."
      }));
    }
  };

  const result = state.result;
  const isolationForestAvailable = result?.isolation_forest_status === "available";
  const isolationForestRequirement = result?.isolation_forest_status
    ?.replace(/^unavailable:\s*/i, "");
  const uninvestigatedAnomalyBlocks = result
    ? result.blocks.filter((block) => (
      block.random_forest_prediction === "Anomaly"
      && !result.incidents.some((incident) => incident.block_id === block.block_id)
    ))
    : [];

  return (
    <div className="hdfs-page">
      <section className="hdfs-upload-panel">
        <div className="hdfs-page-heading">
          <div>
            <p className="hdfs-eyebrow">HDFS LOG ANALYSIS</p>
            <h2>Analyze HDFS block events</h2>
            <p>
              Upload raw HDFS logs. Events are matched to the project templates,
              grouped by block ID, then scored with the saved HDFS model.
            </p>
          </div>
          <span className="hdfs-upload-limit">.log / .txt · 2 MiB max</span>
        </div>

        <form className="hdfs-upload-form" onSubmit={analyzeFile}>
          <label className="hdfs-file-control" htmlFor="hdfs-file-input">
            <span className="hdfs-file-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none">
                <path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" />
                <path d="M5 14v5h14v-5" />
              </svg>
            </span>
            <span>
              <strong>{state.file?.name || "Choose an HDFS log file"}</strong>
              <small>
                {state.file
                  ? `${(state.file.size / 1024).toFixed(1)} KB selected`
                  : "UTF-8 text · up to 20,000 lines"}
              </small>
            </span>
            <span className="hdfs-browse-button">Browse files</span>
          </label>
          <input
            id="hdfs-file-input"
            className="hdfs-hidden-input"
            type="file"
            accept=".log,.txt,text/plain"
            onChange={(event) => selectFile(event.target.files?.[0] ?? null)}
            disabled={state.loading}
          />

          {state.error && <div className="hdfs-alert error" role="alert">{state.error}</div>}
          {state.loading && (
            <div className="hdfs-loading" role="status" aria-live="polite">
              <span className="hdfs-spinner" aria-hidden="true" />
              Parsing HDFS templates and analyzing block features…
            </div>
          )}

          <div className="hdfs-upload-actions">
            <p>
              Only recognized HDFS events with an unambiguous block ID contribute
              to that block&apos;s feature vector.
            </p>
            <button type="submit" disabled={state.loading || !state.file || Boolean(state.error)}>
              {state.loading ? "Analyzing…" : "Analyze HDFS file"}
            </button>
          </div>
        </form>
      </section>

      {!state.result ? (
        <section className="hdfs-empty-state" role="status">
          <span aria-hidden="true">⌁</span>
          <h2>HDFS analysis results</h2>
          <p>Choose an HDFS log file to view block predictions, feature counts, and parsing diagnostics.</p>
        </section>
      ) : (
        <section className="hdfs-results" aria-live="polite">
          <header className="hdfs-results-heading">
            <div>
              <p className="hdfs-eyebrow">ANALYSIS COMPLETE</p>
              <h2>{state.result.filename}</h2>
              <p>
                {state.result.total_lines} uploaded lines · {state.result.parsed_events} recognized events
              </p>
            </div>
            <span className="hdfs-status-badge normal">Analysis completed successfully</span>
          </header>

          <section className="hdfs-simple-view" aria-label="Simple analysis summary">
            <h2>At a glance</h2>
            <dl className="hdfs-summary-metrics">
              <div>
                <dt>Log lines scanned</dt>
                <dd>{state.result.total_lines}</dd>
                <small>Lines in the uploaded file</small>
              </div>
              <div>
                <dt>Recognized events</dt>
                <dd>{state.result.parsed_events}</dd>
                <small>Recognized events in the uploaded log</small>
              </div>
              <div>
                <dt>Blocks analyzed</dt>
                <dd>{state.result.model_eligible_blocks}</dd>
                <small>Had enough recognized events to be assessed</small>
              </div>
              <div>
                <dt>Normal blocks</dt>
                <dd>{state.result.normal_blocks}</dd>
                <small>No unusual pattern flagged</small>
              </div>
              <div>
                <dt>Blocks needing attention</dt>
                <dd>{state.result.anomaly_blocks}</dd>
                <small>Flagged for review, not confirmed failures</small>
              </div>
              <div>
                <dt>Not assessed</dt>
                <dd>
                  {Math.max(
                    state.result.total_blocks - state.result.model_eligible_blocks,
                    0
                  )}
                </dd>
              </div>
            </dl>

            {state.result.incidents.length > 0 || uninvestigatedAnomalyBlocks.length > 0 ? (
              <div className="hdfs-simple-investigations">
                {state.result.incidents.map((incident, index) => (
                  <HdfsSimpleInvestigation
                    key={incident.incident_id}
                    incident={incident}
                    index={index}
                  />
                ))}
                {uninvestigatedAnomalyBlocks.map((block, index) => (
                  <HdfsUninvestigatedBlock
                    key={block.block_id}
                    block={block}
                    index={index}
                  />
                ))}
              </div>
            ) : (
              <p className="hdfs-simple-all-clear">
                No unusual pattern was flagged in the assessed blocks.
              </p>
            )}
          </section>

          <details className="hdfs-technical-details">
            <summary>Technical Details</summary>
            <div className="hdfs-technical-content">
          <span className="hdfs-primary-label">Primary model: HDFS Random Forest</span>
          <dl className="hdfs-summary-metrics">
            <div>
              <dt>Events analyzed</dt>
              <dd>{state.result.parsed_events}</dd>
              <small>Recognized HDFS events</small>
            </div>
            <div>
              <dt>Blocks identified</dt>
              <dd>{state.result.total_blocks}</dd>
              <small>With an unambiguous block ID</small>
            </div>
            <div>
              <dt>Normal blocks</dt>
              <dd>{state.result.normal_blocks}</dd>
              <small>Primary model, eligible blocks</small>
            </div>
            <div>
              <dt>Anomalous blocks</dt>
              <dd>{state.result.anomaly_blocks}</dd>
              <small>Primary model, eligible blocks</small>
            </div>
            <div>
              <dt>Parsing issues</dt>
              <dd>{state.result.parsing_errors.length}</dd>
              <small>{state.result.unmatched_lines} unmatched lines</small>
            </div>
          </dl>

          <section className="hdfs-overall-finding" aria-label="Overall finding">
            <span className="hdfs-status-badge">
              {state.result.anomaly_blocks > 0 ? "Review flagged blocks" : "Summary"}
            </span>
            <p>{getOverallFinding(state.result)}</p>
          </section>

          <section className="hdfs-model-guide" aria-label="How to read model results">
            <div>
              <h3>How to read these results</h3>
              <p>
                <strong>Normal:</strong> the primary model did not identify an unusual pattern
                in this block&apos;s observed event counts.
                {" "}
                <strong>Anomaly:</strong> the model found a pattern worth reviewing; it does not
                confirm a failure or its cause.
              </p>
              <p className="hdfs-input-caveat">
                Results cover only the events in this upload. The dashboard cannot confirm that
                each block&apos;s full history was provided.
              </p>
            </div>
            <div className="hdfs-supporting-model-note">
              <strong>Supporting model: Isolation Forest</strong>
              {isolationForestAvailable ? (
                <p>Available for this upload as an additional, batch-dependent check.</p>
              ) : (
                <p>
                  Not available for this upload: {isolationForestRequirement}. This is expected
                  for smaller uploads, not an error. Random Forest results remain the primary assessment.
                </p>
              )}
            </div>
          </section>

          <section className="hdfs-block-section" aria-labelledby="hdfs-block-title">
            <div className="hdfs-section-heading">
              <div>
                <h2 id="hdfs-block-title">Block-level analysis</h2>
                <p>
                  {state.result.model_eligible_blocks} of {state.result.total_blocks} identified blocks
                  {" "}had model features and received a primary model assessment.
                </p>
              </div>
            </div>
            {state.result.blocks.length === 0 ? (
              <div className="hdfs-alert info" role="status">
                No blocks with unambiguous IDs were found in the recognized events.
              </div>
            ) : (
              <div className="hdfs-block-grid">
                {state.result.blocks.map((block, index) => (
                  <HdfsBlockCard
                    key={block.block_id}
                    block={block}
                    index={index}
                    incidents={state.result.incidents}
                    isolationForestStatus={state.result.isolation_forest_status}
                  />
                ))}
              </div>
            )}
          </section>

          <section className="hdfs-incidents-section" aria-labelledby="hdfs-incidents-title">
            <div className="hdfs-section-heading">
              <div>
                <h2 id="hdfs-incidents-title">Root-cause investigation</h2>
                <p>
                  These findings explain which observed events may be related. A possible cause is
                  a lead for review, not a confirmed explanation.
                </p>
              </div>
              <span>{state.result.incidents.length} investigation{state.result.incidents.length === 1 ? "" : "s"}</span>
            </div>
            {state.result.incidents.length === 0 ? (
              <div className="hdfs-alert info" role="status">
                No root-cause investigation was generated for this upload. Only blocks flagged by
                the primary model are investigated.
              </div>
            ) : (
              <div className="hdfs-incident-list">
                {state.result.incidents.map((incident, index) => (
                  <HdfsIncidentCard
                    key={incident.incident_id}
                    incident={incident}
                    index={index}
                  />
                ))}
              </div>
            )}
            <p className="hdfs-causality-note">
              Observed events and possible explanations are kept separate. Event relationships do
              not prove causation; confidence is a qualitative indicator, not a probability.
            </p>
          </section>

          <section className="hdfs-parsing-section">
            <div className="hdfs-section-heading">
              <div>
                <h2>Parsing diagnostics</h2>
                <p>{state.result.total_lines} lines scanned; errors are not used to invent features.</p>
              </div>
              <span>{state.result.parsing_errors.length} issue{state.result.parsing_errors.length === 1 ? "" : "s"}</span>
            </div>
            {state.result.parsing_errors.length === 0 ? (
              <div className="hdfs-alert success" role="status">
                All non-empty lines matched a template with a parsed timestamp and block ID.
              </div>
            ) : (
              <div className="hdfs-error-list">
                {state.result.parsing_errors.map((issue, index) => (
                  <details key={`${issue.line_number}-${issue.code}-${index}`}>
                    <summary>
                      <span>Line {issue.line_number}</span>
                      <strong>{issue.code.replaceAll("_", " ")}</strong>
                    </summary>
                    <p>{issue.message}</p>
                    {issue.candidate_event_ids?.length > 0 && (
                      <p>Template candidates: {issue.candidate_event_ids.join(", ")}</p>
                    )}
                    <code>{issue.line}{issue.truncated ? "…" : ""}</code>
                  </details>
                ))}
              </div>
            )}
          </section>
            </div>
          </details>
        </section>
      )}
    </div>
  );
}
