import re
import sys
from typing import Any, Dict, List, Optional
from app.adapters.base_adapter import BaseFrameworkAdapter, ParsedMetricPayload


class YOLOAdapter(BaseFrameworkAdapter):
    framework_name = "Ultralytics YOLO"

    def __init__(self):
        self._last_epoch: int = 0
        self._total_epochs: Optional[int] = None

    # Ultralytics YOLO progress bar line pattern: epoch/total GPU_mem box_loss cls_loss dfl_loss
    YOLO_LINE_PATTERN = re.compile(
        r'^\s*(\d+)/(\d+)\s+([0-9\.]+[GM])\s+([0-9\.]+)\s+([0-9\.]+)\s+([0-9\.]+)',
        re.IGNORECASE,
    )
    # Validation summary: Class Images Instances Box(P R mAP50 mAP50-95)
    YOLO_MAP_PATTERN = re.compile(
        r'all\s+\d+\s+\d+\s+([0-9\.]+)\s+([0-9\.]+)\s+([0-9\.]+)\s+([0-9\.]+)',
        re.IGNORECASE,
    )

    def parse_stdout_line(self, line: str) -> Optional[ParsedMetricPayload]:
        if not line or not line.strip():
            return None

        match = self.YOLO_LINE_PATTERN.search(line)
        if match:
            epoch = int(match.group(1))
            total_epochs = int(match.group(2))
            self._last_epoch = epoch
            self._total_epochs = total_epochs

            box_loss = float(match.group(4))
            cls_loss = float(match.group(5))
            dfl_loss = float(match.group(6))
            total_loss = round(box_loss + cls_loss + dfl_loss, 6)
            return ParsedMetricPayload(
                epoch=epoch,
                step=0,
                loss=total_loss,
                val_loss=None,
                accuracy=None,
                eval_metric_name="mAP50-95",
                eval_metric_value=None,
                extra_metrics={"box_loss": box_loss, "cls_loss": cls_loss, "dfl_loss": dfl_loss},
                total_epochs=total_epochs,
                progress_pct=round((epoch / total_epochs) * 100.0, 1) if total_epochs else None,
            )

        map_match = self.YOLO_MAP_PATTERN.search(line)
        if map_match:
            precision = float(map_match.group(1))
            recall = float(map_match.group(2))
            map50 = float(map_match.group(3))
            map50_95 = float(map_match.group(4))

            # Normalize 0..1 to 0..100 percentage; do NOT mislabel mAP as accuracy
            pct_map50_95 = round(map50_95 * 100.0, 4) if map50_95 <= 1.0 else round(map50_95, 4)
            pct_map50 = round(map50 * 100.0, 4) if map50 <= 1.0 else round(map50, 4)
            pct_p = round(precision * 100.0, 4) if precision <= 1.0 else round(precision, 4)
            pct_r = round(recall * 100.0, 4) if recall <= 1.0 else round(recall, 4)

            return ParsedMetricPayload(
                epoch=self._last_epoch,
                step=0,
                loss=None,
                val_loss=None,
                accuracy=None,
                eval_metric_name="mAP50-95",
                eval_metric_value=pct_map50_95,
                extra_metrics={
                    "precision": pct_p,
                    "recall": pct_r,
                    "mAP50": pct_map50,
                    "mAP50-95": pct_map50_95,
                },
                total_epochs=self._total_epochs,
            )

        return None

    def build_launch_command(
        self,
        script_path: str,
        hyperparameters: Dict[str, Any],
        extra_args: Optional[List[str]] = None
    ) -> List[str]:
        if script_path.endswith(".py"):
            cmd = [sys.executable, script_path]
        else:
            cmd = ["yolo", "train"]
        for key, val in hyperparameters.items():
            cmd.append(f"{key}={val}")
        if extra_args:
            cmd.extend(extra_args)
        return cmd
