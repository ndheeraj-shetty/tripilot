import { z } from 'zod';

export const projectSchema = z.object({
  name: z.string().min(2, "Project name must be at least 2 characters"),
  description: z.string().optional(),
  framework: z.enum(["PyTorch", "TensorFlow", "Ultralytics YOLO"]),
  model_name: z.string().min(1, "Model name is required"),
  dataset_path: z.string().min(1, "Dataset path is required"),
  training_script_path: z.string().min(1, "Training script path is required"),
  output_dir: z.string().min(1, "Output directory is required"),
  checkpoint_dir: z.string().min(1, "Checkpoint directory is required"),
  automation_enabled: z.boolean().default(true),
});

export type ProjectFormData = z.infer<typeof projectSchema>;

export interface Project extends ProjectFormData {
  id: string;
  created_at: string;
  updated_at: string;
}

export interface SmtpStatus {
  configured: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_use_tls: boolean;
  from_email: string;
  from_name: string;
}

export interface EmailNotificationLog {
  id: string;
  session_id: string | null;
  project_id: string | null;
  recipient_email: string;
  subject: string;
  notification_type: string;
  system_action: string | null;
  shutdown_delay_sec: number | null;
  status: string;
  error_message: string | null;
  sent_at: string | null;
  created_at: string | null;
}

export interface AppSettings {
  theme: string;
  app_env: string;
  default_output_folder: string;
  default_checkpoint_folder: string;
  postgres_server: string;
  postgres_port: string;
  postgres_db: string;
  email_notifications_enabled: boolean;
  owner_email: string;
  auto_shutdown_enabled: boolean;
  auto_shutdown_action: 'SHUTDOWN' | 'SLEEP' | 'HIBERNATE';
  auto_shutdown_delay_sec: number;
  electricity_rate_per_kwh: number;
  cloud_gpu_rate_per_hr: number;
  zombie_guard_enabled: boolean;
  zombie_action: 'TERMINATE' | 'PAUSE';
  nan_loss_auto_stop: boolean;
  gpu_idle_timeout_min: number;
  early_stopping_patience: number;
  gpu_overheat_threshold_c: number;
  low_disk_threshold_gb: number;
  failure_anomaly_email_enabled: boolean;
  smtp_status?: SmtpStatus;
}
