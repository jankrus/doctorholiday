"""Who must use MFA and which session state a login starts in (BR-05, BR-26, #21).

`MFA_REQUIRED_ROLES` is the one place that says which roles must enrol before they may do anything
else; patients use MFA voluntarily and are offered it once (BR-26).
"""

from doctorholiday.models import Role, SessionState, User

MFA_REQUIRED_ROLES = frozenset({Role.STAFF, Role.DOCTOR, Role.ADMIN})


def login_state(role: Role, *, mfa_enabled: bool) -> SessionState:
    """The state of the session a correct password creates."""
    if mfa_enabled:
        return SessionState.MFA_PENDING
    if role in MFA_REQUIRED_ROLES:
        return SessionState.MFA_ENROLLMENT_REQUIRED
    return SessionState.ACTIVE


def offer_pending(user: User, *, mfa_enabled: bool) -> bool:
    """Whether the patient should still be offered the optional enrolment (BR-26)."""
    return user.role is Role.PATIENT and not mfa_enabled and user.mfa_offer_declined_at is None
