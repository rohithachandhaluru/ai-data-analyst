import type { Coercion, Profile } from "../lib/types";

interface Props {
  profile: Profile | null;
  coercions: Coercion[];
}

function range(column: Profile["columns"][number]): string {
  if (column.semantic_type === "numeric" && column.mean != null) {
    return `${format(column.min)} to ${format(column.max)}, mean ${format(column.mean)}`;
  }
  if (column.semantic_type === "date") {
    return `${String(column.min).slice(0, 10)} to ${String(column.max).slice(0, 10)}`;
  }
  const top = column.top_values.slice(0, 3).map((value) => value.value);
  return top.join(", ") || String(column.min ?? "");
}

function format(value: unknown): string {
  if (typeof value === "number") {
    return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return String(value ?? "");
}

export function ProfileCard({ profile, coercions }: Props) {
  if (!profile) return null;
  const notes = coercions.filter((note) => note.failed > 0 || note.detail);

  return (
    <>
      <section className="card">
        <h2>Columns</h2>
        <div className="scroll">
          <table className="grid">
            <thead>
              <tr>
                <th>column</th>
                <th>type</th>
                <th>nulls</th>
                <th>distinct</th>
                <th>range or top values</th>
              </tr>
            </thead>
            <tbody>
              {profile.columns.map((column) => (
                <tr key={column.name}>
                  <td>
                    <span className="mono">{column.name}</span>
                    {column.original_name !== column.name && (
                      <div style={{ color: "var(--slate)", fontSize: 12 }}>
                        was {column.original_name}
                      </div>
                    )}
                  </td>
                  <td>
                    <span className={`tag ${column.semantic_type}`}>{column.semantic_type}</span>
                  </td>
                  <td className="num">{column.null_count.toLocaleString()}</td>
                  <td className="num">{column.distinct_count.toLocaleString()}</td>
                  <td style={{ color: "var(--slate)" }}>{range(column)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {(profile.quality_flags.length > 0 || notes.length > 0) && (
        <section className="card">
          <h2>What to watch</h2>
          {profile.quality_flags.map((flag, index) => (
            <div key={index} className={`flag ${flag.severity}`}>
              <span className="dot" />
              <span>{flag.message}</span>
            </div>
          ))}
          {notes.map((note) => (
            <div key={note.column} className="flag">
              <span className="dot" />
              <span>
                {note.failed > 0 ? (
                  <>
                    <span className="mono">{note.column}</span>: {note.failed} value
                    {note.failed === 1 ? "" : "s"} could not be read as {note.action}
                    {note.failure_examples.length > 0 && (
                      <> — kept as null: {note.failure_examples.join(", ")}</>
                    )}
                  </>
                ) : (
                  <>
                    <span className="mono">{note.column}</span>: {note.detail}
                  </>
                )}
              </span>
            </div>
          ))}
        </section>
      )}
    </>
  );
}
