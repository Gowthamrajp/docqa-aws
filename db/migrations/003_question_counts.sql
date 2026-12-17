-- How many questions the public page has answered today, for the limits in app/limits.py. Only numbers: no question, and
-- nothing about who asked.

CREATE TABLE question_counts (
    day date PRIMARY KEY,
    questions int NOT NULL,
    minute timestamptz NOT NULL,
    this_minute int NOT NULL
);
