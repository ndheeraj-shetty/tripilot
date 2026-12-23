import { useState, useEffect, useRef } from 'react';
import { trainingApi, StartTrainingPayload } from '../services/trainingApi';
import { settingsApi } from '../services/settingsApi';

export interface TelemetryState {
  cpu_utilization_pct: number;
  ram_used_bytes: number;
  ram_total_bytes: number;
  gpu_available?: boolean;
  gpu_utilization_pct: number | null;
  gpu_memory_used_mb: number | null;
  gpu_memory_total_mb: number | null;
  gpu_temperature_c: number | null;
  gpu_power_draw_watts: number | null;
  disk_free_space_bytes: number;
  network_sent_bytes_sec?: number;
  network_recv_bytes_sec?: number;
  gpu_state?: 'Active' | 'Idle' | 'Released';
  gpu_name?: string;
}

export interface MetricState {
  training_run_id?: string;
  project_id?: string;
  epoch: number;
  step: number;
  loss?: number | null;
  val_loss?: number | null;
  accuracy?: number | null;
  eval_metric_name?: string | null;
  eval_metric_value?: number | null;
  extra_metrics?: Record<string, any> | null;
  learning_rate?: number | null;
  total_epochs?: number | null;
  current_batch?: number | null;
  total_batches?: number | null;
  progress_pct?: number | null;
  eta_sec?: number | null;
  elapsed_sec?: number | null;
  stage?: string | null;
  timestamp?: string | null;
}

const ACTIVE_SESSION_STORAGE_KEY = 'tripilot_active_session_id';

export function mergeEpochMetric(prev: MetricState[], incoming: MetricState): MetricState[] {
  const epochNum = incoming.epoch ?? 0;
  if (epochNum <= 0) {
    return [...prev, incoming];
  }
  const idx = prev.findIndex((item) => item.epoch === epochNum);
  if (idx === -1) {
    return [...prev, incoming].sort((a, b) => a.epoch - b.epoch);
  }
  const existing = prev[idx];
  const merged: MetricState = {
    ...existing,
    step: incoming.step ?? existing.step,
    loss: incoming.loss !== undefined && incoming.loss !== null ? incoming.loss : existing.loss,
    val_loss: incoming.val_loss !== undefined && incoming.val_loss !== null ? incoming.val_loss : existing.val_loss,
    accuracy: incoming.accuracy !== undefined && incoming.accuracy !== null ? incoming.accuracy : existing.accuracy,
    eval_metric_name: incoming.eval_metric_name ?? existing.eval_metric_name,
    eval_metric_value:
      incoming.eval_metric_value !== undefined && incoming.eval_metric_value !== null
        ? incoming.eval_metric_value
        : existing.eval_metric_value,
    extra_metrics:
      incoming.extra_metrics || existing.extra_metrics
        ? { ...(existing.extra_metrics || {}), ...(incoming.extra_metrics || {}) }
        : undefined,
    learning_rate: incoming.learning_rate ?? existing.learning_rate,
    total_epochs: incoming.total_epochs ?? existing.total_epochs,
    current_batch: incoming.current_batch ?? existing.current_batch,
    total_batches: incoming.total_batches ?? existing.total_batches,
    progress_pct: incoming.progress_pct ?? existing.progress_pct,
    timestamp: incoming.timestamp ?? existing.timestamp,
  };
  const next = [...prev];
  next[idx] = merged;
  return next;
}

export const useLiveTraining = (initialSessionId?: string) => {
  const savedSessionId =
    initialSessionId || (typeof window !== 'undefined' ? window.localStorage.getItem(ACTIVE_SESSION_STORAGE_KEY) || undefined : undefined);

  const [activeSessionId, setActiveSessionId] = useState<string | undefined>(savedSessionId);
  const [status, setStatus] = useState<string>('IDLE');
  const [pid, setPid] = useState<number | null>(null);
  const [telemetry, setTelemetry] = useState<TelemetryState | null>(null);
  const [metrics, setMetrics] = useState<MetricState[]>([]);
  const [isLoadingMetrics, setIsLoadingMetrics] = useState<boolean>(false);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [sessionFramework, setSessionFramework] = useState<string | undefined>(undefined);
  const [logs, setLogs] = useState<string[]>([]);
  const [isConnected, setIsConnected] = useState<boolean>(false);
  const [isStarting, setIsStarting] = useState<boolean>(false);

  // Extended Progress & Timeline State
  const [gpuState, setGpuState] = useState<'Active' | 'Idle' | 'Released'>('Idle');
  const [currentEpoch, setCurrentEpoch] = useState<number>(0);
  const [totalEpochs, setTotalEpochs] = useState<number>(0);
  const [currentBatch, setCurrentBatch] = useState<number>(0);
  const [totalBatches, setTotalBatches] = useState<number>(0);
  const [progressPct, setProgressPct] = useState<number>(0);
  const [etaSec, setEtaSec] = useState<number>(0);
  const [elapsedSec, setElapsedSec] = useState<number>(0);
  const [stage, setStage] = useState<string>('IDLE');
  const sessionStartMsRef = useRef<number | null>(null);

  // Extended Cost & Auto-Shutdown State
  const [gpuReleasesCount, setGpuReleasesCount] = useState<number>(0);
  const [autoShutdownSec, setAutoShutdownSec] = useState<number | null>(null);
  const [autoShutdownEnabled, setAutoShutdownEnabled] = useState<boolean>(true);
  const [isShutdownInitiating, setIsShutdownInitiating] = useState<boolean>(false);
  const [electricityRate, setElectricityRate] = useState<number>(0.15);
  const [cloudGpuRate, setCloudGpuRate] = useState<number>(2.50);

  useEffect(() => {
    settingsApi
      .getSettings()
      .then((s) => {
        if (s?.electricity_rate_per_kwh !== undefined) setElectricityRate(Number(s.electricity_rate_per_kwh));
        if (s?.cloud_gpu_rate_per_hr !== undefined) setCloudGpuRate(Number(s.cloud_gpu_rate_per_hr));
      })
      .catch(() => {});
  }, []);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<any>(null);

  // Poll initial 1Hz system telemetry if no active session
  useEffect(() => {
    let timer: any;
    const fetchSystem = async () => {
      try {
        const telem = await trainingApi.getSystemMetrics();
        setTelemetry({ ...telem, gpu_state: gpuState });
      } catch (err) {
        console.error('Failed to fetch system telemetry:', err);
      }
    };

    fetchSystem();
    timer = setInterval(fetchSystem, 1000);
    return () => clearInterval(timer);
  }, [gpuState]);

  // Live elapsed timer while a session is RUNNING
  useEffect(() => {
    if (status !== 'RUNNING') return;
    if (!sessionStartMsRef.current) {
      sessionStartMsRef.current = Date.now() - elapsedSec * 1000;
    }
    const timer = setInterval(() => {
      if (sessionStartMsRef.current) {
        const elapsed = Math.max(0, Math.floor((Date.now() - sessionStartMsRef.current) / 1000));
        setElapsedSec(elapsed);
        if (progressPct > 0 && progressPct < 100) {
          setEtaSec(Math.max(0, Math.round((elapsed / progressPct) * (100 - progressPct))));
        }
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [status, progressPct]);

  // Load historical metrics when activeSessionId changes or on page reload
  useEffect(() => {
    let cancelled = false;

    if (!activeSessionId) {
      setMetrics([]);
      setCurrentEpoch(0);
      setIsLoadingMetrics(false);
      setMetricsError(null);
      // Try restoring latest session from backend if none in localStorage
      trainingApi
        .listSessions(undefined, 1)
        .then((res) => {
          if (!cancelled && res?.sessions?.length > 0) {
            setActiveSessionId(res.sessions[0].id);
          }
        })
        .catch(() => {});
      return () => {
        cancelled = true;
      };
    }

    if (typeof window !== 'undefined') {
      window.localStorage.setItem(ACTIVE_SESSION_STORAGE_KEY, activeSessionId);
    }

    setMetrics([]);
    setCurrentEpoch(0);
    setIsLoadingMetrics(true);
    setMetricsError(null);

    trainingApi
      .getMetrics(activeSessionId, 500)
      .then((res) => {
        if (cancelled) return;
        const rawMetrics: MetricState[] = Array.isArray(res?.metrics) ? res.metrics : [];
        let aggregated: MetricState[] = [];
        for (const item of rawMetrics) {
          aggregated = mergeEpochMetric(aggregated, item);
        }
        setMetrics(aggregated);
        if (aggregated.length > 0) {
          const last = aggregated[aggregated.length - 1];
          setCurrentEpoch(last.epoch || 0);
          if (last.total_epochs) setTotalEpochs(last.total_epochs);
          if (last.current_batch) setCurrentBatch(last.current_batch);
          if (last.total_batches) setTotalBatches(last.total_batches);
          if (last.progress_pct !== undefined && last.progress_pct !== null) {
            setProgressPct(last.progress_pct);
          } else if (last.total_epochs && last.epoch) {
            setProgressPct(Math.min(100, Math.round((last.epoch / last.total_epochs) * 100)));
          }
        }
        if (res?.session) {
          if (res.session.pid !== undefined) setPid(res.session.pid);
          if (res.session.start_time) {
            const startMs = new Date(res.session.start_time).getTime();
            sessionStartMsRef.current = startMs;
            const endMs = res.session.end_time ? new Date(res.session.end_time).getTime() : Date.now();
            setElapsedSec(Math.max(0, Math.floor((endMs - startMs) / 1000)));
          }
          if (res.session.status) {
            setStatus(res.session.status);
            if (res.session.status === 'COMPLETED') {
              setProgressPct(100);
              setEtaSec(0);
              setGpuState('Released');
            } else if (res.session.status === 'FAILED' || res.session.status === 'CANCELLED') {
              setEtaSec(0);
              setGpuState('Released');
            } else if (res.session.status === 'RUNNING') {
              setGpuState('Active');
            }
          }
          if (res.session.framework) {
            setSessionFramework(res.session.framework);
          }
        }
        trainingApi
          .getLogs(activeSessionId, 300)
          .then((logRes) => {
            if (!cancelled && Array.isArray(logRes?.logs)) {
              setLogs(logRes.logs);
            }
          })
          .catch(() => {});
      })
      .catch((err) => {
        if (!cancelled) {
          setMetricsError(err?.message || 'Failed to load training metrics');
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoadingMetrics(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activeSessionId]);

  const selectSession = (sessionId: string) => {
    if (sessionId && sessionId !== activeSessionId) {
      setLogs([]);
      setProgressPct(0);
      setActiveSessionId(sessionId);
    }
  };

  // Fetch initial shutdown status on session/page load for page refresh synchronization
  useEffect(() => {
    let isMounted = true;
    const checkShutdownStatus = async () => {
      try {
        const res = await trainingApi.getShutdownStatus(activeSessionId);
        if (isMounted && res) {
          if (res.status === 'CANCELLED') {
            setAutoShutdownSec(null);
            setIsShutdownInitiating(false);
          } else if (res.status === 'INITIATING') {
            setAutoShutdownSec(0);
            setIsShutdownInitiating(true);
          } else if (res.active && res.remaining_sec !== undefined) {
            setAutoShutdownSec(res.remaining_sec);
          }
        }
      } catch (err) {
        console.error('Error fetching shutdown status:', err);
      }
    };
    checkShutdownStatus();
    return () => {
      isMounted = false;
    };
  }, [activeSessionId]);

  // WebSocket Connection with Auto-reconnect
  useEffect(() => {
    let isSubscribed = true;

    const connectWebSocket = () => {
      if (!isSubscribed) return;
      const wsHost = import.meta.env.VITE_WS_URL || `ws://${window.location.hostname}:8000`;
      const targetSession = activeSessionId || initialSessionId || 'global';
      const wsUrl = `${wsHost}/api/v1/training/ws/${targetSession}`;

      console.log(`Connecting WebSocket to ${wsUrl}...`);
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        if (isSubscribed) {
          console.log(`WebSocket connected to ${wsUrl}`);
          setIsConnected(true);
        }
      };

      ws.onclose = () => {
        if (isSubscribed) {
          setIsConnected(false);
          reconnectTimerRef.current = setTimeout(connectWebSocket, 2000);
        }
      };

      ws.onerror = (err) => {
        console.error('WebSocket Error:', err);
        ws.close();
      };

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.session_id && activeSessionId && data.session_id !== activeSessionId) {
            return;
          }
          if (data.type === 'TELEMETRY_UPDATE' && data.telemetry) {
            setTelemetry(data.telemetry);
            if (data.telemetry.gpu_state) setGpuState(data.telemetry.gpu_state);
          } else if (data.type === 'METRIC_UPDATE' && data.metric) {
            const m: MetricState = data.metric;
            setMetrics((prev) => mergeEpochMetric(prev, m));
            if (m.epoch !== undefined && m.epoch !== null && m.epoch > 0) {
              setCurrentEpoch((prev) => Math.max(prev, m.epoch));
            }
            if (m.total_epochs !== undefined && m.total_epochs !== null && m.total_epochs > 0) {
              setTotalEpochs(m.total_epochs);
            }
            if (m.current_batch !== undefined && m.current_batch !== null) {
              setCurrentBatch(m.current_batch);
            } else if (m.step !== undefined && m.step !== null) {
              setCurrentBatch(m.step);
            }
            if (m.total_batches !== undefined && m.total_batches !== null) setTotalBatches(m.total_batches);
            if (m.progress_pct !== undefined && m.progress_pct !== null) {
              setProgressPct(m.progress_pct);
            } else if (m.epoch && (m.total_epochs || totalEpochs)) {
              const tot = m.total_epochs || totalEpochs;
              if (tot > 0) setProgressPct(Math.min(100, Math.round((m.epoch / tot) * 100)));
            }
            if (m.eta_sec !== undefined && m.eta_sec !== null) setEtaSec(m.eta_sec);
            if (m.elapsed_sec !== undefined && m.elapsed_sec !== null) setElapsedSec(m.elapsed_sec);
            if (m.stage) setStage(m.stage);
          } else if (data.type === 'CONSOLE_LOG' && data.line) {
            setLogs((prev) => [...prev, data.line]);
            const l = data.line;
            if (l.includes('[STAGE: DATASET_LOADED]')) setStage('DATASET_LOADED');
            else if (l.includes('[STAGE: ENVIRONMENT_READY]')) setStage('ENVIRONMENT_READY');
            else if (l.includes('[STAGE: TRAINING_STARTED]')) setStage('TRAINING_STARTED');
            else if (l.includes('[STAGE: TRAINING_RUNNING]')) setStage('TRAINING_RUNNING');
            else if (l.includes('[STAGE: MODEL_SAVING]')) setStage('MODEL_SAVING');
            else if (l.includes('[STAGE: COMPLETED]')) setStage('COMPLETED');
            else if (l.includes('GPU Released')) setGpuState('Released');
          } else if (data.type === 'STATUS_UPDATE' && data.status) {
            setStatus(data.status);
            if (data.pid !== undefined) setPid(data.pid);
            if (data.status === 'COMPLETED' || data.status === 'CANCELLED' || data.status === 'FAILED') {
              setGpuState('Released');
              setGpuReleasesCount((prev) => prev + 1);
            } else if (data.status === 'RUNNING') {
              setGpuState('Active');
            }
          } else if (data.type === 'GPU_RELEASED') {
            setGpuState('Released');
            setGpuReleasesCount((prev) => prev + 1);
          } else if (data.type === 'AUTOMATION_COUNTDOWN') {
            if (data.status === 'CANCELLED') {
              setAutoShutdownSec(null);
              setIsShutdownInitiating(false);
            } else if (data.status === 'INITIATING') {
              setAutoShutdownSec(0);
              setIsShutdownInitiating(true);
            } else {
              setAutoShutdownSec(data.remaining_sec !== undefined ? data.remaining_sec : null);
              if (data.remaining_sec === 0) {
                setIsShutdownInitiating(true);
              }
            }
          }
        } catch (err) {
          console.error('Error parsing WS payload:', err);
        }
      };
    };

    connectWebSocket();

    return () => {
      isSubscribed = false;
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (wsRef.current) wsRef.current.close();
    };
  }, [activeSessionId, initialSessionId]);

  const startTraining = async (payload: StartTrainingPayload) => {
    setIsStarting(true);
    setMetrics([]);
    setLogs([]);
    setCurrentEpoch(0);
    setTotalEpochs(0);
    setCurrentBatch(0);
    setTotalBatches(0);
    setProgressPct(0);
    setEtaSec(0);
    setElapsedSec(0);
    sessionStartMsRef.current = Date.now();
    setGpuState('Active');
    setStage('INITIALIZING');
    try {
      const res = await trainingApi.start(payload);
      if (typeof window !== 'undefined' && res.session_id) {
        window.localStorage.setItem(ACTIVE_SESSION_STORAGE_KEY, res.session_id);
      }
      setActiveSessionId(res.session_id);
      setStatus(res.status || 'RUNNING');
      setPid(res.pid);
      return res;
    } catch (err) {
      setStatus('IDLE');
      setGpuState('Idle');
      throw err;
    } finally {
      setIsStarting(false);
    }
  };

  const getTargetSession = (targetSessionId?: string) => {
    if (targetSessionId && targetSessionId !== 'active') return targetSessionId;
    return activeSessionId;
  };

  const pauseTraining = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to pause.');
    const res = await trainingApi.pause(sid);
    setStatus('PAUSED');
    return res;
  };

  const resumeTraining = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to resume.');
    const res = await trainingApi.resume(sid);
    setStatus('RUNNING');
    return res;
  };

  const stopTraining = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to stop.');
    const res = await trainingApi.stop(sid);
    setStatus('CANCELLED');
    setGpuState('Released');
    return res;
  };

  const killTraining = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to kill.');
    const res = await trainingApi.kill(sid);
    setStatus('CANCELLED');
    setGpuState('Released');
    return res;
  };

  const releaseGpuResource = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to release GPU.');
    const res = await trainingApi.releaseGpu(sid);
    setGpuState('Released');
    setGpuReleasesCount((prev) => prev + 1);
    return res;
  };

  const cancelShutdown = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    setAutoShutdownSec(null);
    setIsShutdownInitiating(false);
    if (sid) {
      try {
        await trainingApi.cancelShutdown(sid);
      } catch (e) {
        console.error('Cancel shutdown API error:', e);
      }
    }
  };

  const shutdownNow = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    setAutoShutdownSec(0);
    setIsShutdownInitiating(true);
    if (sid) {
      try {
        await trainingApi.shutdownNow(sid);
      } catch (e) {
        console.error('Shutdown now API error:', e);
      }
    }
  };

  const restartTraining = async (targetSessionId?: string) => {
    const sid = getTargetSession(targetSessionId);
    if (!sid) throw new Error('No active training session to restart.');
    setIsStarting(true);
    try {
      const res = await trainingApi.restart(sid);
      if (res.session_id) setActiveSessionId(res.session_id);
      setStatus(res.status || 'RUNNING');
      setPid(res.pid);
      setGpuState('Active');
      return res;
    } finally {
      setIsStarting(false);
    }
  };

  // Real energy & cost calculations from GPU power draw and configured rates
  const durationHours = elapsedSec / 3600;
  const gpuWatts = telemetry?.gpu_power_draw_watts || 0;
  const energyKwh = (gpuWatts / 1000) * durationHours;
  const currentSessionCost = parseFloat((energyKwh * electricityRate).toFixed(4));
  const estimatedUnoptimizedCost = parseFloat((durationHours * cloudGpuRate).toFixed(4));
  const moneySaved = parseFloat(Math.max(0, estimatedUnoptimizedCost - currentSessionCost).toFixed(4));
  const gpuHoursSaved = parseFloat((gpuReleasesCount > 0 ? durationHours : 0).toFixed(2));

  return {
    status,
    pid,
    telemetry,
    metrics,
    isLoadingMetrics,
    metricsError,
    sessionFramework,
    selectSession,
    logs,
    isConnected,
    isStarting,
    activeSessionId,
    gpuState,
    currentEpoch,
    totalEpochs,
    currentBatch,
    totalBatches,
    progressPct,
    etaSec,
    elapsedSec,
    stage,
    currentSessionCost,
    estimatedUnoptimizedCost,
    moneySaved,
    gpuHoursSaved,
    gpuReleasesCount,
    electricityRate,
    cloudGpuRate,
    autoShutdownSec,
    autoShutdownEnabled,
    isShutdownInitiating,
    setAutoShutdownEnabled,
    setAutoShutdownSec,
    clearLogs: () => setLogs([]),
    startTraining,
    pauseTraining,
    resumeTraining,
    stopTraining,
    killTraining,
    releaseGpuResource,
    cancelShutdown,
    shutdownNow,
    restartTraining,
  };
};
