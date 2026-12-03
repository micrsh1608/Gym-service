import '@fontsource/be-vietnam-pro/400.css';
import '@fontsource/be-vietnam-pro/500.css';
import '@fontsource/be-vietnam-pro/600.css';
import '@fontsource/be-vietnam-pro/700.css';
import '@fontsource/be-vietnam-pro/800.css';
import './styles.css';
import { Banknote, Bell, Building2, CalendarDays, ChartNoAxesCombined, ChevronRight, ClipboardCheck, CreditCard, Dumbbell, FileText, LayoutDashboard, LogOut, Menu, Monitor, QrCode, RefreshCw, ShieldCheck, Ticket, UserRound, Users, WifiOff, X, type LucideIcon } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import type { Role } from './api';
import { AuthPage, ChangePasswordPage, ForgotPasswordPage, MemberDetailPage, MembersPage, ProfilePage, ResetPasswordPage, VerifyEmailPage } from './people';
import { AttendancePage, BookingHistoryPage, ClassRosterPage, ClassesPage } from './booking';
import { PaymentsPage, PaymentPage, PlansPage, SubscriptionsPage } from './commerce';
import { Brand, Busy, Heading } from './components';
import { NotificationBell, NotificationsPage } from './notifications';
import { PolicyPage } from './policies';
import { initPwa, usePwaStatus } from './pwa';
import { SessionProvider, useSession } from './session';
import { MemberOverviewPage, OverviewPage } from './overview';
import { CashierPage } from './cashier';
import { FinanceDetailPage, FinancePage } from './finance';
import { KioskDevicesPage, KioskTerminalPage } from './kiosk';
import { MemberPassPage } from './pass';
import { RoomsPage } from './rooms';
import { TrainerDetailPage, TrainersPage } from './trainers';
import './motion.css';

const roleNames: Record<Role, string> = { ADMIN: 'Quản trị viên', STAFF: 'Nhân viên', MEMBER: 'Hội viên' };
const dayFormat = new Intl.DateTimeFormat('vi-VN', { weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'Asia/Ho_Chi_Minh' });

type NavigationLink = { to: string; text: string; icon: LucideIcon };

function navigationFor(role: Role): NavigationLink[] {
  return [
    ...(role === 'STAFF' ? [] : [{ to: '/overview', text: 'Tổng quan', icon: LayoutDashboard }]),
    { to: '/classes', text: 'Lịch lớp', icon: CalendarDays },
    ...(role === 'MEMBER' ? [] : [{ to: '/rooms', text: 'Phòng tập', icon: Building2 }]),
    { to: '/trainers', text: 'Huấn luyện viên', icon: UserRound },
    { to: '/plans', text: 'Gói tập', icon: Dumbbell },
    ...(role === 'MEMBER' ? [
      { to: '/pass', text: 'Thẻ hội viên', icon: QrCode },
      { to: '/notifications', text: 'Thông báo', icon: Bell },
      { to: '/subscriptions', text: 'Gói của tôi', icon: Ticket },
      { to: '/history', text: 'Lịch sử tập', icon: ClipboardCheck },
      { to: '/payments', text: 'Thanh toán', icon: CreditCard },
    ] : [
      { to: '/members', text: 'Hội viên', icon: Users },
      ...(role === 'ADMIN' ? [{ to: '/staff', text: 'Nhân viên', icon: ShieldCheck }] : []),
      { to: '/cashier', text: 'Thu ngân', icon: Banknote },
      ...(role === 'ADMIN' ? [{ to: '/finance', text: 'Tài chính', icon: ChartNoAxesCombined }] : []),
      { to: '/attendance', text: 'Ra vào phòng tập', icon: ClipboardCheck },
      ...(role === 'ADMIN' ? [{ to: '/kiosk/devices', text: 'Thiết bị Kiosk', icon: Monitor }] : []),
    ]),
    { to: '/policy', text: 'Chính sách', icon: FileText },
  ];
}

function Navigation({ links, onSelect }: { links: NavigationLink[]; onSelect?: () => void }) {
  return <nav aria-label="Điều hướng chính" className="workspace-navigation">
    {links.map(({ to, text, icon: Icon }) => <NavLink className="workspace-link" key={to} to={to} onClick={onSelect}>
      <Icon size={19} aria-hidden="true" /><span>{text}</span>
    </NavLink>)}
  </nav>;
}

function Layout({ children }: { children?: ReactNode } = {}) {
  const { session, ready, logout } = useSession();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const loggingOut = useRef(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLElement>(null);

  useEffect(() => { setMenuOpen(false); }, [location.pathname]);

  if (!ready) return <main className="content"><Busy /></main>;
  if (!session) return <Navigate to="/login" replace state={loggingOut.current ? null : { from: location.pathname }} />;
  if (session.user.must_change_password) return <Navigate to="/change-password" replace />;
  const { user } = session;
  const nav = navigationFor(user.role);
  const currentSection = nav.find(link => location.pathname === link.to || location.pathname.startsWith(`${link.to}/`))?.text ?? 'Hồ sơ';
  const initials = user.display_name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toUpperCase();
  const closeMenu = () => setMenuOpen(false);
  const selectMobilePage = () => {
    closeMenu();
    content.current?.focus({ preventScroll: true });
  };
  const handleLogout = () => {
    loggingOut.current = true;
    void logout();
  };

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
        <button className="workspace-link logout" type="button" onClick={handleLogout}><LogOut size={19} aria-hidden="true" /><span>Đăng xuất</span></button>
      </div>
    </aside>
    <div className="workspace-main">
      <header className="topbar">
        <div className="topbar-inner">
          <NavLink className="mobile-brand brand-link" to="/" aria-label="GymFlow, trang chủ" onClick={closeMenu}><Brand /></NavLink>
          <div className="workspace-breadcrumb"><span>GymFlow</span><ChevronRight size={14} aria-hidden="true" /><strong>{currentSection}</strong></div>
          <div className="topbar-actions">
            {location.pathname !== '/overview' && <span className="workspace-date"><CalendarDays size={17} aria-hidden="true" />{dayFormat.format(new Date())}</span>}
            {user.role === 'MEMBER' && <NotificationBell onNavigate={closeMenu} />}
            <NavLink className="identity" to="/profile" aria-label={`Hồ sơ của ${user.display_name}`} onClick={closeMenu}>
              <span className="avatar" aria-hidden="true">{initials}</span>
              <span className="identity-text"><strong>{user.display_name}</strong><small>{roleNames[user.role]}</small></span>
            </NavLink>
            <button className="menu-toggle" type="button" ref={menuButton} aria-expanded={menuOpen} aria-controls="mobile-navigation" onClick={() => setMenuOpen(open => !open)}>
              {menuOpen ? <X size={19} aria-hidden="true" /> : <Menu size={19} aria-hidden="true" />}<span>Menu</span>
            </button>
          </div>
        </div>
        <div className="mobile-navigation" id="mobile-navigation" data-open={menuOpen} inert={!menuOpen} aria-hidden={!menuOpen}>
          <div className="mobile-navigation-clip">
            <div className="mobile-navigation-inner">
              <Navigation links={nav} onSelect={selectMobilePage} />
              <div className="workspace-account">
                <NavLink className="workspace-link" to="/profile" onClick={selectMobilePage}><UserRound size={19} aria-hidden="true" /><span>Hồ sơ</span></NavLink>
                <button className="workspace-link logout" type="button" onClick={handleLogout}><LogOut size={19} aria-hidden="true" /><span>Đăng xuất</span></button>
              </div>
            </div>
          </div>
        </div>
      </header>
      <main className="content" ref={content} tabIndex={-1}>{children ?? <Outlet />}</main>
    </div>
  </div>;
}

function PolicyRoute() {
  const { session, ready } = useSession();
  if (!ready) return <main className="content"><Busy /></main>;
  return session && !session.user.must_change_password ? <Layout><PolicyPage /></Layout> : <PolicyPage />;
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
  return session && roles.includes(session.user.role) ? children : <>
    <Heading title="Bạn không có quyền truy cập trang này" />
    <Link className="button secondary" to="/">Về trang chính</Link>
  </>;
}

function PwaStatusBanners() {
  const { online, updateAvailable, applyUpdate } = usePwaStatus();
  if (online && !updateAvailable) return null;
  return (
    <div className="pwa-banner-stack" aria-live="polite">
      {!online && (
        <div className="pwa-banner pwa-banner-offline" role="alert">
          <WifiOff size={17} aria-hidden="true" />
          <span>Bạn đang ngoại tuyến. Các thao tác thay đổi dữ liệu (đặt lớp, thanh toán, quét Kiosk) đã tạm khóa cho tới khi có mạng trở lại.</span>
        </div>
      )}
      {updateAvailable && (
        <div className="pwa-banner pwa-banner-update" role="status">
          <RefreshCw size={17} aria-hidden="true" />
          <span>Đã có phiên bản GymFlow mới.</span>
          <button type="button" className="button primary small" onClick={applyUpdate}>Cập nhật ngay</button>
        </div>
      )}
    </div>
  );
}

initPwa();

createRoot(document.getElementById('root')!).render(
  <BrowserRouter><SessionProvider><PwaStatusBanners /><Routes>
    <Route path="/login" element={<AuthPage />} />
    <Route path="/register" element={<AuthPage register />} />
    <Route path="/verify-email" element={<VerifyEmailPage />} />
    <Route path="/forgot-password" element={<ForgotPasswordPage />} />
    <Route path="/reset-password" element={<ResetPasswordPage />} />
    <Route path="/change-password" element={<ChangePasswordPage />} />
    <Route path="/policy" element={<PolicyRoute />} />
    <Route path="/kiosk/gym" element={<KioskTerminalPage mode="GYM" />} />
    <Route path="/kiosk/class" element={<KioskTerminalPage mode="CLASS" />} />
    <Route element={<Layout />}>
      <Route index element={<StartPage />} />
      <Route path="/pass" element={<Allow roles={['MEMBER']}><MemberPassPage /></Allow>} />
      <Route path="/notifications" element={<Allow roles={['MEMBER', 'STAFF', 'ADMIN']}><NotificationsPage /></Allow>} />
      <Route path="/kiosk/devices" element={<Allow roles={['ADMIN']}><KioskDevicesPage /></Allow>} />
      <Route path="/classes" element={<ClassesPage />} />
      <Route path="/classes/:id/roster" element={<Allow roles={['STAFF', 'ADMIN']}><ClassRosterPage /></Allow>} />
      <Route path="/rooms" element={<Allow roles={['STAFF', 'ADMIN']}><RoomsPage /></Allow>} />
      <Route path="/trainers" element={<TrainersPage />} />
      <Route path="/trainers/:id" element={<TrainerDetailPage />} />
      <Route path="/attendance" element={<Allow roles={['STAFF', 'ADMIN']}><AttendancePage /></Allow>} />
      <Route path="/history" element={<Allow roles={['MEMBER']}><AttendancePage /></Allow>} />
      <Route path="/history/bookings" element={<Allow roles={['MEMBER']}><BookingHistoryPage /></Allow>} />
      <Route path="/profile" element={<ProfilePage />} />
      <Route path="/overview" element={<Allow roles={['ADMIN', 'MEMBER']}><RoleOverview /></Allow>} />
      <Route path="/plans" element={<PlansPage />} />
      <Route path="/subscriptions" element={<Allow roles={['MEMBER']}><SubscriptionsPage /></Allow>} />
      <Route path="/members" element={<Allow roles={['STAFF', 'ADMIN']}><MembersPage /></Allow>} />
      <Route path="/members/:id" element={<Allow roles={['STAFF', 'ADMIN']}><MemberDetailPage key="member-details" /></Allow>} />
      <Route path="/staff" element={<Allow roles={['ADMIN']}><MembersPage key="staff" staff /></Allow>} />
      <Route path="/cashier" element={<Allow roles={['STAFF', 'ADMIN']}><CashierPage /></Allow>} />
      <Route path="/finance" element={<Allow roles={['ADMIN']}><FinancePage /></Allow>} />
      <Route path="/finance/:id" element={<Allow roles={['ADMIN']}><FinanceDetailPage /></Allow>} />
      <Route path="/payments" element={<Allow roles={['MEMBER']}><PaymentsPage /></Allow>} />
      <Route path="/payments/:id/checkout" element={<Allow roles={['MEMBER']}><PaymentPage key="checkout" mode="checkout" /></Allow>} />
      <Route path="/payments/:id/mock" element={<Allow roles={['MEMBER']}><PaymentPage key="mock" mode="mock" /></Allow>} />
      <Route path="/payments/:id/result" element={<Allow roles={['MEMBER']}><PaymentPage key="result" mode="result" /></Allow>} />
      <Route path="*" element={<Navigate replace to="/classes" />} />
    </Route>
  </Routes></SessionProvider></BrowserRouter>,
);
