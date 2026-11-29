-- Equanta online: the database tables. Run once in the Supabase SQL editor.
--
-- Only the server's service role may touch these tables. Row level security
-- is on with no policies, so browser clients (anon and signed-in) are denied
-- everything. This is the second lock; the first is that the web API checks
-- the personal key before any query.

create table if not exists portfolios (
    user_id text primary key,
    doc     jsonb not null,
    version int not null
);
alter table portfolios enable row level security;

create table if not exists api_keys (
    key_hash   text primary key,       -- sha256 of the key; the key is never stored
    user_id    text not null,
    label      text,
    created_at timestamptz default now(),
    revoked_at timestamptz
);
alter table api_keys enable row level security;

create table if not exists usage (
    user_id text,
    month   text,                      -- "YYYY-MM"
    screens int not null default 0,
    primary key (user_id, month)
);
alter table usage enable row level security;

-- People who asked for early access on the public page. Only the server touches this.
create table if not exists early_access (
    email        text primary key,     -- trimmed and lower-cased before it is stored
    requested_at timestamptz not null default now(),
    unsub_key    text unique,          -- in unsubscribe links instead of the email; deleting the row removes the person
    constraint early_access_email_length check (length(email) <= 254)
);
alter table early_access enable row level security;
-- For a table made by an earlier version of this file (safe to run again).
-- A row made before keys existed has no key, so the sender skips it. The live list starts empty at
-- go-live, so there is nothing to backfill; a repeat sign-up would give such a row its key anyway.
alter table early_access add column if not exists unsub_key text unique;
alter table early_access alter column requested_at set default now();
update early_access set requested_at = now() where requested_at is null;
alter table early_access alter column requested_at set not null;
alter table early_access drop constraint if exists early_access_email_length;
alter table early_access add constraint early_access_email_length check (length(email) <= 254);

-- Connect-this-Mac approvals already used, so one approval makes one key.
-- Only the server touches this. Expired rows are deleted on the next approval.
create table if not exists connect_used (
    pair       text primary key,       -- a sha256 digest in hex; no email or state is stored
    expires_at timestamptz not null
);
alter table connect_used enable row level security;

-- People who unsubscribed: only the unsubscribe key (an HMAC of the address made with EQUANTA_SECRET) and
-- the date, never an address. A new sign-up whose key is here is not kept, and nothing is mailed to a key
-- here. Rotating EQUANTA_SECRET changes every key, so this list would stop matching: never rotate the
-- secret without a migration. Only the server touches this.
create table if not exists do_not_email (
    unsub_key text primary key,
    added_at  timestamptz not null default now()
);
alter table do_not_email enable row level security;

-- Supabase grants new public tables to anon and authenticated by default.
-- Take that away, so row level security is not the only lock.
revoke all on table portfolios, api_keys, usage, early_access, connect_used, do_not_email from anon, authenticated;
-- Tables made later start locked too.
alter default privileges in schema public revoke all on tables from anon, authenticated;

-- Add one screen and return the new count, in a single atomic statement.
create or replace function bump_usage(p_user text, p_month text) returns int
language sql set search_path = public as $$
    insert into usage (user_id, month, screens) values (p_user, p_month, 1)
    on conflict (user_id, month) do update set screens = usage.screens + 1
    returning screens;
$$;
revoke all on function bump_usage(text, text) from public, anon, authenticated;
