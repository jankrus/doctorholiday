"""Domain errors raised by repositories when the database rejects a write."""


class DataConflictError(Exception):
    """A write broke a uniqueness or exclusion rule; the API answers 409."""


class EmailAlreadyRegisteredError(DataConflictError):
    pass


class TimeAlreadyBookedError(DataConflictError):
    """The doctor already has a booked appointment overlapping this time (BR-09)."""


class WorkingHoursOverlapError(DataConflictError):
    """Two working-hours entries of one weekday overlap (BR-08, `working_hours_no_overlap`)."""


class OpenInvitationExistsError(DataConflictError):
    """The e-mail already has an open invitation (`invitations_one_open_per_email`, BR-14)."""


class AccessGrantActiveError(DataConflictError):
    """The admin already has an active grant (`admin_access_grants_no_overlap`, BR-17)."""
