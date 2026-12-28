-- Saved chats: one row per chat, one row per question and its answer.
CREATE TABLE IF NOT EXISTS chats (
    id          UUID PRIMARY KEY,
    username    VARCHAR(255) NOT NULL REFERENCES users(username) ON DELETE CASCADE,
    title       TEXT        NOT NULL,
    renamed     BOOLEAN     NOT NULL DEFAULT false,  -- the user's own title, never replaced
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chat_turns (
    id        BIGSERIAL PRIMARY KEY,
    chat_id   UUID  NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    question  TEXT  NOT NULL,
    response  JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chats_user ON chats(username, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_turns_chat ON chat_turns(chat_id, id);

-- Generated SQL runs as this login. It can read the operations tables and nothing else, so a
-- question cannot reach accounts, password hashes or other people's chats.
-- Change the password outside local development and set OPS_READER_PASSWORD to match.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ops_reader') THEN
        CREATE ROLE ops_reader LOGIN PASSWORD 'ops_reader';
    END IF;
END
$$;
ALTER ROLE ops_reader SET default_transaction_read_only = on;
ALTER ROLE ops_reader SET statement_timeout = '10s';
GRANT SELECT ON clusters, nodes, deployments, pods, incidents, alerts, oncall_logs TO ops_reader;
