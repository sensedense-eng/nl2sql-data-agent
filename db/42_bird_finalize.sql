-- Superuser action 3 of 3 (decision S2-9): after import and verification, bird_owner can no longer
-- log in. It keeps owning database "bird" and its tables. A future re-import needs LOGIN again,
-- which is a decision for the maintainer, never automatic.
ALTER ROLE bird_owner NOLOGIN;
