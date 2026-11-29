import { type ReactNode } from "react";
import { Line, LineChart, ResponsiveContainer } from "recharts";

export function V2Kpi({
  label,
  value,
  delta,
  values,
  tone = "blue",
  icon,
}: {
  label: string;
  value: string | number;
  delta?: string;
  values?: number[];
  tone?: "blue" | "purple" | "green" | "amber" | "cyan";
  icon?: ReactNode;
}) {
  const data = (values ?? []).map((point, index) => ({ index, point }));
  return (
    <article className={`v2-kpi tone-${tone}${data.length ? "" : " without-chart"}`}>
      <div className="v2-kpi-copy">
        <span>{icon}<em>{label}</em></span>
        <strong>{value}</strong>
        {delta ? <small>{delta}</small> : null}
      </div>
      {data.length ? <div className="v2-kpi-chart" aria-hidden="true">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data}>
            <Line type="monotone" dataKey="point" stroke="currentColor" strokeWidth={2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div> : null}
    </article>
  );
}

