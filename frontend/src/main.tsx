import '@fontsource/be-vietnam-pro/400.css';
import '@fontsource/be-vietnam-pro/500.css';
import '@fontsource/be-vietnam-pro/600.css';
import '@fontsource/be-vietnam-pro/700.css';
import '@fontsource/be-vietnam-pro/800.css';
import './styles.css';
import { CalendarDays, ClipboardCheck, CreditCard, Dumbbell, LayoutDashboard, LogOut, Ticket, UserCircle, Users } from 'lucide-react';
import type { ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import type { Role } from './api';
import { AuthPage, MembersPage, ProfilePage } from './people';
import { AttendancePage, BookingHistoryPage, ClassesPage } from './booking';
import { PaymentsPage, PaymentPage, PlansPage, SubscriptionsPage } from './commerce';
import { Brand } from './components';
import { SessionProvider, useSession } from './session';
import { OverviewPage } from './overview';

const roleNames: Record<Role, string> = { ADMIN: 'Quản trị viên', STAFF: 'Nhân viên', MEMBER: 'Hội viên' };

function Layout() {
  const { session, setSession } = useSession();
  const location = useLocation();
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  const { user } = session;
  const nav = [
    ...(user.role === 'ADMIN' ? [{ to: '/overview', text: 'Tổng quan', icon: LayoutDashboard }] : []),
    { to: '/classes', text: 'Lịch lớp', icon: CalendarDays },
    ...(user.role === 'STAFF' ? [] : [{ to: '/plans', text: 'Gói tập', icon: Dumbbell }]),
    ...(user.role === 'MEMBER' ? [
      { to: '/subscriptions', text: 'Gói của tôi', icon: Ticket },
      { to: '/payments', text: 'Thanh toán', icon: CreditCard },
    ] : [
      { to: '/members', text: 'Hội viên', icon: Users },
    ]),
    { to: user.role === 'MEMBER' ? '/history' : '/attendance', text: user.role === 'MEMBER' ? 'Lịch sử tập' : 'Check-in', icon: ClipboardCheck },
    { to: '/profile', text: 'Hồ sơ', icon: UserCircle },
  ];
  const initials = user.display_name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toUpperCase();
  return <div className="workspace">
    <aside className="sidebar">
      <NavLink className="brand-link" to="/" aria-label="GymFlow"><Brand /></NavLink>
      <nav aria-label="Điều hướng chính">{nav.map(({ to, text, icon: Icon }) => <NavLink key={to} to={to}><Icon size={20} /><span>{text}</span></NavLink>)}</nav>
      <button className="logout" onClick={() => setSession(null)}><LogOut size={20} /><span>Đăng xuất</span></button>
    </aside>
    <div className="workspace-main">
      <div className="topbar"><span>Phòng tập GymFlow</span><div className="identity"><span className="avatar">{initials}</span><div><strong>{user.display_name}</strong><small>{roleNames[user.role]}</small></div></div></div>
      <main className="content"><Outlet /></main>
    </div>
  </div>;
}

function StartPage() {
  const { session } = useSession();
  return <Navigate to={session?.user.role === 'ADMIN' ? '/overview' : '/classes'} replace />;
}

function Allow({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { session } = useSession();
  return session && roles.includes(session.user.role) ? children : <Navigate replace to="/classes" />;
}

createRoot(document.getElementById('root')!).render(
  <BrowserRouter><SessionProvider><Routes>
    <Route path="/login" element={<AuthPage />} />
    <Route path="/register" element={<AuthPage register />} />
    <Route element={<Layout />}>
      <Route index element={<StartPage />} />
      <Route path="/classes" element={<ClassesPage />} />
      <Route path="/attendance" element={<AttendancePage />} />
      <Route path="/history" element={<Allow roles={['MEMBER']}><AttendancePage /></Allow>} />
      <Route path="/history/bookings" element={<Allow roles={['MEMBER']}><BookingHistoryPage /></Allow>} />
      <Route path="/profile" element={<ProfilePage />} />
      <Route path="/overview" element={<Allow roles={['ADMIN']}><OverviewPage /></Allow>} />
      <Route path="/plans" element={<Allow roles={['MEMBER', 'ADMIN']}><PlansPage /></Allow>} />
      <Route path="/subscriptions" element={<Allow roles={['MEMBER']}><SubscriptionsPage /></Allow>} />
      <Route path="/members" element={<Allow roles={['STAFF', 'ADMIN']}><MembersPage /></Allow>} />
      <Route path="/payments" element={<Allow roles={['MEMBER']}><PaymentsPage /></Allow>} />
      <Route path="/payments/:id/checkout" element={<Allow roles={['MEMBER']}><PaymentPage key="checkout" mode="checkout" /></Allow>} />
      <Route path="/payments/:id/mock" element={<Allow roles={['MEMBER']}><PaymentPage key="mock" mode="mock" /></Allow>} />
      <Route path="/payments/:id/result" element={<Allow roles={['MEMBER']}><PaymentPage key="result" mode="result" /></Allow>} />
      <Route path="*" element={<Navigate replace to="/classes" />} />
    </Route>
  </Routes></SessionProvider></BrowserRouter>,
);
