import { useEffect, useRef } from "react";
import Plotly from "plotly.js-dist-min";
import type { Chart } from "../lib/types";

export function ChartView({ chart }: { chart: Chart }) {
  const node = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = node.current;
    if (!element) return;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    void Plotly.newPlot(element, chart.spec.data, chart.spec.layout, {
      displayModeBar: false,
      responsive: true,
      staticPlot: false,
      ...(reduceMotion ? { transition: { duration: 0 } } : {})
    });
    return () => Plotly.purge(element);
  }, [chart]);

  return (
    <div>
      <div className="chart" ref={node} />
      {chart.truncated && (
        <p className="empty">Only the first 200 rows of {chart.result_id} are plotted.</p>
      )}
    </div>
  );
}
