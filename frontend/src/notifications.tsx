import { ArrowRight, Bell, CheckCheck, Clock3 } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { Link, NavLink } from 'react-router-dom';
import { api, errorText, formatDate, formatTime, type NotificationItem, type Page } from './api';
import { Busy, Empty, Heading, Notice, Pagination, useRequest } from './components';
import { useSession } from './session';

export function NotificationBell({ onNavigate }: { onNavigate?: () => void }) {
  const { session } = useSession();
  const token = session?.access_token;
  const [unread, setUnread] = useState(0);

  useEffect(() => {
    if (!token) {
      setUnread(0);
      return;
    }
    let active = true;
    const fetchCount = () => {
      if (document.hidden || navigator.onLine === false) return;
      api<{ unread_count: number }>('/api/notifications/me/unread-count', {}, token)
        .then(res => { if (active) setUnread(res.unread_count); })
        .catch(() => { /* ignore transient poll errors */ });
    };
    fetchCount();
    const timer = window.setInterval(fetchCount, 45_000);
    const onFocus = () => fetchCount();
    window.addEventListener('focus', onFocus);
    window.addEventListener('gymflow:notifications-updated', onFocus);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('gymflow:notifications-updated', onFocus);
    };
  }, [token]);

  return (
    <NavLink
      to="/notifications"
      className="button secondary small"
      aria-label={unread > 0 ? `Thông báo (${unread} chưa đọc)` : 'Thông báo'}
      onClick={onNavigate}
      style={{ position: 'relative', gap: '0.35rem', paddingInline: '0.65rem' }}
    >
      <Bell size={16} aria-hidden="true" />
      {unread > 0 && (
        <span
          style={{
            background: '#c92a2a',
            color: '#fff',
            borderRadius: '999px',
            padding: '0.05rem 0.4rem',
            fontSize: '0.72rem',
            fontWeight: 700,
            lineHeight: 1.3,
          }}
        >
          {unread > 99 ? '99+' : unread}
        </span>
      )}
    </NavLink>
  );
}

export function NotificationsPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState({ message: '', good: false });

  const load = useCallback(
    () => api<Page<NotificationItem>>(
      `/api/notifications/me?offset=${offset}&limit=20${unreadOnly ? '&unread_only=true' : ''}`,
      {},
      token,
    ),
    [offset, token, unreadOnly],
  );
  const { data, error, reload } = useRequest(load);

  async function markRead(id: string) {
    setBusyId(id);
    try {
      await api(`/api/notifications/${id}/read`, { method: 'POST' }, token);
      window.dispatchEvent(new Event('gymflow:notifications-updated'));
      reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setBusyId(null);
    }
  }

  async function markAllRead() {
    setBusyId('all');
    setNotice({ message: '', good: false });
    try {
      await api('/api/notifications/me/read-all', { method: 'POST' }, token);
      window.dispatchEvent(new Event('gymflow:notifications-updated'));
      setNotice({ message: 'Đã đánh dấu tất cả thông báo là đã đọc.', good: true });
      reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="booking-workspace">
      <Heading
        title="Trung tâm thông báo"
        subtitle="Theo dõi lời mời danh sách chờ, nhắc lịch tập, cập nhật thanh toán và nhắc gia hạn gói."
        actions={
          <div className="actions">
            <label className="check" style={{ marginRight: '0.5rem' }}>
              <input
                type="checkbox"
                checked={unreadOnly}
                onChange={e => { setUnreadOnly(e.target.checked); setOffset(0); }}
              />
              Chỉ xem chưa đọc
            </label>
            <button
              type="button"
              className="button secondary small"
              disabled={busyId !== null}
              onClick={() => void markAllRead()}
            >
              <CheckCheck size={15} aria-hidden="true" /> Đọc tất cả
            </button>
          </div>
        }
      />
      {notice.message && <Notice {...notice} />}
      {error && <Notice message={error} />}
      {!data && !error && <Busy />}
      {data && (data.items.length ? (
        <section className="panel operations-card" aria-label="Danh sách thông báo">
          <ul className="operations-list">
            {data.items.map(item => (
              <li
                key={item.id}
                style={{
                  flexDirection: 'column',
                  alignItems: 'stretch',
                  gap: '0.5rem',
                  background: item.read_at ? 'transparent' : '#f4fbf7',
                  borderLeft: item.read_at ? '3px solid transparent' : '3px solid #26734d',
                  paddingLeft: '0.75rem',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.75rem', flexWrap: 'wrap' }}>
                  <div>
                    <strong>{item.title}</strong>
                    <p className="muted" style={{ margin: '0.25rem 0 0' }}>{item.body}</p>
                    <small className="muted" style={{ display: 'inline-flex', alignItems: 'center', gap: '0.35rem', marginTop: '0.3rem' }}>
                      <Clock3 size={13} aria-hidden="true" />
                      {formatDate(item.created_at)} · {formatTime(item.created_at)}
                      {item.expires_at ? ` · Hạn: ${formatDate(item.expires_at)} ${formatTime(item.expires_at)}` : ''}
                      {item.is_expired ? ' · (Đã hết hạn)' : ''}
                    </small>
                  </div>
                  <div className="actions" style={{ alignItems: 'center' }}>
                    {!item.read_at && (
                      <button
                        type="button"
                        className="button secondary small"
                        disabled={busyId !== null}
                        onClick={() => void markRead(item.id)}
                      >
                        Đã đọc
                      </button>
                    )}
                    {item.action_route && !item.is_expired && (
                      <Link
                        className="button primary small"
                        to={item.action_route}
                        onClick={() => { if (!item.read_at) void markRead(item.id); }}
                      >
                        Mở ngay <ArrowRight size={14} aria-hidden="true" />
                      </Link>
                    )}
                  </div>
                </div>
              </li>
            ))}
          </ul>
          <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />
        </section>
      ) : (
        <Empty>{unreadOnly ? 'Bạn không có thông báo chưa đọc nào.' : 'Bạn chưa có thông báo nào.'}</Empty>
      ))}
    </div>
  );
}
