import React, { useMemo } from 'react';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts';
import { MetricState, TelemetryState } from '../../hooks/useLiveTraining';

interface LiveChartsProps {
  metrics: MetricState[];
  telemetry: TelemetryState | null;
  status?: string;
  isLoading?: boolean;
  error?: string | null;
  framework?: string;
  activeSessionId?: string;
}

const PCT_METRICS = new Set(['accuracy', 'mAP50-95', 'mAP50', 'precision', 'recall', 'f1_score']);

function getEvalDisplayMeta(metrics: MetricState[], framework?: string) {
  const detected = [...metrics]
    .reverse()
    .find((m) => m.eval_metric_name)?.eval_metric_name;

  if (detected) {
    const key = detected;
    if (key === 'mAP50-95') return { title: 'Validation mAP50-95 Curve', label: 'mAP50-95 (%)', isPct: true };
    if (key === 'mAP50') return { title: 'Validation mAP50 Curve', label: 'mAP50 (%)', isPct: true };
    if (key === 'r2') return { title: 'Validation R² Score Curve', label: 'R² Score', isPct: false };
    if (key === 'mae' || key === 'mse' || key === 'rmse') {
      return { title: `Validation ${key.toUpperCase()} Curve`, label: key.toUpperCase(), isPct: false };
    }
    if (PCT_METRICS.has(key)) {
      const pretty = key === 'accuracy' ? 'Accuracy' : key.replace('_', ' ');
      return { title: `Validation ${pretty} Curve`, label: `${pretty} (%)`, isPct: true };
    }
    return { title: `Validation ${key} Curve`, label: key, isPct: false };
  }

  if (framework && framework.toLowerCase().includes('yolo')) {
    return { title: 'Validation mAP50-95 Curve', label: 'mAP50-95 (%)', isPct: true };
  }

  return { title: 'Validation Accuracy Curve', label: 'Val Accuracy (%)', isPct: true };
}

export const LiveCharts: React.FC<LiveChartsProps> = ({
  metrics,
  status = 'IDLE',
  isLoading = false,
  error = null,
  framework,
  activeSessionId,
}) => {
  const chartData = useMemo(
    () =>
      metrics
        .filter((m) => typeof m.epoch === 'number' && m.epoch > 0)
        .map((m) => ({
          ...m,
          eval_value:
            m.eval_metric_value !== undefined && m.eval_metric_value !== null
              ? m.eval_metric_value
              : m.accuracy !== undefined && m.accuracy !== null
              ? m.accuracy
              : null,
        })),
    [metrics]
  );

  const evalMeta = useMemo(() => getEvalDisplayMeta(chartData, framework), [chartData, framework]);
  const latest = chartData.length > 0 ? chartData[chartData.length - 1] : null;
  const hasLossData = chartData.some((m) => m.loss !== undefined && m.loss !== null || (m.val_loss !== undefined && m.val_loss !== null));
  const hasEvalData = chartData.some((m) => m.eval_value !== undefined && m.eval_value !== null);

  const emptyMessage = useMemo(() => {
    if (isLoading) return 'Loading historical metrics...';
    if (error) return `Unable to load metrics: ${error}`;
    if (!activeSessionId) return 'Start a training run or select a previous run to view real-time metrics.';
    if (status === 'FAILED') return 'Training failed before epoch metrics were recorded.';
    if (status === 'CANCELLED') return 'Training was cancelled before epoch metrics were recorded.';
    if (status === 'RUNNING' || status === 'STARTING') return 'Waiting for first completed epoch metrics...';
    return 'No epoch metrics recorded for this training run.';
  }, [isLoading, error, activeSessionId, status]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      {/* Loss Convergence Chart */}
      <div className="glass-panel p-6 rounded-2xl space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="font-bold text-white text-sm">Training &amp; Validation Loss Curve</h3>
          <span className="text-xs text-slate-400 font-mono">
            {latest
              ? `Ep ${latest.epoch} • Train: ${latest.loss != null ? latest.loss.toFixed(4) : 'N/A'} • Val: ${
                  latest.val_loss != null ? latest.val_loss.toFixed(4) : 'N/A'
                }`
              : 'Live Loss Metrics'}
          </span>
        </div>
        <div className="h-60 w-full">
          {!hasLossData ? (
            <div className="h-full w-full flex items-center justify-center rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 text-center text-xs text-slate-400 font-mono">
              {emptyMessage}
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="trainLossGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.4} />
                    <stop offset="95%" stopColor="#3b82f6" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="valLossGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#f43f5e" stopOpacity={0.4} />
                    <stop offset="95%" stopColor="#f43f5e" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
                <XAxis dataKey="epoch" allowDecimals={false} stroke="#64748b" fontSize={11} />
                <YAxis stroke="#64748b" fontSize={11} />
                <Tooltip
                  labelFormatter={(label) => `Epoch ${label}`}
                  contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', borderRadius: '12px', color: '#fff', fontSize: '12px' }}
                />
                <Area
                  type="monotone"
                  dataKey="loss"
                  stroke="#3b82f6"
                  strokeWidth={2}
                  fillOpacity={1}
                  fill="url(#trainLossGrad)"
                  name="Train Loss"
                  connectNulls={false}
                  isAnimationActive={false}
                />
                <Area
                  type="monotone"
                  dataKey="val_loss"
                  stroke="#f43f5e"
                  strokeWidth={2}
                  fillOpacity={1}
                  fill="url(#valLossGrad)"
                  name="Val Loss"
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {/* Accuracy / Task-Specific Evaluation Curve Chart */}
      <div className="glass-panel p-6 rounded-2xl space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="font-bold text-white text-sm">{evalMeta.title}</h3>
          <span className="text-xs text-slate-400 font-mono">
            {latest && latest.eval_value != null
              ? `Ep ${latest.epoch} • ${latest.eval_value.toFixed(2)}${evalMeta.isPct ? '%' : ''}`
              : 'Validation Metrics'}
          </span>
        </div>
        <div className="h-60 w-full">
          {!hasEvalData ? (
            <div className="h-full w-full flex items-center justify-center rounded-xl border border-dashed border-slate-800 bg-slate-950/40 px-4 text-center text-xs text-slate-400 font-mono">
              {hasLossData
                ? 'Validation metrics unavailable for this epoch yet.'
                : emptyMessage}
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1f2937" />
                <XAxis dataKey="epoch" allowDecimals={false} stroke="#64748b" fontSize={11} />
                <YAxis
                  stroke="#64748b"
                  fontSize={11}
                  domain={evalMeta.isPct ? [0, 100] : ['auto', 'auto']}
                />
                <Tooltip
                  labelFormatter={(label) => `Epoch ${label}`}
                  contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', borderRadius: '12px', color: '#fff', fontSize: '12px' }}
                />
                <Line
                  type="monotone"
                  dataKey="eval_value"
                  stroke="#10b981"
                  strokeWidth={2.5}
                  dot={{ r: 3 }}
                  name={evalMeta.label}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </div>
  );
};
