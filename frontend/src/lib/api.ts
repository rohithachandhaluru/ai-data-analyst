import type { Analysis, Dataset, Definition, Profile } from "./types";

const BASE = import.meta.env.VITE_API_BASE ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, init);
  if (!response.ok) {
    const body = await response.text();
    let detail = body;
    try {
      detail = JSON.parse(body).detail ?? body;
    } catch {
      /* server returned plain text */
    }
    throw new Error(detail || `${response.status} ${response.statusText}`);
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

export const api = {
  uploadDataset(file: File, sheet?: string) {
    const form = new FormData();
    form.append("file", file);
    if (sheet) form.append("sheet", sheet);
    return request<{ dataset_id: string; status: string; filename: string }>("/api/datasets", {
      method: "POST",
      body: form
    });
  },
  getDataset(id: string) {
    return request<Dataset>(`/api/datasets/${id}`);
  },
  listDatasets() {
    return request<Dataset[]>("/api/datasets");
  },
  getProfile(id: string) {
    return request<Profile>(`/api/datasets/${id}/profile`);
  },
  chooseSheet(id: string, sheet: string) {
    const form = new FormData();
    form.append("sheet", sheet);
    return request<{ dataset_id: string }>(`/api/datasets/${id}/sheet`, {
      method: "POST",
      body: form
    });
  },
  ask(datasetId: string, question: string) {
    return request<{ analysis_id: string; status: string }>("/api/analyses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dataset_id: datasetId, question })
    });
  },
  getAnalysis(id: string) {
    return request<Analysis>(`/api/analyses/${id}`);
  },
  listDefinitions() {
    return request<Definition[]>("/api/definitions");
  },
  addDefinition(term: string, definition: string) {
    return request<Definition>("/api/definitions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ term, definition })
    });
  },
  seedDefinitions() {
    return request<{ created: string[] }>("/api/definitions/seed", { method: "POST" });
  },
  deleteDefinition(term: string) {
    return request<void>(`/api/definitions/${encodeURIComponent(term)}`, { method: "DELETE" });
  }
};

export function poll<T>(
  fetcher: () => Promise<T>,
  done: (value: T) => boolean,
  onUpdate: (value: T) => void,
  intervalMs = 900
): () => void {
  let stopped = false;
  let timer: number | undefined;

  const tick = async () => {
    if (stopped) return;
    try {
      const value = await fetcher();
      if (stopped) return;
      onUpdate(value);
      if (done(value)) return;
    } catch {
      /* keep polling: a transient failure should not end the run */
    }
    timer = window.setTimeout(tick, intervalMs);
  };

  void tick();
  return () => {
    stopped = true;
    if (timer) window.clearTimeout(timer);
  };
}
