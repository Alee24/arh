import React from 'react';

interface BarDatum {
  label: string;
  value: number;
}

export const SimpleBarChart: React.FC<{
  title: string;
  subtitle?: string;
  data: BarDatum[];
  emptyMessage?: string;
}> = ({ title, subtitle, data, emptyMessage = 'No data available yet.' }) => {
  const maxVal = Math.max(...data.map((d) => d.value), 1);

  return (
    <div className="card p-5">
      <div className="mb-4">
        <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">{title}</h3>
        {subtitle && <p className="text-xs text-slate-500 dark:text-slate-400">{subtitle}</p>}
      </div>
      {data.length === 0 ? (
        <div className="flex h-44 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-400 dark:border-slate-800">
          {emptyMessage}
        </div>
      ) : (
        <div className="space-y-2.5">
          {data.slice(0, 10).map((item) => {
            const pct = Math.max((item.value / maxVal) * 100, 3);
            return (
              <div key={item.label} className="space-y-1">
                <div className="flex items-center justify-between text-xs">
                  <span className="truncate pr-2 font-medium text-slate-700 dark:text-slate-300" title={item.label}>
                    {item.label}
                  </span>
                  <span className="font-mono text-slate-500 dark:text-slate-400">{item.value.toLocaleString()}</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                  <div
                    className="h-full rounded-full bg-brand-600 transition-all duration-300 dark:bg-brand-500"
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
