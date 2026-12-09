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

-- Deleting an early_access row by hand (for example in the Supabase table editor) must not let the person
-- be added back or mailed, so any delete of a row that has a key puts that key on do_not_email, whoever
-- or whatever does the delete. The app's own unsubscribe already lists the key first; this repeat is
-- ignored (on conflict do nothing), so the first date stays. Only a well-formed key is copied.
-- Note: a row deleted just to erase a test sign-up leaves its scrambled key behind too, so that address
-- cannot sign up again. Take its key off do_not_email by hand if that was not wanted.
-- The function is deliberately not security definer: it runs with the caller's own rights (the server's
-- service role or the owner in the table editor), both of which can write do_not_email, and an empty
-- search_path with the schema written out stops anything else from taking its place.
create or replace function early_access_remember_unsub() returns trigger
language plpgsql set search_path = '' as $$
begin
    if old.unsub_key ~ '^[0-9a-f]{64}$' then
        insert into public.do_not_email (unsub_key) values (old.unsub_key) on conflict do nothing;
    end if;
    return old;
end;
$$;
revoke all on function early_access_remember_unsub() from public, anon, authenticated;
drop trigger if exists early_access_remember_unsub on early_access;
create trigger early_access_remember_unsub after delete on early_access
    for each row execute function early_access_remember_unsub();

-- A truncate skips row triggers, so it would delete every row and lose every key unlisted. Refuse it.
-- To empty the table on purpose, drop this trigger first (and copy the keys to do_not_email).
create or replace function early_access_no_truncate() returns trigger
language plpgsql set search_path = '' as $$
begin
    raise exception 'truncate on early_access is refused: it would drop unsubscribe keys unlisted';
end;
$$;
revoke all on function early_access_no_truncate() from public, anon, authenticated;
drop trigger if exists early_access_no_truncate on early_access;
create trigger early_access_no_truncate before truncate on early_access
    for each statement execute function early_access_no_truncate();

-- Site-wide daily counters for the owner's Usage page. One row per day and kind: only a number. No listing
-- text, name, email, address or user id is ever stored here, and the table refuses any kind not on the list.
-- Only the server touches this.
-- To add a kind later, an existing database needs its check changed by hand (this file's create table is
-- skipped when the table exists): alter table site_counters drop constraint site_counters_kind_check, then
-- alter table site_counters add constraint site_counters_kind_check check (kind in (... the new list ...)).
create table if not exists site_counters (
    day   date not null,
    kind  text not null check (kind in ('screen', 'sign_in_ok', 'sign_in_failed', 'early_access_signup',
                                        'account_deleted', 'error_5xx')),
    count int not null default 0,
    primary key (day, kind)
);
alter table site_counters enable row level security;

-- The weekly email. digest_prefs holds one row per account that ever touched the switch (off by default: no
-- row means off). digest_sent holds one row per account per ISO week that was handled: state 'sent' is written
-- only after the mail provider accepted the message, so a week is never sent twice; state 'empty' means there
-- was nothing to say that week. The run is daily, so a week with no row is tried again the next day. sent_on is
-- the date of the run; the next email covers what is dated after the latest 'sent' date. Only ids, a flag, a
-- week label, a state and a date: never an address or any listing text. Deleting an account removes its rows.
-- Only the server touches these.
create table if not exists digest_prefs (
    user_id    text primary key,
    enabled    boolean not null default false,
    updated_at timestamptz not null default now()
);
alter table digest_prefs enable row level security;

create table if not exists digest_sent (
    user_id text not null,
    week    text not null check (week ~ '^[0-9]{4}-W[0-9]{2}$'),   -- "2026-W50"
    state   text not null check (state in ('sent', 'empty')),
    sent_on date not null,
    primary key (user_id, week)
);
alter table digest_sent enable row level security;

-- Supabase grants new public tables to anon and authenticated by default.
-- Take that away, so row level security is not the only lock.
revoke all on table portfolios, api_keys, usage, early_access, connect_used, do_not_email, site_counters,
    digest_prefs, digest_sent from anon, authenticated;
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

-- Add one to a day's counter in a single atomic statement. When the day's row is brand new (a few times a day
-- at most), rows older than p_oldest are deleted; the server sends the first day of the month 13 months back
-- ([usage].keep_months), so 13 months are kept. (xmax = 0 is true only for a row this statement inserted.)
-- Like the early_access functions above, it is deliberately not security definer: it runs with the server's own
-- rights (the service role), and an empty search_path with the schema written out stops anything else from
-- taking a name's place.
create or replace function bump_counter(p_day date, p_kind text, p_oldest date) returns void
language plpgsql set search_path = '' as $$
declare
    made boolean;
begin
    insert into public.site_counters as c (day, kind, count) values (p_day, p_kind, 1)
    on conflict (day, kind) do update set count = c.count + 1
    returning (xmax = 0) into made;
    if made then
        delete from public.site_counters where day < p_oldest;
    end if;
end;
$$;
revoke all on function bump_counter(date, text, date) from public, anon, authenticated;

-- Add a key unless the user already holds p_max live keys. The count and the insert happen under a
-- per-user lock, so two requests at the same moment cannot both pass the limit. Returns false when full.
-- Like the other functions, it is not security definer: it runs with the server's own rights.
create or replace function add_key(p_user text, p_hash text, p_label text, p_max int) returns boolean
language plpgsql set search_path = '' as $$
begin
    perform pg_advisory_xact_lock(hashtextextended('api_keys:' || p_user, 0));
    if (select count(*) from public.api_keys where user_id = p_user and revoked_at is null) >= p_max then
        return false;
    end if;
    insert into public.api_keys (key_hash, user_id, label) values (p_hash, p_user, p_label);
    return true;
end;
$$;
revoke all on function add_key(text, text, text, int) from public, anon, authenticated;
