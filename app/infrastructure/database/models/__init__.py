"""
SQLAlchemy ORM models for the application.

These models map to PostgreSQL tables and handle persistence.
Domain entities are pure Python; these models bridge to the database.
"""

from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.associations import user_projects
from app.infrastructure.database.models.user import UserModel
from app.infrastructure.database.models.project import ProjectModel
from app.infrastructure.database.models.person import PersonModel
from app.infrastructure.database.models.worker import WorkerModel
from app.infrastructure.database.models.labor_entry import LaborEntryModel
from app.infrastructure.database.models.invoice import InvoiceModel
from app.infrastructure.database.models.invoice_attachment import InvoiceAttachmentModel
from app.infrastructure.database.models.invoice_number_counter import InvoiceNumberCounterModel
from app.infrastructure.database.models.task import TaskModel
from app.infrastructure.database.models.invitation import InvitationModel
from app.infrastructure.database.models.note_orm import NoteOrm, NoteDismissalOrm
from app.infrastructure.database.models.chat_message import (
    ChatChannelReadOrm,
    ChatMessageOrm,
    ChatMessageReactionOrm,
    ChatMessageReportOrm,
    ChatUserBlockOrm,
)
from app.infrastructure.database.models.login_otp import LoginOtpOrm
from app.infrastructure.database.models.push_device import PushDeviceOrm
from app.infrastructure.database.models.notification_preference import NotificationPreferenceModel
from app.infrastructure.database.models.chat_push_marker import ChatPushMarkerModel
from app.infrastructure.database.models.notification_event import NotificationEventModel
from app.infrastructure.database.models.scheduled_reminder import ScheduledReminderLogModel
from app.infrastructure.database.models.billing_document import BillingDocumentModel
from app.infrastructure.database.models.billing_document_template import BillingDocumentTemplateModel

from app.infrastructure.database.models.billing_number_counter import BillingNumberCounterModel
from app.infrastructure.database.models.company import CompanyModel
from app.infrastructure.database.models.user_company_access import UserCompanyAccessModel
from app.infrastructure.database.models.payment_method import PaymentMethodModel
from app.infrastructure.database.models.labor_role import LaborRoleModel
from app.infrastructure.database.models.project_document import ProjectDocumentModel
from app.infrastructure.database.models.project_analysis import ProjectAnalysisModel, ProjectAnalysisTagRow
from app.infrastructure.database.models.project_photo import ProjectPhotoRow
from app.infrastructure.database.models.labor_activity import LaborActivityModel
from app.infrastructure.database.models.labor_day_description import LaborDayDescriptionModel
from app.infrastructure.database.models.labor_week_plan_item import (
    LaborWeekPlanEntryModel,
    LaborWeekPlanItemModel,
)
from app.infrastructure.database.models.labor_payment_note import LaborPaymentNoteModel
from app.infrastructure.database.models.labor_month_closure import (
    LaborMonthClosureEditModel,
    LaborMonthClosureModel,
)
from app.infrastructure.database.models.labor_bulk_payment_batch import LaborBulkPaymentBatchModel
from app.infrastructure.database.models.bibliotheque_supplier import BibliothequeSupplierModel
from app.infrastructure.database.models.bibliotheque_product import BibliothequeProductModel
from app.infrastructure.database.models.bibliotheque_purchase import BibliothequePurchaseModel
from app.infrastructure.database.models.inventory_warehouse import InventoryWarehouseModel
from app.infrastructure.database.models.inventory_item import InventoryItemModel
from app.infrastructure.database.models.chiffrage_poste import ChiffragePosteModel
from app.infrastructure.database.models.chiffrage_article import ChiffrageArticleModel
from app.infrastructure.database.models.chiffrage_quote import ChiffrageQuoteModel
from app.infrastructure.database.models.chiffrage_unit import ChiffrageUnitModel
from app.infrastructure.database.models.chiffrage_store import ChiffrageStoreModel
from app.infrastructure.database.models.chiffrage_room import ChiffrageRoomModel
from app.infrastructure.database.models.chiffrage_phase import ChiffragePhaseModel
from app.infrastructure.database.models.worker_rate_change import WorkerRateChangeModel
from app.infrastructure.database.models.company_person import CompanyPersonModel
from app.infrastructure.database.models.company_member_grant import CompanyMemberGrantModel
from app.infrastructure.database.models.api_key import ApiKeyOrm
from app.infrastructure.database.models.assistant_imports import (
    AssistantMaterialImportModel,
    InvoiceAiImportModel,
)
from app.infrastructure.database.models.assistant_job import AssistantJobModel
from app.infrastructure.database.models.assistant_audit_log import AssistantAuditLogModel

__all__ = [
    "Base",
    "user_projects",
    "UserModel",
    "ProjectModel",
    "PersonModel",
    "WorkerModel",
    "LaborEntryModel",
    "InvoiceModel",
    "InvoiceAttachmentModel",
    "InvoiceNumberCounterModel",
    "TaskModel",
    "InvitationModel",
    "NoteOrm",
    "ChatMessageOrm",
    "LoginOtpOrm",
    "PushDeviceOrm",
    "ChatChannelReadOrm",
    "ChatMessageReactionOrm",
    "ChatMessageReportOrm",
    "ChatUserBlockOrm",
    "NoteDismissalOrm",
    "BillingDocumentModel",
    "BillingDocumentTemplateModel",
    "BillingNumberCounterModel",
    "CompanyModel",
    "UserCompanyAccessModel",
    "PaymentMethodModel",
    "ProjectDocumentModel",
    "ProjectAnalysisModel",
    "ProjectAnalysisTagRow",
    "ProjectPhotoRow",
    "LaborRoleModel",
    "LaborActivityModel",
    "LaborDayDescriptionModel",
    "LaborWeekPlanEntryModel",
    "LaborWeekPlanItemModel",
    "LaborPaymentNoteModel",
    "LaborMonthClosureModel",
    "LaborMonthClosureEditModel",
    "LaborBulkPaymentBatchModel",
    "BibliothequeSupplierModel",
    "BibliothequeProductModel",
    "BibliothequePurchaseModel",
    "InventoryWarehouseModel",
    "InventoryItemModel",
    "WorkerRateChangeModel",
    "ChiffragePosteModel",
    "ChiffrageArticleModel",
    "ChiffrageQuoteModel",
    "ChiffrageUnitModel",
    "ChiffrageStoreModel",
    "ChiffrageRoomModel",
    "ChiffragePhaseModel",
    "CompanyPersonModel",
    "CompanyMemberGrantModel",
    "ApiKeyOrm",
    "NotificationPreferenceModel",
    "ChatPushMarkerModel",
    "NotificationEventModel",
    "ScheduledReminderLogModel",
    "InvoiceAiImportModel",
    "AssistantMaterialImportModel",
    "AssistantJobModel",
    "AssistantAuditLogModel",
]
