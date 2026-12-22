import os
import sys
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.adapters.pytorch_adapter import PyTorchAdapter
from app.adapters.tensorflow_adapter import TensorFlowAdapter
from app.adapters.yolo_adapter import YOLOAdapter
from app.core.database import Base
from app.domain.models.models import Project
from app.domain.schemas.telemetry_schema import MetricData
from app.repositories.session_repo import SessionRepository


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_real_pytorch_training_and_db_isolation(db_session: AsyncSession):
    torch = pytest.importorskip("torch")
    import torch.nn as nn

    torch.manual_seed(42)
    X_train = torch.randn(64, 4)
    y_train = (X_train[:, 0] + X_train[:, 1] > 0).long()
    X_val = torch.randn(32, 4)
    y_val = (X_val[:, 0] + X_val[:, 1] > 0).long()

    model = nn.Sequential(nn.Linear(4, 8), nn.ReLU(), nn.Linear(8, 2))
    optimizer = torch.optim.SGD(model.parameters(), lr=0.1)
    criterion = nn.CrossEntropyLoss()

    project = Project(
        id=uuid.uuid4(),
        name="Real-PyTorch-Test",
        framework="PyTorch",
        model_name="MLP",
        dataset_path="./data",
        training_script_path="./train.py",
        output_dir="./storage/outputs",
        checkpoint_dir="./storage/checkpoints",
    )
    db_session.add(project)
    await db_session.commit()

    repo = SessionRepository(db_session)
    sess_a = await repo.create_session(project.id, "Run-A", {})
    sess_b = await repo.create_session(project.id, "Run-B", {})

    adapter = PyTorchAdapter()
    recorded_expected = []

    for epoch in range(1, 4):
        model.train()
        optimizer.zero_grad()
        out = model(X_train)
        loss = criterion(out, y_train)
        loss.backward()
        optimizer.step()
        train_loss = float(loss.item())

        model.eval()
        with torch.no_grad():
            val_out = model(X_val)
            val_loss = float(criterion(val_out, y_val).item())
            preds = val_out.argmax(dim=1)
            val_acc = float((preds == y_val).float().mean().item() * 100.0)

        log_line = (
            f"Epoch [{epoch}/3] Train Loss: {train_loss:.6f} | "
            f"Val Loss: {val_loss:.6f} | Val Accuracy: {val_acc:.2f}%"
        )
        parsed = adapter.parse_stdout_line(log_line)
        assert parsed is not None
        assert parsed.epoch == epoch
        assert abs(parsed.loss - train_loss) < 1e-4
        assert abs(parsed.val_loss - val_loss) < 1e-4
        assert abs(parsed.accuracy - round(val_acc, 2)) < 0.05

        await repo.add_metric(sess_a.id, MetricData(**parsed.model_dump()))
        recorded_expected.append((epoch, train_loss, val_loss, val_acc))

    # Session B has only epoch 1 with no validation metrics yet
    parsed_b = adapter.parse_stdout_line("Epoch [1/5] Train Loss: 0.9912")
    assert parsed_b is not None
    assert parsed_b.val_loss is None
    assert parsed_b.accuracy is None
    await repo.add_metric(sess_b.id, MetricData(**parsed_b.model_dump()))

    # Verify Session A and Session B do not mix
    metrics_a = await repo.get_session_metrics(sess_a.id)
    metrics_b = await repo.get_session_metrics(sess_b.id)
    assert len(metrics_a) == 3
    assert [m.epoch for m in metrics_a] == [1, 2, 3]
    assert len(metrics_b) == 1
    assert metrics_b[0].val_loss is None
    assert metrics_b[0].accuracy is None


def test_tensorflow_adapter_tracks_epochs_and_real_metrics():
    adapter = TensorFlowAdapter()
    assert adapter.parse_stdout_line("Epoch 2/10") is None
    m = adapter.parse_stdout_line(
        "500/500 [==============================] - 2s 4ms/step - loss: 0.4512 - accuracy: 0.8120 - val_loss: 0.4910 - val_accuracy: 0.7950"
    )
    assert m is not None
    assert m.epoch == 2
    assert m.total_epochs == 10
    assert m.loss == 0.4512
    assert m.val_loss == 0.4910
    assert m.accuracy == 79.5
    assert m.eval_metric_name == "accuracy"


def test_yolo_adapter_does_not_mislabel_map_as_accuracy():
    adapter = YOLOAdapter()
    train_m = adapter.parse_stdout_line("      3/10      1.5G      1.200      0.800      1.100")
    assert train_m is not None
    assert train_m.epoch == 3
    assert abs(train_m.loss - 3.1) < 1e-5
    assert train_m.accuracy is None

    val_m = adapter.parse_stdout_line("                   all        128        929      0.812      0.745      0.790      0.542")
    assert val_m is not None
    assert val_m.epoch == 3
    assert val_m.accuracy is None
    assert val_m.eval_metric_name == "mAP50-95"
    assert val_m.eval_metric_value == 54.2
    assert val_m.extra_metrics["mAP50"] == 79.0
