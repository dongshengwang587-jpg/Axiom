from app.analysis.anomaly import MetricPoint, detect_anomalies


def test_detects_overfitting_and_generalization_gap():
    points = []
    for i in range(1, 8):
        points.append(MetricPoint(
            epoch=i,
            step=i * 100,
            train_loss=0.6 - i * 0.04,
            val_loss=0.4 + i * 0.04,
            train_accuracy=0.78 + i * 0.025,
            val_accuracy=0.78 - i * 0.005,
            gradient_norm=2.0,
            gpu_utilization=75.0,
        ))

    result = detect_anomalies(points)
    types = {item["type"] for item in result}
    assert "possible_overfitting" in types
    assert "generalization_gap" in types


def test_detects_gradient_explosion():
    points = [
        MetricPoint(epoch=i, step=i, train_loss=1 / i, gradient_norm=2.0)
        for i in range(1, 10)
    ]
    points.append(MetricPoint(epoch=10, step=10, train_loss=0.1, gradient_norm=150.0))

    result = detect_anomalies(points)
    assert any(item["type"] == "gradient_explosion" for item in result)
