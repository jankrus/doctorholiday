-- #55: a new invitation for an e-mail replaces its open one (BR-14). The old row is kept as
-- history and marked with revoked_at; invitations are never deleted.
ALTER TABLE invitations ADD COLUMN revoked_at timestamptz;

-- An invitation is either accepted or replaced, never both.
ALTER TABLE invitations ADD CONSTRAINT invitations_revoked_check
  CHECK (revoked_at IS NULL OR accepted_at IS NULL);

-- At most one invitation per e-mail that is neither accepted nor replaced, also for concurrent
-- requests. Expired invitations count until a new invitation for the e-mail replaces them.
CREATE UNIQUE INDEX invitations_one_open_per_email ON invitations (email)
  WHERE accepted_at IS NULL AND revoked_at IS NULL;
