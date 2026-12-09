-- The app's own store: questions asked and the checked answers to them, kept apart from the research
-- graph. No run reads it, and an answering session writes nothing anywhere else.
CREATE TABLE threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    harness TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE turns (
    id INTEGER PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(id),
    question TEXT NOT NULL,
    as_of TEXT,  -- The cutoff the question was asked at, a date; NULL for everything Stated holds.
    effort INTEGER NOT NULL,  -- Minutes the user gave the session.
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
    answer TEXT,  -- The checked answer document as JSON, when done.
    error TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
) STRICT;

CREATE INDEX turns_by_thread ON turns(thread_id, id);
