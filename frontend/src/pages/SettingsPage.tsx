import React, { useEffect, useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { useQuery } from '@tanstack/react-query';
import {
  ServerIcon,
  FolderIcon,
  SwatchIcon,
  EnvelopeIcon,
  PaperAirplaneIcon,
  PowerIcon,
  CheckCircleIcon,
  ExclamationTriangleIcon,
  ClockIcon,
  CurrencyDollarIcon,
  ShieldExclamationIcon,
} from '@heroicons/react/24/outline';
import { useSettings } from '../hooks/useSettings';
import { useToast } from '../components/common/Toast';
import { settingsApi } from '../services/settingsApi';

const settingsSchema = z.object({
  theme: z.string(),
  app_env: z.string(),
  default_output_folder: z.string().min(1, 'Default output folder is required'),
  default_checkpoint_folder: z.string().min(1, 'Default checkpoint folder is required'),
  postgres_server: z.string().min(1, 'PostgreSQL server host is required'),
  postgres_port: z.string().min(1, 'PostgreSQL port is required'),
  postgres_db: z.string().min(1, 'PostgreSQL database name is required'),
  email_notifications_enabled: z.boolean(),
  owner_email: z
    .string()
    .trim()
    .refine((val) => val === '' || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val), {
      message: 'Please enter a valid email address',
    }),
  auto_shutdown_enabled: z.boolean(),
  auto_shutdown_action: z.enum(['SHUTDOWN', 'SLEEP', 'HIBERNATE']),
  auto_shutdown_delay_sec: z.coerce.number().int().min(5, 'Minimum 5 seconds').max(3600, 'Maximum 3600 seconds'),
  electricity_rate_per_kwh: z.coerce.number().min(0, 'Must be >= 0').max(10, 'Must be <= 10'),
  cloud_gpu_rate_per_hr: z.coerce.number().min(0, 'Must be >= 0').max(100, 'Must be <= 100'),
  zombie_guard_enabled: z.boolean(),
  zombie_action: z.enum(['TERMINATE', 'PAUSE']),
  nan_loss_auto_stop: z.boolean(),
  gpu_idle_timeout_min: z.coerce.number().int().min(1, 'Minimum 1 minute').max(240),
  early_stopping_patience: z.coerce.number().int().min(1, 'Minimum 1 epoch').max(100),
  gpu_overheat_threshold_c: z.coerce.number().min(50).max(110),
  low_disk_threshold_gb: z.coerce.number().min(0.5).max(500),
  failure_anomaly_email_enabled: z.boolean(),
});

type SettingsFormData = z.infer<typeof settingsSchema>;

export const SettingsPage: React.FC = () => {
  const { settings, isLoading, updateSettings } = useSettings();
  const { showToast } = useToast();
  const [isSendingTest, setIsSendingTest] = useState(false);

  const {
    data: emailHistory,
    refetch: refetchEmailHistory,
  } = useQuery({
    queryKey: ['email-notifications'],
    queryFn: () => settingsApi.getEmailNotificationLogs(10),
  });

  const {
    register,
    handleSubmit,
    reset,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<SettingsFormData>({
    resolver: zodResolver(settingsSchema),
  });

  useEffect(() => {
    if (settings) {
      reset({
        theme: settings.theme || 'dark',
        app_env: settings.app_env || 'development',
        default_output_folder: settings.default_output_folder || './storage/outputs',
        default_checkpoint_folder: settings.default_checkpoint_folder || './storage/checkpoints',
        postgres_server: settings.postgres_server || 'localhost',
        postgres_port: settings.postgres_port || '5432',
        postgres_db: settings.postgres_db || 'trainpilot_db',
        email_notifications_enabled: Boolean(settings.email_notifications_enabled),
        owner_email: settings.owner_email || '',
        auto_shutdown_enabled: settings.auto_shutdown_enabled ?? true,
        auto_shutdown_action: (settings.auto_shutdown_action as 'SHUTDOWN' | 'SLEEP' | 'HIBERNATE') || 'SHUTDOWN',
        auto_shutdown_delay_sec: settings.auto_shutdown_delay_sec ?? 30,
        electricity_rate_per_kwh: settings.electricity_rate_per_kwh ?? 0.15,
        cloud_gpu_rate_per_hr: settings.cloud_gpu_rate_per_hr ?? 2.5,
        zombie_guard_enabled: settings.zombie_guard_enabled ?? true,
        zombie_action: (settings.zombie_action as 'TERMINATE' | 'PAUSE') || 'TERMINATE',
        nan_loss_auto_stop: settings.nan_loss_auto_stop ?? true,
        gpu_idle_timeout_min: settings.gpu_idle_timeout_min ?? 10,
        early_stopping_patience: settings.early_stopping_patience ?? 5,
        gpu_overheat_threshold_c: settings.gpu_overheat_threshold_c ?? 88,
        low_disk_threshold_gb: settings.low_disk_threshold_gb ?? 5,
        failure_anomaly_email_enabled: settings.failure_anomaly_email_enabled ?? true,
      });
    }
  }, [settings, reset]);

  const onSubmit = async (data: SettingsFormData) => {
    try {
      await updateSettings(data);
      showToast('Settings Saved', 'System configurations updated successfully.', 'success');
    } catch (err: any) {
      showToast('Save Failed', err.message, 'error');
    }
  };

  const handleSendTestEmail = async () => {
    const ownerEmail = watch('owner_email');
    setIsSendingTest(true);
    try {
      const res = await settingsApi.sendTestEmail(ownerEmail || undefined);
      await refetchEmailHistory();
      if (res.status === 'SENT') {
        showToast('Test Email Sent', `Verification email delivered to ${res.recipient_email}.`, 'success');
      } else {
        showToast('Test Email Failed', res.error || 'Could not send test email.', 'error');
      }
    } catch (err: any) {
      showToast('Test Email Failed', err?.message || 'Failed to reach email endpoint.', 'error');
    } finally {
      setIsSendingTest(false);
    }
  };

  if (isLoading) {
    return <div className="p-8 text-center text-slate-400 font-mono text-xs">Loading application settings...</div>;
  }

  return (
    <div className="space-y-6 max-w-4xl mx-auto">
      <div>
        <h1 className="text-2xl font-bold text-white tracking-tight">System Settings</h1>
        <p className="text-slate-400 text-xs mt-1">Configure global application defaults, database connection, and theme settings.</p>
      </div>

      <form onSubmit={handleSubmit(onSubmit)} className="space-y-6">
        {/* Application Defaults */}
        <div className="glass-panel p-6 rounded-2xl space-y-4">
          <div className="flex items-center gap-2 text-blue-400 font-semibold text-sm">
            <FolderIcon className="w-5 h-5" />
            <span>Default Application Folders</span>
          </div>

          <div className="space-y-4 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Default Output Directory</label>
              <input
                {...register('default_output_folder')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
              {errors.default_output_folder && (
                <p className="text-rose-400 text-[11px] mt-1">{errors.default_output_folder.message}</p>
              )}
            </div>

            <div>
              <label className="block text-slate-400 mb-1">Default Checkpoint Directory</label>
              <input
                {...register('default_checkpoint_folder')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
              {errors.default_checkpoint_folder && (
                <p className="text-rose-400 text-[11px] mt-1">{errors.default_checkpoint_folder.message}</p>
              )}
            </div>
          </div>
        </div>

        {/* Database Configuration */}
        <div className="glass-panel p-6 rounded-2xl space-y-4">
          <div className="flex items-center gap-2 text-purple-400 font-semibold text-sm">
            <ServerIcon className="w-5 h-5" />
            <span>PostgreSQL Database Connection</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Database Host</label>
              <input
                {...register('postgres_server')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block text-slate-400 mb-1">Database Port</label>
              <input
                {...register('postgres_port')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>

            <div>
              <label className="block text-slate-400 mb-1">Database Name</label>
              <input
                {...register('postgres_db')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>
        </div>

        {/* Theme Settings */}
        <div className="glass-panel p-6 rounded-2xl space-y-4">
          <div className="flex items-center gap-2 text-emerald-400 font-semibold text-sm">
            <SwatchIcon className="w-5 h-5" />
            <span>User Interface & Theme</span>
          </div>

          <div className="grid grid-cols-2 gap-4 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Theme</label>
              <select
                {...register('theme')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white focus:outline-none focus:border-blue-500"
              >
                <option value="dark">Dark Mode (Default)</option>
                <option value="system">System Preference</option>
              </select>
            </div>

            <div>
              <label className="block text-slate-400 mb-1">Application Environment</label>
              <input
                {...register('app_env')}
                readOnly
                className="w-full bg-slate-900/60 border border-slate-800 rounded-xl px-3.5 py-2.5 text-slate-400 font-mono"
              />
            </div>
          </div>
        </div>

        {/* Email Notification Settings */}
        <div className="glass-panel p-6 rounded-2xl space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-amber-400 font-semibold text-sm">
              <EnvelopeIcon className="w-5 h-5" />
              <span>Email Notification Settings</span>
            </div>

            {settings?.smtp_status?.configured ? (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/30">
                <CheckCircleIcon className="w-3.5 h-3.5" />
                SMTP Configured ({settings.smtp_status.smtp_host}:{settings.smtp_status.smtp_port})
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-500/10 text-amber-400 border border-amber-500/30">
                <ExclamationTriangleIcon className="w-3.5 h-3.5" />
                SMTP Credentials Not Configured
              </span>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <label className="flex items-center justify-between bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-3 cursor-pointer">
              <div>
                <span className="block text-white font-medium">Enable Email Notifications</span>
                <span className="text-[11px] text-slate-400">Notify owner when training finishes</span>
              </div>
              <input
                type="checkbox"
                {...register('email_notifications_enabled')}
                className="w-4 h-4 accent-blue-500 rounded"
              />
            </label>

            <div>
              <label className="block text-slate-400 mb-1">Owner Email Address</label>
              <input
                type="email"
                placeholder="owner@example.com"
                {...register('owner_email')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
              {errors.owner_email && (
                <p className="text-rose-400 text-[11px] mt-1">{errors.owner_email.message}</p>
              )}
            </div>
          </div>

          {/* Post-Training Power Automation */}
          <div className="pt-2 border-t border-slate-800/80 space-y-3">
            <div className="flex items-center gap-2 text-slate-300 font-medium text-xs">
              <PowerIcon className="w-4 h-4 text-rose-400" />
              <span>Post-Training Power Automation</span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <label className="flex items-center justify-between bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-2.5 cursor-pointer">
                <span className="text-white font-medium">Auto Power Action</span>
                <input
                  type="checkbox"
                  {...register('auto_shutdown_enabled')}
                  className="w-4 h-4 accent-blue-500 rounded"
                />
              </label>

              <div>
                <label className="block text-slate-400 mb-1">Configured Action</label>
                <select
                  {...register('auto_shutdown_action')}
                  className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2 text-white focus:outline-none focus:border-blue-500"
                >
                  <option value="SHUTDOWN">Shutdown</option>
                  <option value="SLEEP">Sleep</option>
                  <option value="HIBERNATE">Hibernate</option>
                </select>
              </div>

              <div>
                <label className="block text-slate-400 mb-1">Shutdown Delay (seconds)</label>
                <input
                  type="number"
                  min={5}
                  max={3600}
                  {...register('auto_shutdown_delay_sec')}
                  className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2 text-white font-mono focus:outline-none focus:border-blue-500"
                />
                {errors.auto_shutdown_delay_sec && (
                  <p className="text-rose-400 text-[11px] mt-1">{errors.auto_shutdown_delay_sec.message}</p>
                )}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
            <span className="text-[11px] text-slate-400 font-mono">
              Sender: {settings?.smtp_status?.from_email || 'Set SMTP_USER in backend/.env'}
            </span>
            <button
              type="button"
              onClick={handleSendTestEmail}
              disabled={isSendingTest}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-white text-xs font-semibold transition disabled:opacity-50"
            >
              <PaperAirplaneIcon className="w-4 h-4 text-blue-400" />
              {isSendingTest ? 'Sending Test Email...' : 'Send Test Email'}
            </button>
          </div>
        </div>

        {/* Real Electricity & Cloud Cost Calculator */}
        <div className="glass-panel p-6 rounded-2xl space-y-4">
          <div className="flex items-center gap-2 text-emerald-400 font-semibold text-sm">
            <CurrencyDollarIcon className="w-5 h-5" />
            <span>Electricity &amp; Cloud Cost Calculator</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Local Electricity Rate ($/kWh)</label>
              <input
                type="number"
                step="0.01"
                {...register('electricity_rate_per_kwh')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-slate-400 mb-1">Equivalent Cloud GPU Rate ($/hr)</label>
              <input
                type="number"
                step="0.05"
                {...register('cloud_gpu_rate_per_hr')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3.5 py-2.5 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>
        </div>

        {/* Zombie Run & Anomaly Protection */}
        <div className="glass-panel p-6 rounded-2xl space-y-4">
          <div className="flex items-center gap-2 text-rose-400 font-semibold text-sm">
            <ShieldExclamationIcon className="w-5 h-5" />
            <span>Zombie Run Guard &amp; Failure/Anomaly Alerts</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            <label className="flex items-center justify-between bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-3 cursor-pointer">
              <span className="text-white font-medium">Enable Zombie Guard</span>
              <input type="checkbox" {...register('zombie_guard_enabled')} className="w-4 h-4 accent-blue-500 rounded" />
            </label>

            <label className="flex items-center justify-between bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-3 cursor-pointer">
              <span className="text-white font-medium">Auto-Stop on NaN Loss</span>
              <input type="checkbox" {...register('nan_loss_auto_stop')} className="w-4 h-4 accent-blue-500 rounded" />
            </label>

            <label className="flex items-center justify-between bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-3 cursor-pointer">
              <span className="text-white font-medium">Failure &amp; Anomaly Emails</span>
              <input
                type="checkbox"
                {...register('failure_anomaly_email_enabled')}
                className="w-4 h-4 accent-blue-500 rounded"
              />
            </label>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-5 gap-4 text-xs">
            <div>
              <label className="block text-slate-400 mb-1">Zombie Action</label>
              <select
                {...register('zombie_action')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-white focus:outline-none focus:border-blue-500"
              >
                <option value="TERMINATE">Terminate</option>
                <option value="PAUSE">Pause</option>
              </select>
            </div>
            <div>
              <label className="block text-slate-400 mb-1">GPU Idle Timeout (min)</label>
              <input
                type="number"
                {...register('gpu_idle_timeout_min')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-slate-400 mb-1">Early Stop Patience (epochs)</label>
              <input
                type="number"
                {...register('early_stopping_patience')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-slate-400 mb-1">Overheat Alert (°C)</label>
              <input
                type="number"
                step="0.5"
                {...register('gpu_overheat_threshold_c')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-slate-400 mb-1">Low Disk Alert (GB)</label>
              <input
                type="number"
                step="0.5"
                {...register('low_disk_threshold_gb')}
                className="w-full bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-white font-mono focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>
        </div>

        {/* Submit */}
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={isSubmitting}
            className="px-6 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold shadow-lg shadow-blue-500/20 transition"
          >
            {isSubmitting ? 'Saving Settings...' : 'Save Settings'}
          </button>
        </div>
      </form>

      {/* Notification History */}
      <div className="glass-panel p-6 rounded-2xl space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-slate-200 font-semibold text-sm">
            <ClockIcon className="w-5 h-5 text-blue-400" />
            <span>Recent Email Notification History</span>
          </div>
          {emailHistory?.latest && (
            <span className="text-[11px] text-slate-400 font-mono">
              Latest: {emailHistory.latest.status}
            </span>
          )}
        </div>

        {!emailHistory?.logs?.length ? (
          <p className="text-xs text-slate-400">No email notifications recorded yet.</p>
        ) : (
          <div className="space-y-2">
            {emailHistory.logs.map((log) => (
              <div
                key={log.id}
                className="flex flex-wrap items-center justify-between gap-2 bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-2.5 text-xs"
              >
                <div className="space-y-0.5">
                  <div className="text-white font-medium">
                    {log.notification_type === 'TEST_EMAIL' ? 'Test Email' : 'Training Completed'} &rarr;{' '}
                    <span className="font-mono text-slate-300">{log.recipient_email || 'N/A'}</span>
                  </div>
                  {log.error_message && (
                    <div className="text-[11px] text-rose-400">{log.error_message}</div>
                  )}
                </div>
                <div className="flex items-center gap-3">
                  {log.system_action && log.system_action !== 'NONE' && (
                    <span className="text-[11px] font-mono text-amber-400">{log.system_action}</span>
                  )}
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                      log.status === 'SENT'
                        ? 'bg-emerald-500/15 text-emerald-400'
                        : log.status === 'FAILED'
                        ? 'bg-rose-500/15 text-rose-400'
                        : 'bg-slate-700 text-slate-300'
                    }`}
                  >
                    {log.status}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
