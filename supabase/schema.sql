-- =========================
-- EXTENSIONS
-- =========================
create extension if not exists pgcrypto;

-- =========================
-- CORE TABLES
-- =========================

create table if not exists public.user_profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  email text,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now())
);

create table if not exists public.itineraries (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  destination text not null,
  number_of_days integer not null check (number_of_days between 1 and 10),
  trip_start date,
  itinerary_type text not null,
  budget text not null check (budget in ('Low', 'Medium', 'High')),
  title text not null,
  summary text,
  status text not null default 'saved' check (status in ('saved')),
  source_prompt jsonb not null,
  client_request_id text,
  current_version integer not null default 1 check (current_version >= 1),
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now())
);

create table if not exists public.itinerary_versions (
  id uuid primary key default gen_random_uuid(),
  itinerary_id uuid not null references public.itineraries (id) on delete cascade,
  version_number integer not null check (version_number >= 1),
  itinerary_json jsonb not null,
  created_at timestamptz not null default timezone('utc', now()),
  unique (itinerary_id, version_number)
);

create table if not exists public.itinerary_messages (
  id uuid primary key default gen_random_uuid(),
  itinerary_id uuid not null references public.itineraries (id) on delete cascade,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  created_at timestamptz not null default timezone('utc', now())
);

-- =========================
-- PLANNER JOURNALS & SAVED PLACES
-- =========================

create table if not exists public.planner_journals (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  title text not null,
  active_destination text,
  spreads_json jsonb not null default '[]'::jsonb,
  messages_json jsonb not null default '[]'::jsonb,
  trip_request_json jsonb,
  trip_data_json jsonb,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now())
);

create table if not exists public.saved_places (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  place_key text not null,
  kind text not null default 'place' check (kind in ('place', 'stay')),
  destination text,
  place_json jsonb not null,
  created_at timestamptz not null default timezone('utc', now()),
  unique (user_id, place_key)
);

-- =========================
-- HITL FEEDBACK LOGGING
-- =========================

create table if not exists public.trip_feedback (
  id text primary key,
  user_id uuid references auth.users (id) on delete set null,
  request_id text,
  thread_id text,
  destination text not null,
  rating text not null check (rating in ('up', 'down')),
  reason_tags jsonb not null default '[]'::jsonb,
  comment text,
  overrode_flight boolean not null default false,
  overrode_stay boolean not null default false,
  overrode_transport boolean not null default false,
  approved_booking boolean,
  created_at timestamptz not null default timezone('utc', now())
);

-- =========================
-- SAFE ALTERS & INDEXES
-- =========================

alter table public.itineraries
  add column if not exists client_request_id text;

create index if not exists itineraries_user_id_updated_at_idx
  on public.itineraries (user_id, updated_at desc);

create unique index if not exists itineraries_user_id_client_request_id_uidx
  on public.itineraries (user_id, client_request_id)
  where client_request_id is not null;

create index if not exists itinerary_versions_itinerary_id_version_number_idx
  on public.itinerary_versions (itinerary_id, version_number desc);

create index if not exists itinerary_messages_itinerary_id_created_at_idx
  on public.itinerary_messages (itinerary_id, created_at asc);

create index if not exists planner_journals_user_id_updated_at_idx
  on public.planner_journals (user_id, updated_at desc);

create index if not exists saved_places_user_id_created_at_idx
  on public.saved_places (user_id, created_at desc);

create index if not exists trip_feedback_created_at_idx
  on public.trip_feedback (created_at desc);

-- =========================
-- RLS ENABLE
-- =========================

alter table public.user_profiles enable row level security;
alter table public.itineraries enable row level security;
alter table public.itinerary_versions enable row level security;
alter table public.itinerary_messages enable row level security;
alter table public.planner_journals enable row level security;
alter table public.saved_places enable row level security;
alter table public.trip_feedback enable row level security;

-- =========================
-- POLICIES (IDEMPOTENT)
-- =========================

drop policy if exists "Users can view their own profile" on public.user_profiles;
create policy "Users can view their own profile"
  on public.user_profiles
  for select
  using (auth.uid() = id);

drop policy if exists "Users can insert their own profile" on public.user_profiles;
create policy "Users can insert their own profile"
  on public.user_profiles
  for insert
  with check (auth.uid() = id);

drop policy if exists "Users can update their own profile" on public.user_profiles;
create policy "Users can update their own profile"
  on public.user_profiles
  for update
  using (auth.uid() = id)
  with check (auth.uid() = id);

drop policy if exists "Users can manage their own itineraries" on public.itineraries;
create policy "Users can manage their own itineraries"
  on public.itineraries
  for all
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

drop policy if exists "Users can manage versions of their own itineraries" on public.itinerary_versions;
create policy "Users can manage versions of their own itineraries"
  on public.itinerary_versions
  for all
  using (
    exists (
      select 1
      from public.itineraries
      where itineraries.id = itinerary_versions.itinerary_id
        and itineraries.user_id = auth.uid()
    )
  )
  with check (
    exists (
      select 1
      from public.itineraries
      where itineraries.id = itinerary_versions.itinerary_id
        and itineraries.user_id = auth.uid()
    )
  );

drop policy if exists "Users can manage messages of their own itineraries" on public.itinerary_messages;
create policy "Users can manage messages of their own itineraries"
  on public.itinerary_messages
  for all
  using (
    exists (
      select 1
      from public.itineraries
      where itineraries.id = itinerary_messages.itinerary_id
        and itineraries.user_id = auth.uid()
    )
  )
  with check (
    exists (
      select 1
      from public.itineraries
      where itineraries.id = itinerary_messages.itinerary_id
        and itineraries.user_id = auth.uid()
    )
  );

drop policy if exists "Users can manage their own planner journals" on public.planner_journals;
create policy "Users can manage their own planner journals"
  on public.planner_journals
  for all
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

drop policy if exists "Users can manage their own saved places" on public.saved_places;
create policy "Users can manage their own saved places"
  on public.saved_places
  for all
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

drop policy if exists "Anyone can insert trip feedback" on public.trip_feedback;
create policy "Anyone can insert trip feedback"
  on public.trip_feedback
  for insert
  with check (user_id is null or auth.uid() = user_id);

drop policy if exists "Users can view their own trip feedback" on public.trip_feedback;
create policy "Users can view their own trip feedback"
  on public.trip_feedback
  for select
  using (auth.uid() = user_id);
