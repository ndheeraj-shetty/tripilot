import re
import sys
from typing import Any, Dict, List, Optional
from app.adapters.base_adapter import BaseFrameworkAdapter, ParsedMetricPayload


def _normalize_pct(val: Optional[float]) -> Optional[float]:
    if val is None:
        return None
    if 0.0 <= val <= 1.0:
        return round(val * 100.0, 4)
    return round(val, 4)


class TensorFlowAdapter(BaseFrameworkAdapter):
    framework_name = "TensorFlow"

    def __init__(self):
        self._current_epoch: int = 0
        self._total_epochs: Optional[int] = None

    # TensorFlow Keras output format:
    # Epoch 1/10
    # 500/500 [==============================] - 2s 4ms/step - loss: 0.4512 - accuracy: 0.8120 - val_loss: 0.4910 - val_accuracy: 0.7950
    EPOCH_PATTERN = re.compile(r'Epoch\s+(\d+)\s*/\s*(\d+)', re.IGNORECASE)
    STEP_PATTERN = re.compile(r'(\d+)\s*/\s*(\d+)\s*\[[=>.\s]+\]')
    LOSS_PATTERN = re.compile(r'(?:^|\s)loss:\s*([0-9]+\.?[0-9]*(?:e[-+]?[0-9]+)?)', re.IGNORECASE)
    VAL_LOSS_PATTERN = re.compile(r'val_loss:\s*([0-9]+\.?[0-9]*(?:e[-+]?[0-9]+)?)', re.IGNORECASE)
    VAL_ACC_PATTERN = re.compile(r'val_(?:accuracy|acc):\s*([0-9]+\.?[0-9]*)', re.IGNORECASE)
    MAE_PATTERN = re.compile(r'(?:val_)?mae:\s*([0-9]+\.?[0-9]*)', re.IGNORECASE)
    MSE_PATTERN = re.compile(r'(?:val_)?mse:\s*([0-9]+\.?[0-9]*)', re.IGNORECASE)
    RMSE_PATTERN = re.compile(r'(?:val_)?rmse:\s*([0-9]+\.?[0-9]*)', re.IGNORECASE)

    def parse_stdout_line(self, line: str) -> Optional[ParsedMetricPayload]:
        if not line or not line.strip():
            return None

        epoch_match = self.EPOCH_PATTERN.search(line)
        if epoch_match:
            self._current_epoch = int(epoch_match.group(1))
            self._total_epochs = int(epoch_match.group(2))

        loss_match = self.LOSS_PATTERN.search(line)
        val_loss_match = self.VAL_LOSS_PATTERN.search(line)
        val_acc_match = self.VAL_ACC_PATTERN.search(line)
        mae_match = self.MAE_PATTERN.search(line)
        mse_match = self.MSE_PATTERN.search(line)
        rmse_match = self.RMSE_PATTERN.search(line)

        if not (loss_match or val_loss_match or val_acc_match):
            return None

        step_match = self.STEP_PATTERN.search(line)
        step = int(step_match.group(1)) if step_match else 0
        total_batches = int(step_match.group(2)) if step_match else None

        loss = float(loss_match.group(1)) if loss_match else None
        val_loss = float(val_loss_match.group(1)) if val_loss_match else None
        val_acc = _normalize_pct(float(val_acc_match.group(1))) if val_acc_match else None

        extra: Dict[str, Any] = {}
        if mae_match:
            extra["mae"] = float(mae_match.group(1))
        if mse_match:
            extra["mse"] = float(mse_match.group(1))
        if rmse_match:
            extra["rmse"] = float(rmse_match.group(1))

        eval_name: Optional[str] = None
        eval_val: Optional[float] = None
        if val_acc is not None:
            eval_name = "accuracy"
            eval_val = val_acc
        elif "rmse" in extra:
            eval_name = "rmse"
            eval_val = extra["rmse"]
        elif "mae" in extra:
            eval_name = "mae"
            eval_val = extra["mae"]
        elif "mse" in extra:
            eval_name = "mse"
            eval_val = extra["mse"]

        progress_pct = None
        if self._current_epoch and self._total_epochs:
            progress_pct = round((self._current_epoch / self._total_epochs) * 100.0, 1)

        return ParsedMetricPayload(
            epoch=self._current_epoch,
            step=step,
            loss=loss,
            val_loss=val_loss,
            accuracy=val_acc,
            eval_metric_name=eval_name,
            eval_metric_value=eval_val,
            extra_metrics=extra or None,
            total_epochs=self._total_epochs,
            current_batch=step,
            total_batches=total_batches,
            progress_pct=progress_pct,
        )

    def build_launch_command(
        self,
        script_path: str,
        hyperparameters: Dict[str, Any],
        extra_args: Optional[List[str]] = None
    ) -> List[str]:
        cmd = [sys.executable, script_path]
        for key, val in hyperparameters.items():
            cmd.append(f"--{key}")
            cmd.append(str(val))
        if extra_args:
            cmd.extend(extra_args)
        return cmd
