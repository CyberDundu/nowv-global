# NowV Backend Development Standards

## 1. Architecture

- Keep API routes, business logic, database access and configuration separate.
- Use FastAPI for HTTP APIs.
- Use Pydantic models for request and response validation.
- Keep external service integrations behind dedicated modules.
- Avoid placing business logic directly inside route handlers.

## 2. Python Code Quality

- Use Python type hints.
- Prefer small, focused functions.
- Use descriptive names.
- Handle expected errors explicitly.
- Never silently suppress unexpected exceptions.
- Keep dependencies pinned in requirements.lock.

## 3. Security

- Never commit credentials, API keys, tokens or passwords.
- Never trust user IDs supplied by clients as proof of identity.
- Derive authenticated identity from verified server-side sessions.
- Enforce authorization on every protected operation.
- Keep Supabase privileged credentials server-side.
- Keep Row Level Security enabled.
- Validate uploads by size, MIME type and file content where appropriate.
- Never expose raw database or provider errors to clients.
- Use secure, HTTP-only cookies for browser sessions in production.
- Apply authentication rate limits and abuse protection.

## 4. Database

- Use explicit, reviewed database migrations.
- Do not modify or delete existing production data without an approved migration plan.
- Preserve existing user accounts, compatible password hashes and message history where possible.
- Preserve media references and verify storage objects during migration.
- Add appropriate foreign keys, constraints and indexes.
- Test migrations against a non-production environment first.

## 5. Testing

- Every important business rule must have automated tests.
- Test successful operations and failure cases.
- Test authorization boundaries, including unauthorized users.
- Test input validation and malformed requests.
- Test database migrations before production deployment.
- Run the full test suite before considering a change complete.

## 6. API Design

- Keep versioned API routes under /api/v1.
- Use consistent response formats and HTTP status codes.
- Validate all external input.
- Avoid leaking internal implementation details in API errors.
- Document endpoints through OpenAPI.

## 7. Development Workflow

- Inspect before modifying existing code.
- Make small, reviewable changes.
- Run tests after each meaningful change.
- Never commit secrets or local environment files.
- Keep the old NowV application and database intact until migration is verified.
