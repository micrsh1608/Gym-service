import {
  ArrowUpRight, CalendarCheck, CalendarDays, Check, ChevronRight, Clock3,
  DoorOpen, Plus, Search, Users,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, NavLink } from 'react-router-dom';
import {
  ApiError, api, errorText, formatDate, formatTime, localDate, localDatetime,
  type Attendance, type Booking, type GymClass, type MyBooking, type Page, type User,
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
  const [notice, setNotice] = useState({ message: '', good: false });
  const formSection = useRef<HTMLElement>(null);
  const load = useCallback(async () => {
    const search = new URLSearchParams({ offset: String(offset) });
    if (date) {
      const start = dateStart(date);
      search.set('from', start.toISOString());
      search.set('to', new Date(start.getTime() + dayLength).toISOString());
    } else {
      search.set('from', new Date().toISOString());
    }
    const [classes, bookings] = await Promise.all([
      api<Page<GymClass>>(`/api/classes?${search}`, {}, token),
      member ? getActiveBookings(token) : Promise.resolve(new Set<string>()),
    ]);
    return { classes, bookings };
  }, [date, member, offset, token]);
  const { data, error, reload } = useRequest(load);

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
        name: fields.get('name'), instructor: fields.get('instructor'),
        starts_at: starts.toISOString(), ends_at: ends.toISOString(), capacity: Number(fields.get('capacity')),
      }),
    }, current ? 'Đã cập nhật lớp.' : 'Đã thêm lớp.', () => setEditing(null));
  }

  const current = editing === 'new' ? null : editing;
  return <div className="booking-workspace">
    <header className="schedule-hero">
      <div>
        <h1>Lịch lớp</h1>
        <p>{member ? 'Chọn giờ tập và giữ chỗ cho lớp phù hợp với bạn.' : 'Quản lý giờ tập, huấn luyện viên và sức chứa từng lớp.'}</p>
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
          <label>Huấn luyện viên<input name="instructor" defaultValue={current?.instructor} maxLength={120} required /></label>
        </div>
        <div className="form-columns">
          <label>Bắt đầu (giờ Việt Nam)<input name="start" type="datetime-local" defaultValue={current ? localDatetime(current.starts_at) : undefined} required /></label>
          <label>Kết thúc (giờ Việt Nam)<input name="end" type="datetime-local" defaultValue={current ? localDatetime(current.ends_at) : undefined} required /></label>
        </div>
        <label>Sức chứa<input name="capacity" type="number" min="1" max="10000" defaultValue={current?.capacity} required /></label>
        <div className="actions">
          <button className="button primary" disabled={pending !== null}>{pending === 'save' ? 'Đang lưu…' : 'Lưu lớp'}</button>
          <button type="button" className="button secondary" onClick={() => setEditing(null)}>Đóng</button>
        </div>
      </form>
    </section>}
    {cancel && <section ref={formSection} tabIndex={-1} className="panel form-panel booking-class-form" aria-labelledby="class-cancel-title">
      <h2 id="class-cancel-title">Hủy lớp {cancel.name}?</h2>
      <p className="muted">Các chỗ đã đặt của lớp này sẽ được hủy.</p>
      {notice.message && !notice.good && <Notice {...notice} />}
      <div className="actions">
        <button className="button danger" disabled={pending !== null} onClick={() => change('cancel', `/api/classes/${cancel.id}`, { method: 'DELETE' }, 'Đã hủy lớp.', () => setCancel(null))}>{pending === 'cancel' ? 'Đang hủy…' : 'Xác nhận hủy'}</button>
        <button className="button secondary" onClick={() => setCancel(null)}>Giữ lớp</button>
      </div>
    </section>}
    <ScheduleDates date={date} onChange={selectDate} />
    {notice.message && (notice.good || (!editing && !cancel)) && <Notice {...notice} />}
    {error && <LoadError message={error} retry={reload} />}
    <section className="schedule-results" aria-labelledby="schedule-results-title">
      <div className="schedule-results-heading">
        <h2 id="schedule-results-title">{date ? `Lịch ngày ${formatDate(dateStart(date).toISOString())}` : 'Lớp sắp tới'}</h2>
        {data && <span>{data.classes.total} lớp</span>}
      </div>
      {!data && !error && <Busy />}
      {data && (data.classes.items.length ? <div className="schedule-card-grid">{data.classes.items.map(gymClass => {
        const booked = data.bookings.has(gymClass.id);
        const available = Math.max(0, gymClass.capacity - gymClass.booked_count);
        const now = Date.now();
        const started = Date.parse(gymClass.starts_at) <= now;
        const ended = Date.parse(gymClass.ends_at) <= now;
        const classTiming = ended ? 'Đã kết thúc' : 'Đã bắt đầu';
        return <article className="schedule-class-card" key={gymClass.id}>
          <div className="schedule-class-photo">
            <img src={classPhoto(gymClass.name)} alt="" loading="lazy" decoding="async" width="600" height="318" />
            <span className={`schedule-status ${booked ? 'booked' : ''} ${!available || started ? 'unavailable' : ''}`}>
              {booked ? <Check size={15} /> : <span className="schedule-status-dot" />}
              {booked ? 'Đã đặt' : started ? classTiming : available ? `Còn ${available} chỗ` : 'Hết chỗ'}
            </span>
          </div>
          <div className="schedule-card-body">
            <div className="schedule-class-name"><h3>{gymClass.name}</h3><p>HLV {gymClass.instructor}</p></div>
            <div className="schedule-class-time">
              <span><CalendarDays size={15} /><time dateTime={gymClass.starts_at}>{formatDate(gymClass.starts_at)}</time></span>
              <span><Clock3 size={15} /><span>{formatTime(gymClass.starts_at)}–{formatTime(gymClass.ends_at)}</span></span>
            </div>
            <div className="schedule-capacity">
              <div><Users size={15} /><span>{gymClass.booked_count}/{gymClass.capacity} chỗ đã đặt</span></div>
              <progress aria-label="Tỷ lệ chỗ đã đặt" value={gymClass.booked_count} max={gymClass.capacity} />
            </div>
            {member ? <button className={`button schedule-book-action ${booked ? 'secondary' : 'primary'}`} disabled={pending !== null || started || (!booked && !available)}
              onClick={() => change(gymClass.id, `/api/classes/${gymClass.id}/book`, { method: booked ? 'DELETE' : 'POST' }, booked ? 'Đã hủy đặt chỗ.' : 'Đã đặt chỗ thành công.')}>
              {pending === gymClass.id ? 'Đang xử lý…' : started ? classTiming : booked ? 'Hủy đặt chỗ' : available ? 'Đặt chỗ' : 'Hết chỗ'}
              {!booked && !started && available > 0 && pending !== gymClass.id && <ChevronRight size={16} />}
            </button> : <div className="actions schedule-staff-actions">
              <button className="button secondary" onClick={() => { setCancel(null); setEditing(gymClass); setNotice({ message: '', good: false }); }}>Chỉnh sửa</button>
              <button className="button link-danger" disabled={pending !== null || started} onClick={() => { setEditing(null); setCancel(gymClass); setNotice({ message: '', good: false }); }}>Hủy lớp</button>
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

export function BookingHistoryPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<MyBooking>>(`/api/bookings/me?offset=${offset}`, {}, token), [offset, token]);
  const { data, error, reload } = useRequest(load);
  return <div className="booking-workspace activity-workspace">
    <Heading title="Lịch sử tập" actions={<Link className="button secondary" to="/classes">Xem lịch lớp <ArrowUpRight size={16} /></Link>} />
    <HistoryTabs />
    {error && <LoadError message={error} retry={reload} />}
    {!data && !error && <Busy />}
    {data && (data.items.length ? <ul className="activity-list" aria-label="Lớp đã đặt">{data.items.map(item => <li key={item.id}>
      <img className="activity-thumbnail" src={classPhoto(item.gym_class.name)} alt="" loading="lazy" width="70" height="57" />
      <div className="activity-item-name"><strong>{item.gym_class.name}</strong><span>HLV {item.gym_class.instructor}</span></div>
      <div className="activity-time"><time dateTime={item.gym_class.starts_at}>{formatDate(item.gym_class.starts_at)}</time><span>{formatTime(item.gym_class.starts_at)}–{formatTime(item.gym_class.ends_at)}</span></div>
      <Status status={item.status} />
    </li>)}</ul> : <Empty>Bạn chưa đặt lớp nào.</Empty>)}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </div>;
}

export function AttendancePage() {
  const { session } = useSession();
  const token = session!.access_token;
  const member = session!.user.role === 'MEMBER';
  const [query, setQuery] = useState<string | null>(null);
  const [memberOffset, setMemberOffset] = useState(0);
  const [checking, setChecking] = useState<string | null>(null);
  const [notice, setNotice] = useState({ message: '', good: false });
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<Attendance>>(`/api/attendance${member ? '/me' : ''}?offset=${offset}`, {}, token), [member, offset, token]);
  const history = useRequest(load);
  const lookup = useCallback(() => query === null ? Promise.resolve(null) : api<Page<User>>(
    `/api/members?${new URLSearchParams({ q: query, offset: String(memberOffset) })}`, {}, token,
  ), [query, memberOffset, token]);
  const members = useRequest(lookup);

  function searchMembers(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = String(new FormData(event.currentTarget).get('search')).trim();
    if (!next) {
      setQuery(null);
      setNotice({ message: 'Nhập tên hoặc email để tìm hội viên.', good: false });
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
      history.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setChecking(null);
    }
  }

  return <div className="booking-workspace activity-workspace">
    <Heading title={member ? 'Lịch sử tập' : 'Check-in hội viên'} />
    {member ? <HistoryTabs /> : <section className="attendance-search" aria-labelledby="attendance-search-title">
      <div className="attendance-search-title"><span><Search size={19} /></span><h2 id="attendance-search-title">Tìm hội viên</h2></div>
      <form className="attendance-search-form" onSubmit={searchMembers}>
        <input aria-label="Tên hoặc email hội viên" name="search" placeholder="Tên hoặc email hội viên" required />
        <button className="button schedule-hero-action">Tìm kiếm <ChevronRight size={17} /></button>
      </form>
    </section>}
    {notice.message && <Notice {...notice} />}
    {!member && query !== null && <section className="attendance-search-results" aria-label="Kết quả tìm hội viên">
      {members.error && <LoadError message={members.error} retry={members.reload} />}
      {!members.data && !members.error && <Busy />}
      {members.data && (members.data.items.length ? <ul className="attendance-members">{members.data.items.map(user => <li key={user.id}>
        <span className="attendance-user-icon" aria-hidden="true">{user.display_name.trim().charAt(0).toLocaleUpperCase('vi-VN')}</span>
        <div className="activity-item-name"><strong>{user.display_name}</strong><span>{user.email}</span></div>
        {user.is_active ? <button type="button" disabled={checking !== null} className="button primary" onClick={() => checkIn(user)}>
          <DoorOpen size={16} /> {checking === user.id ? 'Đang xác nhận…' : 'Check-in'}
        </button> : <span className="status neutral">Tạm khóa</span>}
      </li>)}</ul> : <Empty>Không tìm thấy hội viên.</Empty>)}
      {members.data && <Pagination offset={memberOffset} total={members.data.total} limit={members.data.limit} onChange={setMemberOffset} />}
    </section>}
    <section aria-label="Lượt vào phòng" className="attendance-log">
      {!member && <h2>Lịch sử check-in</h2>}
      {history.error && <LoadError message={history.error} retry={history.reload} />}
      {!history.data && !history.error && <Busy />}
      {history.data && (history.data.items.length ? <ul className="activity-list attendance-list">{history.data.items.map(item => <li key={item.id}>
        <span className="attendance-user-icon" aria-hidden="true"><DoorOpen size={20} /></span>
        <div className="activity-item-name"><strong>{formatDate(item.checked_in_at)}</strong>{!member && <span>{item.member_id}</span>}</div>
        <div className="activity-time"><Clock3 size={16} /><time dateTime={item.checked_in_at}>{formatTime(item.checked_in_at)}</time></div>
      </li>)}</ul> : <Empty>Chưa có lượt check-in.</Empty>)}
      {history.data && <Pagination offset={offset} total={history.data.total} limit={history.data.limit} onChange={setOffset} />}
    </section>
  </div>;
}
