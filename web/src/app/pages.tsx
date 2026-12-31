import { lazy } from 'react';
import { Navigate, useLocation } from 'react-router';
import BrowseView from '@/routes/browse/index';
import OutboxView from '@/routes/outbox/index';
import TodayView from '@/routes/today/index';

// Each view is its own chunk. The shell renders at once and shows a skeleton while a view loads.
// Kept apart from routes.tsx so this file exports only components (fast refresh needs that).
// Today, Jobs and Outbox are in the main bundle instead (Knock opens on Today): a view that loads late is shown by React at least 300 ms after its
// skeleton, and its list is only asked for then, so a page load asked for the list 0.3 s after the sidebar.
export const OutboxPage = OutboxView;
export const NeedsYouPage = lazy(() => import('@/routes/needs-you/index'));
export const NoGoPage = lazy(() => import('@/routes/no-go/index'));
export const CompanyPage = lazy(() => import('@/routes/company/index'));
export const DonePage = lazy(() => import('@/routes/done/index'));
export const AppliedPage = lazy(() => import('@/routes/applied/index'));
export const PostsPage = lazy(() => import('@/routes/posts/index'));
export const BrowsePage = BrowseView;
export const TodayPage = TodayView;

/**
 * Element for child paths the parent view reads itself (`/outbox/:touchId`, `/no-go/people`).
 * Renders nothing; giving the child a component keeps React Router from warning about an empty leaf.
 */
export function ParentReads() {
  return null;
}

/** The old `/today` address opens Today at `/`, keeping the query (`?scenario=`). */
export function ToToday() {
  const { search } = useLocation();
  return <Navigate to={{ pathname: '/', search }} replace />;
}

/** The old `/proposals` and unknown paths open the job list, keeping the query (`?scenario=`). */
export function ToJobs() {
  const { search } = useLocation();
  return <Navigate to={{ pathname: '/browse', search }} replace />;
}
