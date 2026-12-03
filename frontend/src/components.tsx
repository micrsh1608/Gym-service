import { Activity, AlertCircle, CircleCheck, Inbox, LoaderCircle } from 'lucide-react';
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { errorText } from './api';

export function Brand() {
  return <div className="brand"><span className="brand-icon"><Activity size={24} strokeWidth={2.5} aria-hidden="true" /></span><span>Gym<span>Flow</span></span></div>;
}

export function Heading({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return <header className="page-heading"><div><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>{actions}</header>;
}

export function Notice({ message, good = false }: { message: string; good?: boolean }) {
  const Icon = good ? CircleCheck : AlertCircle;
  return <div className={`notice ${good ? 'notice-good' : ''}`} role={good ? 'status' : 'alert'}><Icon size={19} aria-hidden="true" />{message}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><span className="empty-icon"><Inbox size={22} aria-hidden="true" /></span><p>{children}</p></div>;
}

export function Busy() {
  return <div className="empty" role="status"><span className="empty-icon"><LoaderCircle className="spin" size={22} aria-hidden="true" /></span><p>Đang tải dữ liệu…</p></div>;
}

export function Status({ status }: { status: string }) {
  const labels: Record<string, [string, string]> = {
    PAID: ['Đã thanh toán', 'success'], FAILED: ['Thất bại', 'error'], PENDING: ['Đang xác nhận', 'waiting'],
    PENDING_PAYMENT: ['Chờ thanh toán', 'waiting'], SCHEDULED: ['Đã lên lịch', 'neutral'],
    ACTIVE: ['Còn hiệu lực', 'success'], EXPIRED: ['Hết hạn', 'neutral'],
    BOOKED: ['Đã đặt', 'success'], CANCELLED: ['Đã hủy', 'neutral'],
    REVIEW: ['Chờ đối soát', 'waiting'], PAYMENT_FAILED: ['Thanh toán thất bại', 'error'],
    COMPLETED: ['Đã hoàn thành', 'success'], ATTENDED: ['Có mặt', 'success'], NO_SHOW: ['Vắng', 'neutral'],
    OPEN: ['Đang tập', 'success'], CLOSED: ['Đã ra về', 'neutral'], LEGACY: ['Lượt cũ', 'neutral'],
    STALE: ['Mở quá hạn', 'waiting'],
    ADMIN_KNOWN_TIME: ['Đóng bất thường (có giờ ra)', 'neutral'],
    ADMIN_UNKNOWN_TIME: ['Đóng bất thường (không rõ giờ ra)', 'waiting'],
    UNRESOLVED: ['Chưa xử lý', 'waiting'],
    ACKNOWLEDGED: ['Đã ghi nhận', 'neutral'],
    RESOLVED_WITH_EVIDENCE: ['Đã chốt có chứng cứ', 'success'],
    CONFIRMED_PAID: ['Xác nhận đã thu', 'success'],
    CONFIRMED_NOT_PAID: ['Xác nhận chưa thu', 'neutral'],
    STILL_UNKNOWN: ['Chưa xác định', 'waiting'],
    CONFLICT: ['Xung đột cần điều tra', 'error'],
    PROVIDER_UNAVAILABLE: ['Cổng thanh toán bận', 'error'],
    WAITING: ['Đang chờ chỗ', 'waiting'],
    OFFERED: ['Đang giữ chỗ (10p)', 'success'],
    ACCEPTED: ['Đã nhận chỗ', 'success'],
    WITHDRAWN: ['Đã rời hàng chờ', 'neutral'],
    LATE_CANCELLATION: ['Hủy muộn (<4h)', 'error'],
    REQUIRES_REVIEW: ['Chờ quầy xử lý', 'waiting'],
    RESOLVED: ['Đã xử lý ngoại lệ', 'success'],
    NEEDS_REVIEW: ['Cần rà soát lớp', 'waiting'],
    FINALIZED: ['Đã chốt lớp', 'success'],
    RELEASED_UNCLAIMED: ['Đã giải phóng suất', 'waiting'],
    REVOKED: ['Đã gỡ', 'neutral'],
    ENTRY: ['Cổng VÀO', 'success'],
    EXIT: ['Cổng RA', 'waiting'],
    BIDIRECTIONAL: ['Hai chiều', 'neutral'],
  };
  const [label, tone] = labels[status] ?? [status, 'neutral'];
  return <span className={`status ${tone}`}><span />{label}</span>;
}

export function useRequest<T>(load: () => Promise<T>) {
  const [result, setResult] = useState<{ source: typeof load; data?: T; error: string }>();
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    let current = true;
    load().then(value => { if (current) setResult({ source: load, data: value, error: '' }); }).catch(reason => {
      if (current) setResult(previous => ({ source: load, data: previous?.source === load ? previous.data : undefined, error: errorText(reason) }));
    });
    return () => { current = false; };
  }, [load, revision]);
  return { data: result?.source === load ? result.data : undefined, error: result?.source === load ? result.error : '', reload };
}

export function Pagination({ offset, total, limit, onChange }: { offset: number; total: number; limit: number; onChange: (value: number) => void }) {
  if (total <= limit && offset === 0) return null;
  return <nav className="pagination" aria-label="Phân trang">
    <button className="button secondary" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Trang trước</button>
    <span>{Math.min(offset + 1, total)}–{Math.min(offset + limit, total)} / {total}</span>
    <button className="button secondary" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Trang sau</button>
  </nav>;
}
