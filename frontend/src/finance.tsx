import { ArrowLeft, ArrowRight, Banknote, CreditCard, FlaskConical, RefreshCw, Search, ShieldAlert } from 'lucide-react';
import { useCallback, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  api, errorText, formatDate, formatMoney, formatTime, localDate,
  type AuditLog, type FinanceStats, type FulfillmentReviewItem, type Page, type Payment, type Receipt, type ReconcileResult,
  type StaffCashSummary, type User,
} from './api';
import { ReceiptDetails, providerName } from './commerce';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';

interface FinanceAttempt {
  id: string;
  txn_ref: string;
  provider?: 'MOCK' | 'VNPAY' | 'SEPAY';
  payment_code?: string | null;
  status: string;
  provider_transaction_no: string | null;
  provider_response_code?: string | null;
  provider_transaction_status?: string | null;
  provider_transaction_date?: string | null;
  last_reconciled_at?: string | null;
  last_reconcile_outcome?: string | null;
  review_reason: string | null;
  created_at: string;
  expires_at: string;
}

interface FinanceReviewRecord {
  id: string;
  source?: 'IPN' | 'QUERYDR' | 'SYSTEM' | 'SEPAY_WEBHOOK' | 'SEPAY_API';
  reason: string;
  provider_transaction_no: string | null;
  amount_vnd: number;
  provider_response_code: string;
  provider_transaction_status: string;
  observed_at: string;
  resolution_status?: 'UNRESOLVED' | 'ACKNOWLEDGED' | 'RESOLVED_WITH_EVIDENCE';
  resolved_at?: string | null;
  resolved_by?: string | null;
  resolution_note?: string | null;
  resolution_evidence_ref?: string | null;
}

interface FinanceOrder extends Payment {
  attempts: FinanceAttempt[];
  review_records: FinanceReviewRecord[];
  receipt: Receipt | null;
  needs_review?: boolean;
  can_reconcile?: boolean;
}

function range(from: string, to: string) {
  const start = new Date(`${from}T00:00:00+07:00`);
  const end = new Date(`${to}T00:00:00+07:00`);
  end.setUTCDate(end.getUTCDate() + 1);
  return new URLSearchParams({ from_at: start.toISOString(), to_at: end.toISOString() });
}

const reconcileOutcomeText: Record<ReconcileResult['outcome'], { text: string; good: boolean }> = {
  CONFIRMED_PAID: { text: 'Đối soát xác nhận đã thanh toán thành công. Đơn đã chốt PAID và phát sự kiện kích hoạt gói qua Outbox.', good: true },
  CONFIRMED_NOT_PAID: { text: 'Đối soát xác nhận giao dịch chưa thu tiền. Lần thanh toán đã đóng FAILED và mở lại cho hội viên thử lại an toàn.', good: true },
  STILL_UNKNOWN: { text: 'Cổng thanh toán chưa xác nhận dứt khoát kết quả giao dịch. Đơn tiếp tục giữ trạng thái REVIEW.', good: false },
  CONFLICT: { text: 'Phát hiện xung đột đối soát (VD: lệch số tiền, chuyển khoản muộn hoặc trùng giao dịch). Đã lưu bằng chứng review.', good: false },
  PROVIDER_UNAVAILABLE: { text: 'Không thể kết nối cổng đối soát hoặc thiếu cấu hình credentials. Đơn giữ nguyên REVIEW.', good: false },
};

function FinanceTotals({ stats, from, to, onShowBacklog }: { stats: FinanceStats; from: string; to: string; onShowBacklog: () => void }) {
  const backlog = stats.review_backlog_count ?? stats.review_count;
  const lateCount = stats.unresolved_late_success_count ?? 0;
  const totals = [
    { label: 'Tiền mặt đã thu', note: 'Doanh thu thực tế', value: formatMoney(stats.cash_paid_amount_vnd), icon: Banknote },
    { label: 'SePay VietQR (Test)', note: 'Chế độ mô phỏng Test mode', value: formatMoney(stats.sepay_test_paid_amount_vnd ?? 0), icon: CreditCard },
    { label: 'VNPay Sandbox (Lịch sử)', note: 'Lịch sử cổng cũ', value: formatMoney(stats.vnpay_sandbox_paid_amount_vnd), icon: CreditCard },
    { label: 'Mô phỏng (Dev/Test)', note: 'Không tính doanh thu thực', value: formatMoney(stats.mock_paid_amount_vnd), icon: FlaskConical },
    {
      label: 'Backlog đối soát (toàn thời gian)',
      note: lateCount > 0 ? `Gồm ${lateCount} đơn có bằng chứng muộn/trùng` : 'Tất cả đơn REVIEW chưa giải quyết',
      value: String(backlog),
      icon: ShieldAlert,
      action: backlog > 0,
    },
  ];
  return <>
    <div className="card-grid finance-totals">{totals.map(({ label, note, value, icon: Icon, action }) => <section className="panel finance-metric" key={label}>
      <span className="item-icon"><Icon size={20} aria-hidden="true" /></span>
      <p className="muted">{label}</p>
      <strong className="money">{value}</strong>
      <small className="muted">{note}</small>
      {action && <button type="button" className="button secondary small" onClick={onShowBacklog}>Xem toàn bộ backlog</button>}
    </section>)}</div>
    <section className="panel finance-counts-wrap">
      <p className="muted" style={{ margin: '0 0 0.5rem' }}>
        Thống kê theo kỳ lọc (giờ Việt Nam UTC+7): <strong>{from}</strong> đến <strong>{to}</strong>
        {stats.created_orders_count != null && ` · Tổng đơn tạo trong kỳ: ${stats.created_orders_count}`}
      </p>
      <dl className="finance-counts" style={{ margin: 0 }}>
        <div><dt>Đã thu</dt><dd>{stats.paid_count}</dd></div>
        <div><dt>Đang chờ</dt><dd>{stats.pending_count}</dd></div>
        <div><dt>Đối soát trong kỳ</dt><dd>{stats.review_count}</dd></div>
        <div><dt>Thất bại</dt><dd>{stats.failed_count}</dd></div>
        <div><dt>Đã hủy</dt><dd>{stats.cancelled_count}</dd></div>
      </dl>
    </section>
  </>;
}

export function FinancePage() {
  const { session } = useSession();
  const token = session!.access_token;
  const today = localDate(new Date());
  const [formFrom, setFormFrom] = useState(today);
  const [formTo, setFormTo] = useState(today);
  const [formProvider, setFormProvider] = useState('');
  const [formStatus, setFormStatus] = useState('');
  const [formNeedsReview, setFormNeedsReview] = useState(false);
  const [formIgnoreDate, setFormIgnoreDate] = useState(false);
  const [memberSearch, setMemberSearch] = useState('');
  const [memberResults, setMemberResults] = useState<User[] | null>(null);
  const [selectedMember, setSelectedMember] = useState<User | null>(null);
  const [searchingMember, setSearchingMember] = useState(false);

  const [filters, setFilters] = useState({
    from: today, to: today, provider: '', status: '', member_id: '', needsReview: false, ignoreDate: false,
  });
  const [offset, setOffset] = useState(0);
  const [auditOffset, setAuditOffset] = useState(0);
  const [notice, setNotice] = useState('');
  const [resolvingSubId, setResolvingSubId] = useState<string | null>(null);
  const [subNotice, setSubNotice] = useState({ message: '', good: false });
  const [savingSubResolve, setSavingSubResolve] = useState(false);

  const { from, to } = filters;
  const loadStats = useCallback(() => api<FinanceStats>(`/api/payments/admin/stats?${range(from, to)}`, {}, token), [from, to, token]);
  const loadOrders = useCallback(() => {
    const query = filters.ignoreDate ? new URLSearchParams() : range(filters.from, filters.to);
    for (const key of ['provider', 'status', 'member_id'] as const) if (filters[key]) query.set(key, filters[key]);
    if (filters.needsReview) query.set('needs_review', 'true');
    query.set('offset', String(offset));
    return api<Page<Payment>>(`/api/payments/admin/orders?${query}`, {}, token);
  }, [filters, offset, token]);
  const loadStaffCash = useCallback(async () => {
    const [summary, staffPage] = await Promise.all([
      api<StaffCashSummary>(`/api/payments/admin/cash-by-staff?${range(from, to)}`, {}, token),
      api<Page<User>>('/api/staff?limit=100', {}, token).catch(() => ({ items: [], total: 0, limit: 100, offset: 0 })),
    ]);
    const names = Object.fromEntries(staffPage.items.map(item => [item.id, `${item.display_name} (${item.email})`]));
    if (session?.user) names[session.user.id] = `${session.user.display_name} (Admin)`;
    return { summary, names };
  }, [from, to, token, session]);
  const loadAudit = useCallback(() => api<Page<AuditLog>>(`/api/payments/admin/audit-logs?limit=10&offset=${auditOffset}`, {}, token), [auditOffset, token]);
  const loadSubReviewQueue = useCallback(() => api<Page<FulfillmentReviewItem>>('/api/subscriptions/review-queue?limit=20', {}, token), [token]);

  const stats = useRequest(loadStats);
  const orders = useRequest(loadOrders);
  const staffCash = useRequest(loadStaffCash);
  const auditLogs = useRequest(loadAudit);
  const subReviewQueue = useRequest(loadSubReviewQueue);

  async function resolveSubReview(event: FormEvent<HTMLFormElement>, subId: string) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const note = String(fields.get('note') ?? '').trim();
    const evidenceRef = String(fields.get('evidence_ref') ?? '').trim();
    if (!note) return;
    setSavingSubResolve(true);
    setSubNotice({ message: '', good: false });
    try {
      await api(`/api/subscriptions/${subId}/resolve-review`, {
        method: 'POST',
        body: JSON.stringify({ note, evidence_ref: evidenceRef || null }),
      }, token);
      setResolvingSubId(null);
      setSubNotice({ message: 'Đã ghi nhận xử lý ngoại lệ cấp gói add-on vào nhật ký kiểm toán.', good: true });
      subReviewQueue.reload();
    } catch (reason) {
      setSubNotice({ message: errorText(reason), good: false });
    } finally {
      setSavingSubResolve(false);
    }
  }

  async function findMembers() {
    const q = memberSearch.trim();
    if (!q) { setMemberResults(null); return; }
    setSearchingMember(true);
    try {
      const page = await api<Page<User>>(`/api/members?${new URLSearchParams({ q, limit: '8' })}`, {}, token);
      setMemberResults(page.items);
    } catch (reason) {
      setNotice(errorText(reason));
    } finally {
      setSearchingMember(false);
    }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!formIgnoreDate && formFrom > formTo) {
      setNotice('Ngày kết thúc phải từ ngày bắt đầu trở đi.');
      return;
    }
    setNotice('');
    setOffset(0);
    setFilters({
      from: formFrom, to: formTo, provider: formProvider, status: formStatus,
      member_id: selectedMember?.id ?? '', needsReview: formNeedsReview, ignoreDate: formIgnoreDate,
    });
  }

  function showAllBacklog() {
    setFormNeedsReview(true);
    setFormIgnoreDate(true);
    setFormStatus('');
    setFormProvider('');
    setSelectedMember(null);
    setMemberResults(null);
    setOffset(0);
    setNotice('');
    setFilters(prev => ({
      ...prev, provider: '', status: '', member_id: '', needsReview: true, ignoreDate: true,
    }));
  }

  return <><Heading title="Tài chính" subtitle="Tra cứu giao dịch, đối soát SePay API v2 / VNPay QueryDR, ngoại lệ add-on và kiểm toán theo giờ Việt Nam (UTC+7)." />
    {notice && <Notice message={notice} />}
    <form className="panel form-stack finance-filter" onSubmit={search}>
      <div className="form-columns">
        <label>Từ ngày<input type="date" name="from" value={formFrom} onChange={e => setFormFrom(e.target.value)} disabled={formIgnoreDate} required={!formIgnoreDate} /></label>
        <label>Đến ngày<input type="date" name="to" value={formTo} onChange={e => setFormTo(e.target.value)} disabled={formIgnoreDate} required={!formIgnoreDate} /></label>
      </div>
      <div className="form-columns">
        <label>Phương thức<select name="provider" value={formProvider} onChange={e => setFormProvider(e.target.value)}>
          <option value="">Tất cả</option><option value="CASH">Tiền mặt</option><option value="SEPAY">SePay VietQR (Test)</option><option value="VNPAY">VNPay (Lịch sử)</option><option value="MOCK">Mô phỏng</option>
        </select></label>
        <label>Trạng thái<select name="status" value={formStatus} onChange={e => setFormStatus(e.target.value)}>
          <option value="">Tất cả</option><option value="PENDING">Đang chờ</option><option value="REVIEW">Đối soát</option><option value="PAID">Đã thu</option><option value="FAILED">Thất bại</option><option value="CANCELLED">Đã hủy</option>
        </select></label>
      </div>
      <div>
        <label>Lọc theo hội viên (tìm theo mã GF, tên, email, SĐT)
          <div className="actions" style={{ marginTop: '0.35rem' }}>
            <input value={memberSearch} onChange={e => setMemberSearch(e.target.value)} placeholder="VD: GF-..., Nguyễn Minh Anh, 090..." maxLength={120} />
            <button type="button" className="button secondary" disabled={searchingMember} onClick={findMembers}>
              <Search size={16} aria-hidden="true" /> {searchingMember ? 'Đang tìm…' : 'Tìm hội viên'}
            </button>
            {selectedMember && <button type="button" className="button secondary" onClick={() => { setSelectedMember(null); setMemberResults(null); }}>Bỏ chọn</button>}
          </div>
        </label>
        {selectedMember && <p className="muted" style={{ marginTop: '0.35rem' }}>Đang lọc: <strong>{selectedMember.display_name}</strong>{selectedMember.member_code ? ` · ${selectedMember.member_code}` : ''} ({selectedMember.email})</p>}
        {memberResults && (memberResults.length ? <ul className="operations-list" style={{ marginTop: '0.5rem' }}>{memberResults.map(m => <li key={m.id}>
          <div><strong>{m.display_name}</strong><small>{m.member_code ? `${m.member_code} · ` : ''}{m.email}</small></div>
          <button type="button" className="button secondary small" onClick={() => { setSelectedMember(m); setMemberResults(null); }}>Chọn</button>
        </li>)}</ul> : <p className="muted" style={{ marginTop: '0.35rem' }}>Không tìm thấy hội viên phù hợp.</p>)}
      </div>
      <div className="form-columns">
        <label className="check"><input type="checkbox" name="needs_review" checked={formNeedsReview} onChange={e => setFormNeedsReview(e.target.checked)} /> Chỉ xem đơn cần đối soát</label>
        <label className="check"><input type="checkbox" name="ignore_date" checked={formIgnoreDate} onChange={e => setFormIgnoreDate(e.target.checked)} /> Xem toàn thời gian (bỏ giới hạn ngày)</label>
      </div>
      <div className="actions">
        <button className="button primary">Áp dụng bộ lọc</button>
        <button type="button" className="button secondary" onClick={showAllBacklog}>Toàn bộ backlog đối soát</button>
      </div>
    </form>

    {stats.error && <><Notice message={stats.error} /><button className="button secondary" onClick={stats.reload}>Tải lại thống kê</button></>}
    {!stats.data && !stats.error && <Busy />}
    {stats.data && <FinanceTotals stats={stats.data} from={filters.from} to={filters.to} onShowBacklog={showAllBacklog} />}

    {orders.error && <><Notice message={orders.error} /><button className="button secondary" onClick={orders.reload}>Tải lại giao dịch</button></>}
    {!orders.data && !orders.error && <Busy />}
    {orders.data && <section className="panel table-panel commerce-table" aria-label="Danh sách giao dịch">
      {filters.ignoreDate && <p className="muted" style={{ padding: '0.75rem 1rem 0', margin: 0 }}>Đang hiển thị đơn toàn thời gian ({orders.data.total} đơn).</p>}
      {orders.data.items.length ? <table>
        <thead><tr><th>Ngày giao dịch</th><th>Phương thức</th><th>Số tiền</th><th>Trạng thái</th><th>Chi tiết</th></tr></thead>
        <tbody>{orders.data.items.map(item => <tr key={item.id}>
          <td data-label="Ngày giao dịch">{formatDate(item.paid_at ?? item.created_at)}</td><td data-label="Phương thức">{providerName(item.provider)}</td>
          <td data-label="Số tiền"><strong className="money">{formatMoney(item.amount_vnd)}</strong></td><td data-label="Trạng thái"><Status status={item.status} /></td>
          <td data-label="Chi tiết"><Link className="text-link commerce-table-link" to={`/finance/${item.id}`}>Mở đơn <ArrowRight size={15} aria-hidden="true" /></Link></td>
        </tr>)}</tbody>
      </table> : <Empty>Không có giao dịch trong bộ lọc này.</Empty>}
    </section>}
    {orders.data && <Pagination {...orders.data} onChange={setOffset} />}

    <section className="panel operations-card finance-detail" aria-labelledby="cash-by-staff-title">
      <div className="schedule-results-heading">
        <h2 id="cash-by-staff-title">Thu tiền mặt theo nhân viên</h2>
        {staffCash.data && <strong className="money">{formatMoney(staffCash.data.summary.total_amount_vnd)} ({staffCash.data.summary.total_receipt_count} biên nhận)</strong>}
      </div>
      {staffCash.error && <Notice message={staffCash.error} />}
      {!staffCash.data && !staffCash.error && <Busy />}
      {staffCash.data && (staffCash.data.summary.items.length ? <ul className="operations-list">{staffCash.data.summary.items.map(item => <li key={item.staff_id}>
        <div><strong>{staffCash.data!.names[item.staff_id] ?? item.staff_id}</strong><small>{item.receipt_count} biên nhận trong kỳ lọc</small></div>
        <strong className="money">{formatMoney(item.total_amount_vnd)}</strong>
      </li>)}</ul> : <Empty>Chưa có biên nhận tiền mặt trong khoảng ngày đã chọn.</Empty>)}
    </section>

    <section className="panel operations-card finance-detail" aria-labelledby="sub-review-queue-title">
      <div className="schedule-results-heading">
        <h2 id="sub-review-queue-title">Ngoại lệ cấp gói add-on (Fulfillment Review Queue)</h2>
        <button type="button" className="button secondary small" onClick={subReviewQueue.reload}>Làm mới</button>
      </div>
      <p className="muted" style={{ marginTop: 0 }}>
        Các giao dịch add-on đã thanh toán (`PAID`) nhưng gói gốc đã hết hạn trước khi kích hoạt, cần hoàn tiền thủ công hoặc xử lý tại quầy (không tự động cộng thêm thời hạn).
      </p>
      {subNotice.message && <Notice {...subNotice} />}
      {subReviewQueue.error && <Notice message={subReviewQueue.error} />}
      {!subReviewQueue.data && !subReviewQueue.error && <Busy />}
      {subReviewQueue.data && (subReviewQueue.data.items.length ? (
        <ul className="operations-list">
          {subReviewQueue.data.items.map(item => (
            <li key={item.id} style={{ flexDirection: 'column', alignItems: 'stretch', gap: '0.6rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.75rem', flexWrap: 'wrap' }}>
                <div>
                  <strong>{item.plan_name} · {formatMoney(item.amount_vnd)}</strong>
                  <small style={{ display: 'block' }}>
                    Hội viên: <Link className="text-link" to={`/members/${item.member_id}`}>{item.member_id}</Link>
                    {item.payment_order_id ? <> · Đơn: <Link className="text-link" to={`/finance/${item.payment_order_id}`}>{item.payment_order_id.slice(0, 8)}…</Link></> : ''}
                  </small>
                  {item.fulfillment_reason && <small style={{ display: 'block', color: '#9a3412' }}>Lý do: {item.fulfillment_reason}</small>}
                  {item.fulfillment_resolution_note && <small style={{ display: 'block' }}>Đã xử lý: {item.fulfillment_resolution_note}</small>}
                </div>
                <div className="roster-actions">
                  <Status status={item.fulfillment_status ?? item.status} />
                  {(item.fulfillment_status === 'REQUIRES_REVIEW' || item.status === 'REQUIRES_REVIEW') && (
                    <button
                      type="button"
                      className="button primary small"
                      onClick={() => setResolvingSubId(resolvingSubId === item.id ? null : item.id)}
                    >
                      {resolvingSubId === item.id ? 'Đóng' : 'Đánh dấu đã xử lý'}
                    </button>
                  )}
                </div>
              </div>
              {resolvingSubId === item.id && (
                <form className="form-stack" onSubmit={e => void resolveSubReview(e, item.id)}>
                  <label>Ghi chú xử lý (bắt buộc)
                    <textarea name="note" rows={2} maxLength={500} required placeholder="VD: Đã hoàn tiền mặt 50.000 đ tại quầy / đã bù quyền vào gói mới" />
                  </label>
                  <label>Mã tham chiếu biên nhận / hoàn tiền (tùy chọn)
                    <input name="evidence_ref" maxLength={120} placeholder="VD: REFUND-ADDON-2026-01" />
                  </label>
                  <div className="actions">
                    <button className="button primary small" disabled={savingSubResolve}>{savingSubResolve ? 'Đang lưu…' : 'Xác nhận đã xử lý'}</button>
                    <button type="button" className="button secondary small" disabled={savingSubResolve} onClick={() => setResolvingSubId(null)}>Hủy</button>
                  </div>
                </form>
              )}
            </li>
          ))}
        </ul>
      ) : <Empty>Không có giao dịch add-on nào cần xử lý ngoại lệ.</Empty>)}
    </section>

    <section className="panel operations-card finance-detail" aria-labelledby="payment-audit-title">
      <div className="schedule-results-heading">
        <h2 id="payment-audit-title">Nhật ký kiểm toán thanh toán</h2>
        <button type="button" className="button secondary small" onClick={auditLogs.reload}>Làm mới</button>
      </div>
      {auditLogs.error && <Notice message={auditLogs.error} />}
      {!auditLogs.data && !auditLogs.error && <Busy />}
      {auditLogs.data && (auditLogs.data.items.length ? <ul className="operations-list">{auditLogs.data.items.map(log => <li key={log.id}>
        <div>
          <strong>{log.action}</strong>
          <small>{log.resource_type} · {log.resource_id} · Vai trò: {log.actor_role}</small>
          {log.reason && <small>Lý do: {log.reason}</small>}
          <small>{formatDate(log.created_at)} · {formatTime(log.created_at)} · Corr: {log.correlation_id}</small>
        </div>
      </li>)}</ul> : <Empty>Chưa có bản ghi kiểm toán thanh toán.</Empty>)}
      {auditLogs.data && <Pagination {...auditLogs.data} onChange={setAuditOffset} />}
    </section>
  </>;
}

export function FinanceDetailPage() {
  const { id } = useParams();
  const { session } = useSession();
  const token = session!.access_token;
  const load = useCallback(() => api<FinanceOrder>(`/api/payments/admin/orders/${id}`, {}, token), [id, token]);
  const { data, error, reload } = useRequest(load);
  const memberId = data?.member_id;
  const loadMember = useCallback(() => memberId ? api<User>(`/api/members/${memberId}`, {}, token) : Promise.resolve(null), [memberId, token]);
  const member = useRequest(loadMember);

  const [reconciling, setReconciling] = useState<string | null>(null);
  const [reconcileResult, setReconcileResult] = useState<ReconcileResult | null>(null);
  const [resolvingRecordId, setResolvingRecordId] = useState<string | null>(null);
  const [savingResolution, setSavingResolution] = useState(false);
  const [resolutionStatus, setResolutionStatus] = useState<'ACKNOWLEDGED' | 'RESOLVED_WITH_EVIDENCE'>('ACKNOWLEDGED');
  const [notice, setNotice] = useState({ message: '', good: false });

  async function reconcile(attemptId?: string) {
    if (!id) return;
    setReconciling(attemptId ?? 'latest');
    setNotice({ message: '', good: false });
    try {
      const result = await api<ReconcileResult>(`/api/payments/admin/orders/${id}/reconcile`, {
        method: 'POST',
        body: JSON.stringify(attemptId ? { attempt_id: attemptId } : {}),
      }, token);
      setReconcileResult(result);
      const info = reconcileOutcomeText[result.outcome];
      setNotice({ message: info.text, good: info.good });
      reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setReconciling(null);
    }
  }

  async function submitResolution(event: FormEvent<HTMLFormElement>, recordId: string) {
    event.preventDefault();
    if (!id) return;
    const fields = new FormData(event.currentTarget);
    const note = String(fields.get('note') ?? '').trim();
    const evidenceRef = String(fields.get('evidence_ref') ?? '').trim();
    if (!note) return;
    if (resolutionStatus === 'RESOLVED_WITH_EVIDENCE' && !evidenceRef) {
      setNotice({ message: 'Cần nhập mã tham chiếu bằng chứng khi đánh dấu Đã xử lý có bằng chứng.', good: false });
      return;
    }
    setSavingResolution(true);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/payments/admin/orders/${id}/review-records/${recordId}/resolution`, {
        method: 'POST',
        body: JSON.stringify({
          resolution_status: resolutionStatus,
          note,
          evidence_ref: evidenceRef || null,
        }),
      }, token);
      setResolvingRecordId(null);
      setNotice({ message: 'Đã lưu ghi nhận đối soát ngoại lệ vào nhật ký kiểm toán.', good: true });
      reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setSavingResolution(false);
    }
  }

  return <><Link className="back-link" to="/finance"><ArrowLeft size={17} aria-hidden="true" /> Tài chính</Link>
    <Heading title="Chi tiết giao dịch" subtitle={data?.id}
      actions={data?.can_reconcile && <button type="button" className="button primary" disabled={reconciling !== null} onClick={() => reconcile()}>
        <RefreshCw size={16} aria-hidden="true" /> {reconciling === 'latest' ? 'Đang đối soát…' : data.provider === 'SEPAY' ? 'Đối soát SePay API v2' : 'Đối soát VNPay (QueryDR)'}
      </button>} />
    {notice.message && <Notice {...notice} />}
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {reconcileResult && <section className="panel operations-card finance-detail" aria-label="Kết quả đối soát QueryDR">
      <div className="schedule-results-heading">
        <h2>Kết quả QueryDR gần nhất</h2>
        <Status status={reconcileResult.outcome} />
      </div>
      <dl className="details">
        <div><dt>Mã yêu cầu</dt><dd>{reconcileResult.evidence.request_id}</dd></div>
        <div><dt>TxnRef</dt><dd>{reconcileResult.evidence.txn_ref}</dd></div>
        <div><dt>Ngày GD VNPay</dt><dd>{reconcileResult.evidence.transaction_date}</dd></div>
        <div><dt>Response / TxStatus</dt><dd>{reconcileResult.evidence.response_code ?? '—'} / {reconcileResult.evidence.transaction_status ?? '—'}</dd></div>
        {reconcileResult.evidence.provider_transaction_no && <div><dt>Mã GD VNPay</dt><dd>{reconcileResult.evidence.provider_transaction_no}</dd></div>}
        {reconcileResult.evidence.bank_code && <div><dt>Ngân hàng</dt><dd>{reconcileResult.evidence.bank_code}</dd></div>}
        {reconcileResult.evidence.detail && <div><dt>Chi tiết</dt><dd>{reconcileResult.evidence.detail}</dd></div>}
      </dl>
    </section>}
    {data && <><section className="panel operations-card finance-detail">
      <div className="schedule-results-heading"><h2>{formatMoney(data.amount_vnd)}</h2><Status status={data.status} /></div>
      <dl className="details">
        <div><dt>Phương thức</dt><dd>{providerName(data.provider)}</dd></div>
        <div><dt>Hội viên</dt><dd>{member.data ? <Link className="text-link" to={`/members/${memberId}`}>{member.data.display_name}{member.data.member_code ? ` · ${member.data.member_code}` : ''}</Link> : data.member_id}</dd></div>
        <div><dt>Ngày tạo</dt><dd>{formatDate(data.created_at)} · {formatTime(data.created_at)}</dd></div>
        {data.paid_at && <div><dt>Thời gian thu</dt><dd>{formatDate(data.paid_at)} · {formatTime(data.paid_at)}</dd></div>}
      </dl>
    </section>
      {data.attempts.length > 0 && <section className="panel operations-card finance-detail"><h2>Các lần thanh toán</h2><ul className="operations-list">{data.attempts.map(attempt => <li key={attempt.id}>
        <div>
          <strong>{attempt.txn_ref}</strong>
          <small>{formatDate(attempt.created_at)} · {formatTime(attempt.created_at)}</small>
          {attempt.provider_transaction_no && <small>Mã VNPay {attempt.provider_transaction_no}</small>}
          {attempt.review_reason && <small>Lý do: {attempt.review_reason}</small>}
          {attempt.last_reconciled_at && <small>Đối soát lần cuối: {formatDate(attempt.last_reconciled_at)} · {formatTime(attempt.last_reconciled_at)} ({attempt.last_reconcile_outcome ?? '—'})</small>}
        </div>
        <div className="roster-actions">
          <Status status={attempt.status} />
          {data.can_reconcile && data.attempts.length > 1 && <button type="button" className="button secondary small" disabled={reconciling !== null} onClick={() => reconcile(attempt.id)}>
            {reconciling === attempt.id ? 'Đang hỏi…' : 'QueryDR lần này'}
          </button>}
        </div>
      </li>)}</ul></section>}
      {(data.review_records.length > 0 || data.status === 'REVIEW') && <section className="panel operations-card finance-detail">
        <h2>Bằng chứng đối soát</h2>
        {data.review_records.length ? <ul className="operations-list">{data.review_records.map(record => <li key={record.id} style={{ flexDirection: 'column', alignItems: 'stretch', gap: '0.6rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '0.75rem', flexWrap: 'wrap' }}>
            <div>
              <strong>{record.reason}</strong> <small className="muted">({record.source ?? 'IPN'})</small>
              <small style={{ display: 'block' }}>{formatDate(record.observed_at)} · {formatTime(record.observed_at)} · Mã {record.provider_response_code}/{record.provider_transaction_status}</small>
              {record.provider_transaction_no && <small style={{ display: 'block' }}>Mã VNPay {record.provider_transaction_no}</small>}
              {record.resolution_note && <small style={{ display: 'block' }}>Ghi nhận xử lý: {record.resolution_note}{record.resolution_evidence_ref ? ` · Mã bằng chứng: ${record.resolution_evidence_ref}` : ''}</small>}
            </div>
            <div className="roster-actions">
              <strong>{formatMoney(record.amount_vnd)}</strong>
              <Status status={record.resolution_status ?? 'UNRESOLVED'} />
              <button type="button" className="button secondary small" onClick={() => {
                setResolvingRecordId(resolvingRecordId === record.id ? null : record.id);
                setResolutionStatus('ACKNOWLEDGED');
              }}>
                {resolvingRecordId === record.id ? 'Đóng' : 'Ghi nhận xử lý'}
              </button>
            </div>
          </div>
          {resolvingRecordId === record.id && <form className="form-stack" onSubmit={e => submitResolution(e, record.id)}>
            <p className="muted" style={{ margin: 0 }}>Ghi nhận đối soát ngoại lệ chỉ cập nhật hồ sơ kiểm toán, không bao giờ tự ép đơn sang PAID.</p>
            <label>Trạng thái xử lý
              <select value={resolutionStatus} onChange={e => setResolutionStatus(e.target.value as 'ACKNOWLEDGED' | 'RESOLVED_WITH_EVIDENCE')}>
                <option value="ACKNOWLEDGED">Đã tiếp nhận xử lý (ACKNOWLEDGED)</option>
                {data.status !== 'REVIEW' && <option value="RESOLVED_WITH_EVIDENCE">Đã xử lý có bằng chứng (RESOLVED_WITH_EVIDENCE)</option>}
              </select>
            </label>
            <label>Ghi chú xử lý<textarea name="note" rows={2} maxLength={500} required placeholder="VD: Đã đối chiếu sao kê ngân hàng / hoàn tiền thủ công tại quầy" /></label>
            {resolutionStatus === 'RESOLVED_WITH_EVIDENCE' && <label>Mã tham chiếu bằng chứng<input name="evidence_ref" maxLength={120} required placeholder="VD: REFUND-2026-001 hoặc mã giao dịch ngân hàng" /></label>}
            <div className="actions">
              <button className="button primary small" disabled={savingResolution}>{savingResolution ? 'Đang lưu…' : 'Lưu ghi nhận'}</button>
              <button type="button" className="button secondary small" disabled={savingResolution} onClick={() => setResolvingRecordId(null)}>Hủy</button>
            </div>
          </form>}
        </li>)}</ul> : <p className="muted">Chưa có bằng chứng xác minh kết quả. Dùng nút “Đối soát VNPay (QueryDR)” để hỏi lại trạng thái giao dịch.</p>}
      </section>}
      {data.receipt && <ReceiptDetails receipt={data.receipt} />}
    </>}
  </>;
}
