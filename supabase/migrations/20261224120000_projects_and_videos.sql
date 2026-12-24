-- Saved projects and finished videos. Each row belongs to one signed-in user.
create table public.projects (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  name text not null check (char_length(name) between 1 and 120),
  data jsonb not null check (jsonb_typeof(data) = 'object' and pg_column_size(data) < 4000000),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index projects_user_updated_idx on public.projects (user_id, updated_at desc);

create table public.videos (
  id uuid primary key,              -- the render job; its files are stored as output/<id>.mp4, .srt and .txt
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  project_id uuid references public.projects (id) on delete set null,
  title text not null check (char_length(title) between 1 and 120),
  format text not null check (format in ('9:16', '1:1', '16:9')),
  seconds numeric(8, 2) not null check (seconds > 0),
  bytes bigint not null check (bytes > 0),
  created_at timestamptz not null default now()
);
create index videos_user_created_idx on public.videos (user_id, created_at desc);
create index videos_project_idx on public.videos (project_id);

create function public.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end $$;
create trigger projects_touch before update on public.projects
  for each row execute function public.touch_updated_at();

alter table public.projects enable row level security;
alter table public.videos enable row level security;

create policy "own projects" on public.projects for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
create policy "read own videos" on public.videos for select to authenticated
  using ((select auth.uid()) = user_id);
create policy "add own videos" on public.videos for insert to authenticated
  with check ((select auth.uid()) = user_id and (project_id is null or exists (
    select 1 from public.projects p where p.id = project_id and p.user_id = (select auth.uid()))));
create policy "delete own videos" on public.videos for delete to authenticated
  using ((select auth.uid()) = user_id);

revoke all on public.projects, public.videos from anon, authenticated;
grant select, insert, update, delete on public.projects to authenticated;
grant select, insert, delete on public.videos to authenticated;
revoke execute on function public.touch_updated_at() from public, anon, authenticated;
