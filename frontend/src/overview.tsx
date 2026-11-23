import { CalendarDays, ClipboardCheck, Ticket, Users } from 'lucide-react';
import { useCallback } from 'react';
import { Link } from 'react-router-dom';
import { api, formatDate, formatTime, localDate, type Attendance, type GymClass, type Page, type User } from './api';
import { Busy, Empty, Heading, Notice, useRequest } from './components';
import { useSession } from './session';

interface Stats { scheduled_class_count: number; booked_count: number }

export function OverviewPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const load = useCallback(async () => {
    const now = new Date();
    const from = encodeURIComponent(now.toISOString());
    const [members, stats, checkIns, classes] = await Promise.all([
      api<Page<User>>('/api/members?limit=1', {}, token),
      api<Stats>(`/api/classes/stats?from=${from}`, {}, token),
      api<Page<Attendance>>(`/api/attendance?date=${localDate(now)}&limit=1`, {}, token),
      api<Page<GymClass>>(`/api/classes?from=${from}&limit=5`, {}, token),
    ]);
    return { members: members.total, checkIns: checkIns.total, stats, classes: classes.items };
  }, [token]);
  const { data, error, reload } = useRequest(load);

  return <><Heading title="Tổng quan" subtitle="Số liệu hội viên, lịch lớp và lượt tập của phòng gym." />
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại số liệu</button></>}
    {!data && !error && <Busy />}
    {data && <>
      <div className="metric-grid">
        <section className="panel metric"><span className="item-icon"><Users size={20} /></span><p>Hội viên</p><strong>{data.members}</strong></section>
        <section className="panel metric"><span className="item-icon"><CalendarDays size={20} /></span><p>Lớp sắp tới</p><strong>{data.stats.scheduled_class_count}</strong></section>
        <section className="panel metric"><span className="item-icon"><Ticket size={20} /></span><p>Chỗ đã đặt</p><strong>{data.stats.booked_count}</strong></section>
        <section className="panel metric"><span className="item-icon"><ClipboardCheck size={20} /></span><p>Check-in hôm nay</p><strong>{data.checkIns}</strong></section>
      </div>
      <section className="panel schedule-panel">
        <header><h2>Lịch lớp sắp tới</h2><Link className="text-link" to="/classes">Xem lịch lớp</Link></header>
        {data.classes.length ? <ul>{data.classes.map(item => <li key={item.id}>
          <div><strong>{item.name}</strong><span className="muted">{formatDate(item.starts_at)} · {formatTime(item.starts_at)} · {item.instructor}</span></div>
          <span className="availability">{item.booked_count}/{item.capacity} đã đặt</span>
        </li>)}</ul> : <Empty>Chưa có lớp sắp tới.</Empty>}
      </section>
    </>}
  </>;
}
