import { CalendarDays, Clock3, Plus, Search, Users } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';
import { Link, NavLink } from 'react-router-dom';
import { api, errorText, formatDate, formatTime, localDatetime, type Attendance, type Booking, type GymClass, type MyBooking, type Page, type User } from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';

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

export function ClassesPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const member = session!.user.role === 'MEMBER';
  const [editing, setEditing] = useState<GymClass | 'new' | null>(null);
  const [cancel, setCancel] = useState<GymClass | null>(null);
  const [busy, setBusy] = useState(false);
  const [offset, setOffset] = useState(0);
  const [date, setDate] = useState('');
  const [notice, setNotice] = useState({ message: '', good: false });
  const load = useCallback(async () => {
    const search = new URLSearchParams({ offset: String(offset) });
    if (date) {
      const start = new Date(`${date}T00:00:00+07:00`);
      search.set('from', start.toISOString());
      search.set('to', new Date(start.getTime() + 86400000).toISOString());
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

  async function change(path: string, options: RequestInit, message: string, after?: () => void) {
    setBusy(true);
    setNotice({ message: '', good: false });
    try {
      await api(path, options, token);
      after?.();
      setNotice({ message, good: true });
      reload();
    } catch (reason) { setNotice({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const starts_at = new Date(`${fields.get('start')}+07:00`).toISOString();
    const ends_at = new Date(`${fields.get('end')}+07:00`).toISOString();
    if (ends_at <= starts_at) {
      setNotice({ message: 'Giờ kết thúc phải sau giờ bắt đầu.', good: false });
      return;
    }
    const current = editing === 'new' ? null : editing;
    await change(current ? `/api/classes/${current.id}` : '/api/classes', {
      method: current ? 'PATCH' : 'POST',
      body: JSON.stringify({ name: fields.get('name'), instructor: fields.get('instructor'), starts_at, ends_at, capacity: Number(fields.get('capacity')) }),
    }, current ? 'Đã cập nhật lớp.' : 'Đã thêm lớp.', () => setEditing(null));
  }

  const current = editing === 'new' ? null : editing;
  return <><Heading title="Lịch lớp" subtitle={member ? 'Xem giờ tập và đặt chỗ cho các lớp sắp tới.' : 'Quản lý lịch tập, huấn luyện viên và số chỗ.'}
    actions={member ? <Link className="button secondary" to="/history/bookings">Lớp đã đặt</Link>
      : <button className="button primary" onClick={() => { setEditing('new'); setCancel(null); }}><Plus size={18} /> Thêm lớp</button>} />
    {notice.message && <Notice {...notice} />}{error && <Notice message={error} />}
    {editing && <section className="panel form-panel"><h2>{current ? 'Chỉnh sửa lớp' : 'Thêm lớp tập'}</h2><form key={current?.id ?? 'new'} className="form-stack" onSubmit={save}>
      <div className="form-columns"><label>Tên lớp<input name="name" defaultValue={current?.name} maxLength={120} required /></label><label>Huấn luyện viên<input name="instructor" defaultValue={current?.instructor} maxLength={120} required /></label></div>
      <div className="form-columns"><label>Bắt đầu (giờ Việt Nam)<input name="start" type="datetime-local" defaultValue={current ? localDatetime(current.starts_at) : undefined} required /></label><label>Kết thúc (giờ Việt Nam)<input name="end" type="datetime-local" defaultValue={current ? localDatetime(current.ends_at) : undefined} required /></label></div>
      <label>Sức chứa<input name="capacity" type="number" min="1" max="10000" defaultValue={current?.capacity} required /></label>
      <div className="actions"><button className="button primary" disabled={busy}>Lưu lớp</button><button type="button" className="button secondary" onClick={() => setEditing(null)}>Đóng</button></div>
    </form></section>}
    {cancel && <section className="panel form-panel"><h2>Hủy lớp {cancel.name}?</h2><p className="muted">Các chỗ đã đặt của lớp này sẽ được hủy.</p><div className="actions">
      <button className="button danger" disabled={busy} onClick={() => change(`/api/classes/${cancel.id}`, { method: 'DELETE' }, 'Đã hủy lớp.', () => setCancel(null))}>Xác nhận hủy</button>
      <button className="button secondary" onClick={() => setCancel(null)}>Giữ lớp</button>
    </div></section>}
    <div className="toolbar"><label><CalendarDays size={19} /> <span>Ngày tập</span><input type="date" value={date} onChange={event => { setDate(event.target.value); setOffset(0); }} /></label>
      {date && <button className="button secondary small" onClick={() => { setDate(''); setOffset(0); }}>Lịch sắp tới</button>}
      {data && <span className="toolbar-count">{data.classes.total} lớp</span>}
    </div>
    {!data && !error && <Busy />}
    {data && (data.classes.items.length ? <div className="card-grid">{data.classes.items.map(gymClass => {
      const booked = data.bookings.has(gymClass.id);
      const available = Math.max(0, gymClass.capacity - gymClass.booked_count);
      const started = Date.parse(gymClass.starts_at) <= Date.now();
      return <article className="panel class-card" key={gymClass.id}>
        <div className="class-card-top"><span className="item-icon"><CalendarDays size={21} /></span>{booked ? <Status status="BOOKED" /> : <span className={`availability ${!available ? 'neutral' : ''}`}>{available ? `Còn ${available} chỗ` : 'Hết chỗ'}</span>}</div>
        <h2>{gymClass.name}</h2><p className="muted">HLV {gymClass.instructor}</p>
        <div className="class-meta"><div><CalendarDays size={16} /> {formatDate(gymClass.starts_at)}</div><div><Clock3 size={16} /> {formatTime(gymClass.starts_at)}–{formatTime(gymClass.ends_at)}</div><div><Users size={16} /> {gymClass.booked_count}/{gymClass.capacity} chỗ đã đặt</div></div>
        {member ? <button className={`button ${booked ? 'secondary' : 'primary'}`} disabled={busy || started || (!booked && !available)} onClick={() => change(`/api/classes/${gymClass.id}/book`, { method: booked ? 'DELETE' : 'POST' }, booked ? 'Đã hủy đặt chỗ.' : 'Đã đặt chỗ thành công.')}>{started ? 'Lớp đã bắt đầu' : booked ? 'Hủy đặt chỗ' : 'Đặt chỗ'}</button> : <div className="actions"><button className="button secondary" onClick={() => { setCancel(null); setEditing(gymClass); }}>Chỉnh sửa</button><button className="button link-danger" disabled={busy || started} onClick={() => { setEditing(null); setCancel(gymClass); }}>Hủy lớp</button></div>}
      </article>;
    })}</div> : <Empty>{date ? 'Ngày này chưa có lớp.' : 'Chưa có lớp nào sắp tới.'}</Empty>)}
    {data && <Pagination offset={offset} total={data.classes.total} limit={data.classes.limit} onChange={setOffset} />}
  </>;
}

function HistoryTabs() {
  return <nav className="history-tabs" aria-label="Loại lịch sử tập">
    <NavLink end to="/history">Lượt vào phòng</NavLink>
    <NavLink to="/history/bookings">Lớp đã đặt</NavLink>
  </nav>;
}

export function BookingHistoryPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<MyBooking>>(`/api/bookings/me?offset=${offset}`, {}, token), [offset, token]);
  const { data, error, reload } = useRequest(load);
  return <><Heading title="Lịch sử tập" subtitle="Xem các lớp bạn đã đặt và trạng thái từng lượt." actions={<Link className="button secondary" to="/classes">Xem lịch lớp</Link>} /><HistoryTabs />
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {data && <section className="panel table-panel">{data.items.length ? <table><thead><tr><th>Lớp</th><th>Huấn luyện viên</th><th>Ngày và giờ</th><th>Trạng thái</th></tr></thead>
      <tbody>{data.items.map(item => <tr key={item.id}><td><strong>{item.gym_class.name}</strong></td><td>{item.gym_class.instructor}</td>
        <td>{formatDate(item.gym_class.starts_at)} · {formatTime(item.gym_class.starts_at)}–{formatTime(item.gym_class.ends_at)}</td>
        <td><Status status={item.status} /></td></tr>)}</tbody></table> : <Empty>Bạn chưa đặt lớp nào.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function AttendancePage() {
  const { session } = useSession();
  const token = session!.access_token;
  const member = session!.user.role === 'MEMBER';
  const [query, setQuery] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState({ message: '', good: false });
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<Attendance>>(`/api/attendance${member ? '/me' : ''}?offset=${offset}`, {}, token), [member, offset, token]);
  const history = useRequest(load);
  const lookup = useCallback(() => query === null ? Promise.resolve(null) : api<Page<User>>(`/api/members?q=${encodeURIComponent(query)}`, {}, token), [query, token]);
  const members = useRequest(lookup);

  async function checkIn(user: User) {
    setBusy(true);
    setNotice({ message: '', good: false });
    try {
      await api('/api/attendance/check-in', { method: 'POST', body: JSON.stringify({ member_id: user.id }) }, token);
      setNotice({ message: `Đã check-in cho ${user.display_name}.`, good: true });
      history.reload();
    } catch (reason) { setNotice({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  return <><Heading title={member ? 'Lịch sử tập' : 'Check-in hội viên'} subtitle={member ? 'Các lượt check-in của bạn tại GymFlow.' : 'Tra cứu hội viên trước khi xác nhận lượt tập.'} />
    {member && <HistoryTabs />}
    {!member && <><form className="search-form" onSubmit={event => { event.preventDefault(); setQuery(String(new FormData(event.currentTarget).get('search')).trim()); setNotice({ message: '', good: false }); }}>
      <Search size={20} /><input aria-label="Tên hoặc email hội viên" name="search" placeholder="Tên hoặc email hội viên" required /><button className="button primary">Tìm hội viên</button>
    </form>
    {members.error && <Notice message={members.error} />}
    {members.data && (members.data.items.length ? <div className="panel check-in-list">{members.data.items.map(user => <div key={user.id}><div><strong>{user.display_name}</strong><p className="muted">{user.email}</p></div><button disabled={busy} className="button secondary" onClick={() => checkIn(user)}>Check-in</button></div>)}</div> : <Empty>Không tìm thấy hội viên.</Empty>)}</>}
    {notice.message && <Notice {...notice} />}{history.error && <Notice message={history.error} />}{!history.data && !history.error && <Busy />}
    {history.data && <section className="panel table-panel">{history.data.items.length ? <table><thead><tr><th>Ngày</th><th>Giờ check-in</th>{!member && <th>Mã hội viên</th>}</tr></thead><tbody>
      {history.data.items.map(item => <tr key={item.id}><td>{formatDate(item.checked_in_at)}</td><td>{formatTime(item.checked_in_at)}</td>{!member && <td className="muted">{item.member_id}</td>}</tr>)}</tbody></table> : <Empty>Chưa có lượt check-in.</Empty>}</section>}
    {history.data && <Pagination offset={offset} total={history.data.total} limit={history.data.limit} onChange={setOffset} />}
  </>;
}
