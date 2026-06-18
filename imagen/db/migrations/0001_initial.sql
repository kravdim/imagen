-- Initial schema v0.0.0
-- Tables: users, generations, settings

PRAGMA foreign_keys = ON;

-- Settings table (created first so schema_version row can be written
-- after the rest of the schema is applied)
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,                    -- JSON-encoded value
    updated_at TEXT NOT NULL                -- ISO 8601 UTC
);

-- Users: Telegram user info (id is Telegram user_id)
CREATE TABLE users (
    id INTEGER PRIMARY KEY,                -- Telegram user_id (bigint, but stored as INTEGER for sorting)
    username TEXT,                          -- @username (mutable, can be NULL)
    first_name TEXT,                        -- first name
    nsfw_enabled BOOLEAN NOT NULL DEFAULT 0, -- user opted into NSFW content
    locale TEXT,                            -- e.g. 'ru', 'en'
    created_at TEXT NOT NULL,               -- ISO 8601 UTC
    updated_at TEXT NOT NULL                -- ISO 8601 UTC
);

CREATE INDEX idx_users_username ON users(username) WHERE username IS NOT NULL;

-- Generations: one row per image generation request
CREATE TABLE generations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    comfyui_prompt_id TEXT,                 -- ComfyUI prompt_id returned by /prompt endpoint
    mode TEXT NOT NULL,                     -- 'verbatim' | 'polished' (verbatim=user prompt, polished=LLM-enhanced)
    raw_prompt TEXT NOT NULL,               -- original user prompt
    final_prompt TEXT NOT NULL,             -- prompt sent to ComfyUI (same as raw_prompt for verbatim mode)
    negative_prompt TEXT,                   -- optional negative prompt
    model TEXT NOT NULL,                    -- 'flux1' | 'flux2' | 'sdxl'
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    steps INTEGER NOT NULL,
    cfg_scale REAL NOT NULL,
    seed BIGINT,                            -- NULL means random seed
    status TEXT NOT NULL,                   -- 'pending' | 'submitting' | 'in_progress' | 'completed' | 'failed' | 'timeout' | 'cancelled'
    error_message TEXT,                     -- error details if status is failed/timeout
    image_filename TEXT,                    -- relative path in IMAGEN_DATA_DIR/output/
    image_size_bytes INTEGER,               -- size of generated image
    generation_time_ms INTEGER,             -- total time from submit to completed
    created_at TEXT NOT NULL,               -- ISO 8601 UTC
    completed_at TEXT,                      -- ISO 8601 UTC, NULL if not completed
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX idx_generations_user_id ON generations(user_id, created_at DESC);
CREATE INDEX idx_generations_status ON generations(status) WHERE status IN ('pending', 'submitting', 'in_progress');
CREATE INDEX idx_generations_comfyui_prompt_id ON generations(comfyui_prompt_id) WHERE comfyui_prompt_id IS NOT NULL;
