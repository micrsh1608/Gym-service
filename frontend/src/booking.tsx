import {
  AlertTriangle, ArrowLeft, ArrowUpRight, CalendarCheck, CalendarDays, Check, ChevronRight, Clock3,
  DoorOpen, LogOut, Plus, Search, Sparkles, Users,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, NavLink, useParams } from 'react-router-dom';
import {
  ApiError, api, errorText, formatDate, formatMoney, formatTime, localDate, localDatetime,
  type Attendance, type Booking, type ClassUpgradeStatus, type GymClass, type MemberBookingQuota, type MemberStrikes, type MyBooking, type Page, type Trainer, type TrainingRoom, type User,
} from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';
import './booking.css';

const vietnamTime = 'Asia/Ho_Chi_Minh';
const weekdays = new Intl.DateTimeFormat('vi-VN', { weekday: 'short', timeZone: vietnamTime });
const shortDate = new Intl.DateTimeFormat('vi-VN', { day: '2-digit', month: '2-digit', timeZone: vietnamTime });
const fullDate = new Intl.DateTimeFormat('vi-VN', { dateStyle: 'full', timeZone: vietnamTime });
const dayLength = 24 * 60 * 60 * 1000;

function dateStart(date: string) {
  return new Date(`${date}T00:00:00+07:00`);
}

function classPhoto(name: string) {
  const normalized = name.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
  if (/yoga|pilates|mobility|gian co/.test(normalized)) return '/gym-yoga.webp';
  if (/hiit|cardio|tabata|boxing|dance|zumba/.test(normalized)) return '/gym-hiit.webp';
  if (/strength|power|crossfit|lifting|ta |suc manh/.test(normalized)) return '/gym-strength.webp';
  return '/gym-interior.webp';
}

async function getActiveBookings(token: string) {
  const active = new Set<string>();
  let offset = 0;
  while (true) {
    const page = await api<Page<Booking>>(`/api/bookings/me?limit=100&offset=${offset}`, {}, token);
    for (const booking of page.items) if (booking.status === 'BOOKED') active.add(booking.class_id);
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) return active;
  }
}

function ScheduleDates({ date, onChange }: { date: string; onChange: (date: string) => void }) {
  const today = dateStart(localDate(new Date()));
  const days = Array.from({ length: 7 }, (_, index) => new Date(today.getTime() + index * dayLength));

  return <section className="schedule-dates" aria-label="Lọc lịch tập theo ngày">
    <div className="schedule-date-controls">
      <button type="button" className="schedule-all-dates" aria-pressed={!date} onClick={() => onChange('')}>
        <CalendarDays size={16} strokeWidth={2.1} /> Lịch sắp tới
      </button>
      <label className="schedule-date-picker">
        <span>Chọn ngày</span>
        <input type="date" aria-label="Chọn ngày" value={date} onChange={event => onChange(event.target.value)} />
      </label>
    </div>
    <div className="schedule-date-grid">{days.map((day, index) => {
      const value = localDate(day);
      return <button type="button" key={value} aria-label={fullDate.format(day)} aria-pressed={date === value} onClick={() => onChange(value)}>
        <span>{index === 0 ? 'Hôm nay' : weekdays.format(day)}</span>
        <strong>{shortDate.format(day)}</strong>
      </button>;
    })}</div>
  </section>;
}

function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="booking-load-error"><Notice message={message} /><button className="button secondary small" onClick={retry}>Tải lại</button></div>;
}

export function ClassesPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const member = session!.user.role === 'MEMBER';
  const [editing, setEditing] = useState<GymClass | 'new' | null>(null);
  const [cancel, setCancel] = useState<GymClass | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [date, setDate] = useState('');
  const [classStatus, setClassStatus] = useState<GymClass['status']>('SCHEDULED');
  const [notice, setNotice] = useState({ message: '', good: false });
  const formSection = useRef<HTMLElement>(null);
  const load = useCallback(async () => {
    const search = new URLSearchParams({ offset: String(offset) });
    if (!member) search.set('status', classStatus);
    if (date) {
      const start = dateStart(date);
      search.set('from', start.toISOString());
      search.set('to', new Date(start.getTime() + dayLength).toISOString());
    } else if (classStatus === 'SCHEDULED') {
      search.set('from', (member ? new Date() : dateStart(localDate(new Date()))).toISOString());
    }
    const [classes, bookings, strikes, classUpgrade, quota, reviewQueue] = await Promise.all([
      api<Page<GymClass>>(`/api/classes?${search}`, {}, token),
      member ? getActiveBookings(token) : Promise.resolve(new Set<string>()),
      member ? api<MemberStrikes>('/api/bookings/me/strikes', {}, token).catch(() => null) : Promise.resolve(null),
      member ? api<ClassUpgradeStatus>('/api/subscriptions/me/class-upgrade', {}, token).catch(() => null) : Promise.resolve(null),
      member ? api<MemberBookingQuota>('/api/bookings/me/quota', {}, token).catch(() => null) : Promise.resolve(null),
      !member ? api<Page<GymClass>>('/api/classes/review-queue?limit=5', {}, token).catch(() => null) : Promise.resolve(null),
    ]);
    return { classes, bookings, strikes, classUpgrade, quota, reviewQueue };
  }, [classStatus, date, member, offset, token]);
  const { data, error, reload } = useRequest(load);
  const needsResources = editing !== null;
  const loadResources = useCallback(async () => {
    if (!needsResources) return null;
    const trainers: Trainer[] = [];
    while (true) {
      const page = await api<Page<Trainer>>(`/api/trainers?limit=100&offset=${trainers.length}`, {}, token);
      trainers.push(...page.items);
      if (!page.items.length || trainers.length >= page.total) break;
    }
    const rooms: TrainingRoom[] = [];
    while (true) {
      const page = await api<Page<TrainingRoom>>(`/api/rooms?limit=100&offset=${rooms.length}`, {}, token);
      rooms.push(...page.items);
      if (!page.items.length || rooms.length >= page.total) break;
    }
    return { trainers, rooms };
  }, [needsResources, token]);
  const resources = useRequest(loadResources);

  useEffect(() => {
    if (editing !== null || cancel !== null) {
      formSection.current?.focus({ preventScroll: true });
      formSection.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [editing, cancel]);

  function selectDate(value: string) {
    setDate(value);
    setOffset(0);
    if (!editing && !cancel) setNotice({ message: '', good: false });
  }

  async function change(actionId: string, path: string, options: RequestInit, message: string, after?: () => void) {
    setPending(actionId);
    setNotice({ message: '', good: false });
    try {
      await api(path, options, token);
      after?.();
      setNotice({ message, good: true });
      reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
      if (reason instanceof ApiError && [404, 409].includes(reason.status)) reload();
    } finally {
      setPending(null);
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const starts = new Date(`${fields.get('start')}+07:00`);
    const ends = new Date(`${fields.get('end')}+07:00`);
    if (Number.isNaN(starts.getTime()) || Number.isNaN(ends.getTime()) || ends <= starts) {
      setNotice({ message: 'Giờ kết thúc phải sau giờ bắt đầu.', good: false });
      return;
    }
    const current = editing === 'new' ? null : editing;
    await change('save', current ? `/api/classes/${current.id}` : '/api/classes', {
      method: current ? 'PATCH' : 'POST',
      body: JSON.stringify({
        name: fields.get('name'),
        trainer_id: fields.get('trainer_id'),
        room_id: fields.get('room_id'),
        starts_at: starts.toISOString(),
        ends_at: ends.toISOString(),
        capacity: Number(fields.get('capacity')),
      }),
    }, current ? 'Đã cập nhật lớp.' : 'Đã thêm lớp.', () => setEditing(null));
  }

  const current = editing === 'new' ? null : editing;
  const trainerList = resources.data?.trainers;
  const roomList = resources.data?.rooms;
  return <div className="booking-workspace">
    <header className="schedule-hero">
      <div>
        <h1>Lịch lớp</h1>
        <p>{member ? 'Chọn giờ tập và giữ chỗ cho lớp phù hợp với bạn.' : 'Quản lý giờ tập, huấn luyện viên, phòng tập và sức chứa từng lớp.'}</p>
      </div>
      {member ? <Link className="button schedule-hero-action" to="/history/bookings">Lớp đã đặt <ArrowUpRight size={17} /></Link>
        : <button className="button schedule-hero-action" onClick={() => { setEditing('new'); setCancel(null); setNotice({ message: '', good: false }); }}><Plus size={18} /> Thêm lớp</button>}
    </header>
    {editing && <section ref={formSection} tabIndex={-1} className="panel form-panel booking-class-form" aria-labelledby="class-form-title">
      <h2 id="class-form-title">{current ? 'Chỉnh sửa lớp' : 'Thêm lớp tập'}</h2>
      {notice.message && !notice.good && <Notice {...notice} />}
      <form key={current?.id ?? 'new'} className="form-stack" onSubmit={save}>
        <div className="form-columns">
          <label>Tên lớp<input name="name" defaultValue={current?.name} maxLength={120} required /></label>
          <label>Huấn luyện viên<select name="trainer_id" defaultValue={current?.trainer_id ?? ''} required>
            <option value="" disabled>Chọn huấn luyện viên</option>
            {current?.trainer_id && !trainerList?.some(trainer => trainer.id === current.trainer_id) && <option value={current.trainer_id}>{current.instructor}</option>}
            {trainerList?.map(trainer => <option value={trainer.id} key={trainer.id}>{trainer.full_name} · {trainer.specialization}</option>)}
          </select></label>
        </div>
        <div className="form-columns">
          <label>Phòng tập<select name="room_id" defaultValue={current?.room_id ?? ''} required>
            <option value="" disabled>Chọn phòng tập</option>
            {current?.room_id && !roomList?.some(room => room.id === current.room_id) && <option value={current.room_id}>{current.room_name ?? current.room_id}</option>}
            {roomList?.map(room => <option value={room.id} key={room.id}>{room.name} · tối đa {room.capacity} chỗ</option>)}
          </select></label>
          <label>Sức chứa<input name="capacity" type="number" min="1" max="10000" defaultValue={current?.capacity} required /></label>
        </div>
        {resources.error && <LoadError message={resources.error} retry={resources.reload} />}
        {trainerList?.length === 0 && <p className="muted">Chưa có huấn luyện viên đang hoạt động. <Link className="text-link" to="/trainers">Xem huấn luyện viên</Link></p>}
        {roomList?.length === 0 && <p className="muted">Chưa có phòng tập đang hoạt động. <Link className="text-link" to="/rooms">Quản lý phòng tập</Link></p>}
        <div className="form-columns">
          <label>Bắt đầu (giờ Việt Nam)<input name="start" type="datetime-local" defaultValue={current ? localDatetime(current.starts_at) : undefined} required /></label>
          <label>Kết thúc (giờ Việt Nam)<input name="end" type="datetime-local" defaultValue={current ? localDatetime(current.ends_at) : undefined} required /></label>
        </div>
        <div className="actions">
          <button className="button primary" aria-busy={pending === 'save'} disabled={pending !== null || !trainerList?.length || !roomList?.length}>{pending === 'save' ? 'Đang lưu…' : 'Lưu lớp'}</button>
          <button type="button" className="button secondary" onClick={() => setEditing(null)}>Đóng</button>
        </div>
      </form>
    </section>}
    {cancel && <section ref={formSection} tabIndex={-1} className="panel form-panel booking-class-form" aria-labelledby="class-cancel-title">
      <h2 id="class-cancel-title">Hủy lớp {cancel.name}?</h2>
      <p className="muted">Các chỗ đã đặt của lớp này sẽ được hủy.</p>
      {notice.message && !notice.good && <Notice {...notice} />}
      <form className="form-stack" onSubmit={event => {
        event.preventDefault();
        const reason = String(new FormData(event.currentTarget).get('reason')).trim();
        if (!reason) return;
        void change('cancel', `/api/classes/${cancel.id}/cancel`, { method: 'POST', body: JSON.stringify({ reason }) }, 'Đã hủy lớp.', () => setCancel(null));
      }}>
        <label>Lý do hủy<textarea name="reason" required maxLength={500} rows={3} /></label>
        <div className="actions">
          <button className="button danger" aria-busy={pending === 'cancel'} disabled={pending !== null}>{pending === 'cancel' ? 'Đang hủy…' : 'Xác nhận hủy'}</button>
          <button className="button secondary" type="button" disabled={pending !== null} onClick={() => setCancel(null)}>Giữ lớp</button>
        </div>
      </form>
    </section>}
    {!member && <label className="schedule-status-filter">Trạng thái lớp<select value={classStatus} onChange={event => { setClassStatus(event.target.value as GymClass['status']); setOffset(0); }}>
      <option value="SCHEDULED">Đã lên lịch</option><option value="COMPLETED">Đã hoàn thành</option><option value="CANCELLED">Đã hủy</option>
    </select></label>}
    <ScheduleDates date={date} onChange={selectDate} />
    {!member && data?.reviewQueue && data.reviewQueue.total > 0 && (
      <section className="panel form-panel" role="status" style={{ borderLeft: '4px solid #b45309', background: '#fffbeb' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
          <div>
            <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
              <AlertTriangle size={17} color="#b45309" aria-hidden="true" />
              Có {data.reviewQueue.total} lớp cần rà soát điểm danh / sự cố (hệ thống không tự tính vi phạm)
            </strong>
            <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginTop: '0.45rem' }}>
              {data.reviewQueue.items.map(item => (
                <Link key={item.id} className="button secondary small" to={`/classes/${item.id}/roster`}>
                  {item.name} ({formatDate(item.starts_at)}) <ChevronRight size={14} />
                </Link>
              ))}
            </div>
          </div>
        </div>
      </section>
    )}
    {member && data?.quota && (
      <section className="panel form-panel" aria-label="Quyền lợi đặt lớp theo gói">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
          <div>
            <strong>
              {data.quota.allows_group_classes
                ? `Quyền đặt lớp (${data.quota.plan_name ?? 'Gói lớp nhóm'})`
                : 'Tài khoản hiện chưa có quyền đặt lớp nhóm'}
            </strong>
            <p className="muted" style={{ margin: '0.25rem 0 0' }}>
              {data.quota.allows_group_classes ? (
                <>
                  Đang dùng <strong>{data.quota.used_future_bookings}{data.quota.max_future_bookings != null ? `/${data.quota.max_future_bookings}` : ''}</strong> suất lớp tương lai
                  {data.quota.active_hold_count > 0 ? ` (gồm ${data.quota.active_hold_count} lượt giữ chỗ)` : ''}
                  {' · '}Đặt trước tối đa <strong>{data.quota.booking_advance_days != null ? `${data.quota.booking_advance_days} ngày` : 'Không giới hạn (gói cũ)'}</strong>
                  {' · '}Hủy miễn phí trước <strong>{data.quota.late_cancellation_hours} giờ</strong>
                </>
              ) : (
                'Chọn gói Standard (7 ngày / 3 suất), Premium (14 ngày / 5 suất) hoặc mua Add-on lớp nhóm (+50.000đ) để đặt lớp.'
              )}
            </p>
          </div>
          <Link className="text-link" to="/policy">Xem chính sách lớp</Link>
        </div>
      </section>
    )}
    {member && data?.classUpgrade?.eligible && (
      <section className="panel form-panel" role="status" style={{ border: '2px solid #26734d', background: '#f3fbf5' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
          <div>
            <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
              <Sparkles size={17} color="#26734d" aria-hidden="true" />
              Gói {data.classUpgrade.target_plan_name} hiện chỉ gồm tập tại phòng gym
            </strong>
            <p className="muted" style={{ margin: '0.25rem 0 0' }}>
              Thanh toán bổ sung <strong>{formatMoney(data.classUpgrade.amount_vnd)}</strong> để mở ngay quyền đặt lớp nhóm (tối đa {data.classUpgrade.max_future_bookings ?? 3} suất tương lai, đặt trước {data.classUpgrade.booking_advance_days ?? 7} ngày)
              {data.classUpgrade.target_ends_at ? ` đến hết ngày ${formatDate(data.classUpgrade.target_ends_at)}` : ''} — không kéo dài ngày tập gym.
            </p>
          </div>
          <Link
            className="button primary"
            to={data.classUpgrade.pending_payment_order_id
              ? `/payments/${data.classUpgrade.pending_payment_order_id}/${data.classUpgrade.pending_payment_method === 'CASH' ? 'result' : 'checkout'}`
              : '/plans'}
          >
            {data.classUpgrade.pending_payment_order_id
              ? `Tiếp tục thanh toán (+${formatMoney(data.classUpgrade.amount_vnd)})`
              : `Mở quyền đặt lớp (+${formatMoney(data.classUpgrade.amount_vnd)})`}
          </Link>
        </div>
      </section>
    )}
    {member && data?.strikes && (data.strikes.is_restricted || data.strikes.active_count > 0) && (
      <section className={`panel strike-banner ${data.strikes.is_restricted ? 'strike-restricted' : ''}`} role="status">
        <div className="strike-banner-head">
          <AlertTriangle size={18} aria-hidden="true" />
          <strong>
            {data.strikes.is_restricted
              ? `Tài khoản đang bị tạm hạn chế đặt lớp ${data.strikes.restriction_days ?? 7} ngày`
              : `Điểm vi phạm chưa tiêu thụ trong 30 ngày: ${data.strikes.eligible_unconsumed_count ?? data.strikes.active_count}/${data.strikes.restriction_threshold} (tổng ${data.strikes.active_count} trong 30 ngày)`}
          </strong>
        </div>
        <p className="muted" style={{ margin: '0.35rem 0 0' }}>
          {data.strikes.is_restricted && data.strikes.restricted_until
            ? `Có thể đặt lớp trở lại từ ${formatDate(data.strikes.restricted_until)} ${formatTime(data.strikes.restricted_until)}. Bạn vẫn vào phòng gym tự do, xem/hủy lớp đã đặt và điểm danh các lớp đã xác nhận bình thường.`
            : `Hủy lớp khi còn dưới ${data.strikes.late_cancellation_hours ?? 4} giờ hoặc vắng không điểm danh sẽ cộng 1 vi phạm (hiệu lực 30 ngày). Đạt ${data.strikes.restriction_threshold} vi phạm chưa tiêu thụ sẽ tạm hạn chế đặt lớp ${data.strikes.restriction_days ?? 7} ngày.`}
          {' '}<Link className="text-link" to="/history/bookings">Xem chi tiết vi phạm & hạn chế</Link>
        </p>
      </section>
    )}
    {notice.message && (notice.good || (!editing && !cancel)) && <Notice {...notice} />}
    {error && <LoadError message={error} retry={reload} />}
    <section className="schedule-results" aria-labelledby="schedule-results-title">
      <div className="schedule-results-heading">
        <h2 id="schedule-results-title">{date ? `Lịch ngày ${formatDate(dateStart(date).toISOString())}` : classStatus === 'SCHEDULED' ? (member ? 'Lớp sắp tới' : 'Lớp từ hôm nay') : 'Kết quả lịch lớp'}</h2>
        {data && <span>{data.classes.total} lớp</span>}
      </div>
      {!data && !error && <Busy />}
      {data && (data.classes.items.length ? <div className="schedule-card-grid">{data.classes.items.map(gymClass => {
        const booked = data.bookings.has(gymClass.id);
        const heldCount = gymClass.held_count ?? 0;
        const waitTotal = gymClass.waitlist_count ?? 0;
        const available = gymClass.seats_remaining ?? Math.max(0, gymClass.capacity - gymClass.booked_count - heldCount);
        const now = Date.now();
        const startsMs = Date.parse(gymClass.starts_at);
        const started = startsMs <= now;
        const ended = Date.parse(gymClass.ends_at) <= now;
        const classTiming = ended ? 'Đã kết thúc' : 'Đã bắt đầu';
        const wlState = gymClass.my_waitlist_state;
        const isWaiting = wlState === 'WAITING';
        const isOffered = wlState === 'OFFERED' && Boolean(gymClass.my_hold_id);
        const isRestricted = Boolean(data.strikes?.is_restricted);
        const lateHours = data.quota?.late_cancellation_hours ?? data.strikes?.late_cancellation_hours ?? 4;
        const withinLateWindow = startsMs - now < lateHours * 60 * 60 * 1000;
        const needWaitlist = !booked && !started && (available === 0 || waitTotal > 0);
        return <article className="schedule-class-card" key={gymClass.id}>
          <div className="schedule-class-photo">
            <img src={classPhoto(gymClass.name)} alt="" loading="lazy" decoding="async" width="600" height="318" />
            <span className={`schedule-status ${booked || isOffered ? 'booked' : ''} ${(!available && !isOffered) || started ? 'unavailable' : ''}`}>
              {booked ? <Check size={15} /> : <span className="schedule-status-dot" />}
              {gymClass.status === 'CANCELLED' ? 'Đã hủy' : gymClass.status === 'COMPLETED' ? 'Đã hoàn thành'
                : booked ? 'Đã đặt'
                  : isOffered ? 'Đang giữ chỗ cho bạn'
                    : isWaiting ? `Danh sách chờ #${gymClass.my_waitlist_position ?? ''}`
                      : started ? classTiming : available ? `Còn ${available} chỗ` : 'Hết chỗ'}
            </span>
          </div>
          <div className="schedule-card-body">
            <div className="schedule-class-name">
              <h3>{gymClass.name}</h3>
              <p>HLV {gymClass.instructor}{gymClass.room_name ? ` · ${gymClass.room_name}` : ''}</p>
            </div>
            <div className="schedule-class-time">
              <span><CalendarDays size={15} /><time dateTime={gymClass.starts_at}>{formatDate(gymClass.starts_at)}</time></span>
              <span><Clock3 size={15} /><span>{formatTime(gymClass.starts_at)}–{formatTime(gymClass.ends_at)}</span></span>
            </div>
            <div className="schedule-capacity">
              <div>
                <Users size={15} />
                <span>
                  {gymClass.booked_count}/{gymClass.capacity} chỗ đã đặt
                  {heldCount > 0 ? ` · ${heldCount} giữ chỗ` : ''}
                  {waitTotal > 0 ? ` · ${waitTotal} đang chờ` : ''}
                </span>
              </div>
              <progress aria-label="Tỷ lệ chỗ đã đặt" value={gymClass.booked_count + heldCount} max={gymClass.capacity} />
            </div>
            {member && isOffered && gymClass.my_hold_id && (
              <div className="waitlist-hold-box">
                <p><strong>Có chỗ trống dành riêng cho bạn (giữ chỗ tối đa 10 phút)!</strong>{gymClass.my_hold_expires_at ? ` Hạn xác nhận: ${formatTime(gymClass.my_hold_expires_at)}` : ''}</p>
                <div className="actions">
                  <button
                    className="button primary small"
                    aria-busy={pending === gymClass.id}
                    disabled={pending !== null || isRestricted}
                    onClick={() => change(gymClass.id, `/api/classes/${gymClass.id}/holds/${gymClass.my_hold_id}/accept`, { method: 'POST' }, 'Đã xác nhận giữ chỗ thành công!')}
                  >
                    {pending === gymClass.id ? 'Đang xác nhận…' : 'Nhận chỗ ngay'}
                  </button>
                  <button
                    className="button secondary small"
                    aria-busy={pending === `${gymClass.id}:decline`}
                    disabled={pending !== null}
                    onClick={() => change(`${gymClass.id}:decline`, `/api/classes/${gymClass.id}/waitlist/me`, { method: 'DELETE' }, 'Đã từ chối lượt giữ chỗ.')}
                  >
                    {pending === `${gymClass.id}:decline` ? 'Đang từ chối…' : 'Từ chối'}
                  </button>
                </div>
              </div>
            )}
            {!member && gymClass.finalization_status === 'NEEDS_REVIEW' && (
              <div style={{ marginTop: '0.35rem' }}><Status status="NEEDS_REVIEW" /></div>
            )}
            {member ? (
              isOffered ? null : isWaiting ? (
                <button
                  className="button secondary schedule-book-action"
                  aria-busy={pending === gymClass.id}
                  disabled={pending !== null || started}
                  onClick={() => change(gymClass.id, `/api/classes/${gymClass.id}/waitlist/me`, { method: 'DELETE' }, 'Đã rời danh sách chờ.')}
                >
                  {pending === gymClass.id ? 'Đang xử lý…' : `Rời danh sách chờ (vị trí #${gymClass.my_waitlist_position ?? '-'})`}
                </button>
              ) : booked ? (
                <button
                  className="button secondary schedule-book-action"
                  aria-busy={pending === gymClass.id}
                  disabled={pending !== null || started}
                  onClick={() => {
                    if (withinLateWindow && !window.confirm(`Lớp sắp diễn ra trong dưới ${lateHours} giờ. Hủy bây giờ sẽ bị tính 1 lần hủy muộn (vi phạm 30 ngày; 3 vi phạm = hạn chế đặt lớp 7 ngày). Bạn vẫn muốn hủy?`)) return;
                    void change(gymClass.id, `/api/classes/${gymClass.id}/book`, { method: 'DELETE' }, withinLateWindow ? 'Đã hủy đặt chỗ (ghi nhận hủy muộn).' : 'Đã hủy đặt chỗ.');
                  }}
                >
                  {pending === gymClass.id ? 'Đang xử lý…' : started ? classTiming : withinLateWindow ? `Hủy đặt chỗ (hủy muộn <${lateHours}h)` : 'Hủy đặt chỗ'}
                </button>
              ) : needWaitlist ? (
                <button
                  className="button secondary schedule-book-action"
                  aria-busy={pending === gymClass.id}
                  disabled={pending !== null || started || isRestricted}
                  onClick={() => change(gymClass.id, `/api/classes/${gymClass.id}/waitlist/me`, { method: 'POST' }, 'Đã vào danh sách chờ theo thứ tự FIFO.')}
                >
                  {pending === gymClass.id ? 'Đang xếp hàng…' : isRestricted ? 'Đang tạm chặn đặt lớp' : 'Vào danh sách chờ'}
                </button>
              ) : (
                <button
                  className="button schedule-book-action primary"
                  aria-busy={pending === gymClass.id}
                  disabled={pending !== null || started || isRestricted}
                  onClick={() => change(gymClass.id, `/api/classes/${gymClass.id}/book`, { method: 'POST' }, 'Đã đặt chỗ thành công.')}
                >
                  {pending === gymClass.id ? 'Đang xử lý…' : started ? classTiming : isRestricted ? 'Đang tạm chặn đặt lớp' : 'Đặt chỗ'}
                  {!started && !isRestricted && pending !== gymClass.id && <ChevronRight size={16} />}
                </button>
              )
            ) : <div className="actions schedule-staff-actions">
              <Link className="button secondary" to={`/classes/${gymClass.id}/roster`}>Danh sách lớp</Link>
              {gymClass.status === 'SCHEDULED' && !started && <>
                <button className="button secondary" onClick={() => { setCancel(null); setEditing(gymClass); setNotice({ message: '', good: false }); }}>Sửa</button>
                <button className="button link-danger" disabled={pending !== null} onClick={() => { setEditing(null); setCancel(gymClass); setNotice({ message: '', good: false }); }}>Hủy lớp</button>
              </>}
            </div>}
          </div>
        </article>;
      })}</div> : <Empty>{date ? 'Ngày này chưa có lớp.' : 'Chưa có lớp nào sắp tới.'}</Empty>)}
      {data && <Pagination offset={offset} total={data.classes.total} limit={data.classes.limit} onChange={setOffset} />}
    </section>
  </div>;
}

function HistoryTabs() {
  return <nav className="activity-tabs" aria-label="Loại lịch sử tập">
    <NavLink end to="/history"><DoorOpen size={17} /> Lượt vào phòng</NavLink>
    <NavLink to="/history/bookings"><CalendarCheck size={17} /> Lớp đã đặt</NavLink>
  </nav>;
}

async function memberLabels(ids: string[], token: string) {
  return Object.fromEntries(await Promise.all([...new Set(ids)].map(async id => {
    const user = await api<User>(`/api/members/${id}`, {}, token).catch(() => null);
    return [id, user ? [user.display_name, user.member_code].filter(Boolean).join(' · ') : id];
  })));
}

export function ClassRosterPage() {
  const { id } = useParams();
  const { session } = useSession();
  const token = session!.access_token;
  const isAdmin = session!.user.role === 'ADMIN';
  const [offset, setOffset] = useState(0);
  const [working, setWorking] = useState(false);
  const [correctingId, setCorrectingId] = useState<string | null>(null);
  const [reportingIncident, setReportingIncident] = useState(false);
  const [completingPanel, setCompletingPanel] = useState(false);
  const [waiveStrikes, setWaiveStrikes] = useState(false);
  const [notice, setNotice] = useState({ message: '', good: false });
  const load = useCallback(async () => {
    const [gymClass, bookings] = await Promise.all([
      api<GymClass>(`/api/classes/${id}`, {}, token),
      api<Page<Booking>>(`/api/classes/${id}/bookings?offset=${offset}`, {}, token),
    ]);
    const names = await memberLabels(bookings.items.map(booking => booking.member_id), token);
    return { gymClass, bookings, names };
  }, [id, offset, token]);
  const { data, error, reload } = useRequest(load);
  const gymClass = data?.gymClass;
  const markable = gymClass?.status === 'SCHEDULED' && Date.parse(gymClass.starts_at) <= Date.now();
  const canComplete = markable && Date.parse(gymClass.ends_at) <= Date.now();
  const canCorrectClass = isAdmin && (gymClass?.status === 'COMPLETED' || markable);

  async function update(path: string, options: RequestInit, message: string, after?: () => void) {
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      await api(path, options, token);
      after?.();
      setNotice({ message, good: true });
    } catch (reason) { setNotice({ message: errorText(reason), good: false }); }
    finally { setWorking(false); reload(); }
  }

  function submitComplete(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const reason = String(fields.get('reason') ?? '').trim() || null;
    if (waiveStrikes && !reason) {
      setNotice({ message: 'Vui lòng nhập lý do khi miễn tính vi phạm vắng mặt.', good: false });
      return;
    }
    void update(
      `/api/classes/${id}/complete`,
      { method: 'POST', body: JSON.stringify({ waive_no_show_strikes: waiveStrikes, reason }) },
      waiveStrikes ? 'Đã chốt lớp và miễn vi phạm vắng mặt cho buổi có sự cố.' : 'Đã hoàn thành lớp và cập nhật điểm danh.',
      () => { setCompletingPanel(false); setWaiveStrikes(false); },
    );
  }

  function submitIncident(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const note = String(new FormData(event.currentTarget).get('note') ?? '').trim();
    if (!note) return;
    void update(
      `/api/classes/${id}/incident`,
      { method: 'POST', body: JSON.stringify({ note }) },
      'Đã báo cáo sự cố điểm danh. Hệ thống sẽ không tự phạt vắng mặt lớp này.',
      () => setReportingIncident(false),
    );
  }

  function submitCorrection(event: FormEvent<HTMLFormElement>, booking: Booking) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const nextStatus = String(fields.get('status'));
    const reason = String(fields.get('reason') ?? '').trim();
    if (!reason) return;
    void update(
      `/api/classes/${id}/bookings/${booking.id}/attendance/correction`,
      { method: 'POST', body: JSON.stringify({ status: nextStatus, reason }) },
      'Đã điều chỉnh điểm danh và ghi nhật ký kiểm toán.',
      () => setCorrectingId(null),
    );
  }

  return <div className="booking-workspace">
    <Link className="back-link" to="/classes"><ArrowLeft size={17} aria-hidden="true" /> Lịch lớp</Link>
    <Heading title={gymClass?.name ?? 'Danh sách lớp'} subtitle={gymClass ? `${formatDate(gymClass.starts_at)} · ${formatTime(gymClass.starts_at)}–${formatTime(gymClass.ends_at)} · ${gymClass.instructor}${gymClass.room_name ? ` · ${gymClass.room_name}` : ''}` : undefined}
      actions={<div className="actions">
        {gymClass?.status === 'SCHEDULED' && (
          <button type="button" className="button secondary" disabled={working} onClick={() => setReportingIncident(v => !v)}>
            Báo sự cố điểm danh
          </button>
        )}
        {canComplete && (
          <button type="button" className="button primary" disabled={working} onClick={() => { setCompletingPanel(v => !v); setWaiveStrikes(Boolean(gymClass?.has_attendance_incident)); }}>
            {gymClass?.finalization_status === 'NEEDS_REVIEW' ? 'Rà soát & Chốt lớp' : 'Hoàn thành lớp'}
          </button>
        )}
      </div>} />
    {notice.message && <Notice {...notice} />}
    {gymClass && (gymClass.finalization_status === 'NEEDS_REVIEW' || gymClass.has_attendance_incident) && (
      <section className="panel form-panel" role="status" style={{ borderLeft: '4px solid #b45309', background: '#fffbeb' }}>
        <strong>Trạng thái rà soát: {gymClass.finalization_status === 'NEEDS_REVIEW' ? 'Cần nhân viên xác nhận trước khi chốt lớp' : 'Đã ghi nhận sự cố điểm danh'}</strong>
        <p className="muted" style={{ margin: '0.25rem 0 0' }}>
          {gymClass.incident_note ? `Ghi chú sự cố: ${gymClass.incident_note}. ` : ''}
          {gymClass.review_reason === 'NO_ATTENDANCE_EVIDENCE' ? 'Chưa có bằng chứng điểm danh nào nên worker tự động không trừ điểm vi phạm.' : ''}
        </p>
      </section>
    )}
    {reportingIncident && gymClass?.status === 'SCHEDULED' && (
      <section className="panel form-panel">
        <h2>Báo sự cố điểm danh / Kiosk lớp</h2>
        <form className="form-stack" onSubmit={submitIncident}>
          <label>Mô tả sự cố<input name="note" maxLength={500} required placeholder="VD: Kiosk mất mạng / HLV đổi lịch đột xuất" /></label>
          <div className="actions">
            <button className="button primary small" disabled={working}>Lưu sự cố</button>
            <button type="button" className="button secondary small" onClick={() => setReportingIncident(false)}>Đóng</button>
          </div>
        </form>
      </section>
    )}
    {completingPanel && canComplete && (
      <section className="panel form-panel">
        <h2>Hoàn thành & chốt điểm danh lớp</h2>
        <form className="form-stack" onSubmit={submitComplete}>
          <label className="check">
            <input type="checkbox" checked={waiveStrikes} onChange={e => setWaiveStrikes(e.target.checked)} />
            Miễn tính điểm vi phạm vắng mặt (dùng khi có sự cố Kiosk / sự cố phòng tập)
          </label>
          <label>Lý do / Ghi chú chốt lớp
            <input name="reason" maxLength={500} required={waiveStrikes} placeholder={waiveStrikes ? 'Bắt buộc ghi rõ lý do miễn phạt…' : 'Tùy chọn'} />
          </label>
          <div className="actions">
            <button className="button primary small" disabled={working}>Xác nhận chốt lớp</button>
            <button type="button" className="button secondary small" onClick={() => setCompletingPanel(false)}>Hủy</button>
          </div>
        </form>
      </section>
    )}
    {error && <LoadError message={error} retry={reload} />}
    {!data && !error && <Busy />}
    {data && <section className="panel operations-card" aria-label="Danh sách đặt lớp">
      <div className="schedule-results-heading">
        <h2>Danh sách đặt lớp</h2>
        <div className="actions">
          <Status status={data.gymClass.status} />
          {data.gymClass.finalized_by_role && <small className="muted">Chốt bởi: {data.gymClass.finalized_by_role}</small>}
        </div>
      </div>
      {data.gymClass.cancellation_reason && <p className="muted">{data.gymClass.cancellation_reason}</p>}
      {data.bookings.items.length ? <ul className="operations-list">{data.bookings.items.map(booking => {
        const correctable = canCorrectClass && (booking.status === 'ATTENDED' || booking.status === 'NO_SHOW');
        const oppositeStatus = booking.status === 'ATTENDED' ? 'NO_SHOW' : 'ATTENDED';
        return <li key={booking.id} style={{ flexDirection: 'column', alignItems: 'stretch', gap: '0.5rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
            <div><strong>{data.names[booking.member_id]}</strong></div>
            <div className="roster-actions">
              <Status status={booking.status} />
              {markable && booking.status === 'BOOKED' && <button className="button secondary small" disabled={working}
                onClick={() => update(`/api/classes/${id}/bookings/${booking.id}/attendance`, { method: 'PATCH', body: JSON.stringify({ status: 'ATTENDED' }) }, 'Đã ghi nhận có mặt.')}>Ghi có mặt</button>}
              {correctable && <button type="button" className="button secondary small" disabled={working}
                onClick={() => setCorrectingId(correctingId === booking.id ? null : booking.id)}>
                {correctingId === booking.id ? 'Đóng' : 'Điều chỉnh'}
              </button>}
            </div>
          </div>
          {correctingId === booking.id && <form className="form-stack" onSubmit={e => submitCorrection(e, booking)}>
            <div className="form-columns">
              <label>Trạng thái mới
                <select name="status" defaultValue={oppositeStatus}>
                  <option value="ATTENDED">Có mặt (ATTENDED)</option>
                  <option value="NO_SHOW">Vắng (NO_SHOW)</option>
                </select>
              </label>
              <label>Lý do điều chỉnh<input name="reason" maxLength={500} required placeholder="VD: Quầy quên bấm điểm danh khi học viên đến" /></label>
            </div>
            <div className="actions">
              <button className="button primary small" disabled={working}>{working ? 'Đang lưu…' : 'Lưu điều chỉnh'}</button>
              <button type="button" className="button secondary small" disabled={working} onClick={() => setCorrectingId(null)}>Hủy</button>
            </div>
          </form>}
        </li>;
      })}</ul> : <Empty>Chưa có ai đặt lớp.</Empty>}
      <Pagination {...data.bookings} onChange={setOffset} />
    </section>}
  </div>;
}

export function BookingHistoryPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [offset, setOffset] = useState(0);
  const [tab, setTab] = useState<'all' | 'upcoming' | 'history'>('all');
  const load = useCallback(async () => {
    const [bookings, strikes] = await Promise.all([
      api<Page<MyBooking>>(`/api/bookings/me?offset=${offset}`, {}, token),
      api<MemberStrikes>('/api/bookings/me/strikes', {}, token).catch(() => null),
    ]);
    return { bookings, strikes };
  }, [offset, token]);
  const { data, error, reload } = useRequest(load);
  const nowMs = Date.now();
  const filteredItems = (data?.bookings.items ?? []).filter(item => {
    const upcoming = item.status === 'BOOKED' && item.gym_class.status === 'SCHEDULED' && Date.parse(item.gym_class.starts_at) > nowMs;
    if (tab === 'upcoming') return upcoming;
    if (tab === 'history') return !upcoming;
    return true;
  });

  return <div className="booking-workspace activity-workspace">
    <Heading title="Lịch sử tập" actions={<Link className="button secondary" to="/classes">Xem lịch lớp <ArrowUpRight size={16} /></Link>} />
    <HistoryTabs />
    {data?.strikes && (
      <section className={`panel strike-banner ${data.strikes.is_restricted ? 'strike-restricted' : ''}`} aria-label="Điểm vi phạm và đợt hạn chế đặt lớp">
        <div className="strike-banner-head">
          <AlertTriangle size={18} aria-hidden="true" />
          <strong>
            Vi phạm trong 30 ngày: {data.strikes.active_count} (chưa tiêu thụ: {data.strikes.eligible_unconsumed_count ?? data.strikes.active_count}/{data.strikes.restriction_threshold})
          </strong>
        </div>
        {data.strikes.is_restricted && data.strikes.restricted_until && (
          <p className="muted" style={{ margin: '0.25rem 0 0' }}>
            Đợt hạn chế đặt lớp {data.strikes.restriction_days ?? 7} ngày có hiệu lực đến <strong>{formatDate(data.strikes.restricted_until)} {formatTime(data.strikes.restricted_until)}</strong>. Quyền vào phòng gym và các lớp đã xác nhận trước đó không bị ảnh hưởng.
          </p>
        )}
        {data.strikes.restriction_history && data.strikes.restriction_history.length > 0 && (
          <div style={{ marginTop: '0.6rem' }}>
            <small className="muted" style={{ fontWeight: 600 }}>Lịch sử đợt hạn chế đặt lớp (7 ngày)</small>
            <ul className="strike-list">
              {data.strikes.restriction_history.slice(0, 4).map(r => (
                <li key={r.id}>
                  <div>
                    <strong>{formatDate(r.starts_at)} {formatTime(r.starts_at)} → {formatDate(r.ends_at)} {formatTime(r.ends_at)}</strong>
                    {r.reversal_reason && <span className="muted"> · Đã gỡ: {r.reversal_reason}</span>}
                  </div>
                  <Status status={r.status} />
                </li>
              ))}
            </ul>
          </div>
        )}
        {data.strikes.items.length > 0 && (
          <div style={{ marginTop: '0.6rem' }}>
            <small className="muted" style={{ fontWeight: 600 }}>Chi tiết điểm vi phạm (cửa sổ 30 ngày)</small>
            <ul className="strike-list">
              {data.strikes.items.slice(0, 6).map(strike => (
                <li key={strike.id}>
                  <div>
                    <strong>{strike.class_name}</strong>
                    <span className="muted">
                      {' · '}{strike.strike_type === 'LATE_CANCELLATION' ? `Hủy muộn (<${data.strikes?.late_cancellation_hours ?? 4}h)` : 'Vắng không điểm danh'}
                      {' · '}Hết hạn {formatDate(strike.expires_at)}
                      {strike.is_consumed ? ' · Đã dùng cho đợt hạn chế 7 ngày' : ''}
                      {!strike.is_active && strike.reversal_reason ? ` · Đã gỡ (${strike.reversal_reason})` : ''}
                    </span>
                  </div>
                  <Status status={strike.is_currently_active ? 'LATE_CANCELLATION' : 'CANCELLED'} />
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    )}
    <div className="actions" role="tablist" aria-label="Lọc lớp đã đặt">
      <button type="button" role="tab" aria-selected={tab === 'all'} className={`button small ${tab === 'all' ? 'primary' : 'secondary'}`} onClick={() => setTab('all')}>Tất cả</button>
      <button type="button" role="tab" aria-selected={tab === 'upcoming'} className={`button small ${tab === 'upcoming' ? 'primary' : 'secondary'}`} onClick={() => setTab('upcoming')}>Sắp tới</button>
      <button type="button" role="tab" aria-selected={tab === 'history'} className={`button small ${tab === 'history' ? 'primary' : 'secondary'}`} onClick={() => setTab('history')}>Lịch sử</button>
    </div>
    {error && <LoadError message={error} retry={reload} />}
    {!data && !error && <Busy />}
    {data && (filteredItems.length ? <ul className="activity-list" aria-label="Lớp đã đặt">{filteredItems.map(item => <li key={item.id}>
      <img className="activity-thumbnail" src={classPhoto(item.gym_class.name)} alt="" loading="lazy" width="70" height="57" />
      <div className="activity-item-name">
        <strong>{item.gym_class.name}</strong>
        <span>HLV {item.gym_class.instructor}{item.gym_class.room_name ? ` · ${item.gym_class.room_name}` : ''}</span>
        {item.cancellation_reason === 'LATE_CANCELLATION' && <span className="muted">Lý do: Hủy muộn dưới {data.strikes?.late_cancellation_hours ?? 4} giờ</span>}
        {item.status === 'RELEASED_UNCLAIMED' && <span className="muted">Suất chưa điểm danh đã giải phóng: {item.release_reason ?? 'Liên hệ quầy'}</span>}
      </div>
      <div className="activity-time"><time dateTime={item.gym_class.starts_at}>{formatDate(item.gym_class.starts_at)}</time><span>{formatTime(item.gym_class.starts_at)}–{formatTime(item.gym_class.ends_at)}</span></div>
      <Status status={item.status} />
    </li>)}</ul> : <Empty>{tab === 'upcoming' ? 'Bạn chưa có lớp sắp tới nào.' : 'Bạn chưa đặt lớp nào.'}</Empty>)}
    {data && <Pagination offset={offset} total={data.bookings.total} limit={data.bookings.limit} onChange={setOffset} />}
  </div>;
}

export function AttendancePage() {
  const { session } = useSession();
  const token = session!.access_token;
  const member = session!.user.role === 'MEMBER';
  const [query, setQuery] = useState<string | null>(null);
  const [memberOffset, setMemberOffset] = useState(0);
  const [checking, setChecking] = useState<string | null>(null);
  const [closingId, setClosingId] = useState<string | null>(null);
  const [knownCheckoutTime, setKnownCheckoutTime] = useState(false);
  const [staleOnly, setStaleOnly] = useState(false);
  const [notice, setNotice] = useState({ message: '', good: false });
  const [offset, setOffset] = useState(0);
  const [openOffset, setOpenOffset] = useState(0);
  const [historyDate, setHistoryDate] = useState('');
  const load = useCallback(async () => {
    const filter = new URLSearchParams({ offset: String(offset) });
    if (!member && historyDate) filter.set('date', historyDate);
    const visits = await api<Page<Attendance>>(`/api/attendance${member ? '/me' : ''}?${filter}`, {}, token);
    const names = member ? {} : await memberLabels(visits.items.map(visit => visit.member_id), token);
    return { visits, names };
  }, [historyDate, member, offset, token]);
  const history = useRequest(load);
  const loadOpen = useCallback(async () => {
    if (member) return null;
    const params = new URLSearchParams({ offset: String(openOffset) });
    if (staleOnly) params.set('stale_only', 'true');
    const visits = await api<Page<Attendance>>(`/api/attendance/open?${params}`, {}, token);
    return { visits, names: await memberLabels(visits.items.map(visit => visit.member_id), token) };
  }, [member, openOffset, staleOnly, token]);
  const opened = useRequest(loadOpen);
  const lookup = useCallback(() => query === null ? Promise.resolve(null) : api<Page<User>>(
    `/api/members?${new URLSearchParams({ q: query, offset: String(memberOffset) })}`, {}, token,
  ), [query, memberOffset, token]);
  const members = useRequest(lookup);

  function searchMembers(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = String(new FormData(event.currentTarget).get('search')).trim();
    if (!next) {
      setQuery(null);
      setNotice({ message: 'Nhập mã, tên, email hoặc số điện thoại để tìm hội viên.', good: false });
      return;
    }
    setNotice({ message: '', good: false });
    if (query === next && memberOffset === 0) members.reload();
    setQuery(next);
    setMemberOffset(0);
  }

  async function checkIn(user: User) {
    setChecking(user.id);
    setNotice({ message: '', good: false });
    try {
      await api('/api/attendance/check-in', { method: 'POST', body: JSON.stringify({ member_id: user.id }) }, token);
      setNotice({ message: `Đã check-in cho ${user.display_name}.`, good: true });
      setOffset(0);
      setOpenOffset(0);
      history.reload();
      opened.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setChecking(null);
    }
  }

  async function checkOut(visit: Attendance) {
    setChecking(visit.id);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/attendance/${visit.id}/check-out`, { method: 'POST' }, token);
      setNotice({ message: 'Đã ghi giờ ra cho lượt tập.', good: true });
      setOpenOffset(0);
      setOffset(0);
      history.reload();
      opened.reload();
    } catch (reason) { setNotice({ message: errorText(reason), good: false }); }
    finally { setChecking(null); }
  }

  async function adminClose(event: FormEvent<HTMLFormElement>, visit: Attendance) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const reason = String(fields.get('reason') ?? '').trim();
    if (!reason) return;
    let actualOut: string | null = null;
    if (knownCheckoutTime) {
      const raw = String(fields.get('actual_checked_out_at') ?? '').trim();
      const parsed = new Date(`${raw}+07:00`);
      if (!raw || Number.isNaN(parsed.getTime())) {
        setNotice({ message: 'Vui lòng nhập giờ ra thực tế hợp lệ.', good: false });
        return;
      }
      actualOut = parsed.toISOString();
    }
    setChecking(visit.id);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/attendance/${visit.id}/close`, {
        method: 'POST',
        body: JSON.stringify({ reason, actual_checked_out_at: actualOut }),
      }, token);
      setClosingId(null);
      setKnownCheckoutTime(false);
      setNotice({ message: actualOut ? 'Đã đóng bất thường kèm giờ ra thực tế.' : 'Đã đóng bất thường (không ghi giả giờ ra).', good: true });
      setOpenOffset(0);
      setOffset(0);
      history.reload();
      opened.reload();
    } catch (reasonErr) {
      setNotice({ message: errorText(reasonErr), good: false });
    } finally {
      setChecking(null);
    }
  }

  return <div className="booking-workspace activity-workspace">
    <Heading title={member ? 'Lịch sử tập' : 'Vào và ra phòng tập'} />
    {member ? <HistoryTabs /> : <section className="attendance-search" aria-labelledby="attendance-search-title">
      <div className="attendance-search-title"><span><Search size={19} /></span><h2 id="attendance-search-title">Tìm hội viên</h2></div>
      <form className="attendance-search-form" onSubmit={searchMembers}>
        <input aria-label="Từ khóa tìm hội viên" name="search" placeholder="Mã hội viên, tên, email hoặc số điện thoại" required />
        <button className="button schedule-hero-action">Tìm kiếm <ChevronRight size={17} /></button>
      </form>
    </section>}
    {notice.message && <Notice {...notice} />}
    {!member && query !== null && <section className="attendance-search-results" aria-label="Kết quả tìm hội viên">
      {members.error && <LoadError message={members.error} retry={members.reload} />}
      {!members.data && !members.error && <Busy />}
      {members.data && (members.data.items.length ? <ul className="attendance-members">{members.data.items.map(user => <li key={user.id}>
        <span className="attendance-user-icon" aria-hidden="true">{user.display_name.trim().charAt(0).toLocaleUpperCase('vi-VN')}</span>
        <div className="activity-item-name"><strong>{user.display_name}</strong><span>{user.member_code && `${user.member_code} · `}{user.email}</span></div>
        {user.is_active ? <button type="button" disabled={checking !== null} className="button primary" onClick={() => checkIn(user)}>
          <DoorOpen size={16} /> {checking === user.id ? 'Đang xác nhận…' : 'Check-in'}
        </button> : <span className="status neutral">Tạm khóa</span>}
      </li>)}</ul> : <Empty>Không tìm thấy hội viên.</Empty>)}
      {members.data && <Pagination offset={memberOffset} total={members.data.total} limit={members.data.limit} onChange={setMemberOffset} />}
    </section>}
    {!member && <section className="attendance-log" aria-label="Các lượt đang mở">
      <div className="visit-history-heading">
        <div>
          <h2>Đang tập (ước tính theo phiên OPEN) {opened.data && <span className="muted">· {opened.data.visits.total}</span>}</h2>
          <small className="muted">Chỉ phản ánh số phiên OPEN trên hệ thống (không phải cảm biến đếm người vật lý). Nhân viên hỗ trợ check-in/out thủ công khi Kiosk lỗi hoặc điện thoại hết pin.</small>
        </div>
        <label className="check"><input type="checkbox" checked={staleOnly} onChange={e => { setStaleOnly(e.target.checked); setOpenOffset(0); }} /> Chỉ xem phiên quá hạn</label>
      </div>
      {opened.error && <LoadError message={opened.error} retry={opened.reload} />}
      {!opened.data && !opened.error && <Busy />}
      {opened.data && (opened.data.visits.items.length ? <ul className="attendance-members attendance-open-list">{opened.data.visits.items.map(visit => <li key={visit.id}>
        <div className="attendance-open-row">
          <span className="attendance-user-icon"><DoorOpen size={20} aria-hidden="true" /></span>
          <div className="activity-item-name">
            <strong>{opened.data!.names[visit.member_id]}</strong>
            <span>{formatDate(visit.checked_in_at)} · {formatTime(visit.checked_in_at)}</span>
            {visit.is_stale && <div><Status status="STALE" /></div>}
          </div>
          <div className="actions">
            <button type="button" className="button secondary" disabled={checking !== null} onClick={() => checkOut(visit)}><LogOut size={16} aria-hidden="true" /> {checking === visit.id ? 'Đang lưu…' : 'Check-out'}</button>
            <button type="button" className="button link-danger" disabled={checking !== null} onClick={() => { setClosingId(closingId === visit.id ? null : visit.id); setKnownCheckoutTime(false); }}>
              {closingId === visit.id ? 'Đóng mẫu' : 'Đóng bất thường'}
            </button>
          </div>
        </div>
        {closingId === visit.id && <form className="form-stack" onSubmit={e => adminClose(e, visit)}>
          <label>Lý do đóng phiên bất thường<input name="reason" maxLength={500} required placeholder="VD: Hội viên quên check-out khi rời phòng tập" /></label>
          <label className="check"><input type="checkbox" checked={knownCheckoutTime} onChange={e => setKnownCheckoutTime(e.target.checked)} /> Biết giờ ra thực tế (nếu bỏ chọn sẽ không ghi giả giờ ra)</label>
          {knownCheckoutTime && <label>Giờ ra thực tế (giờ Việt Nam)<input name="actual_checked_out_at" type="datetime-local" required /></label>}
          <div className="actions">
            <button className="button danger small" disabled={checking !== null}>{checking === visit.id ? 'Đang đóng…' : 'Xác nhận đóng phiên'}</button>
            <button type="button" className="button secondary small" onClick={() => setClosingId(null)}>Hủy</button>
          </div>
        </form>}
      </li>)}</ul> : <Empty>{staleOnly ? 'Không có phiên quá hạn nào.' : 'Chưa có lượt đang tập.'}</Empty>)}
      {opened.data && <Pagination {...opened.data.visits} onChange={setOpenOffset} />}
    </section>}
    <section aria-label="Lượt vào phòng" className="attendance-log">
      {!member && <div className="visit-history-heading"><h2>Lịch sử ra vào</h2><label>Ngày<input type="date" value={historyDate} onChange={event => { setHistoryDate(event.target.value); setOffset(0); }} /></label></div>}
      {history.error && <LoadError message={history.error} retry={history.reload} />}
      {!history.data && !history.error && <Busy />}
      {history.data && (history.data.visits.items.length ? <ul className="activity-list attendance-list">{history.data.visits.items.map(item => <li key={item.id}>
        <span className="attendance-user-icon" aria-hidden="true"><DoorOpen size={20} /></span>
        <div className="activity-item-name">
          <strong>{member ? formatDate(item.checked_in_at) : history.data!.names[item.member_id]}</strong>
          {!member && <span>{formatDate(item.checked_in_at)}</span>}
          <span>{formatTime(item.checked_in_at)}
            {item.checked_out_at ? ` – ${formatTime(item.checked_out_at)}` : item.closure_kind === 'ADMIN_UNKNOWN_TIME' ? ' · Không rõ giờ ra' : ''}
            {item.duration_seconds != null ? ` · ${item.duration_seconds < 60 ? `${item.duration_seconds} giây` : `${Math.floor(item.duration_seconds / 60)} phút`}` : ''}</span>
          {item.closure_reason && <span className="muted">Lý do đóng: {item.closure_reason}</span>}
        </div>
        <div className="roster-actions">
          {item.is_stale && <Status status="STALE" />}
          {item.closure_kind && item.closure_kind !== 'NORMAL'
            ? <Status status={item.closure_kind} />
            : <Status status={item.legacy_record ? 'LEGACY' : item.status ?? 'OPEN'} />}
        </div>
      </li>)}</ul> : <Empty>Chưa có lượt check-in.</Empty>)}
      {history.data && <Pagination {...history.data.visits} onChange={setOffset} />}
    </section>
  </div>;
}
