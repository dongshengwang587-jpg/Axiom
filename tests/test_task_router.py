from app.orchestration.task_router import TaskRouter


def test_route_diagnosis():
    route = TaskRouter().route("为什么验证集准确率下降？")
    assert route.intent == "diagnose_training"
    assert route.requires_planner is True


def test_route_status():
    route = TaskRouter().route("训练现在进行到第几轮？")
    assert route.intent == "query_status"
    assert route.requires_tools is True
