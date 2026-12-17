import { Flex, Spinner } from '@radix-ui/themes';
import { Outlet, type RouteObject } from 'react-router';
import { guestOnly, mfaPending, toHome } from './auth/guards';
import { logoutAction } from './auth/logout';
import { loadSession } from './auth/session';
import { ToastRouteSync } from './components/Toasts';
import { AppLayout, appLayoutLoader } from './pages/AppLayout';
import { AccountMfaPage, accountMfaLoader } from './pages/account/AccountMfaPage';
import { AccountPage, accountAction, accountLoader } from './pages/account/AccountPage';
import { AdminPage, adminAction, adminLoader } from './pages/admin/AdminPage';
import { AuditPage, auditLoader } from './pages/admin/AuditPage';
import { AuthLayout } from './pages/auth/AuthLayout';
import { ForgotPasswordPage, forgotPasswordAction } from './pages/auth/ForgotPasswordPage';
import { InvitationPage, invitationAction } from './pages/auth/InvitationPage';
import { LoginPage, loginAction } from './pages/auth/LoginPage';
import { MfaPage, accountMfaAction, mfaAction, mfaShouldRevalidate } from './pages/auth/MfaPage';
import { RegisterPage, registerAction } from './pages/auth/RegisterPage';
import { SetupPage, setupAction, setupLoader } from './pages/auth/SetupPage';
import { ErrorPage } from './pages/ErrorPage';
import { NotFoundPage } from './pages/NotFoundPage';
import {
  AppointmentsPage,
  appointmentsAction,
  appointmentsLoader,
} from './pages/patient/AppointmentsPage';
import { BookPage, bookAction, bookLoader } from './pages/patient/BookPage';
import { ReschedulePage, rescheduleAction, rescheduleLoader } from './pages/patient/ReschedulePage';
import { StaffPage, staffAction, staffLoader } from './pages/staff/StaffPage';
import {
  StaffResetCodePage,
  staffResetCodeAction,
  staffResetCodeLoader,
} from './pages/staff/StaffResetCodePage';
import {
  StaffAppointmentsPage,
  staffAppointmentsAction,
  staffAppointmentsLoader,
} from './pages/staff/StaffAppointmentsPage';
import { StaffBookPage, staffBookAction, staffBookLoader } from './pages/staff/StaffBookPage';
import {
  StaffReschedulePage,
  staffRescheduleAction,
  staffRescheduleLoader,
} from './pages/staff/StaffReschedulePage';

export const routes: RouteObject[] = [
  {
    id: 'root',
    path: '/',
    loader: () => loadSession(),
    element: (
      <>
        <ToastRouteSync />
        <Outlet />
      </>
    ),
    errorElement: <ErrorPage />,
    hydrateFallbackElement: (
      <Flex justify="center" p="9">
        <Spinner size="3" />
      </Flex>
    ),
    children: [
      // Redirect only; `element: null` says so (React Router 8 warns about a leaf without one).
      { index: true, loader: toHome, element: null },
      {
        element: <AuthLayout />,
        children: [
          { path: 'login', loader: guestOnly, action: loginAction, element: <LoginPage /> },
          {
            path: 'register',
            loader: guestOnly,
            action: registerAction,
            element: <RegisterPage />,
          },
          {
            path: 'forgot-password',
            loader: guestOnly,
            action: forgotPasswordAction,
            element: <ForgotPasswordPage />,
          },
          {
            path: 'mfa',
            loader: mfaPending,
            action: mfaAction,
            shouldRevalidate: mfaShouldRevalidate,
            element: <MfaPage />,
          },
          { path: 'setup', loader: setupLoader, action: setupAction, element: <SetupPage /> },
          {
            path: 'invitation',
            loader: guestOnly,
            action: invitationAction,
            element: <InvitationPage />,
          },
        ],
      },
      // Form target only; a direct visit goes to the start page.
      { path: 'logout', loader: toHome, action: logoutAction },
      {
        id: 'app',
        element: <AppLayout />,
        loader: appLayoutLoader,
        // Settings rarely change: reload them after a form submission or on another page, not
        // when only the query (week, doctor filter) changes.
        shouldRevalidate: ({ currentUrl, nextUrl, formMethod }) =>
          formMethod !== undefined || currentUrl.pathname !== nextUrl.pathname,
        children: [
          {
            path: 'appointments',
            loader: appointmentsLoader,
            action: appointmentsAction,
            element: <AppointmentsPage />,
          },
          {
            path: 'appointments/book',
            loader: bookLoader,
            action: bookAction,
            element: <BookPage />,
          },
          {
            path: 'appointments/:id/reschedule',
            loader: rescheduleLoader,
            action: rescheduleAction,
            element: <ReschedulePage />,
          },
          {
            path: 'staff',
            loader: staffLoader,
            action: staffAction,
            element: <StaffPage />,
          },
          {
            path: 'staff/appointments',
            loader: staffAppointmentsLoader,
            action: staffAppointmentsAction,
            element: <StaffAppointmentsPage />,
          },
          {
            path: 'staff/appointments/book',
            loader: staffBookLoader,
            action: staffBookAction,
            element: <StaffBookPage />,
          },
          {
            path: 'staff/reset-codes',
            loader: staffResetCodeLoader,
            action: staffResetCodeAction,
            element: <StaffResetCodePage />,
          },
          {
            path: 'staff/appointments/:id/reschedule',
            loader: staffRescheduleLoader,
            action: staffRescheduleAction,
            element: <StaffReschedulePage />,
          },
          {
            path: 'account',
            loader: accountLoader,
            action: accountAction,
            element: <AccountPage />,
          },
          {
            path: 'account/mfa',
            loader: accountMfaLoader,
            action: accountMfaAction,
            // Confirming turns MFA on: the loader would redirect before the recovery codes show.
            shouldRevalidate: mfaShouldRevalidate,
            element: <AccountMfaPage />,
          },
          {
            path: 'admin',
            loader: adminLoader,
            action: adminAction,
            element: <AdminPage />,
          },
          { path: 'admin/audit', loader: auditLoader, element: <AuditPage /> },
          { path: '*', element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
