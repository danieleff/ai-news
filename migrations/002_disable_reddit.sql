-- Reddit closed self-service API access (Nov 2025); the Reddit sources only produce 403 errors.
UPDATE sources SET enabled = false WHERE kind = 'reddit';
