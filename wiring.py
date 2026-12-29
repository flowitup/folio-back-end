"""
Dependency Injection Wiring

This module defines the dependency injection container pattern for the hexagonal architecture.
Ports (interfaces) are defined here and bound to infrastructure implementations.

The core domain should depend only on ports (abstractions), not on concrete implementations.
This follows the Dependency Inversion Principle.
"""

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol
from uuid import UUID

# Import port interfaces from application layer
from app.application.ports.email_port import EmailPort
from app.application.ports.token_issuer import TokenIssuerPort
from app.application.ports.session_manager import SessionManagerPort
from app.application.ports.user_repository import UserRepositoryPort

# Import domain services
from app.domain.services.authorization import AuthorizationService

# Import use cases
from app.application.usecases import LogoutUseCase
from app.application.projects import (
    CreateProjectUseCase,
    ListProjectsUseCase,
    GetProjectUseCase,
    UpdateProjectUseCase,
    DeleteProjectUseCase,
)
from app.application.labor import (
    IWorkerRepository,
    ILaborEntryRepository,
    IWorkerRateChangeRepository,
    CreateWorkerUseCase,
    UpdateWorkerUseCase,
    DeleteWorkerUseCase,
    ListWorkersUseCase,
    LogAttendanceUseCase,
    UpdateAttendanceUseCase,
    DeleteAttendanceUseCase,
    ListLaborEntriesUseCase,
    GetLaborSummaryUseCase,
    GetMonthlyLaborSummaryUseCase,
    SetWorkerRateChangeUseCase,
    ListWorkerRateChangesUseCase,
    DeleteWorkerRateChangeUseCase,
)
from app.application.labor.export_labor_usecase import ExportLaborUseCase
from app.application.labor.submit_own_attendance import SubmitOwnAttendanceUseCase
from app.application.labor.validate_attendance import RejectAttendanceUseCase, ValidateAttendanceUseCase
from app.application.labor.list_pending_attendance import ListPendingAttendanceUseCase
from app.application.labor.edit_own_attendance import DecideAttendanceChangeUseCase, EditOwnAttendanceUseCase
from app.application.labor.labor_role_ports import ILaborRoleRepository
from app.application.labor.create_labor_role_usecase import CreateLaborRoleUseCase
from app.application.labor.update_labor_role_usecase import UpdateLaborRoleUseCase
from app.application.labor.delete_labor_role_usecase import DeleteLaborRoleUseCase
from app.application.labor.list_labor_roles_usecase import ListLaborRolesUseCase
from app.application.labor.ports import ILaborActivityRepository, ILaborDayDescriptionRepository
from app.application.labor.labor_activity_usecases import (
    CreateLaborActivityUseCase,
    ListLaborActivitiesUseCase,
    UpdateLaborActivityUseCase,
    DeleteLaborActivityUseCase,
)
from app.application.labor.labor_day_description_usecases import (
    SetLaborDayDescriptionUseCase,
    ListLaborDayDescriptionsUseCase,
)
from app.application.labor.labor_month_closure_usecases import (
    CloseLaborMonthUseCase,
    ListLaborMonthClosuresUseCase,
    RecordClosedMonthEditsUseCase,
    ReopenLaborMonthUseCase,
)
from app.application.labor.labor_payment_note_usecases import (
    SetLaborPaymentNoteUseCase,
    ListLaborPaymentNotesUseCase,
)
from app.application.invoice.export_invoices_usecase import ExportInvoicesUseCase
from app.application.invoice import (
    IInvoiceRepository,
    CreateInvoiceUseCase,
    ListInvoicesUseCase,
    GetInvoiceUseCase,
    UpdateInvoiceUseCase,
    DeleteInvoiceUseCase,
    UploadAttachmentUseCase,
    ListAttachmentsUseCase,
    GetAttachmentUseCase,
    RenameAttachmentUseCase,
    DeleteAttachmentUseCase,
)
from app.application.invoice.ports import IAttachmentStorage, IInvoiceAttachmentRepository
from app.application.invoice.list_materials_expenses_usecase import ListMaterialsExpensesUseCase
from app.application.invoice.set_refundable_status_usecase import SetInvoiceRefundableStatusUseCase
from app.application.invoice.get_labor_payments_summary_usecase import GetLaborPaymentsSummaryUseCase
from app.infrastructure.adapters.funds_release_adapter import FundsReleaseAdapter
from app.application.task import (
    ITaskRepository,
    CreateTaskUseCase,
    ListTasksUseCase,
    GetTaskUseCase,
    UpdateTaskUseCase,
    MoveTaskUseCase,
    DeleteTaskUseCase,
)
from app.application.invitations import (
    CreateInvitationUseCase,
    VerifyInvitationUseCase,
    AcceptInvitationUseCase,
    RevokeInvitationUseCase,
    ListInvitationsUseCase,
)
from app.application.admin import BulkAddExistingUserUseCase

# Payment methods use-cases (invoice-payment-method feature)
from app.application.payment_methods.list_payment_methods_usecase import ListPaymentMethodsUseCase
from app.application.payment_methods.create_payment_method_usecase import CreatePaymentMethodUseCase
from app.application.payment_methods.update_payment_method_usecase import UpdatePaymentMethodUseCase
from app.application.payment_methods.delete_payment_method_usecase import DeletePaymentMethodUseCase
from app.application.payment_methods.seed_payment_methods_for_company_usecase import (
    SeedPaymentMethodsForCompanyUseCase,
)
from app.application.payment_methods.ports import IPaymentMethodRepository
from app.application.project_documents import (
    UploadProjectDocumentUseCase,
    ListProjectDocumentsUseCase,
    GetProjectDocumentUseCase,
    DeleteProjectDocumentUseCase,
    RenameProjectDocumentUseCase,
    PurgeSoftDeletedDocumentsUseCase,
)
from app.application.project_documents.presign_project_document_upload import (
    PresignProjectDocumentUploadUseCase,
)
from app.application.project_documents.confirm_project_document_upload import (
    ConfirmProjectDocumentUploadUseCase,
)
from app.application.project_documents.ports import IDocumentStorage, IProjectDocumentRepository
from app.application.project_analyses.ports import ProjectAnalysisRepositoryPort
from app.application.project_analyses.create_project_analysis_usecase import CreateProjectAnalysisUseCase
from app.application.project_analyses.list_project_analyses_usecase import ListProjectAnalysesUseCase
from app.application.project_analyses.list_project_analysis_tags_usecase import ListProjectAnalysisTagsUseCase
from app.application.project_analyses.get_project_analysis_usecase import GetProjectAnalysisUseCase
from app.application.project_analyses.get_project_analysis_content_usecase import GetProjectAnalysisContentUseCase
from app.application.project_analyses.update_project_analysis_usecase import UpdateProjectAnalysisUseCase
from app.application.project_analyses.delete_project_analysis_usecase import DeleteProjectAnalysisUseCase
from app.application.chiffrage.get_chiffrage_tree_usecase import GetChiffrageTreeUseCase
from app.application.chiffrage.poste_usecases import (
    CreatePosteUseCase,
    DeletePosteUseCase,
    ReorderPosteUseCase,
    UpdatePosteUseCase,
)
from app.application.chiffrage.article_usecases import (
    CreateArticleUseCase,
    DeleteArticleUseCase,
    ReorderArticleUseCase,
    UpdateArticleUseCase,
)
from app.application.chiffrage.quote_usecases import (
    CreateQuoteUseCase,
    DeleteQuoteUseCase,
    SelectQuoteUseCase,
    UnselectQuoteUseCase,
    UpdateQuoteUseCase,
)
from app.application.chiffrage.article_image_usecases import (
    DeleteArticleImageUseCase,
    GetArticleImageUseCase,
    SetArticleImageFromUrlUseCase,
    UploadArticleImageUseCase,
)
from app.application.chiffrage.room_usecases import (
    CreateRoomUseCase,
    DeleteRoomUseCase,
    ReorderRoomUseCase,
    UpdateRoomUseCase,
)
from app.application.chiffrage.phase_usecases import (
    ListPostePhasesUseCase,
    CreatePhaseUseCase,
    DeletePhaseUseCase,
    ReorderPhaseUseCase,
    UpdatePhaseUseCase,
)
from app.application.chiffrage.store_usecases import (
    CreateStoreUseCase,
    DeleteStoreUseCase,
    UpdateStoreUseCase,
)
from app.application.chiffrage.unit_usecases import (
    CreateUnitUseCase,
    DeleteUnitUseCase,
    ListUnitsUseCase,
)
from app.application.notes.create_note_usecase import CreateNoteUseCase
from app.application.notes.list_project_notes_usecase import ListProjectNotesUseCase
from app.application.notes.update_note_usecase import UpdateNoteUseCase
from app.application.notes.delete_note_usecase import DeleteNoteUseCase
from app.application.notes.list_due_notifications_usecase import ListDueNotificationsUseCase
from app.application.notes.dismiss_notification_usecase import DismissNotificationUseCase
from app.application.api_keys.create_api_key_usecase import CreateApiKeyUseCase
from app.application.api_keys.list_api_keys_usecase import ListApiKeysUseCase
from app.application.api_keys.revoke_api_key_usecase import RevokeApiKeyUseCase

# Companies use-cases (phase 03)
from app.application.companies import (
    CreateCompanyUseCase,
    UpdateCompanyUseCase,
    DeleteCompanyUseCase,
    ListAllCompaniesUseCase,
    ListAttachedUsersUseCase,
    BootAttachedUserUseCase,
    AttachUserToCompanyUseCase,
    ListMyCompaniesUseCase,
    GetCompanyUseCase,
    SetPrimaryCompanyUseCase,
    SetMemberRoleUseCase,
    DetachCompanyUseCase,
)

# Billing use-cases (phase 04 + 08)
from app.application.billing import (
    CreateBillingDocumentUseCase,
    CloneBillingDocumentUseCase,
    ConvertDevisToFactureUseCase,
    UpdateBillingDocumentUseCase,
    UpdateBillingDocumentStatusUseCase,
    ListBillingDocumentsUseCase,
    GetBillingDocumentUseCase,
    DeleteBillingDocumentUseCase,
    RenderBillingDocumentPdfUseCase,
    RenderBillingDocumentXlsxUseCase,
    CreateTemplateUseCase,
    UpdateTemplateUseCase,
    ListTemplatesUseCase,
    GetTemplateUseCase,
    DeleteTemplateUseCase,
    ApplyTemplateToCreateDocumentUseCase,
    ImportBillingDocumentUseCase,
    ListActivitySuggestionsUseCase,
)

# =============================================================================
# PORTS (Interfaces)
# =============================================================================
# EmailPort is now imported from app.application.ports.email_port (single
# canonical contract: .send(EmailPayload)). The legacy send_email(to, subject,
# body, html_body) Protocol that used to live here had zero callers and was
# removed during the M3 unification.


class QueuePort(Protocol):
    """Port for task queue operations."""

    def enqueue(self, task_name: str, payload: Dict[str, Any]) -> str: ...


class ProjectRepository(Protocol):
    """Port for project persistence operations."""

    def find_all(self) -> list: ...

    def find_by_id(self, project_id: UUID) -> Optional[Any]: ...

    def save(self, project: Any) -> Any: ...

    def delete(self, project_id: UUID) -> bool: ...


# =============================================================================
# CONTAINER
# =============================================================================


@dataclass
class Container:
    """
    Dependency Injection Container.

    Holds references to all infrastructure implementations bound to their ports.
    """

    # Infrastructure ports
    queue_service: Optional[QueuePort] = None
    project_repository: Optional[ProjectRepository] = None

    # Email — single canonical port (EmailPayload-based) + Jinja2 renderer.
    email_port: Optional[EmailPort] = None  # ResendEmailAdapter | InMemoryEmailAdapter
    email_renderer: Optional[Any] = None  # EmailRenderer

    # Auth ports
    user_repository: Optional[UserRepositoryPort] = None
    token_issuer: Optional[TokenIssuerPort] = None
    session_manager: Optional[SessionManagerPort] = None

    # Labor ports
    worker_repository: Optional[IWorkerRepository] = None
    labor_entry_repository: Optional[ILaborEntryRepository] = None
    labor_role_repository: Optional[ILaborRoleRepository] = None
    labor_activity_repository: Optional[ILaborActivityRepository] = None
    labor_day_description_repository: Optional[ILaborDayDescriptionRepository] = None
    worker_rate_change_repository: Optional[IWorkerRateChangeRepository] = None

    # Invoice ports and use cases
    invoice_repository: Optional[IInvoiceRepository] = None
    worker_reader: Optional[Any] = None  # WorkerReaderPort — cross-BC read for invoice worker_id links
    create_invoice_usecase: Optional[CreateInvoiceUseCase] = None
    list_invoices_usecase: Optional[ListInvoicesUseCase] = None
    get_invoice_usecase: Optional[GetInvoiceUseCase] = None
    update_invoice_usecase: Optional[UpdateInvoiceUseCase] = None
    # Tick "Ngân hàng đã hoàn cho khách" (S3-BE-6); typed loosely to keep the import local.
    set_bank_refunded_client_usecase: Optional[Any] = None
    delete_invoice_usecase: Optional[DeleteInvoiceUseCase] = None
    get_labor_payments_summary_usecase: Optional[GetLaborPaymentsSummaryUseCase] = None

    # Attachment storage + repository
    attachment_storage: Optional[IAttachmentStorage] = None
    invoice_attachment_repository: Optional[IInvoiceAttachmentRepository] = None
    upload_attachment_usecase: Optional[UploadAttachmentUseCase] = None
    list_attachments_usecase: Optional[ListAttachmentsUseCase] = None
    get_attachment_usecase: Optional[GetAttachmentUseCase] = None
    rename_attachment_usecase: Optional[RenameAttachmentUseCase] = None
    delete_attachment_usecase: Optional[DeleteAttachmentUseCase] = None

    # Task (planning Kanban) ports + use cases
    task_repository: Optional[ITaskRepository] = None
    create_task_usecase: Optional[CreateTaskUseCase] = None
    list_tasks_usecase: Optional[ListTasksUseCase] = None
    get_task_usecase: Optional[GetTaskUseCase] = None
    update_task_usecase: Optional[UpdateTaskUseCase] = None
    move_task_usecase: Optional[MoveTaskUseCase] = None
    delete_task_usecase: Optional[DeleteTaskUseCase] = None

    # Domain services (configured after ports)
    authorization_service: Optional[AuthorizationService] = None

    # Use cases (configured after domain services)
    logout_usecase: Optional[LogoutUseCase] = None
    # Self-service account erasure (App Store 5.1.1(v)); wired post-configure in
    # app/__init__.py and tests, because it needs the company repositories.
    delete_account_usecase: Optional[Any] = None
    # Sign in with a phone number + SMS code (wired post-configure in app/__init__.py and tests)
    sms_sender: Optional[Any] = None
    # Global budget of outgoing SMS (sliding windows); the sender above spends it before each send
    sms_budget: Optional[Any] = None
    # Second, smaller pool for the flows where the requester picks the destination number (sign-up and
    # phone-change codes), so they cannot use up the one the sign-in codes draw from.
    sms_open_budget: Optional[Any] = None
    sms_open_sender: Optional[Any] = None
    # Push notifications (attendance): device registry, provider adapter, notifier
    push_device_repository: Optional[Any] = None
    notification_preference_repository: Optional[Any] = None
    notification_event_repository: Optional[Any] = None
    push_dispatcher: Optional[Any] = None
    chat_push_marker_repository: Optional[Any] = None
    task_push_notifier: Optional[Any] = None
    membership_push_notifier: Optional[Any] = None
    billing_push_notifier: Optional[Any] = None
    company_activity_notifier: Optional[Any] = None
    push_sender: Optional[Any] = None
    attendance_push_notifier: Optional[Any] = None
    login_otp_repository: Optional[Any] = None
    request_otp_usecase: Optional[Any] = None
    verify_otp_usecase: Optional[Any] = None
    request_signup_otp_usecase: Optional[Any] = None
    verify_signup_otp_usecase: Optional[Any] = None
    # Verified sign-in phone change: code texted to the new number (see app/application/usecases/change_phone.py).
    request_phone_change_code_usecase: Optional[Any] = None
    confirm_phone_change_usecase: Optional[Any] = None
    # Texts a sign-up code to the phone an invitation acceptor is claiming — gated by the
    # invitation token instead of being open to anyone (see AcceptInvitationUseCase).
    request_invite_otp_usecase: Optional[Any] = None
    set_join_code_usecase: Optional[Any] = None
    join_company_by_code_usecase: Optional[Any] = None

    # Project use cases
    create_project_usecase: Optional[CreateProjectUseCase] = None
    list_projects_usecase: Optional[ListProjectsUseCase] = None
    get_project_usecase: Optional[GetProjectUseCase] = None
    update_project_usecase: Optional[UpdateProjectUseCase] = None
    delete_project_usecase: Optional[DeleteProjectUseCase] = None

    # Invitation repos (bound in phase 05)
    invitation_repo: Optional[Any] = None  # SqlAlchemyInvitationRepository
    project_membership_repo: Optional[Any] = None  # SqlAlchemyProjectMembershipRepository

    # Invitation use cases (repos wired in phase 05)
    # app_base_url is read from APP_BASE_URL env var at configure_container time
    create_invitation_usecase: Optional[CreateInvitationUseCase] = None
    verify_invitation_usecase: Optional[VerifyInvitationUseCase] = None
    accept_invitation_usecase: Optional[AcceptInvitationUseCase] = None
    revoke_invitation_usecase: Optional[RevokeInvitationUseCase] = None
    list_invitations_usecase: Optional[ListInvitationsUseCase] = None

    # Admin use cases
    bulk_add_existing_user_usecase: Optional[BulkAddExistingUserUseCase] = None

    # Notes repos + use cases (phase 03)
    # --- chiffrage (per-project material provisioning) ---
    chiffrage_repository: Optional[Any] = None  # SqlAlchemyChiffrageRepository
    get_chiffrage_tree_usecase: Optional[GetChiffrageTreeUseCase] = None
    create_chiffrage_poste_usecase: Optional[CreatePosteUseCase] = None
    update_chiffrage_poste_usecase: Optional[UpdatePosteUseCase] = None
    delete_chiffrage_poste_usecase: Optional[DeletePosteUseCase] = None
    reorder_chiffrage_poste_usecase: Optional[ReorderPosteUseCase] = None
    create_chiffrage_article_usecase: Optional[CreateArticleUseCase] = None
    update_chiffrage_article_usecase: Optional[UpdateArticleUseCase] = None
    delete_chiffrage_article_usecase: Optional[DeleteArticleUseCase] = None
    reorder_chiffrage_article_usecase: Optional[ReorderArticleUseCase] = None
    create_chiffrage_quote_usecase: Optional[CreateQuoteUseCase] = None
    update_chiffrage_quote_usecase: Optional[UpdateQuoteUseCase] = None
    delete_chiffrage_quote_usecase: Optional[DeleteQuoteUseCase] = None
    select_chiffrage_quote_usecase: Optional[SelectQuoteUseCase] = None
    unselect_chiffrage_quote_usecase: Optional[UnselectQuoteUseCase] = None
    list_chiffrage_rooms_usecase: Optional[Any] = None
    create_chiffrage_room_usecase: Optional[CreateRoomUseCase] = None
    update_chiffrage_room_usecase: Optional[UpdateRoomUseCase] = None
    delete_chiffrage_room_usecase: Optional[DeleteRoomUseCase] = None
    reorder_chiffrage_room_usecase: Optional[ReorderRoomUseCase] = None
    list_chiffrage_phases_usecase: Optional[ListPostePhasesUseCase] = None
    create_chiffrage_phase_usecase: Optional[CreatePhaseUseCase] = None
    update_chiffrage_phase_usecase: Optional[UpdatePhaseUseCase] = None
    delete_chiffrage_phase_usecase: Optional[DeletePhaseUseCase] = None
    reorder_chiffrage_phase_usecase: Optional[ReorderPhaseUseCase] = None
    chiffrage_image_storage: Optional[Any] = None  # ChiffrageImageStorage
    upload_chiffrage_article_image_usecase: Optional[UploadArticleImageUseCase] = None
    set_chiffrage_article_image_from_url_usecase: Optional[SetArticleImageFromUrlUseCase] = None
    delete_chiffrage_article_image_usecase: Optional[DeleteArticleImageUseCase] = None
    get_chiffrage_article_image_usecase: Optional[GetArticleImageUseCase] = None
    create_chiffrage_store_usecase: Optional[CreateStoreUseCase] = None
    update_chiffrage_store_usecase: Optional[UpdateStoreUseCase] = None
    delete_chiffrage_store_usecase: Optional[DeleteStoreUseCase] = None
    list_chiffrage_units_usecase: Optional[ListUnitsUseCase] = None
    create_chiffrage_unit_usecase: Optional[CreateUnitUseCase] = None
    delete_chiffrage_unit_usecase: Optional[DeleteUnitUseCase] = None
    note_repo: Optional[Any] = None  # SqlAlchemyNoteRepository (NoteRepositoryPort + NoteQueryPort)
    note_dismissal_repo: Optional[Any] = None  # SqlAlchemyNoteDismissalRepository
    note_membership_reader: Optional[Any] = None  # SqlAlchemyProjectMembershipReader
    create_note_usecase: Optional[CreateNoteUseCase] = None
    list_project_notes_usecase: Optional[ListProjectNotesUseCase] = None
    update_note_usecase: Optional[UpdateNoteUseCase] = None
    delete_note_usecase: Optional[DeleteNoteUseCase] = None

    # Personal automation API keys (repo + use-cases wired in app/__init__.py
    # once db.session exists — same late-injection pattern as notes above).
    api_key_repository: Optional[Any] = None  # SqlAlchemyApiKeyRepository (ApiKeyRepositoryPort)
    create_api_key_usecase: Optional[CreateApiKeyUseCase] = None
    list_api_keys_usecase: Optional[ListApiKeysUseCase] = None
    revoke_api_key_usecase: Optional[RevokeApiKeyUseCase] = None
    list_due_notifications_usecase: Optional[ListDueNotificationsUseCase] = None
    dismiss_notification_usecase: Optional[DismissNotificationUseCase] = None

    # Chat (team chat, FEATURE_CHAT) repo + use-cases
    chat_repo: Optional[Any] = None  # SqlAlchemyChatRepository (messages + reads + directory)
    list_chat_channels_usecase: Optional[Any] = None
    list_chat_messages_usecase: Optional[Any] = None
    send_chat_message_usecase: Optional[Any] = None
    mark_chat_channel_read_usecase: Optional[Any] = None
    get_chat_attachment_usecase: Optional[Any] = None
    report_chat_message_usecase: Optional[Any] = None
    set_chat_reaction_usecase: Optional[Any] = None
    remove_chat_reaction_usecase: Optional[Any] = None
    block_chat_user_usecase: Optional[Any] = None
    unblock_chat_user_usecase: Optional[Any] = None
    list_blocked_chat_users_usecase: Optional[Any] = None
    list_chat_reports_usecase: Optional[Any] = None
    resolve_chat_report_usecase: Optional[Any] = None

    # Invoice export use case
    export_invoices_usecase: Optional[ExportInvoicesUseCase] = None

    # Company-scoped materials & services expense use-cases
    list_materials_expenses_usecase: Optional[ListMaterialsExpensesUseCase] = None
    set_refundable_status_usecase: Optional[SetInvoiceRefundableStatusUseCase] = None

    # -----------------------------------------------------------------------
    # Companies repos + use-cases (phase 03)
    # -----------------------------------------------------------------------
    company_repo: Optional[Any] = None  # SqlAlchemyCompanyRepository
    user_company_access_repo: Optional[Any] = None  # SqlAlchemyUserCompanyAccessRepository

    # Company-aware authz resolver read port (app.application.authz.ports.AuthzReaderPort).
    # Wired in app/__init__.py alongside the other company repos; None in test fixtures
    # that don't need resolver-derived permissions — callers must degrade gracefully.
    authz_reader: Optional[Any] = None  # SqlAlchemyAuthzReader

    # companies use-cases: admin
    create_company_usecase: Optional[CreateCompanyUseCase] = None
    update_company_usecase: Optional[UpdateCompanyUseCase] = None
    delete_company_usecase: Optional[DeleteCompanyUseCase] = None
    list_all_companies_usecase: Optional[ListAllCompaniesUseCase] = None
    list_attached_users_usecase: Optional[ListAttachedUsersUseCase] = None
    boot_attached_user_usecase: Optional[BootAttachedUserUseCase] = None
    attach_user_to_company_usecase: Optional[AttachUserToCompanyUseCase] = None

    # companies use-cases: authenticated user
    list_my_companies_usecase: Optional[ListMyCompaniesUseCase] = None
    get_company_usecase: Optional[GetCompanyUseCase] = None
    set_primary_company_usecase: Optional[SetPrimaryCompanyUseCase] = None
    set_member_role_usecase: Optional[SetMemberRoleUseCase] = None
    detach_company_usecase: Optional[DetachCompanyUseCase] = None

    # Onboarding (Phase 2 slice B): add member by phone, import, directory,
    # derived "new members" notification feed, project assignments.
    add_member_by_phone_usecase: Optional[Any] = None  # AddMemberByPhoneUseCase
    import_members_usecase: Optional[Any] = None  # ImportMembersUseCase
    list_directory_usecase: Optional[Any] = None  # ListDirectoryUseCase
    update_member_pay_defaults_usecase: Optional[Any] = None  # UpdateMemberPayDefaultsUseCase
    list_new_members_usecase: Optional[Any] = None  # ListNewMembersUseCase
    assign_project_member_usecase: Optional[Any] = None  # AssignProjectMemberUseCase
    unassign_project_member_usecase: Optional[Any] = None  # UnassignProjectMemberUseCase

    # -----------------------------------------------------------------------
    # Payment methods repo + use-cases (invoice-payment-method feature)
    # -----------------------------------------------------------------------
    payment_method_repo: Optional[IPaymentMethodRepository] = None
    list_payment_methods_usecase: Optional[ListPaymentMethodsUseCase] = None
    create_payment_method_usecase: Optional[CreatePaymentMethodUseCase] = None
    update_payment_method_usecase: Optional[UpdatePaymentMethodUseCase] = None
    delete_payment_method_usecase: Optional[DeletePaymentMethodUseCase] = None
    seed_payment_methods_usecase: Optional[SeedPaymentMethodsForCompanyUseCase] = None

    # -----------------------------------------------------------------------
    # Billing repos + use-cases (phase 04)
    # -----------------------------------------------------------------------
    billing_document_repo: Optional[Any] = None  # SqlAlchemyBillingDocumentRepository
    billing_template_repo: Optional[Any] = None  # SqlAlchemyBillingTemplateRepository
    billing_counter_repo: Optional[Any] = None  # SqlAlchemyBillingNumberCounterRepository
    billing_pdf_renderer: Optional[Any] = None  # ReportLabBillingDocumentPdfRenderer
    billing_xlsx_renderer: Optional[Any] = None  # OpenpyxlBillingDocumentXlsxRenderer

    # billing-document use-cases
    create_billing_document_usecase: Optional[CreateBillingDocumentUseCase] = None
    clone_billing_document_usecase: Optional[CloneBillingDocumentUseCase] = None
    convert_devis_to_facture_usecase: Optional[ConvertDevisToFactureUseCase] = None
    update_billing_document_usecase: Optional[UpdateBillingDocumentUseCase] = None
    update_billing_document_status_usecase: Optional[UpdateBillingDocumentStatusUseCase] = None
    list_billing_documents_usecase: Optional[ListBillingDocumentsUseCase] = None
    get_billing_document_usecase: Optional[GetBillingDocumentUseCase] = None
    delete_billing_document_usecase: Optional[DeleteBillingDocumentUseCase] = None
    render_billing_document_pdf_usecase: Optional[RenderBillingDocumentPdfUseCase] = None
    render_billing_document_xlsx_usecase: Optional[RenderBillingDocumentXlsxUseCase] = None

    # billing-template use-cases
    create_billing_template_usecase: Optional[CreateTemplateUseCase] = None
    update_billing_template_usecase: Optional[UpdateTemplateUseCase] = None
    list_billing_templates_usecase: Optional[ListTemplatesUseCase] = None
    get_billing_template_usecase: Optional[GetTemplateUseCase] = None
    delete_billing_template_usecase: Optional[DeleteTemplateUseCase] = None
    apply_template_usecase: Optional[ApplyTemplateToCreateDocumentUseCase] = None

    # billing-import + activity-suggestions use-cases (phase 08)
    import_billing_document_usecase: Optional[ImportBillingDocumentUseCase] = None
    list_activity_suggestions_usecase: Optional[ListActivitySuggestionsUseCase] = None

    # project-scoped billing document list use-case
    list_project_billing_documents_usecase: Optional[Any] = None  # ListProjectBillingDocumentsUseCase

    # -----------------------------------------------------------------------
    # Project documents repo + use-cases (phase 03)
    # -----------------------------------------------------------------------
    document_storage: Optional[IDocumentStorage] = None
    project_document_repository: Optional[IProjectDocumentRepository] = None
    upload_project_document_usecase: Optional[UploadProjectDocumentUseCase] = None
    list_project_documents_usecase: Optional[ListProjectDocumentsUseCase] = None
    get_project_document_usecase: Optional[GetProjectDocumentUseCase] = None
    delete_project_document_usecase: Optional[DeleteProjectDocumentUseCase] = None
    rename_project_document_usecase: Optional[RenameProjectDocumentUseCase] = None
    purge_soft_deleted_documents_usecase: Optional[PurgeSoftDeletedDocumentsUseCase] = None
    presign_project_document_usecase: Optional[PresignProjectDocumentUploadUseCase] = None
    confirm_project_document_usecase: Optional[ConfirmProjectDocumentUploadUseCase] = None

    # -----------------------------------------------------------------------
    # Project analyses repo + use-cases (project-scoped HTML report library)
    # -----------------------------------------------------------------------
    project_analysis_repository: Optional[ProjectAnalysisRepositoryPort] = None
    create_project_analysis_usecase: Optional[CreateProjectAnalysisUseCase] = None
    list_project_analyses_usecase: Optional[ListProjectAnalysesUseCase] = None
    list_project_analysis_tags_usecase: Optional[ListProjectAnalysisTagsUseCase] = None
    get_project_analysis_usecase: Optional[GetProjectAnalysisUseCase] = None
    get_project_analysis_content_usecase: Optional[GetProjectAnalysisContentUseCase] = None
    update_project_analysis_usecase: Optional[UpdateProjectAnalysisUseCase] = None
    delete_project_analysis_usecase: Optional[DeleteProjectAnalysisUseCase] = None

    # Persons repo + use cases (Phase 1b-ii / 1c of labor-calendar-and-bulk-log plan)
    person_repo: Optional[Any] = None  # SqlAlchemyPersonRepository
    create_person_usecase: Optional[Any] = None  # CreatePersonUseCase
    search_persons_usecase: Optional[Any] = None  # SearchPersonsUseCase
    merge_persons_usecase: Optional[Any] = None  # MergePersonsUseCase

    # Company-scoped person directory (Phase 2 of roles-permissions-redesign).
    # Repository only in this slice — onboarding use cases (add-by-phone,
    # import, sign-up linking, grants) are a later slice built on top.
    company_person_repo: Optional[Any] = None  # SqlAlchemyCompanyPersonRepository

    # Labor use cases
    create_worker_usecase: Optional[CreateWorkerUseCase] = None
    enroll_company_workers_usecase: Optional[Any] = None  # EnrollCompanyWorkersUseCase
    update_worker_usecase: Optional[UpdateWorkerUseCase] = None
    delete_worker_usecase: Optional[DeleteWorkerUseCase] = None
    list_workers_usecase: Optional[ListWorkersUseCase] = None
    log_attendance_usecase: Optional[LogAttendanceUseCase] = None
    bulk_log_attendance_usecase: Optional[Any] = None  # BulkLogAttendanceUseCase (cook 3a)
    find_cross_project_conflicts_usecase: Optional[Any] = None  # Phase 4 (cook 4a)
    update_attendance_usecase: Optional[UpdateAttendanceUseCase] = None
    delete_attendance_usecase: Optional[DeleteAttendanceUseCase] = None
    list_labor_entries_usecase: Optional[ListLaborEntriesUseCase] = None
    get_labor_summary_usecase: Optional[GetLaborSummaryUseCase] = None
    get_monthly_labor_summary_usecase: Optional[GetMonthlyLaborSummaryUseCase] = None
    # Who is still owed, month by month (owner card C4; the C2 preview reads it too).
    get_owed_workers_usecase: Optional[Any] = None  # GetOwedWorkersUseCase
    pay_month_usecase: Optional[Any] = None  # PayMonthUseCase ("Trả cả tháng", S3-BE-2)
    # D3 day roster — wired in app/__init__.py once authz_reader exists (needs
    # worker_repository + labor_entry_repository + the company-aware authz reader).
    get_day_roster_usecase: Optional[Any] = None  # GetDayRosterUseCase
    export_labor_usecase: Optional[ExportLaborUseCase] = None
    # Attendance validation — worker self-log → manager validate / reject, bell feed.
    submit_own_attendance_usecase: Optional[SubmitOwnAttendanceUseCase] = None
    validate_attendance_usecase: Optional[ValidateAttendanceUseCase] = None
    reject_attendance_usecase: Optional[RejectAttendanceUseCase] = None
    list_pending_attendance_usecase: Optional[ListPendingAttendanceUseCase] = None
    edit_own_attendance_usecase: Optional[EditOwnAttendanceUseCase] = None
    decide_attendance_change_usecase: Optional[DecideAttendanceChangeUseCase] = None

    # Labor role use cases
    create_labor_role_usecase: Optional[CreateLaborRoleUseCase] = None
    update_labor_role_usecase: Optional[UpdateLaborRoleUseCase] = None
    delete_labor_role_usecase: Optional[DeleteLaborRoleUseCase] = None
    seed_default_labor_roles_usecase: Optional[Any] = None  # SeedDefaultLaborRolesUseCase (Phase 2)
    list_labor_roles_usecase: Optional[ListLaborRolesUseCase] = None

    # Labor activity use cases
    create_labor_activity_usecase: Optional[CreateLaborActivityUseCase] = None
    list_labor_activities_usecase: Optional[ListLaborActivitiesUseCase] = None
    update_labor_activity_usecase: Optional[UpdateLaborActivityUseCase] = None
    delete_labor_activity_usecase: Optional[DeleteLaborActivityUseCase] = None

    # Labor day description use cases
    set_labor_day_description_usecase: Optional[SetLaborDayDescriptionUseCase] = None
    labor_week_plan_usecases: Optional[Any] = None  # LaborWeekPlanUseCases (weekly plan vs actual)
    list_labor_day_descriptions_usecase: Optional[ListLaborDayDescriptionsUseCase] = None

    # Labor payment note use cases (one note per worker per month, Payments tab)
    set_labor_payment_note_usecase: Optional[SetLaborPaymentNoteUseCase] = None
    list_labor_payment_notes_usecase: Optional[ListLaborPaymentNotesUseCase] = None

    # Closed labor months ("Chốt tháng", QĐ-10): close / reopen / list, and the
    # recorder every write into a closed month goes through (never blocks).
    close_labor_month_usecase: Optional[CloseLaborMonthUseCase] = None
    reopen_labor_month_usecase: Optional[ReopenLaborMonthUseCase] = None
    list_labor_month_closures_usecase: Optional[ListLaborMonthClosuresUseCase] = None
    record_closed_month_edits_usecase: Optional[RecordClosedMonthEditsUseCase] = None

    # Worker rate-change use cases (effective-dated pay-rate timeline)
    set_worker_rate_change_usecase: Optional[SetWorkerRateChangeUseCase] = None
    list_worker_rate_changes_usecase: Optional[ListWorkerRateChangesUseCase] = None
    delete_worker_rate_change_usecase: Optional[DeleteWorkerRateChangeUseCase] = None

    # -----------------------------------------------------------------------
    # Project spent reader (labor + non-released_funds invoices)
    # -----------------------------------------------------------------------
    project_spent_reader: Optional[Any] = None  # SqlAlchemyProjectSpentReader
    get_company_overview_usecase: Optional[Any] = None  # GetCompanyOverviewUseCase (S3-BE-11)
    get_company_labor_days_usecase: Optional[Any] = None  # GetCompanyLaborDaysUseCase
    list_company_personal_expenses_usecase: Optional[Any] = None  # ListCompanyPersonalExpensesUseCase

    # -----------------------------------------------------------------------
    # Bibliotheque repos + use-cases
    # -----------------------------------------------------------------------
    bibliotheque_supplier_repo: Optional[Any] = None  # SqlAlchemyBibliothequeSupplierRepository
    bibliotheque_product_repo: Optional[Any] = None  # SqlAlchemyBibliothequeProductRepository
    bibliotheque_purchase_repo: Optional[Any] = None  # SqlAlchemyBibliothequePurchaseRepository
    bibliotheque_image_storage: Optional[Any] = None  # BibliothequeImageStorage
    bibliotheque_membership_reader: Optional[Any] = None  # CompanyMembershipReader
    bibliotheque_list_suppliers_usecase: Optional[Any] = None  # ListSuppliersUseCase
    bibliotheque_list_categories_usecase: Optional[Any] = None  # ListCategoriesUseCase
    bibliotheque_list_products_usecase: Optional[Any] = None  # ListProductsUseCase
    bibliotheque_get_product_usecase: Optional[Any] = None  # GetProductUseCase
    bibliotheque_get_product_image_usecase: Optional[Any] = None  # GetProductImageUseCase
    bibliotheque_import_usecase: Optional[Any] = None  # ImportPurchasesUseCase
    bibliotheque_update_product_usecase: Optional[Any] = None  # UpdateProductUseCase
    bibliotheque_create_product_usecase: Optional[Any] = None  # CreateProductUseCase
    bibliotheque_delete_product_usecase: Optional[Any] = None  # DeleteProductUseCase
    bibliotheque_upload_image_usecase: Optional[Any] = None  # UploadProductImageUseCase
    bibliotheque_fetch_image_from_url_usecase: Optional[Any] = None  # FetchProductImageFromUrlUseCase

    # -----------------------------------------------------------------------
    # Inventory repos + use-cases (company equipment: warehouses + items)
    # -----------------------------------------------------------------------
    inventory_warehouse_repo: Optional[Any] = None  # SqlAlchemyInventoryWarehouseRepository
    inventory_item_repo: Optional[Any] = None  # SqlAlchemyInventoryItemRepository
    inventory_list_warehouses_usecase: Optional[Any] = None  # ListWarehousesUseCase
    inventory_create_warehouse_usecase: Optional[Any] = None  # CreateWarehouseUseCase
    inventory_update_warehouse_usecase: Optional[Any] = None  # UpdateWarehouseUseCase
    inventory_delete_warehouse_usecase: Optional[Any] = None  # DeleteWarehouseUseCase
    inventory_list_items_usecase: Optional[Any] = None  # ListInventoryItemsUseCase
    inventory_get_item_usecase: Optional[Any] = None  # GetInventoryItemUseCase
    inventory_create_item_usecase: Optional[Any] = None  # CreateInventoryItemUseCase
    inventory_update_item_usecase: Optional[Any] = None  # UpdateInventoryItemUseCase
    inventory_delete_item_usecase: Optional[Any] = None  # DeleteInventoryItemUseCase


# =============================================================================
# EMAIL PORT FACTORY
# =============================================================================

# Module-level singleton for InMemoryEmailAdapter so tests can inspect .sent
_inmemory_email_adapter: Optional[Any] = None


def _build_email_port() -> Any:
    """
    Instantiate the correct email adapter based on EMAIL_PROVIDER env var.

    Supported values: 'resend', 'inmemory' (tests), 'log' (the default: each e-mail is
    written to the API log, like the SMS and push "log" providers). 'smtp' — the former
    default, never implemented, which silently dropped every e-mail — is an alias of 'log'.
    """
    global _inmemory_email_adapter

    provider = (os.environ.get("EMAIL_PROVIDER") or "log").strip().lower()

    if provider == "resend":
        from app.infrastructure.email.resend_adapter import ResendEmailAdapter

        api_key = os.environ.get("RESEND_API_KEY", "")
        from_email = os.environ.get("FROM_EMAIL", "")
        return ResendEmailAdapter(api_key=api_key, from_email=from_email)

    if provider == "inmemory":
        from app.infrastructure.email.inmemory_adapter import InMemoryEmailAdapter

        if _inmemory_email_adapter is None:
            _inmemory_email_adapter = InMemoryEmailAdapter()
        return _inmemory_email_adapter

    if provider in ("log", "smtp"):
        from app.infrastructure.email.logging_adapter import LoggingEmailAdapter

        return LoggingEmailAdapter()

    # Any unknown value is refused at boot (config.validate_boot_settings); nothing wired.
    return None


def _build_email_renderer() -> Any:
    """Return an EmailRenderer pointed at the bundled Jinja2 templates directory."""
    import pathlib
    from app.infrastructure.email.renderer import EmailRenderer

    templates_dir = str(pathlib.Path(__file__).parent / "app" / "infrastructure" / "email" / "templates")
    return EmailRenderer(templates_dir=templates_dir)


class _DirectEmailQueue:
    """Fallback queue that sends emails inline (no Redis/Celery required).

    Used when no real queue_service is configured (e.g. tests, dev with inmemory email).
    The CreateInvitationUseCase calls queue.enqueue('tasks.send_email', {'payload': p}).
    """

    def __init__(self, email_port: Any) -> None:
        self._email_port = email_port

    def enqueue(self, task_name: str, payload: Dict[str, Any]) -> str:
        """Execute the email send inline instead of queuing."""
        import logging

        log = logging.getLogger(__name__)
        if self._email_port is None:
            log.error(
                "email_port=None — task %s skipped (check EMAIL_PROVIDER / RESEND_API_KEY / FROM_EMAIL)", task_name
            )
            return "noop"
        if task_name == "tasks.send_email":
            ep = payload.get("payload")
            if ep is not None:
                try:
                    self._email_port.send(ep)
                except Exception:
                    # exc_info=True surfaces the real cause (bad API key, unverified
                    # sending domain, rate limit, etc.) in journald — previously the
                    # bare `except` swallowed the reason and emails failed silently.
                    log.exception("Inline email send failed for %s to=%s", task_name, getattr(ep, "to", "?"))
        return "inline"


# Global container instance
container = Container()


def configure_container(
    queue_service: Optional[QueuePort] = None,
    project_repository: Optional[ProjectRepository] = None,
    user_repository: Optional[UserRepositoryPort] = None,
    token_issuer: Optional[TokenIssuerPort] = None,
    session_manager: Optional[SessionManagerPort] = None,
    worker_repository: Optional[IWorkerRepository] = None,
    labor_entry_repository: Optional[ILaborEntryRepository] = None,
    invoice_repository: Optional[IInvoiceRepository] = None,
    attachment_storage: Optional[IAttachmentStorage] = None,
    invoice_attachment_repository: Optional[IInvoiceAttachmentRepository] = None,
    task_repository: Optional[ITaskRepository] = None,
    invitation_repo: Optional[Any] = None,
    project_membership_repo: Optional[Any] = None,
) -> Container:
    """
    Configure the dependency injection container.

    This should be called once at application startup to wire up
    infrastructure implementations to their ports.
    """
    global container

    container = Container(
        queue_service=queue_service,
        project_repository=project_repository,
        user_repository=user_repository,
        token_issuer=token_issuer,
        session_manager=session_manager,
        worker_repository=worker_repository,
        labor_entry_repository=labor_entry_repository,
        invoice_repository=invoice_repository,
        attachment_storage=attachment_storage,
        invoice_attachment_repository=invoice_attachment_repository,
        task_repository=task_repository,
        invitation_repo=invitation_repo,
        project_membership_repo=project_membership_repo,
    )

    # Wire up domain services if repositories are provided
    if user_repository:
        container.authorization_service = AuthorizationService(user_repository)

    if token_issuer:
        container.logout_usecase = LogoutUseCase(token_issuer)

    # Wire up project use cases if repository is available
    if project_repository:
        container.create_project_usecase = CreateProjectUseCase(project_repository)
        container.list_projects_usecase = ListProjectsUseCase(project_repository)
        container.get_project_usecase = GetProjectUseCase(project_repository)
        container.update_project_usecase = UpdateProjectUseCase(project_repository)
        # With storage, deleting a project also removes the files its cascaded rows pointed
        # at (documents, photos, invoice attachments, analyses, chiffrage images).
        _project_storage_keys = None
        if attachment_storage is not None:
            from app import db as _project_db
            from app.infrastructure.database.repositories.sqlalchemy_project_storage_key_reader import (
                SqlAlchemyProjectStorageKeyReader,
            )

            _project_storage_keys = SqlAlchemyProjectStorageKeyReader(_project_db.session)
        container.delete_project_usecase = DeleteProjectUseCase(
            project_repository, storage_keys=_project_storage_keys, storage=attachment_storage
        )

    # Wire up labor use cases if repositories are available
    if worker_repository:
        container.create_worker_usecase = CreateWorkerUseCase(worker_repository)
        from app import db as _roster_db
        from app.application.labor.enroll_company_workers import EnrollCompanyWorkersUseCase
        from app.infrastructure.adapters.sqlalchemy_company_worker_roster import SqlAlchemyCompanyWorkerRoster

        container.enroll_company_workers_usecase = EnrollCompanyWorkersUseCase(
            SqlAlchemyCompanyWorkerRoster(_roster_db.session)
        )
        container.update_worker_usecase = UpdateWorkerUseCase(worker_repository)
        container.delete_worker_usecase = DeleteWorkerUseCase(worker_repository)
        # rate_change_repo is None here; re-wired in app/__init__.py once the repo
        # is constructed (same late-wiring pattern as list_labor_entries_usecase).
        container.list_workers_usecase = ListWorkersUseCase(worker_repository, rate_change_repo=None)

    if worker_repository and labor_entry_repository:
        # log_attendance_usecase, update_attendance_usecase, and bulk_log_attendance_usecase
        # are wired in app/__init__.py alongside the other late-wired labor use-cases.
        # rate_change_repo is None here; it is re-wired in app/__init__.py once the repo
        # is constructed (same late-wiring pattern as other repos in _configure_di_container).
        container.list_labor_entries_usecase = ListLaborEntriesUseCase(
            worker_repository, labor_entry_repository, rate_change_repo=None
        )
        container.delete_attendance_usecase = DeleteAttendanceUseCase(labor_entry_repository, worker_repository)

    # Wire rate-change use cases (requires only worker_repository at this point;
    # rate_change_repo is instantiated in app/__init__.py and set on the container there).
    # Use cases are wired in app/__init__.py after the repo is built.

    if labor_entry_repository:
        container.get_labor_summary_usecase = GetLaborSummaryUseCase(labor_entry_repository)
        container.get_monthly_labor_summary_usecase = GetMonthlyLaborSummaryUseCase(labor_entry_repository)
        # Cross-project conflict warn (Phase 4 — cook 4a).
        from app.application.labor.find_cross_project_conflicts import (
            FindCrossProjectConflictsUseCase as _FindConflicts,
        )

        container.find_cross_project_conflicts_usecase = _FindConflicts(
            entry_repo=labor_entry_repository,
        )

    # Who is still owed (C4): earned from the labor entries, paid from the labor invoices,
    # names and is_active from the workers — the same reads as the two summary routes.
    # Built before the labor export, which reads the same figures (S3-BE-7, B9).
    owed_workers_usecase = None
    if worker_repository and labor_entry_repository and invoice_repository:
        from app.application.labor.owed_workers_usecase import GetOwedWorkersUseCase

        owed_workers_usecase = GetOwedWorkersUseCase(
            entry_repo=labor_entry_repository,
            invoice_repo=invoice_repository,
            worker_repo=worker_repository,
        )
        container.get_owed_workers_usecase = owed_workers_usecase

    if worker_repository and labor_entry_repository and project_repository:
        container.export_labor_usecase = ExportLaborUseCase(
            worker_repo=worker_repository,
            entry_repo=labor_entry_repository,
            summary_usecase=GetLaborSummaryUseCase(labor_entry_repository),
            list_entries_usecase=ListLaborEntriesUseCase(worker_repository, labor_entry_repository),
            project_repo=project_repository,
            # list_activities_usecase is wired later in app/__init__.py once
            # SQLAlchemyLaborActivityRepository is constructed (post-configure_container).
            # Default None is safe — PDF renders without activity section until re-wired.
            # "Đã trả" / "Còn nợ" (S3-BE-7, B9): the owed list's own figures; None (no
            # invoice repository) leaves both columns at 0.
            owed_workers_usecase=owed_workers_usecase,
        )

    # Wire invoice use cases
    if invoice_repository:
        container.create_invoice_usecase = CreateInvoiceUseCase(invoice_repository)
        container.list_invoices_usecase = ListInvoicesUseCase(invoice_repository)
        container.get_invoice_usecase = GetInvoiceUseCase(invoice_repository)
        container.update_invoice_usecase = UpdateInvoiceUseCase(invoice_repository)
        from app.application.invoice.set_bank_refunded_client_usecase import SetBankRefundedClientUseCase

        container.set_bank_refunded_client_usecase = SetBankRefundedClientUseCase(invoice_repository)
        # DeleteInvoice gets the attachment repo + storage so it can clean S3 before
        # the FK CASCADE drops the metadata rows (no S3 orphans on invoice delete).
        container.delete_invoice_usecase = DeleteInvoiceUseCase(
            invoice_repository,
            invoice_attachment_repository,
            attachment_storage,
        )
        container.get_labor_payments_summary_usecase = GetLaborPaymentsSummaryUseCase(invoice_repository)

    # Wire invoice export use case (requires both invoice_repository and project_repository)
    if invoice_repository and project_repository:
        container.export_invoices_usecase = ExportInvoicesUseCase(
            invoice_repo=invoice_repository,
            project_repo=project_repository,
        )

    # Wire materials-expenses use-cases (company-scoped refund tracking)
    # access_repo is wired later in app/__init__.py after company repos are built;
    # these use-cases are re-wired there with the full access_repo attached.
    if invoice_repository:
        container.list_materials_expenses_usecase = ListMaterialsExpensesUseCase(
            invoice_repo=invoice_repository,
            access_repo=None,  # re-wired in _configure_di_container with access_repo
        )
        # FundsReleaseAdapter only needs invoice_repository, already available
        # here, so this is a real instance from the start — not a placeholder.
        # _configure_di_container re-wires the same use-case below with
        # access_repo attached, reusing an equivalent adapter built from the
        # fully-constructed repository; it is never left with funds_release=None
        # on the normal app-factory boot path.
        container.set_refundable_status_usecase = SetInvoiceRefundableStatusUseCase(
            invoice_repo=invoice_repository,
            access_repo=None,  # re-wired in _configure_di_container with access_repo
            funds_release=FundsReleaseAdapter(invoice_repo=invoice_repository),
        )

    # Wire task (planning) use cases
    if task_repository:
        container.create_task_usecase = CreateTaskUseCase(task_repository, user_repo=user_repository)
        container.list_tasks_usecase = ListTasksUseCase(task_repository)
        container.get_task_usecase = GetTaskUseCase(task_repository)
        container.update_task_usecase = UpdateTaskUseCase(task_repository, user_repo=user_repository)
        container.move_task_usecase = MoveTaskUseCase(task_repository)
        container.delete_task_usecase = DeleteTaskUseCase(task_repository)

    # Wire attachment use cases
    if invoice_repository and invoice_attachment_repository and attachment_storage:
        container.upload_attachment_usecase = UploadAttachmentUseCase(
            invoice_repository, invoice_attachment_repository, attachment_storage
        )
        container.list_attachments_usecase = ListAttachmentsUseCase(invoice_attachment_repository)
        container.get_attachment_usecase = GetAttachmentUseCase(invoice_attachment_repository, attachment_storage)
        container.rename_attachment_usecase = RenameAttachmentUseCase(invoice_attachment_repository, invoice_repository)
        container.delete_attachment_usecase = DeleteAttachmentUseCase(
            invoice_attachment_repository, attachment_storage, invoice_repository
        )

    # Wire email port + renderer
    container.email_port = _build_email_port()
    container.email_renderer = _build_email_renderer()

    # Wire invitation use cases (phase 05)
    app_base_url = os.environ.get("APP_BASE_URL", "http://localhost:3000")
    if (
        invitation_repo is not None
        and project_membership_repo is not None
        and project_repository is not None
        and user_repository is not None
    ):
        # InMemory queue shim — use email_port directly if no real queue configured
        _queue = queue_service if queue_service is not None else _DirectEmailQueue(container.email_port)

        # H2 — CreateInvitationUseCase + BulkAddExistingUserUseCase now own their
        # transaction boundary: they commit explicitly before enqueueing emails so the
        # queue write only fires for state that persisted. Inject the SQLAlchemy session.
        from app import db as _db

        container.create_invitation_usecase = CreateInvitationUseCase(
            invitation_repo=invitation_repo,
            project_membership_repo=project_membership_repo,
            user_repo=user_repository,
            project_repo=project_repository,
            email_port=container.email_port,
            email_renderer=container.email_renderer,
            queue_port=_queue,
            app_base_url=app_base_url,
            db_session=_db.session,
            authz_reader=container.authz_reader,
        )
        container.verify_invitation_usecase = VerifyInvitationUseCase(
            invitation_repo=invitation_repo,
            project_repo=project_repository,
            user_repo=user_repository,
        )
        container.revoke_invitation_usecase = RevokeInvitationUseCase(
            invitation_repo=invitation_repo,
            user_repo=user_repository,
            db_session=_db.session,
            authz_reader=container.authz_reader,
        )
        container.list_invitations_usecase = ListInvitationsUseCase(
            invitation_repo=invitation_repo,
            user_repo=user_repository,
            authz_reader=container.authz_reader,
        )

        # AcceptInvitationUseCase needs a db session; lazily import db here.
        # token_issuer is the only real precondition: accepting an invitation
        # signs the invitee in, so without an issuer the use case cannot run.
        if token_issuer is not None:
            from app import db as _db

            container.accept_invitation_usecase = AcceptInvitationUseCase(
                invitation_repo=invitation_repo,
                user_repo=user_repository,
                project_membership_repo=project_membership_repo,
                token_issuer=token_issuer,
                db_session=_db.session,
            )

    # Wire admin use cases (requires user, project and membership repos)
    if user_repository is not None and project_repository is not None and project_membership_repo is not None:
        _queue = queue_service if queue_service is not None else _DirectEmailQueue(container.email_port)
        from app import db as _db

        container.bulk_add_existing_user_usecase = BulkAddExistingUserUseCase(
            user_repo=user_repository,
            project_repo=project_repository,
            membership_repo=project_membership_repo,
            email_renderer=container.email_renderer,
            queue_port=_queue,
            app_base_url=os.environ.get("APP_BASE_URL", "http://localhost:3000"),
            db_session=_db.session,
            role_checker=container.authorization_service,
        )

    # Wire notes use cases (phase 03) — always wired; repos are instantiated in
    # _configure_di_container() which injects db.session at app startup.
    # Note: note_repo, note_dismissal_repo, and note_membership_reader are set
    # directly on the container after this function returns (see app/__init__.py).

    # Wire project analyses use-cases. Local db.session import (same lazy
    # pattern as the invitations block above) avoids a circular import at
    # module load time. Reuses the S3AttachmentStorage singleton already
    # built for invoices/documents — namespaced by storage_key prefix
    # ("project-analyses/<project_id>/<id>.html"), no new bucket/adapter.
    if attachment_storage is not None:
        from app import db as _db
        from app.infrastructure.database.repositories.sqlalchemy_project_analysis_repository import (
            SqlAlchemyProjectAnalysisRepository,
        )
        from app.infrastructure.database.repositories.sqlalchemy_project_membership_reader import (
            SqlAlchemyProjectMembershipReader as _AnalysisMembershipReader,
        )

        _analysis_repo = SqlAlchemyProjectAnalysisRepository(_db.session)
        _analysis_membership_reader = _AnalysisMembershipReader(_db.session)

        container.project_analysis_repository = _analysis_repo
        container.create_project_analysis_usecase = CreateProjectAnalysisUseCase(
            repo=_analysis_repo,
            storage=attachment_storage,
            membership_reader=_analysis_membership_reader,
            db_session=_db.session,
        )
        container.list_project_analyses_usecase = ListProjectAnalysesUseCase(
            repo=_analysis_repo,
            membership_reader=_analysis_membership_reader,
        )
        container.list_project_analysis_tags_usecase = ListProjectAnalysisTagsUseCase(
            repo=_analysis_repo,
            membership_reader=_analysis_membership_reader,
        )
        container.get_project_analysis_usecase = GetProjectAnalysisUseCase(
            repo=_analysis_repo,
            membership_reader=_analysis_membership_reader,
        )
        container.get_project_analysis_content_usecase = GetProjectAnalysisContentUseCase(
            repo=_analysis_repo,
            storage=attachment_storage,
            membership_reader=_analysis_membership_reader,
        )
        container.update_project_analysis_usecase = UpdateProjectAnalysisUseCase(
            repo=_analysis_repo,
            membership_reader=_analysis_membership_reader,
            db_session=_db.session,
        )
        container.delete_project_analysis_usecase = DeleteProjectAnalysisUseCase(
            repo=_analysis_repo,
            membership_reader=_analysis_membership_reader,
            db_session=_db.session,
        )

    # ------------------------------------------------------------------
    # Chiffrage — project-scoped material provisioning and price comparison
    # ------------------------------------------------------------------
    from app import db as _chiffrage_db
    from app.infrastructure.database.repositories.sqlalchemy_chiffrage_repository import (
        SqlAlchemyChiffrageRepository,
    )

    _chiffrage_repo = SqlAlchemyChiffrageRepository(_chiffrage_db.session)
    _chiffrage_session = _chiffrage_db.session

    container.chiffrage_repository = _chiffrage_repo
    container.get_chiffrage_tree_usecase = GetChiffrageTreeUseCase(_chiffrage_repo)
    container.create_chiffrage_poste_usecase = CreatePosteUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_poste_usecase = UpdatePosteUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_poste_usecase = DeletePosteUseCase(_chiffrage_repo, _chiffrage_session)
    container.reorder_chiffrage_poste_usecase = ReorderPosteUseCase(_chiffrage_repo, _chiffrage_session)
    container.create_chiffrage_article_usecase = CreateArticleUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_article_usecase = UpdateArticleUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_article_usecase = DeleteArticleUseCase(_chiffrage_repo, _chiffrage_session)
    container.reorder_chiffrage_article_usecase = ReorderArticleUseCase(_chiffrage_repo, _chiffrage_session)
    container.create_chiffrage_quote_usecase = CreateQuoteUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_quote_usecase = UpdateQuoteUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_quote_usecase = DeleteQuoteUseCase(_chiffrage_repo, _chiffrage_session)
    container.select_chiffrage_quote_usecase = SelectQuoteUseCase(_chiffrage_repo, _chiffrage_session)
    container.unselect_chiffrage_quote_usecase = UnselectQuoteUseCase(_chiffrage_repo, _chiffrage_session)

    class _ListRooms:
        """Thin read use-case: the room list needs no rules beyond project access."""

        def __init__(self, repo: Any) -> None:
            self._repo = repo

        def execute(self, *, project_id: Any) -> Any:
            return self._repo.list_rooms(project_id)

    container.list_chiffrage_rooms_usecase = _ListRooms(_chiffrage_repo)
    container.create_chiffrage_room_usecase = CreateRoomUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_room_usecase = UpdateRoomUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_room_usecase = DeleteRoomUseCase(_chiffrage_repo, _chiffrage_session)
    container.reorder_chiffrage_room_usecase = ReorderRoomUseCase(_chiffrage_repo, _chiffrage_session)

    container.list_chiffrage_phases_usecase = ListPostePhasesUseCase(_chiffrage_repo)
    container.create_chiffrage_phase_usecase = CreatePhaseUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_phase_usecase = UpdatePhaseUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_phase_usecase = DeletePhaseUseCase(_chiffrage_repo, _chiffrage_session)
    container.reorder_chiffrage_phase_usecase = ReorderPhaseUseCase(_chiffrage_repo, _chiffrage_session)

    from app.infrastructure.adapters.chiffrage_image_storage import ChiffrageImageStorage
    from config import Config as _ChiffrageConfig

    _chiffrage_image_storage = ChiffrageImageStorage(
        endpoint_url=_ChiffrageConfig.S3_ENDPOINT_URL,
        access_key=_ChiffrageConfig.S3_ACCESS_KEY,
        secret_key=_ChiffrageConfig.S3_SECRET_KEY,
        bucket=_ChiffrageConfig.S3_BUCKET,
        region=_ChiffrageConfig.S3_REGION,
    )
    container.chiffrage_image_storage = _chiffrage_image_storage
    container.upload_chiffrage_article_image_usecase = UploadArticleImageUseCase(
        _chiffrage_repo, _chiffrage_image_storage, _chiffrage_session
    )
    container.set_chiffrage_article_image_from_url_usecase = SetArticleImageFromUrlUseCase(
        _chiffrage_repo, _chiffrage_image_storage, _chiffrage_session
    )
    container.delete_chiffrage_article_image_usecase = DeleteArticleImageUseCase(_chiffrage_repo, _chiffrage_session)
    container.get_chiffrage_article_image_usecase = GetArticleImageUseCase(_chiffrage_repo, _chiffrage_image_storage)
    container.create_chiffrage_store_usecase = CreateStoreUseCase(_chiffrage_repo, _chiffrage_session)
    container.update_chiffrage_store_usecase = UpdateStoreUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_store_usecase = DeleteStoreUseCase(_chiffrage_repo, _chiffrage_session)
    # ---------------------------------------------------------------------
    # Permission resolver read port — every authorization decision in the app
    # goes through it, so it is wired here (not only in app/__init__.py):
    # callers that rebuild the container after create_app() would otherwise be
    # left without a reader, and every check fails closed.
    # ---------------------------------------------------------------------
    from app import db as _authz_db
    from app.api.v1.authz_context import get_reader_cache as _get_reader_cache
    from app.infrastructure.database.repositories.sqlalchemy_authz_reader import (
        SqlAlchemyAuthzReader as _SqlAlchemyAuthzReader,
    )

    container.authz_reader = _SqlAlchemyAuthzReader(_authz_db.session, cache_provider=_get_reader_cache)
    if container.authorization_service is not None:
        container.authorization_service.set_authz_reader(container.authz_reader)
    # Every invitation use-case resolves `project:invite` itself (create, list
    # and revoke), and they are all built above, before the reader exists.
    for _reader_usecase in (
        container.create_invitation_usecase,
        container.list_invitations_usecase,
        container.revoke_invitation_usecase,
        # Task create/update check the assignee can read the task's project.
        container.create_task_usecase,
        container.update_task_usecase,
        # Bulk-add checks the target belongs to each project's company.
        container.bulk_add_existing_user_usecase,
    ):
        if _reader_usecase is not None and hasattr(_reader_usecase, "set_authz_reader"):
            _reader_usecase.set_authz_reader(container.authz_reader)

    container.list_chiffrage_units_usecase = ListUnitsUseCase(_chiffrage_repo)
    container.create_chiffrage_unit_usecase = CreateUnitUseCase(_chiffrage_repo, _chiffrage_session)
    container.delete_chiffrage_unit_usecase = DeleteUnitUseCase(_chiffrage_repo, _chiffrage_session)

    return container


def get_container() -> Container:
    """Return the process-wide container.

    Wiring happens once in configure_container(); rebuilding it here would
    reconstruct every use-case — and an S3 client — on each request.
    """
    return container
