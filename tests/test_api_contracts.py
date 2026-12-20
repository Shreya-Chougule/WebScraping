from backend.main import app


def test_application_contract_exposes_scoped_task_workflows_without_duplicate_operation_ids():
    schema = app.openapi()
    paths = schema["paths"]
    expected_paths = {
        "/chat",
        "/agent/catalog",
        "/agent/automation/status",
        "/agent/workflows",
        "/teams/teams",
        "/teams/workforce",
        "/communications/conversations",
        "/templates/{template_id}/preview",
        "/notifications/read-all",
    }
    assert expected_paths <= paths.keys()

    operation_ids = [
        operation["operationId"]
        for path_item in paths.values()
        for operation in path_item.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(operation_ids) == len(set(operation_ids))
