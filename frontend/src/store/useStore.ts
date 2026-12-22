import { create } from 'zustand';
import { Project, TrainingSession, SystemTelemetry, Metric } from '../types';

interface AppState {
  projects: Project[];
  activeSession: TrainingSession | null;
  latestTelemetry: SystemTelemetry | null;
  metricsHistory: Metric[];
  setProjects: (projects: Project[]) => void;
  setActiveSession: (session: TrainingSession | null) => void;
  setLatestTelemetry: (telemetry: SystemTelemetry) => void;
  addMetric: (metric: Metric) => void;
}

export const useStore = create<AppState>((set) => ({
  projects: [],
  activeSession: null,
  latestTelemetry: null,
  metricsHistory: [],
  setProjects: (projects) => set({ projects }),
  setActiveSession: (session) => set({ activeSession: session }),
  setLatestTelemetry: (telemetry) => set({ latestTelemetry: telemetry }),
  addMetric: (metric) => set((state) => ({ metricsHistory: [...state.metricsHistory, metric] })),
}));
