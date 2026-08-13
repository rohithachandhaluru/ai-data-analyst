import { useEffect, useState } from "react";
import { api, poll } from "./lib/api";
import type { Analysis, Dataset, Profile } from "./lib/types";
import { UploadPanel } from "./components/UploadPanel";
import { ProfileCard } from "./components/ProfileCard";
import { AskPanel, DefinitionsPanel } from "./components/Panels";
import { ResultPanel } from "./components/ResultPanel";

const TERMINAL_ANALYSIS = ["complete", "refused", "incomplete", "failed"];

export default function App() {
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [datasetId, setDatasetId] = useState<string | null>(null);
  const [analysisId, setAnalysisId] = useState<string | null>(null);

  useEffect(() => {
    if (!datasetId) return;
    setProfile(null);
    return poll<Dataset>(
      () => api.getDataset(datasetId),
      (value) => value.status === "ready" || value.status === "failed",
      (value) => {
        setDataset(value);
        if (value.status === "ready") {
          api.getProfile(value.dataset_id).then(setProfile).catch(() => setProfile(null));
        }
      }
    );
  }, [datasetId]);

  useEffect(() => {
    if (!analysisId) return;
    return poll<Analysis>(
      () => api.getAnalysis(analysisId),
      (value) => TERMINAL_ANALYSIS.includes(value.status),
      setAnalysis
    );
  }, [analysisId]);

  const ask = async (question: string) => {
    if (!dataset) return;
    setError(null);
    setAnalysis(null);
    try {
      const created = await api.ask(dataset.dataset_id, question);
      setAnalysisId(created.analysis_id);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    }
  };

  const busy = analysis ? !TERMINAL_ANALYSIS.includes(analysis.status) : Boolean(analysisId && !analysis);

  return (
    <>
      <header className="masthead">
        <div className="masthead-inner">
          <h1>Analyst</h1>
          <span className="rule" />
          <span className="creed">the model asks · duckdb answers</span>
        </div>
      </header>

      <main className="layout">
        <div>
          <UploadPanel
            dataset={dataset}
            onUploaded={(id) => {
              setError(null);
              setAnalysis(null);
              setAnalysisId(null);
              setDatasetId(id);
            }}
            onError={setError}
          />
          <DefinitionsPanel onError={setError} />
        </div>

        <div>
          {error && <div className="banner">{error}</div>}

          <AskPanel ready={dataset?.status === "ready"} busy={busy} onAsk={ask} />

          {analysis ? (
            <ResultPanel analysis={analysis} />
          ) : (
            <>
              {profile ? (
                <ProfileCard profile={profile} coercions={dataset?.ingestion?.coercions ?? []} />
              ) : (
                <section className="card">
                  <h2>No dataset yet</h2>
                  <p className="empty">
                    Upload a CSV or Excel file. It is loaded into DuckDB and profiled there, then
                    every answer you get is traceable back to a query you can read.
                  </p>
                </section>
              )}
            </>
          )}

          {analysis && profile && (
            <details className="receipt card">
              <summary>Dataset profile</summary>
              <ProfileCard profile={profile} coercions={dataset?.ingestion?.coercions ?? []} />
            </details>
          )}
        </div>
      </main>
    </>
  );
}
