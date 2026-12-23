import json
import math
import re
import sys
from typing import Any, Dict, List, Optional
from app.adapters.base_adapter import BaseFrameworkAdapter, ParsedMetricPayload


def _clean_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _normalize_pct(val: Optional[float]) -> Optional[float]:
    if val is None:
        return None
    # Normalize 0..1 ratio to percentage 0..100 consistently
    if 0.0 <= val <= 1.0:
        return round(val * 100.0, 4)
    return round(val, 4)


class PyTorchAdapter(BaseFrameworkAdapter):
    framework_name = "PyTorch"

    def __init__(self):
        self._last_epoch: int = 0
        self._total_epochs: Optional[int] = None
        self._last_batch: int = 0
        self._total_batches: Optional[int] = None

    # Enhanced Regex Patterns for PyTorch logs
    EPOCH_PAIR_PATTERN = re.compile(r'(?:epoch|ep)[:\s]*\[?(\d+)\s*/\s*(\d+)\]?', re.IGNORECASE)
    STEP_PAIR_PATTERN = re.compile(r'(?:step|batch|iter)[:\s]*\[?(\d+)\s*/\s*(\d+)\]?', re.IGNORECASE)
    EPOCH_PATTERN = re.compile(r'(?:epoch|ep)[:\s]*\[?(\d+)\]?', re.IGNORECASE)
    STEP_PATTERN = re.compile(r'(?:step|batch|iter)[:\s]*\[?(\d+)\]?', re.IGNORECASE)
    LOSS_PATTERN = re.compile(r'(?:train[\s_]*loss|training[\s_]*loss|\bloss)[:=\s]+([0-9]+\.?[0-9]*(?:e[-+]?[0-9]+)?|nan|inf)', re.IGNORECASE)
    VAL_LOSS_PATTERN = re.compile(r'(?:val[\s_]*loss|validation[\s_]*loss|test[\s_]*loss)[:=\s]+([0-9]+\.?[0-9]*(?:e[-+]?[0-9]+)?|nan|inf)', re.IGNORECASE)
    VAL_ACC_PATTERN = re.compile(r'(?:val[\s_]*acc|val[\s_]*accuracy|validation[\s_]*accuracy)[:=\s]+([0-9]+\.?[0-9]*)%?', re.IGNORECASE)
    ACC_PATTERN = re.compile(r'(?:\baccuracy|\bacc)[:=\s]+([0-9]+\.?[0-9]*)%?', re.IGNORECASE)
    PRECISION_PATTERN = re.compile(r'(?:val[\s_]*)?precision[:=\s]+([0-9]+\.?[0-9]*)%?', re.IGNORECASE)
    RECALL_PATTERN = re.compile(r'(?:val[\s_]*)?recall[:=\s]+([0-9]+\.?[0-9]*)%?', re.IGNORECASE)
    F1_PATTERN = re.compile(r'(?:val[\s_]*)?(?:f1_score|f1)[:=\s]+([0-9]+\.?[0-9]*)%?', re.IGNORECASE)
    MAP50_PATTERN = re.compile(r'mAP50(?!-95)[:=\s]+([0-9]+\.?[0-9]*)', re.IGNORECASE)
    MAP50_95_PATTERN = re.compile(r'mAP50-95[:=\s]+([0-9]+\.?[0-9]*)', re.IGNORECASE)
    R2_PATTERN = re.compile(r'\br2(?:_score)?[:=\s]+(-?[0-9]+\.?[0-9]*)', re.IGNORECASE)
    MAE_PATTERN = re.compile(r'\bmae[:=\s]+([0-9]+\.?[0-9]*)', re.IGNORECASE)
    MSE_PATTERN = re.compile(r'\bmse[:=\s]+([0-9]+\.?[0-9]*)', re.IGNORECASE)
    RMSE_PATTERN = re.compile(r'\brmse[:=\s]+([0-9]+\.?[0-9]*)', re.IGNORECASE)
    LR_PATTERN = re.compile(r'(?:lr|learning_rate)[:=\s]+([0-9]+\.?[0-9]*(?:e[-+]?[0-9]+)?)', re.IGNORECASE)
    STAGE_PATTERN = re.compile(r'\[STAGE:\s*([A-Z_]+)\]', re.IGNORECASE)
    ETA_PATTERN = re.compile(r'(?:eta)[:=\s]+([0-9]+\.?[0-9]*)s?', re.IGNORECASE)
    ELAPSED_PATTERN = re.compile(r'(?:elapsed)[:=\s]+([0-9]+\.?[0-9]*)s?', re.IGNORECASE)

    def _parse_json_line(self, line: str) -> Optional[ParsedMetricPayload]:
        stripped = line.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            return None
        try:
            data = json.loads(stripped)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None

        epoch = data.get("epoch")
        if epoch is None and "loss" not in data and "train_loss" not in data and "val_loss" not in data and "validation_loss" not in data:
            return None

        if epoch is not None:
            self._last_epoch = int(epoch)
        epoch_val = int(epoch) if epoch is not None else self._last_epoch
        total_epochs = data.get("total_epochs", data.get("epochs"))
        if total_epochs is not None:
            self._total_epochs = int(total_epochs)
        cur_batch = data.get("current_batch", data.get("batch", data.get("step", 0)))
        if cur_batch is not None:
            self._last_batch = int(cur_batch)
        tot_batches = data.get("total_batches", data.get("total_steps", data.get("num_batches")))
        if tot_batches is not None:
            self._total_batches = int(tot_batches)

        train_loss = _clean_float(data.get("train_loss", data.get("loss")))
        val_loss = _clean_float(data.get("val_loss", data.get("validation_loss")))
        val_acc = _clean_float(data.get("val_accuracy", data.get("validation_accuracy", data.get("val_acc"))))
        acc_raw = val_acc if val_acc is not None else _clean_float(data.get("accuracy", data.get("acc")))

        extra: Dict[str, Any] = {}
        for k in ("precision", "recall", "f1_score", "mAP50", "mAP50-95", "mae", "mse", "rmse", "r2"):
            if k in data and _clean_float(data[k]) is not None:
                extra[k] = _clean_float(data[k])

        eval_name = data.get("eval_metric_name")
        eval_val = _clean_float(data.get("eval_metric_value"))
        norm_acc: Optional[float] = None

        if eval_name and eval_val is not None:
            if eval_name in {"accuracy", "precision", "recall", "f1_score", "mAP50", "mAP50-95"}:
                eval_val = _normalize_pct(eval_val)
            if eval_name == "accuracy":
                norm_acc = eval_val
        elif val_acc is not None:
            norm_acc = _normalize_pct(val_acc)
            eval_name = "accuracy"
            eval_val = norm_acc
        elif "mAP50-95" in extra:
            eval_name = "mAP50-95"
            eval_val = _normalize_pct(extra["mAP50-95"])
        elif "mAP50" in extra:
            eval_name = "mAP50"
            eval_val = _normalize_pct(extra["mAP50"])
        elif "r2" in extra:
            eval_name = "r2"
            eval_val = extra["r2"]
        elif "rmse" in extra:
            eval_name = "rmse"
            eval_val = extra["rmse"]
        elif "mae" in extra:
            eval_name = "mae"
            eval_val = extra["mae"]
        elif acc_raw is not None:
            norm_acc = _normalize_pct(acc_raw)

        return ParsedMetricPayload(
            epoch=epoch_val,
            step=int(data.get("step", 0)),
            loss=train_loss,
            val_loss=val_loss,
            accuracy=norm_acc,
            eval_metric_name=eval_name,
            eval_metric_value=eval_val,
            extra_metrics=extra or None,
            learning_rate=_clean_float(data.get("learning_rate", data.get("lr"))),
            total_epochs=self._total_epochs,
            current_batch=self._last_batch,
            total_batches=self._total_batches,
            progress_pct=_clean_float(data.get("progress_pct")),
            eta_sec=_clean_float(data.get("eta_sec")),
            elapsed_sec=_clean_float(data.get("elapsed_sec")),
            stage=data.get("stage"),
        )

    def parse_stdout_line(self, line: str) -> Optional[ParsedMetricPayload]:
        if not line or not line.strip():
            return None

        json_parsed = self._parse_json_line(line)
        if json_parsed is not None:
            return json_parsed

        epoch_pair = self.EPOCH_PAIR_PATTERN.search(line)
        step_pair = self.STEP_PAIR_PATTERN.search(line)
        epoch_match = epoch_pair or self.EPOCH_PATTERN.search(line)
        step_match = step_pair or self.STEP_PATTERN.search(line)
        loss_match = self.LOSS_PATTERN.search(line)
        val_loss_match = self.VAL_LOSS_PATTERN.search(line)
        val_acc_match = self.VAL_ACC_PATTERN.search(line)
        acc_match = self.ACC_PATTERN.search(line)
        precision_match = self.PRECISION_PATTERN.search(line)
        recall_match = self.RECALL_PATTERN.search(line)
        f1_match = self.F1_PATTERN.search(line)
        map50_match = self.MAP50_PATTERN.search(line)
        map50_95_match = self.MAP50_95_PATTERN.search(line)
        r2_match = self.R2_PATTERN.search(line)
        mae_match = self.MAE_PATTERN.search(line)
        mse_match = self.MSE_PATTERN.search(line)
        rmse_match = self.RMSE_PATTERN.search(line)
        lr_match = self.LR_PATTERN.search(line)
        stage_match = self.STAGE_PATTERN.search(line)
        eta_match = self.ETA_PATTERN.search(line)
        elapsed_match = self.ELAPSED_PATTERN.search(line)

        has_any_metric = any([
            loss_match, val_loss_match, val_acc_match, acc_match,
            map50_match, map50_95_match, r2_match, mae_match, mse_match, rmse_match,
        ])
        if not epoch_match and not has_any_metric and not stage_match:
            return None

        def safe_float(match):
            if not match:
                return None
            val = match.group(1).lower()
            if val in ("nan", "inf"):
                return None
            return _clean_float(val)

        if epoch_match:
            epoch = int(epoch_match.group(1))
            self._last_epoch = epoch
        else:
            epoch = self._last_epoch

        if epoch_pair:
            self._total_epochs = int(epoch_pair.group(2))
        total_epochs = self._total_epochs

        if step_match:
            self._last_batch = int(step_match.group(1))
        if step_pair:
            self._total_batches = int(step_pair.group(2))
        current_batch = int(step_match.group(1)) if step_match else self._last_batch
        total_batches = self._total_batches

        loss = safe_float(loss_match)
        val_loss = safe_float(val_loss_match)
        val_acc = _normalize_pct(safe_float(val_acc_match))
        raw_acc = _normalize_pct(safe_float(acc_match))
        lr = safe_float(lr_match)
        stage = stage_match.group(1).upper() if stage_match else None
        eta = safe_float(eta_match)
        elapsed = safe_float(elapsed_match)

        extra: Dict[str, Any] = {}
        if precision_match and safe_float(precision_match) is not None:
            extra["precision"] = _normalize_pct(safe_float(precision_match))
        if recall_match and safe_float(recall_match) is not None:
            extra["recall"] = _normalize_pct(safe_float(recall_match))
        if f1_match and safe_float(f1_match) is not None:
            extra["f1_score"] = _normalize_pct(safe_float(f1_match))
        if map50_match and safe_float(map50_match) is not None:
            extra["mAP50"] = _normalize_pct(safe_float(map50_match))
        if map50_95_match and safe_float(map50_95_match) is not None:
            extra["mAP50-95"] = _normalize_pct(safe_float(map50_95_match))
        if r2_match and safe_float(r2_match) is not None:
            extra["r2"] = safe_float(r2_match)
        if mae_match and safe_float(mae_match) is not None:
            extra["mae"] = safe_float(mae_match)
        if mse_match and safe_float(mse_match) is not None:
            extra["mse"] = safe_float(mse_match)
        if rmse_match and safe_float(rmse_match) is not None:
            extra["rmse"] = safe_float(rmse_match)

        eval_name: Optional[str] = None
        eval_val: Optional[float] = None
        accuracy: Optional[float] = None

        if val_acc is not None:
            eval_name = "accuracy"
            eval_val = val_acc
            accuracy = val_acc
        elif "mAP50-95" in extra:
            eval_name = "mAP50-95"
            eval_val = extra["mAP50-95"]
        elif "mAP50" in extra:
            eval_name = "mAP50"
            eval_val = extra["mAP50"]
        elif "r2" in extra:
            eval_name = "r2"
            eval_val = extra["r2"]
        elif "rmse" in extra:
            eval_name = "rmse"
            eval_val = extra["rmse"]
        elif "mae" in extra:
            eval_name = "mae"
            eval_val = extra["mae"]
        elif "mse" in extra:
            eval_name = "mse"
            eval_val = extra["mse"]
        elif raw_acc is not None:
            eval_name = "accuracy"
            eval_val = raw_acc
            accuracy = raw_acc

        progress_pct = None
        if epoch and total_epochs:
            if current_batch and total_batches:
                progress_pct = round((((epoch - 1) * total_batches + current_batch) / (total_epochs * total_batches)) * 100, 1)
            else:
                progress_pct = round((epoch / total_epochs) * 100, 1)

        return ParsedMetricPayload(
            epoch=epoch,
            step=current_batch,
            loss=loss,
            val_loss=val_loss,
            accuracy=accuracy,
            eval_metric_name=eval_name,
            eval_metric_value=eval_val,
            extra_metrics=extra or None,
            learning_rate=lr,
            total_epochs=total_epochs,
            current_batch=current_batch,
            total_batches=total_batches,
            progress_pct=progress_pct,
            eta_sec=eta,
            elapsed_sec=elapsed,
            stage=stage,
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
