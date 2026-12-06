"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.plot_register import PlotRegisterService
from app.services.sample_point import SamplePointService
from app.services.sample_dispatch import SampleDispatchService
from app.services.detect_result import DetectResultService
from app.services.risk_grade import RiskGradeService
from app.services.remedy_plan import RemedyPlanService
from app.services.remedy_progress import RemedyProgressService
from app.services.effect_assess import EffectAssessService
from app.services.control_measure import ControlMeasureService
from app.services.monitor_well import MonitorWellService
from app.services.groundwater_test import GroundwaterTestService
from app.services.agriculture_safe import AgricultureSafeService
from app.services.tech_review import TechReviewService
from app.services.enterprise_super import EnterpriseSuperService
from app.services.public_disclose import PublicDiscloseService
from app.services.data_summary import DataSummaryService
from app.services.quality_control import QualityControlService
from app.services.training_record import TrainingRecordService
from app.services.qc_field_ticket import QcFieldTicketService, QcCredentialService

SERVICES: dict[str, BaseModuleService] = {
    "plot_register": PlotRegisterService(),
    "sample_point": SamplePointService(),
    "sample_dispatch": SampleDispatchService(),
    "detect_result": DetectResultService(),
    "risk_grade": RiskGradeService(),
    "remedy_plan": RemedyPlanService(),
    "remedy_progress": RemedyProgressService(),
    "effect_assess": EffectAssessService(),
    "control_measure": ControlMeasureService(),
    "monitor_well": MonitorWellService(),
    "groundwater_test": GroundwaterTestService(),
    "agriculture_safe": AgricultureSafeService(),
    "tech_review": TechReviewService(),
    "enterprise_super": EnterpriseSuperService(),
    "public_disclose": PublicDiscloseService(),
    "data_summary": DataSummaryService(),
    "quality_control": QualityControlService(),
    "training_record": TrainingRecordService(),
    "qc_field_ticket": QcFieldTicketService(),
    "qc_credential": QcCredentialService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
