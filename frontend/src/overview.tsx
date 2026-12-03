import { AlertTriangle, ArrowRight, Banknote, Bell, CalendarDays, ClipboardCheck, Dumbbell, FileText, QrCode, RefreshCw, Ticket, Users, type LucideIcon } from 'lucide-react';
import { useCallback, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, formatDate, formatMoney, formatTime, localDate, type Attendance, type FinanceStats, type FulfillmentReviewItem, type GymClass, type MemberBookingQuota, type Page, type Purchase } from './api';
import { Busy, Empty, Notice, useRequest } from './components';
import { useSession } from './session';
import './overview.css';

interface Stats { scheduled_class_count: number; booked_count: number }
interface MemberStats { total_members: number; active_members: number; scheduled_members: number; expiring_members: number; expiring_within_days: number }
interface Metric { label: string; value: number; icon: LucideIcon; money?: boolean }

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
        const available = item.seats_remaining ?? Math.max(0, item.capacity - item.booked_count - (item.held_count ?? 0));
        return <li className="overview-class-row" key={item.id}>
          <time dateTime={item.starts_at} className="overview-class-date">
            <strong>{Number(day)}</strong><span>Tháng {Number(month)}</span>
          </time>
          <div className="overview-class-name">
            <h3>{item.name}</h3>
            <p>{formatTime(item.starts_at)}–{formatTime(item.ends_at)} <span aria-hidden="true">·</span> {item.instructor}{item.room_name ? ` · ${item.room_name}` : ''}</p>
          </div>
          <span className={`overview-capacity${available ? '' : ' is-full'}`}>
            {admin ? `${item.booked_count}/${item.capacity} đã đặt`
              : item.my_waitlist_state === 'OFFERED' ? 'Đang giữ chỗ'
                : item.my_waitlist_state === 'WAITING' ? `Chờ #${item.my_waitlist_position ?? ''}`
                  : available ? `Còn ${available} chỗ` : 'Hết chỗ · Chờ'}
          </span>
        </li>;
      })}
    </ul> : <Empty>Chưa có lớp sắp tới.</Empty>)}
  </section>;
}

export function OverviewPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const loadOps = useCallback(async () => {
    const now = new Date();
    const from = encodeURIComponent(now.toISOString());
    const [stats, checkIns, opened, staleOpened, reviewClasses, reviewAddons] = await Promise.all([
      api<Stats>(`/api/classes/stats?from=${from}`, {}, token),
      api<Page<Attendance>>(`/api/attendance?date=${localDate(now)}&limit=1`, {}, token),
      api<Page<Attendance>>('/api/attendance/open?limit=1', {}, token),
      api<Page<Attendance>>('/api/attendance/open?stale_only=true&limit=1', {}, token),
      api<Page<GymClass>>('/api/classes/review-queue?limit=1', {}, token).catch(() => ({ total: 0 })),
      api<Page<FulfillmentReviewItem>>('/api/subscriptions/review-queue?status=REQUIRES_REVIEW&limit=1', {}, token).catch(() => ({ total: 0 })),
    ]);
    return {
      checkIns: checkIns.total,
      opened: opened.total,
      stale: staleOpened.total,
      reviewClasses: reviewClasses.total,
      reviewAddons: reviewAddons.total,
      ...stats,
    };
  }, [token]);
  const loadMembers = useCallback(() => api<MemberStats>('/api/members/stats', {}, token), [token]);
  const loadFinance = useCallback(() => api<FinanceStats>('/api/payments/admin/stats', {}, token), [token]);
  const ops = useRequest(loadOps);
  const members = useRequest(loadMembers);
  const finance = useRequest(loadFinance);

  const opsCards = ops.data && [
    { label: 'Lớp sắp tới', value: ops.data.scheduled_class_count, icon: CalendarDays },
    { label: 'Chỗ đã đặt ở lớp sắp tới', value: ops.data.booked_count, icon: Ticket },
    { label: 'Check-in hôm nay', value: ops.data.checkIns, icon: ClipboardCheck },
    { label: 'Đang mở phiên (ước tính)', value: ops.data.opened, icon: Users },
  ];
  const memberCards = members.data && [
    { label: 'Tổng hội viên', value: members.data.total_members, icon: Users },
    { label: 'Đang có gói hiệu lực', value: members.data.active_members, icon: Dumbbell },
    { label: 'Đã lên lịch gói mới', value: members.data.scheduled_members, icon: CalendarDays },
    { label: `Hết hạn trong ${members.data.expiring_within_days} ngày`, value: members.data.expiring_members, icon: Ticket },
  ];
  const backlog = finance.data ? (finance.data.review_backlog_count ?? finance.data.review_count) : 0;
  const financeCards = finance.data && [
    { label: 'Tiền mặt hôm nay', value: finance.data.cash_paid_amount_vnd, icon: Banknote, money: true },
    { label: 'SePay VietQR (Test)', value: finance.data.sepay_test_paid_amount_vnd ?? 0, icon: Banknote, money: true },
    { label: 'VNPay lịch sử / Mock', value: finance.data.vnpay_sandbox_paid_amount_vnd + finance.data.mock_paid_amount_vnd, icon: Banknote, money: true },
    { label: 'Backlog đối soát (toàn thời gian)', value: backlog, icon: AlertTriangle },
  ];

  return <div className="overview">
    <OverviewHero title="Tổng quan phòng tập" action="Quản lý lịch lớp">Hội viên, lịch lớp và lượt check-in trong ngày.</OverviewHero>
    {ops.data && ops.data.stale > 0 && <section className="panel operations-card">
      <div className="schedule-results-heading">
        <div>
          <strong>Có {ops.data.stale} phiên tập mở quá hạn (quên check-out)</strong>
          <p className="muted" style={{ margin: '0.25rem 0 0' }}>Nhân viên hoặc quản trị viên có thể kiểm tra và đóng bất thường kèm lý do.</p>
        </div>
        <Link className="button secondary small" to="/attendance">Kiểm tra ra vào <ArrowRight size={15} aria-hidden="true" /></Link>
      </div>
    </section>}
    {ops.data && ops.data.reviewClasses > 0 && <section className="panel operations-card" style={{ borderLeft: '4px solid #b45309' }}>
      <div className="schedule-results-heading">
        <div>
          <strong>Có {ops.data.reviewClasses} lớp học đang chờ rà soát điểm danh</strong>
          <p className="muted" style={{ margin: '0.25rem 0 0' }}>Hệ thống tự động tạm dừng tính vi phạm vắng mặt do có sự cố hoặc chưa có ai điểm danh.</p>
        </div>
        <Link className="button secondary small" to="/classes">Mở Lịch lớp <ArrowRight size={15} aria-hidden="true" /></Link>
      </div>
    </section>}
    {ops.data && ops.data.reviewAddons > 0 && <section className="panel operations-card" style={{ borderLeft: '4px solid #b45309' }}>
      <div className="schedule-results-heading">
        <div>
          <strong>Có {ops.data.reviewAddons} giao dịch add-on cần xử lý ngoại lệ</strong>
          <p className="muted" style={{ margin: '0.25rem 0 0' }}>Hội viên đã thanh toán nhưng gói gốc hết hạn trước khi kích hoạt add-on.</p>
        </div>
        <Link className="button secondary small" to="/finance">Mở Tài chính <ArrowRight size={15} aria-hidden="true" /></Link>
      </div>
    </section>}
    {finance.data && backlog > 0 && <section className="panel operations-card">
      <div className="schedule-results-heading">
        <div>
          <strong>Có {backlog} đơn thanh toán cần đối soát (toàn thời gian)</strong>
          <p className="muted" style={{ margin: '0.25rem 0 0' }}>Mở trang Tài chính để đối soát SePay API v2 / VNPay QueryDR hoặc ghi nhận xử lý ngoại lệ.</p>
        </div>
        <Link className="button secondary small" to="/finance">Mở Tài chính <ArrowRight size={15} aria-hidden="true" /></Link>
      </div>
    </section>}
    <MetricSection title="Vận hành phòng tập" metrics={opsCards} error={ops.error} reload={ops.reload} />
    <MetricSection title="Hội viên và gói đang dùng" metrics={memberCards} error={members.error} reload={members.reload} />
    <MetricSection title="Thanh toán hôm nay & đối soát" metrics={financeCards} error={finance.error} reload={finance.reload} />
    <ClassSchedule token={token} admin />
  </div>;
}

function MetricSection({ title, metrics, error, reload }: { title: string; metrics?: Metric[]; error: string; reload: () => void }) {
  return <section className="overview-metric-section" aria-label={title}>
    <h2>{title}</h2>
    {error && <LoadIssue error={error} reload={reload} />}
    {!metrics && !error && <Busy />}
    {metrics && <dl className="overview-metrics">{metrics.map(({ label, value, icon: Icon, money }) => <div className="overview-card overview-metric" key={label}>
      <dt><span className="overview-icon"><Icon size={21} aria-hidden="true" /></span><span>{label}</span></dt>
      <dd className={money ? 'overview-money' : undefined}>{money ? formatMoney(value) : metricNumber.format(value)}</dd>
    </div>)}</dl>}
  </section>;
}

const purchasePriority: Record<Purchase['status'], number> = {
  ACTIVE: 0, SCHEDULED: 1, REQUIRES_REVIEW: 2, PENDING_PAYMENT: 2, RESOLVED: 3, EXPIRED: 3, PAYMENT_FAILED: 4, CANCELLED: 4,
};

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
  const statusLabel: Record<Purchase['status'], string> = {
    ACTIVE: 'Còn hiệu lực', SCHEDULED: 'Đã lên lịch', PENDING_PAYMENT: 'Chưa kích hoạt', EXPIRED: 'Đã hết hạn',
    PAYMENT_FAILED: 'Thanh toán thất bại', CANCELLED: 'Đã hủy', REQUIRES_REVIEW: 'Cần xử lý ngoại lệ', RESOLVED: 'Đã xử lý ngoại lệ',
  };
  const label = statusLabel[purchase.status];
  const date = purchase.ends_at ? formatDate(purchase.ends_at) : null;
  const pending = purchase.status === 'PENDING_PAYMENT';
  const expired = purchase.status === 'EXPIRED';
  const now = Date.now();
  const start = purchase.starts_at ? Date.parse(purchase.starts_at) : null;
  const end = purchase.ends_at ? Date.parse(purchase.ends_at) : null;

  return <div className="overview-plan-content">
    <span className={`overview-plan-status${purchase.status === 'ACTIVE' ? ' is-active' : ''}`}>{label}</span>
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
  const loadQuick = useCallback(async () => {
    const [quota, unread] = await Promise.all([
      api<MemberBookingQuota>('/api/bookings/me/quota', {}, token).catch(() => null),
      api<{ unread_count: number }>('/api/notifications/me/unread-count', {}, token).catch(() => ({ unread_count: 0 })),
    ]);
    return { quota, unreadCount: unread.unread_count };
  }, [token]);
  const quick = useRequest(loadQuick);
  const quota = quick.data?.quota;

  return <div className="overview">
    <OverviewHero title={name ? `Chào ${name}` : 'Tổng quan hội viên'} action="Xem lịch lớp">Lên lịch buổi tập tiếp theo và theo dõi gói của bạn.</OverviewHero>
    {quota?.is_restricted && quota.restricted_until && (
      <section className="panel operations-card" style={{ borderLeft: '4px solid #c92a2a', background: '#fff5f5' }}>
        <div className="schedule-results-heading">
          <div>
            <strong>Tạm khóa đặt lớp nhóm đến {formatDate(quota.restricted_until)} · {formatTime(quota.restricted_until)}</strong>
            <p className="muted" style={{ margin: '0.25rem 0 0' }}>Bạn vẫn có thể check-in phòng tập bình thường. Xem chi tiết vi phạm trong Lịch sử đặt lớp.</p>
          </div>
          <Link className="button secondary small" to="/history/bookings">Xem chi tiết <ArrowRight size={15} aria-hidden="true" /></Link>
        </div>
      </section>
    )}
    <div className="overview-member-layout">
      <ClassSchedule token={token} />
      <div className="overview-member-side">
        <MemberPlan token={token} />
        <Link className="overview-card overview-history" to="/pass">
          <span className="overview-icon"><QrCode size={21} aria-hidden="true" /></span>
          <span><strong>Thẻ hội viên QR</strong><small>Mở nhanh mã QR check-in Kiosk</small></span>
          <ArrowRight size={18} aria-hidden="true" />
        </Link>
        <Link className="overview-card overview-history" to="/notifications">
          <span className="overview-icon"><Bell size={21} aria-hidden="true" /></span>
          <span>
            <strong>Trung tâm thông báo</strong>
            <small>{quick.data?.unreadCount ? `${quick.data.unreadCount} thông báo chưa đọc` : 'Lời mời chờ, nhắc lịch & gia hạn'}</small>
          </span>
          <ArrowRight size={18} aria-hidden="true" />
        </Link>
        {quota && (
          <Link className="overview-card overview-history" to="/classes">
            <span className="overview-icon"><CalendarDays size={21} aria-hidden="true" /></span>
            <span>
              <strong>Hạn mức đặt lớp</strong>
              <small>
                {!quota.allows_group_classes
                  ? 'Gói hiện tại chưa gồm lớp nhóm'
                  : quota.max_future_bookings != null
                    ? `${quota.used_future_bookings}/${quota.max_future_bookings} suất · Đặt trước ${quota.booking_advance_days ?? '—'} ngày`
                    : `${quota.used_future_bookings} suất sắp tới · Hợp đồng không giới hạn`}
              </small>
            </span>
            <ArrowRight size={18} aria-hidden="true" />
          </Link>
        )}
        <Link className="overview-card overview-history" to="/history/bookings">
          <span className="overview-icon"><ClipboardCheck size={21} aria-hidden="true" /></span>
          <span><strong>Lịch sử tập</strong><small>Lớp đã đặt, điểm vi phạm và check-in</small></span>
          <ArrowRight size={18} aria-hidden="true" />
        </Link>
        <Link className="overview-card overview-history" to="/policy">
          <span className="overview-icon"><FileText size={21} aria-hidden="true" /></span>
          <span><strong>Chính sách hội viên</strong><small>Hủy trước 4h, khóa 7 ngày & add-on</small></span>
          <ArrowRight size={18} aria-hidden="true" />
        </Link>
      </div>
    </div>
  </div>;
}
