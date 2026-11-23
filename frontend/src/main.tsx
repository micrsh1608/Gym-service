import '@fontsource/be-vietnam-pro/400.css';
import '@fontsource/be-vietnam-pro/500.css';
import '@fontsource/be-vietnam-pro/600.css';
import '@fontsource/be-vietnam-pro/700.css';
import '@fontsource/be-vietnam-pro/800.css';
import './styles.css';
import { CalendarDays, ChevronRight, ClipboardCheck, CreditCard, Dumbbell, LayoutDashboard, LogOut, Menu, Ticket, UserRound, Users, X, type LucideIcon } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import type { Role } from './api';
import { AuthPage, MembersPage, ProfilePage } from './people';
import { AttendancePage, BookingHistoryPage, ClassesPage } from './booking';
import { PaymentsPage, PaymentPage, PlansPage, SubscriptionsPage } from './commerce';
import { Brand } from './components';
import { SessionProvider, useSession } from './session';
import { MemberOverviewPage, OverviewPage } from './overview';

const roleNames: Record<Role, string> = { ADMIN: 'Quản trị viên', STAFF: 'Nhân viên', MEMBER: 'Hội viên' };
const dayFormat = new Intl.DateTimeFormat('vi-VN', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'Asia/Ho_Chi_Minh' });

type NavigationLink = { to: string; text: string; icon: LucideIcon };

function navigationFor(role: Role): NavigationLink[] {
  return [
    ...(role === 'STAFF' ? [] : [{ to: '/overview', text: 'Tổng quan', icon: LayoutDashboard }]),
    { to: '/classes', text: 'Lịch lớp', icon: CalendarDays },
    ...(role === 'STAFF' ? [] : [{ to: '/plans', text: 'Gói tập', icon: Dumbbell }]),
    ...(role === 'MEMBER' ? [
      { to: '/subscriptions', text: 'Gói của tôi', icon: Ticket },
      { to: '/history', text: 'Lịch sử tập', icon: ClipboardCheck },
      { to: '/payments', text: 'Thanh toán', icon: CreditCard },
    ] : [
      { to: '/members', text: 'Hội viên', icon: Users },
      { to: '/attendance', text: 'Check-in', icon: ClipboardCheck },
    ]),
  ];
}

function Navigation({ links, onSelect }: { links: NavigationLink[]; onSelect?: () => void }) {
  return <nav aria-label="Điều hướng chính" className="workspace-navigation">
    {links.map(({ to, text, icon: Icon }) => <NavLink className="workspace-link" key={to} to={to} onClick={onSelect}>
      <Icon size={19} aria-hidden="true" /><span>{text}</span>
    </NavLink>)}
  </nav>;
}

function Layout() {
  const { session, setSession } = useSession();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLElement>(null);

  useEffect(() => { setMenuOpen(false); }, [location.pathname]);

  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  const { user } = session;
  const nav = navigationFor(user.role);
  const currentSection = nav.find(link => location.pathname === link.to || location.pathname.startsWith(`${link.to}/`))?.text ?? 'Hồ sơ';
  const initials = user.display_name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toUpperCase();
  const closeMenu = () => setMenuOpen(false);
  const selectMobilePage = () => {
    closeMenu();
    content.current?.focus({ preventScroll: true });
  };
  const logout = () => setSession(null);

  return <div className="workspace" onKeyDown={event => {
    if (event.key === 'Escape' && menuOpen) {
      closeMenu();
      menuButton.current?.focus();
    }
  }}>
    <aside className="sidebar">
      <NavLink className="brand-link" to="/" aria-label="GymFlow, trang chủ"><Brand /></NavLink>
      <Navigation links={nav} />
      <div className="workspace-account">
        <NavLink className="workspace-link" to="/profile"><UserRound size={19} aria-hidden="true" /><span>Hồ sơ</span></NavLink>
        <button className="workspace-link logout" type="button" onClick={logout}><LogOut size={19} aria-hidden="true" /><span>Đăng xuất</span></button>
      </div>
    </aside>
    <div className="workspace-main">
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink className="mobile-brand brand-link" to="/" aria-label="GymFlow, trang chủ" onClick={closeMenu}><Brand /></NavLink>
          <div className="workspace-breadcrumb"><span>GymFlow</span><ChevronRight size={14} aria-hidden="true" /><strong>{currentSection}</strong></div>
          <div className="topbar-actions">
            {location.pathname !== '/overview' && <span className="workspace-date"><CalendarDays size={17} aria-hidden="true" />{dayFormat.format(new Date())}</span>}
            <NavLink className="identity" to="/profile" aria-label={`Hồ sơ của ${user.display_name}`} onClick={closeMenu}>
              <span className="avatar" aria-hidden="true">{initials}</span>
              <span className="identity-text"><strong>{user.display_name}</strong><small>{roleNames[user.role]}</small></span>
            </NavLink>
            <button className="menu-toggle" type="button" ref={menuButton} aria-expanded={menuOpen} aria-controls="mobile-navigation" onClick={() => setMenuOpen(open => !open)}>
              {menuOpen ? <X size={19} aria-hidden="true" /> : <Menu size={19} aria-hidden="true" />}<span>Menu</span>
            </button>
          </div>
        </div>
        <div className="mobile-navigation" id="mobile-navigation" hidden={!menuOpen}>
          <Navigation links={nav} onSelect={selectMobilePage} />
          <div className="workspace-account">
            <NavLink className="workspace-link" to="/profile" onClick={selectMobilePage}><UserRound size={19} aria-hidden="true" /><span>Hồ sơ</span></NavLink>
            <button className="workspace-link logout" type="button" onClick={logout}><LogOut size={19} aria-hidden="true" /><span>Đăng xuất</span></button>
          </div>
        </div>
      </header>
      <main className="content" ref={content} tabIndex={-1}><Outlet /></main>
    </div>
  </div>;
}

function StartPage() {
  const { session } = useSession();
  return <Navigate to={session?.user.role === 'STAFF' ? '/classes' : '/overview'} replace />;
}

function RoleOverview() {
  const { session } = useSession();
  return session?.user.role === 'ADMIN' ? <OverviewPage /> : <MemberOverviewPage />;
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
      <Route path="/overview" element={<Allow roles={['ADMIN', 'MEMBER']}><RoleOverview /></Allow>} />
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
