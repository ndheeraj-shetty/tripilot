import api from './api';
import { AppSettings, EmailNotificationLog } from '../types/project';

export const settingsApi = {
  getSettings: async (): Promise<AppSettings> => {
    const res = await api.get<AppSettings>('/settings');
    return res.data;
  },
  updateSettings: async (data: Partial<AppSettings>): Promise<AppSettings> => {
    const res = await api.put<AppSettings>('/settings', data);
    return res.data;
  },
  sendTestEmail: async (recipientEmail?: string): Promise<{ status: string; recipient_email?: string; error?: string }> => {
    const res = await api.post('/settings/test-email', recipientEmail ? { recipient_email: recipientEmail } : {});
    return res.data;
  },
  getEmailNotificationLogs: async (limit = 20): Promise<{ logs: EmailNotificationLog[]; latest: EmailNotificationLog | null }> => {
    const res = await api.get(`/settings/email-notifications?limit=${limit}`);
    return res.data;
  },
};
