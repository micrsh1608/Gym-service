import { ArrowRight, CalendarDays, ClipboardCheck, Dumbbell, RefreshCw, Ticket, Users } from 'lucide-react';
import { useCallback, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, formatDate, formatTime, localDate, type Attendance, type GymClass, type Page, type Purchase, type User } from './api';
import { Busy, Empty, Notice, useRequest } from './components';
import { useSession } from './session';
import './overview.css';

interface Stats { scheduled_class_count: number; booked_count: number }

const metricNumber = new Intl.NumberFormat('vi-VN');
const calendarDate = new Intl.DateTimeFormat('vi-VN', {
  weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'Asia/Ho_Chi_Minh',
});
const dayInMilliseconds = 86_400_000;

function OverviewHero({ title, children, action }: { title: string; children: ReactNode; action: string }) {
  const now = new Date();
  return <header className="overview-hero">
    <div className="overview-hero-content">
      <time dateTime={localDate(now)} className="overview-date"><CalendarDays size={16} aria-hidden="true" />{calendarDate.format(now)}</time>
      <h1>{title}</h1>
      <p>{children}</p>
      <Link className="overview-hero-action" to="/classes">{action}<ArrowRight size={18} aria-hidden="true" /></Link>
    </div>
  </header>;
}

function LoadIssue({ error, reload }: { error: string; reload: () => void }) {
  return <div className="overview-load-issue">
    <Notice message={error} />
    <button type="button" className="button secondary" onClick={reload}><RefreshCw size={16} aria-hidden="true" /> Tải lại</button>
  </div>;
}

function useUpcomingClasses(token: string) {
  const load = useCallback(async () => {
    const from = encodeURIComponent(new Date().toISOString());
    const result = await api<Page<GymClass>>(`/api/classes?from=${from}&limit=4`, {}, token);
    return result.items;
  }, [token]);
  return useRequest(load);
}

function ClassSchedule({ token, admin = false }: { token: string; admin?: boolean }) {
  const { data, error, reload } = useUpcomingClasses(token);
  return <section className="overview-card overview-schedule" aria-labelledby="overview-class-heading">
    <header className="overview-card-header">
      <h2 id="overview-class-heading">Lớp sắp tới</h2>
      <Link className="overview-text-link" to="/classes">Xem lịch lớp <ArrowRight size={16} aria-hidden="true" /></Link>
    </header>
    {error && <LoadIssue error={error} reload={reload} />}
    {!data && !error && <Busy />}
    {data && (data.length ? <ul className="overview-class-list">
      {data.map(item => {
        const [, month, day] = localDate(item.starts_at).split('-');
        const available = Math.max(0, item.capacity - item.booked_count);
        return <li className="overview-class-row" key={item.id}>
          <time dateTime={item.starts_at} className="overview-class-date">
            <strong>{Number(day)}</strong><span>Tháng {Number(month)}</span>
          </time>
          <div className="overview-class-name">
            <h3>{item.name}</h3>
            <p>{formatTime(item.starts_at)}–{formatTime(item.ends_at)} <span aria-hidden="true">·</span> {item.instructor}</p>
          </div>
          <span className={`overview-capacity${available ? '' : ' is-full'}`}>
            {admin ? `${item.booked_count}/${item.capacity} đã đặt` : available ? `Còn ${available} chỗ` : 'Hết chỗ'}
          </span>
        </li>;
      })}
    </ul> : <Empty>Chưa có lớp sắp tới.</Empty>)}
  </section>;
}

export function OverviewPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const load = useCallback(async () => {
    const now = new Date();
    const from = encodeURIComponent(now.toISOString());
    const [members, stats, checkIns] = await Promise.all([
      api<Page<User>>('/api/members?limit=1', {}, token),
      api<Stats>(`/api/classes/stats?from=${from}`, {}, token),
      api<Page<Attendance>>(`/api/attendance?date=${localDate(now)}&limit=1`, {}, token),
    ]);
    return { members: members.total, checkIns: checkIns.total, ...stats };
  }, [token]);
  const { data, error, reload } = useRequest(load);

  const metrics = data ? [
    { label: 'Tổng hội viên', value: data.members, icon: Users },
    { label: 'Lớp sắp tới', value: data.scheduled_class_count, icon: CalendarDays },
    { label: 'Chỗ đã đặt ở lớp sắp tới', value: data.booked_count, icon: Ticket },
    { label: 'Check-in hôm nay', value: data.checkIns, icon: ClipboardCheck },
  ] : [];

  return <div className="overview">
    <OverviewHero title="Tổng quan phòng tập" action="Quản lý lịch lớp">Hội viên, lịch lớp và lượt check-in trong ngày.</OverviewHero>
    {error && <LoadIssue error={error} reload={reload} />}
    {!data && !error && <Busy />}
    {data && <dl className="overview-metrics" aria-label="Chỉ số vận hành">
      {metrics.map(({ label, value, icon: Icon }) => <div className="overview-card overview-metric" key={label}>
        <dt><span className="overview-icon"><Icon size={21} aria-hidden="true" /></span><span>{label}</span></dt>
        <dd>{metricNumber.format(value)}</dd>
      </div>)}
    </dl>}
    <ClassSchedule token={token} admin />
  </div>;
}

const purchasePriority: Record<Purchase['status'], number> = { ACTIVE: 0, SCHEDULED: 1, PENDING_PAYMENT: 2, EXPIRED: 3 };

async function loadCurrentPurchase(token: string) {
  let offset = 0;
  let nextPurchase: Purchase | null = null;
  while (true) {
    const page = await api<Page<Purchase>>(`/api/subscriptions/me?limit=100&offset=${offset}`, {}, token);
    for (const purchase of page.items) {
      if (purchase.status === 'ACTIVE') return purchase;
      if (!nextPurchase || purchasePriority[purchase.status] < purchasePriority[nextPurchase.status]) {
        nextPurchase = purchase;
      } else if (purchase.status === 'SCHEDULED' && nextPurchase.status === 'SCHEDULED'
        && purchase.starts_at && nextPurchase.starts_at && purchase.starts_at < nextPurchase.starts_at) {
        nextPurchase = purchase;
      }
    }
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) return nextPurchase;
  }
}

function PurchaseSummary({ purchase }: { purchase: Purchase }) {
  const statusLabel = {
    ACTIVE: 'Còn hiệu lực', SCHEDULED: 'Đã lên lịch', PENDING_PAYMENT: 'Chưa kích hoạt', EXPIRED: 'Đã hết hạn',
  }[purchase.status];
  const date = purchase.ends_at ? formatDate(purchase.ends_at) : null;
  const pending = purchase.status === 'PENDING_PAYMENT';
  const expired = purchase.status === 'EXPIRED';
  const now = Date.now();
  const start = purchase.starts_at ? Date.parse(purchase.starts_at) : null;
  const end = purchase.ends_at ? Date.parse(purchase.ends_at) : null;

  return <div className="overview-plan-content">
    <span className={`overview-plan-status${purchase.status === 'ACTIVE' ? ' is-active' : ''}`}>{statusLabel}</span>
    <h3>{purchase.plan_name}</h3>
    {purchase.status === 'SCHEDULED' && purchase.starts_at && <p>Bắt đầu {formatDate(purchase.starts_at)}</p>}
    {(purchase.status === 'ACTIVE' || expired) && date && <p>{expired ? 'Hết hạn' : 'Hiệu lực đến'} {date}</p>}
    {pending && <p>Xem trạng thái thanh toán và kích hoạt.</p>}
    {purchase.status === 'ACTIVE' && start !== null && end !== null && end > start && <div className="overview-plan-progress">
      <progress aria-label="Thời gian đã sử dụng của gói" max={end - start} value={Math.max(0, Math.min(now - start, end - start))} />
      <span>{end - now < dayInMilliseconds ? 'Còn dưới 1 ngày' : `Còn ${Math.ceil((end - now) / dayInMilliseconds)} ngày`}</span>
    </div>}
    <Link className="overview-text-link" to={pending ? '/payments' : expired ? '/plans' : '/subscriptions'}>
      {pending ? 'Xem thanh toán' : expired ? 'Xem gói tập' : 'Xem lịch sử gói'} <ArrowRight size={16} aria-hidden="true" />
    </Link>
  </div>;
}

function MemberPlan({ token }: { token: string }) {
  const load = useCallback(() => loadCurrentPurchase(token), [token]);
  const { data, error, reload } = useRequest(load);
  return <section className="overview-card overview-plan" aria-labelledby="overview-plan-heading">
    <header className="overview-card-header">
      <span className="overview-icon"><Dumbbell size={21} aria-hidden="true" /></span>
      <h2 id="overview-plan-heading">Gói của tôi</h2>
    </header>
    {error && <LoadIssue error={error} reload={reload} />}
    {data === undefined && !error && <Busy />}
    {data === null && <div className="overview-plan-content">
      <h3>Bạn chưa có gói tập</h3>
      <p>Chọn gói để bắt đầu đặt lớp và check-in.</p>
      <Link className="overview-text-link" to="/plans">Xem gói tập <ArrowRight size={16} aria-hidden="true" /></Link>
    </div>}
    {data && <PurchaseSummary purchase={data} />}
  </section>;
}

export function MemberOverviewPage() {
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const name = user.display_name.trim();
  return <div className="overview">
    <OverviewHero title={name ? `Chào ${name}` : 'Tổng quan hội viên'} action="Xem lịch lớp">Lên lịch buổi tập tiếp theo và theo dõi gói của bạn.</OverviewHero>
    <div className="overview-member-layout">
      <ClassSchedule token={token} />
      <div className="overview-member-side">
        <MemberPlan token={token} />
        <Link className="overview-card overview-history" to="/history/bookings">
          <span className="overview-icon"><ClipboardCheck size={21} aria-hidden="true" /></span>
          <span><strong>Lịch sử tập</strong><small>Lớp đã đặt và lượt check-in</small></span>
          <ArrowRight size={18} aria-hidden="true" />
        </Link>
      </div>
    </div>
  </div>;
}
