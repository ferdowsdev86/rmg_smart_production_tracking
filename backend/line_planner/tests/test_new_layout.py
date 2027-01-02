"""New OB layouts must not inherit devices from the line inventory."""

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.mark.parametrize("arrange", ["bulletin", "auto"])
@pytest.mark.parametrize("legacy_assign", [True, False])
def test_generate_starts_without_devices(arrange, legacy_assign):
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
    import django
    django.setup()
    from line_planner import erp_data, erp_views, layout_store

    style = {"obm_id": 22, "line_id": 9, "floor_id": 1, "total_manpower": 1}
    op = {
        "id": 123, "seq": 1, "operation_id": 4, "operation_name": "Stitch",
        "part_name": "Leg", "machine_type": "S/N", "smv": 0.5,
        "section": "Leg", "attachment": "", "layout_id": 43,
    }
    request = SimpleNamespace(data={"obm_id": 22, "arrange": arrange, "assign": legacy_assign})
    with patch.object(erp_data, "get_style", return_value=style), \
         patch.object(erp_data, "ob_operations", return_value=[op]), \
         patch.object(erp_data, "assign_machines") as assign:
        response = erp_views.erp_generate_view.cls().post(request)
    assign.assert_not_called()
    assert response.status_code == 200
    result = response.data
    assert result["operators"][0]["machine_type"] == "S/N"
    assert all(not slot.get("machine_no") and not slot.get("machine_id") for slot in result["operators"])
    assert result["transfers"] == []
    assert not any(row.get("machine_no") for row in layout_store.device_rows(result))
