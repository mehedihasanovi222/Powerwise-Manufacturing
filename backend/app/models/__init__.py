"""Central SQLAlchemy model registry exporting Base and all 37 PowerWise ORM models.

Importing this module registers every table on Base.metadata for Alembic and tests.
Do NOT import this module inside app/main.py so FastAPI startup stays decoupled from DB setup.
"""

from app.core.database import Base
from app.models.analytics import (
    AnomalyEvent,
    AnomalyRun,
    EnergyAnalyticsSnapshot,
    ForecastPoint,
    ForecastRun,
    MlModelRegistry,
)
from app.models.disruption import (
    BackupEnergyLog,
    DisruptionInvestigation,
    GridDisruptionEvent,
)
from app.models.energy import (
    Dataset,
    DatasetUploadHistory,
    DemandLimit,
    ElectricityTariff,
    EnergyRecord,
    EnergySource,
    Equipment,
    ProductionShift,
)
from app.models.identity import (
    Facility,
    Organization,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
    UserPreference,
)
from app.models.production import (
    DowntimeRecord,
    MaintenanceWindow,
    ProductionOrder,
    ProductionQueueItem,
)
from app.models.reporting import (
    AuditLog,
    FactorySettings,
    Notification,
    Report,
)
from app.models.scheduling import (
    BusinessImpactComparison,
    ScheduleAlternative,
    ScheduleRun,
    ScheduleSlot,
)

__all__ = [
    "Base",
    # Domain A: Identity & Organization (8)
    "User",
    "Role",
    "Permission",
    "RolePermission",
    "Organization",
    "Facility",
    "OrganizationMembership",
    "UserPreference",
    # Domain B: Energy & Operational Data (8)
    "EnergySource",
    "Equipment",
    "ProductionShift",
    "ElectricityTariff",
    "DemandLimit",
    "Dataset",
    "DatasetUploadHistory",
    "EnergyRecord",
    # Domain C: Energy Disruption (3)
    "GridDisruptionEvent",
    "DisruptionInvestigation",
    "BackupEnergyLog",
    # Domain D: Production Impact (4)
    "ProductionOrder",
    "MaintenanceWindow",
    "DowntimeRecord",
    "ProductionQueueItem",
    # Domain E: Analytics, Forecasting, Anomalies & ML Registry (6)
    "MlModelRegistry",
    "EnergyAnalyticsSnapshot",
    "ForecastRun",
    "ForecastPoint",
    "AnomalyRun",
    "AnomalyEvent",
    # Domain F1: Production Scheduling & Impact Estimates (4)
    "ScheduleRun",
    "ScheduleAlternative",
    "ScheduleSlot",
    "BusinessImpactComparison",
    # Domain F2: Reporting, Notifications, Settings & Audit (4)
    "Report",
    "Notification",
    "FactorySettings",
    "AuditLog",
]
