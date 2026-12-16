-- Since #21 a STAFF, DOCTOR or ADMIN login without MFA starts in MFA_ENROLLMENT_REQUIRED (BR-05).
-- Sessions created before that went straight to ACTIVE and would keep full access without a
-- second factor until their absolute timeout. They are ended here, once, at the deployment of
-- #21: their owners log in again and must enrol. Patient sessions and sessions of accounts that
-- already use MFA stay.

DELETE FROM sessions
USING users, credentials
WHERE sessions.user_id = users.id
  AND credentials.user_id = users.id
  AND sessions.state = 'ACTIVE'
  AND users.role IN ('STAFF', 'DOCTOR', 'ADMIN')
  AND NOT credentials.mfa_enabled;
