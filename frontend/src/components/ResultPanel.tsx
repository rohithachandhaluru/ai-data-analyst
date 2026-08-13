import type { Analysis, EvidenceResult } from "../lib/types";
import { ChartView } from "./ChartView";

const LABELS: Record<string, string> = {
  plan: "plan",
  schema: "read schema",
  sql: "query",
  sql_error: "query rejected",
  chart: "chart",
  tool_error: "tool error",
  note: "note",
  finish: "conclusion"
};

function ResultTable({ result }: { result: EvidenceResult }) {
  return (
    <>
      <pre className="sql">{result.sql}</pre>
      <div className="scroll">
        <table className="grid">
          <thead>
            <tr>
              {result.columns.map((column) => (
                <th key={column}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {result.rows.slice(0, 100).map((row, index) => (
              <tr key={index}>
                {row.map((cell, cellIndex) => (
                  <td key={cellIndex} className={typeof cell === "number" ? "num" : ""}>
                    {cell === null ? "—" : typeof cell === "number" ? cell.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="empty">
        {result.row_count.toLocaleString()} row{result.row_count === 1 ? "" : "s"} returned
        {result.rows.length > 100 ? ", first 100 shown" : ""}
        {result.truncated ? ", capped by the row limit" : ""}.
      </p>
    </>
  );
}

export function ResultPanel({ analysis }: { analysis: Analysis }) {
  const evidence = new Map(analysis.evidence.map((item) => [item.result_id, item]));
  const running = analysis.status === "queued" || analysis.status === "running";
  const raw = analysis.result;
  const hasContent = Boolean(
    raw && (raw.headline || raw.refusal_reason || (raw.findings ?? []).length > 0)
  );
  const result = hasContent ? raw : null;

  return (
    <>
      <section className="card">
        <div className="row">
          <h2 style={{ margin: 0 }}>Question</h2>
          <span className="spacer" />
          <span className={`status ${analysis.status}`}>{analysis.status}</span>
        </div>
        <p style={{ fontSize: 17, marginBottom: 0 }}>{analysis.question}</p>
        {running && (
          <div className="meter">
            <span />
          </div>
        )}
        {analysis.definitions && analysis.definitions.length > 0 && (
          <p className="empty" style={{ marginBottom: 0 }}>
            Applying {analysis.definitions.map((definition) => definition.term).join(", ")} from the
            definition library.
          </p>
        )}
        {analysis.error && <p className="error-note">{analysis.error}</p>}
      </section>

      {analysis.plan && analysis.plan.steps.length > 0 && (
        <section className="card">
          <h2>Plan</h2>
          <ol className="plan">
            {analysis.plan.steps.map((step, index) => (
              <li key={index}>
                <span>{step}</span>
              </li>
            ))}
          </ol>
          {analysis.plan.assumptions?.length > 0 && (
            <p className="empty" style={{ marginTop: 10 }}>
              Assuming: {analysis.plan.assumptions.join("; ")}
            </p>
          )}
        </section>
      )}

      {analysis.steps.length > 1 && (
        <section className="card">
          <h2>Work</h2>
          <ul className="rail">
            {analysis.steps
              .filter((step) => step.kind !== "plan")
              .map((step) => (
                <li key={step.index} className={step.kind}>
                  <div className="label">
                    {String(step.index).padStart(2, "0")} · {LABELS[step.kind] ?? step.kind}
                    {step.kind === "sql" && step.result_id ? ` · ${step.result_id}` : ""}
                    {step.kind === "sql_error" && step.attempt ? ` · attempt ${step.attempt}` : ""}
                  </div>
                  {step.purpose && <div className="purpose">{step.purpose}</div>}
                  {step.text && <div className="purpose">{step.text}</div>}
                  {step.sql && <pre className="sql">{step.sql}</pre>}
                  {step.error && <p className="error-note">{step.error}</p>}
                  {step.kind === "sql" && (
                    <span className="tag">{step.row_count?.toLocaleString()} rows</span>
                  )}
                </li>
              ))}
          </ul>
        </section>
      )}

      {!result && !running && analysis.status !== "queued" && (
        <section className="card">
          <h2>No conclusion</h2>
          <p className="empty">
            This run ended without a written conclusion
            {analysis.stop_reason ? ` (${analysis.stop_reason})` : ""}. Any query results it did
            produce are listed below as evidence.
          </p>
        </section>
      )}

      {result && (
        <section className="card">
          <h2>{result.answerable ? "Finding" : "Not answerable"}</h2>
          <p className="headline">{result.headline || result.refusal_reason}</p>

          {result.findings.map((finding, index) => {
            const source = finding.result_id ? evidence.get(finding.result_id) : undefined;
            return (
              <div className="finding" key={index}>
                <div>{finding.statement}</div>
                {finding.contribution && (
                  <div className="contribution">{finding.contribution}</div>
                )}
                {source ? (
                  <details className="receipt">
                    <summary>Show the SQL and rows behind this ({source.result_id})</summary>
                    <ResultTable result={source} />
                  </details>
                ) : (
                  <div className="no-evidence">no result set attached to this claim</div>
                )}
              </div>
            );
          })}

          {result.caveats.length > 0 && (
            <>
              <h2 style={{ marginTop: 18 }}>Caveats</h2>
              <ul className="list-reset">
                {result.caveats.map((caveat, index) => (
                  <li key={index}>{caveat}</li>
                ))}
              </ul>
            </>
          )}

          {result.follow_ups.length > 0 && (
            <>
              <h2 style={{ marginTop: 18 }}>Worth asking next</h2>
              <ul className="list-reset">
                {result.follow_ups.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            </>
          )}

          {analysis.stop_reason && (
            <p className="empty" style={{ marginTop: 12 }}>
              Stopped early: {analysis.stop_reason}.
            </p>
          )}
        </section>
      )}

      {analysis.charts.map((chart) => (
        <section className="card" key={chart.chart_id}>
          <h2>Chart · {chart.result_id}</h2>
          <ChartView chart={chart} />
        </section>
      ))}

      {analysis.evidence.length > 0 && (
        <section className="card">
          <h2>All evidence</h2>
          {analysis.evidence.map((result) => (
            <details className="receipt" key={result.result_id} style={{ marginBottom: 8 }}>
              <summary>
                {result.result_id} · {result.purpose || "query"}
              </summary>
              <ResultTable result={result} />
            </details>
          ))}
        </section>
      )}
    </>
  );
}