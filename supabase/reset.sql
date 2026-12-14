-- Clean-slate wipe for previous Wanderlust / Ghumo tables.
-- Run this in the Supabase SQL Editor before re-running supabase/schema.sql
-- when you want to discard old test data.

drop table if exists
  public.saved_places,
  public.planner_journals,
  public.trip_feedback,
  public.itinerary_messages,
  public.itinerary_versions,
  public.itineraries,
  public.user_profiles
cascade;
