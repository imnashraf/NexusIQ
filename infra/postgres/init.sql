-- Supabase PostgreSQL + pgvector initialization
-- Run once in Supabase SQL Editor if pgvector is not already enabled,
-- or allow Alembic migration 0001_phase1_schema to enable the extension.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
