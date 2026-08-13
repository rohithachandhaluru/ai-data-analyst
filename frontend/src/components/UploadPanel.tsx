import { useRef, useState } from "react";
import { api } from "../lib/api";
import type { Dataset } from "../lib/types";

interface Props {
  dataset: Dataset | null;
  onUploaded: (datasetId: string) => void;
  onError: (message: string) => void;
}

export function UploadPanel({ dataset, onUploaded, onError }: Props) {
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const send = async (file: File) => {
    setBusy(true);
    try {
      const created = await api.uploadDataset(file);
      onUploaded(created.dataset_id);
    } catch (error) {
      onError(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };

  const sheets = dataset?.ingestion?.sheets ?? [];
  const ingestion = dataset?.ingestion;

  return (
    <section className="card">
      <h2>Dataset</h2>
      <div
        className={dragging ? "dropzone dragging" : "dropzone"}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          const file = event.dataTransfer.files[0];
          if (file) void send(file);
        }}
      >
        <strong>Drop a CSV or Excel file</strong>
        <span>one file, up to 100 MB</span>
        <div style={{ marginTop: 12 }}>
          <button className="button ghost" disabled={busy} onClick={() => input.current?.click()}>
            {busy ? "Uploading" : "Choose a file"}
          </button>
        </div>
        <input
          ref={input}
          type="file"
          accept=".csv,.xls,.xlsx"
          hidden
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void send(file);
            event.target.value = "";
          }}
        />
      </div>

      {dataset && (
        <div style={{ marginTop: 16 }}>
          <div className="row">
            <span className="mono" style={{ fontSize: 13 }}>
              {dataset.filename}
            </span>
            <span className="spacer" />
            <span className={`status ${dataset.status}`}>{dataset.status}</span>
          </div>

          {(dataset.status === "uploaded" || dataset.status === "processing") && (
            <div className="meter">
              <span />
            </div>
          )}

          {dataset.status === "failed" && (
            <p className="error-note">{dataset.error ?? "Ingestion failed."}</p>
          )}

          {dataset.status === "ready" && ingestion && (
            <dl className="kv" style={{ marginTop: 12 }}>
              <dt>rows</dt>
              <dd>{dataset.row_count?.toLocaleString()}</dd>
              <dt>columns</dt>
              <dd>{dataset.column_count}</dd>
              <dt>table</dt>
              <dd className="mono">{dataset.table}</dd>
              {ingestion.encoding && (
                <>
                  <dt>encoding</dt>
                  <dd>{ingestion.encoding}</dd>
                </>
              )}
              {ingestion.delimiter && (
                <>
                  <dt>delimiter</dt>
                  <dd className="mono">
                    {ingestion.delimiter === "\t" ? "\\t" : ingestion.delimiter}
                  </dd>
                </>
              )}
              <dt>header</dt>
              <dd>{ingestion.header_detected ? "detected in row 1" : "generated"}</dd>
              {ingestion.sheet && (
                <>
                  <dt>sheet</dt>
                  <dd>{ingestion.sheet}</dd>
                </>
              )}
            </dl>
          )}

          {sheets.length > 1 && (
            <div className="field" style={{ marginTop: 12 }}>
              <label htmlFor="sheet">Read a different sheet</label>
              <select
                id="sheet"
                value={ingestion?.sheet ?? ""}
                onChange={async (event) => {
                  try {
                    await api.chooseSheet(dataset.dataset_id, event.target.value);
                    onUploaded(dataset.dataset_id);
                  } catch (error) {
                    onError(error instanceof Error ? error.message : String(error));
                  }
                }}
              >
                {sheets.map((sheet) => (
                  <option key={sheet} value={sheet}>
                    {sheet}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
