import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  ClockIcon,
  MagnifyingGlassIcon,
  FunnelIcon,
} from '@heroicons/react/24/outline';
import { trainingApi } from '../services/trainingApi';

interface TrainingSessionHistoryItem {
  id: string;
  project_id: string;
  project_name: string;
  framework: string;
  model_name: string;
  dataset_path: string;
  session_name: string;
  status: string;
  start_time: string | null;
  end_time: string | null;
  created_at: string | null;
  duration_sec: number | null;
  final_loss: number | null;
  final_val_loss: number | null;
  eval_metric_name: string | null;
  eval_metric_value: number | null;
  avg_gpu_power_watts?: number | null;
  energy_kwh?: number | null;
  electricity_cost?: number | null;
  cloud_cost?: number | null;
  money_saved?: number | null;
}

const PCT_METRICS = new Set(['accuracy', 'mAP50-95', 'mAP50', 'precision', 'recall', 'f1_score']);

function formatDuration(sec: number | null): string {
  if (sec === null || sec === undefined) return 'N/A';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function formatDateTime(iso: string | null): string {
  if (!iso) return 'N/A';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

export const HistoryPage: React.FC = () => {
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('ALL');

  const { data, isLoading } = useQuery({
    queryKey: ['training-history'],
    queryFn: () => trainingApi.listSessions(undefined, 200),
    refetchInterval: 10000,
  });

  const sessions: TrainingSessionHistoryItem[] = data?.sessions || [];

  const filteredHistory = sessions.filter((item) => {
    const q = searchQuery.toLowerCase();
    const matchesSearch =
      item.project_name.toLowerCase().includes(q) ||
      item.model_name.toLowerCase().includes(q) ||
      item.session_name.toLowerCase().includes(q) ||
      (item.dataset_path || '').toLowerCase().includes(q);
    const matchesStatus = statusFilter === 'ALL' || item.status === statusFilter;
    return matchesSearch && matchesStatus;
  });

  return (
    <div className="space-y-6 max-w-7xl mx-auto pb-10">
      <div>
        <h1 className="text-2xl font-bold text-white tracking-tight flex items-center gap-2">
          <ClockIcon className="w-6 h-6 text-blue-400" /> Training History &amp; Cost Archive
        </h1>
        <p className="text-slate-400 text-xs mt-1">
          Historical record of AI model training runs, evaluation metrics, and compute usage.
        </p>
      </div>

      {/* Filter & Search Bar */}
      <div className="glass-panel p-4 rounded-2xl flex flex-col md:flex-row items-center justify-between gap-4 border border-slate-800">
        <div className="relative w-full md:w-80">
          <MagnifyingGlassIcon className="w-4 h-4 text-slate-500 absolute left-3 top-3" />
          <input
            type="text"
            placeholder="Search by project, model, or dataset..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full bg-slate-900 border border-slate-800 rounded-xl pl-9 pr-4 py-2 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 font-mono"
          />
        </div>

        <div className="flex items-center gap-3 w-full md:w-auto">
          <div className="flex items-center gap-2 text-xs font-mono text-slate-400">
            <FunnelIcon className="w-4 h-4 text-slate-500" /> Filter Status:
          </div>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-blue-500 font-mono"
          >
            <option value="ALL">All Statuses</option>
            <option value="COMPLETED">Completed Only</option>
            <option value="RUNNING">Running Only</option>
            <option value="CANCELLED">Cancelled Only</option>
            <option value="FAILED">Failed Only</option>
          </select>
        </div>
      </div>

      {/* History Table */}
      <div className="glass-panel p-6 rounded-2xl border border-slate-800 shadow-xl overflow-x-auto">
        <table className="w-full text-left text-xs font-mono">
          <thead className="bg-slate-900 text-slate-400 uppercase text-[10px] tracking-wider">
            <tr>
              <th className="p-3">Project / Model</th>
              <th className="p-3">Dataset</th>
              <th className="p-3">Start / End Time</th>
              <th className="p-3">Duration</th>
              <th className="p-3">Eval Metric / Loss</th>
              <th className="p-3">GPU Time</th>
              <th className="p-3">Cost Saved</th>
              <th className="p-3">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800 text-slate-300">
            {isLoading ? (
              <tr>
                <td colSpan={8} className="p-8 text-center text-slate-400">
                  Loading training history...
                </td>
              </tr>
            ) : filteredHistory.length === 0 ? (
              <tr>
                <td colSpan={8} className="p-8 text-center text-slate-500 italic">
                  No training history records found.
                </td>
              </tr>
            ) : (
              filteredHistory.map((run) => {
                const durationHrs = run.duration_sec != null ? run.duration_sec / 3600 : 0;
                const cloudCost = run.cloud_cost != null ? run.cloud_cost : durationHrs * 2.5;
                const elecCost = run.electricity_cost;
                const saved = run.money_saved != null ? run.money_saved : 0;
                const metricName = run.eval_metric_name || 'Accuracy';
                const isPct = PCT_METRICS.has(metricName);
                const evalStr =
                  run.eval_metric_value != null
                    ? `${metricName}: ${run.eval_metric_value.toFixed(2)}${isPct ? '%' : ''}`
                    : 'N/A';

                return (
                  <tr key={run.id} className="hover:bg-slate-900/40 transition">
                    <td className="p-3">
                      <div className="font-bold text-white text-xs">{run.project_name}</div>
                      <div className="text-[11px] text-blue-400">
                        {run.model_name} • {run.session_name}
                      </div>
                    </td>
                    <td className="p-3 text-slate-400 max-w-[180px] truncate" title={run.dataset_path}>
                      {run.dataset_path || 'N/A'}
                    </td>
                    <td className="p-3 text-[11px]">
                      <div>{formatDateTime(run.start_time || run.created_at)}</div>
                      <div className="text-slate-500">{formatDateTime(run.end_time)}</div>
                    </td>
                    <td className="p-3 font-semibold text-slate-200">{formatDuration(run.duration_sec)}</td>
                    <td className="p-3">
                      <div className="text-emerald-400 font-bold">{evalStr}</div>
                      <div className="text-slate-500 text-[10px]">
                        Loss: {run.final_loss != null ? run.final_loss.toFixed(4) : 'N/A'}
                      </div>
                    </td>
                    <td className="p-3 text-purple-300">
                      <div>{durationHrs.toFixed(2)} hrs</div>
                      {run.energy_kwh != null && (
                        <div className="text-slate-500 text-[10px]">{run.energy_kwh.toFixed(3)} kWh</div>
                      )}
                    </td>
                    <td className="p-3">
                      <div className="text-emerald-400 font-bold">${saved.toFixed(2)}</div>
                      <div className="text-slate-500 text-[10px]">
                        {elecCost != null ? `Elec: $${elecCost.toFixed(3)} vs ` : ''}Cloud: ${cloudCost.toFixed(2)}
                      </div>
                    </td>
                    <td className="p-3">
                      <span
                        className={`px-2.5 py-1 rounded-full text-[10px] font-bold border ${
                          run.status === 'COMPLETED'
                            ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30'
                            : run.status === 'RUNNING'
                            ? 'bg-blue-500/20 text-blue-400 border-blue-500/30'
                            : run.status === 'CANCELLED'
                            ? 'bg-amber-500/20 text-amber-300 border-amber-500/30'
                            : 'bg-rose-500/20 text-rose-400 border-rose-500/30'
                        }`}
                      >
                        {run.status}
                      </span>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
