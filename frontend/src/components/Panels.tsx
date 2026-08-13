import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Definition } from "../lib/types";

const SUGGESTIONS = [
  "Why did revenue decrease in March?",
  "Which region deteriorated most between February and March, and why?",
  "What was revenue by month?",
  "What is the average order value by region?"
];

interface AskProps {
  ready: boolean;
  busy: boolean;
  onAsk: (question: string) => void;
}

export function AskPanel({ ready, busy, onAsk }: AskProps) {
  const [question, setQuestion] = useState("");

  const submit = () => {
    const trimmed = question.trim();
    if (trimmed.length >= 3) onAsk(trimmed);
  };

  return (
    <section className="card">
      <h2>Ask</h2>
      <textarea
        className="ask"
        value={question}
        placeholder={ready ? "Ask a question about this dataset" : "Load a dataset first"}
        disabled={!ready}
        onChange={(event) => setQuestion(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) submit();
        }}
      />
      <div className="row" style={{ marginTop: 10 }}>
        <button className="button" disabled={!ready || busy || question.trim().length < 3} onClick={submit}>
          {busy ? "Working" : "Run analysis"}
        </button>
        <span className="empty">Cmd or Ctrl + Enter</span>
      </div>
      <div className="suggestions">
        {SUGGESTIONS.map((suggestion) => (
          <button key={suggestion} disabled={!ready || busy} onClick={() => setQuestion(suggestion)}>
            {suggestion}
          </button>
        ))}
      </div>
    </section>
  );
}

export function DefinitionsPanel({ onError }: { onError: (message: string) => void }) {
  const [definitions, setDefinitions] = useState<Definition[]>([]);
  const [term, setTerm] = useState("");
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);

  const refresh = () => {
    api
      .listDefinitions()
      .then(setDefinitions)
      .catch((error) => onError(error instanceof Error ? error.message : String(error)));
  };

  useEffect(refresh, []);

  const guard = (action: Promise<unknown>) =>
    action
      .then(refresh)
      .catch((error) => onError(error instanceof Error ? error.message : String(error)));

  return (
    <section className="card">
      <div className="row">
        <h2 style={{ margin: 0 }}>Definitions</h2>
        <span className="spacer" />
        <button className="button ghost tiny" onClick={() => setOpen((value) => !value)}>
          {open ? "Close" : "Add"}
        </button>
      </div>
      <p className="empty" style={{ marginTop: 8 }}>
        The agent retrieves these per question and applies them literally.
      </p>

      {definitions.length === 0 && (
        <button className="button ghost tiny" onClick={() => guard(api.seedDefinitions())}>
          Load the starter set
        </button>
      )}

      {definitions.map((definition) => (
        <div className="definition" key={definition.term}>
          <div>
            <span className="term">{definition.term}</span>
            <div style={{ color: "var(--slate)" }}>{definition.definition}</div>
          </div>
          <button
            aria-label={`Delete ${definition.term}`}
            onClick={() => guard(api.deleteDefinition(definition.term))}
          >
            ×
          </button>
        </div>
      ))}

      {open && (
        <div style={{ marginTop: 12 }}>
          <div className="field">
            <label htmlFor="term">Term</label>
            <input id="term" value={term} onChange={(event) => setTerm(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="definition">Means</label>
            <textarea
              id="definition"
              rows={3}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </div>
          <button
            className="button tiny"
            disabled={term.trim().length < 1 || text.trim().length < 3}
            onClick={() => {
              void guard(api.addDefinition(term.trim(), text.trim())).then(() => {
                setTerm("");
                setText("");
                setOpen(false);
              });
            }}
          >
            Save definition
          </button>
        </div>
      )}
    </section>
  );
}
