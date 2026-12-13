-- Extensions the application expects, created once when the volume is first
-- initialised.
--
-- pgvector is for Phase 3's semantic matching. It is enabled now rather than
-- when that lands, because adding an extension later means either a migration
-- with superuser rights or recreating the volume -- and the image already
-- ships it.
CREATE EXTENSION IF NOT EXISTS vector;

-- Trigram indexes make the lexical half of matching work in the database
-- rather than only in Python, which is what a listings table of any size will
-- need.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
