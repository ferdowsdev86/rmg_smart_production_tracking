from django.urls import include, path
from rest_framework.routers import DefaultRouter

from line_planner.erp_views import (
    erp_assign_view,
    erp_available_machines_view,
    erp_resolve_machine_view,
    erp_bulletin_attributes_view,
    erp_bulletin_create_view,
    erp_bulletin_employees_view,
    erp_bulletin_skilled_employees_view,
    erp_bulletin_part_operations_view,
    erp_bulletin_shipment_view,
    erp_bulletin_styles_view,
    erp_bulletin_view,
    erp_generate_view,
    erp_lines_view,
    erp_machines_view,
    erp_load_layout_view,
    erp_ob_view,
    erp_operators_view,
    erp_save_layout_view,
    erp_station_device_view,
    erp_styles_view,
)
from line_planner.views import (
    LayoutViewSet,
    MachineTypeViewSet,
    MachineViewSet,
    PlannerLineViewSet,
    StyleViewSet,
    assign_view,
    available_machines_view,
    generate_view,
    save_view,
)

router = DefaultRouter()
router.register(r"machine-types", MachineTypeViewSet, basename="lp-machine-type")
router.register(r"lines", PlannerLineViewSet, basename="lp-line")
router.register(r"styles", StyleViewSet, basename="lp-style")
router.register(r"machines", MachineViewSet, basename="lp-machine")
router.register(r"layouts", LayoutViewSet, basename="lp-layout")

urlpatterns = [
    # live ERP-backed endpoints (mbm_ie OB + line_layout machines)
    path("erp/styles/", erp_styles_view),
    path("erp/lines/", erp_lines_view),
    path("erp/machines/", erp_machines_view),
    path("erp/ob/<int:obm_id>/", erp_ob_view),
    path("erp/bulletin-attributes/", erp_bulletin_attributes_view),
    path("erp/bulletin-part-operations/", erp_bulletin_part_operations_view),
    path("erp/bulletin-styles/", erp_bulletin_styles_view),
    path("erp/bulletin-employees/", erp_bulletin_employees_view),
    path("erp/bulletin-skilled-employees/", erp_bulletin_skilled_employees_view),
    path("erp/bulletin/", erp_bulletin_create_view),
    path("erp/bulletin/<int:obm_id>/", erp_bulletin_view),
    path("erp/bulletin/<int:obm_id>/shipment/", erp_bulletin_shipment_view),
    path("erp/generate/", erp_generate_view),
    path("erp/assign/", erp_assign_view),
    path("erp/operators/", erp_operators_view),
    path("erp/save-layout/", erp_save_layout_view),
    path("erp/station-device/", erp_station_device_view),
    path("erp/saved-layout/", erp_load_layout_view),
    path("erp/available-machines/", erp_available_machines_view),
    path("erp/resolve-machine/", erp_resolve_machine_view),
    # local seeded endpoints (kept from step 1)
    path("generate/", generate_view),
    path("assign/", assign_view),
    path("available-machines/", available_machines_view),
    path("save/", save_view),
    path("", include(router.urls)),
]
