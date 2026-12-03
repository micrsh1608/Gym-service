import { Banknote, ReceiptText, RotateCcw, Search, UserRound } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  api, errorText, formatDate, formatMoney,
  type ClassUpgradeStatus, type Page, type Payment, type Plan, type Purchase, type PurchasePreview, type Receipt, type User,
} from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { ReceiptDetails } from './commerce';
import { useSession } from './session';
import './operations.css';

async function loadMemberSubscriptions(memberId: string, token: string) {
  const items: Purchase[] = [];
  let offset = 0;
  while (true) {
    const page = await api<Page<Purchase>>(`/api/members/${memberId}/subscriptions?limit=100&offset=${offset}`, {}, token);
    items.push(...page.items);
    offset += page.items.length;
    if (page.items.length === 0 || offset >= page.total) break;
  }
  return items;
}

export function CashierPage() {
  const { session } = useSession();
  const { user: actor, access_token: token } = session!;
  const [query, setQuery] = useState<string | null>(null);
  const [memberOffset, setMemberOffset] = useState(0);
  const [orderOffset, setOrderOffset] = useState(0);
  const [searchParams] = useSearchParams();
  const memberId = searchParams.get('member');
  const receiptId = searchParams.get('receipt');
  const loadInitialMember = useCallback(() => memberId ? api<User>(`/api/members/${memberId}`, {}, token) : Promise.resolve(null), [memberId, token]);
  const initialMember = useRequest(loadInitialMember);
  const [chosenMember, setChosenMember] = useState<User>();
  const selectedMember = chosenMember ?? initialMember.data;
  const [selectedOrder, setSelectedOrder] = useState<Payment>();
  const [selectedPlanId, setSelectedPlanId] = useState('');
  const [preview, setPreview] = useState<PurchasePreview | null>(null);
  const [receipt, setReceipt] = useState<Receipt>();
  const loadReceipt = useCallback(() => receiptId ? api<Receipt>(`/api/payments/${receiptId}/receipt`, {}, token) : Promise.resolve(null), [receiptId, token]);
  const storedReceipt = useRequest(loadReceipt);
  const [working, setWorking] = useState(false);
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');
  const loadMembers = useCallback(() => query === null ? Promise.resolve(null) : api<Page<User>>(
    `/api/members?${new URLSearchParams({ q: query, offset: String(memberOffset) })}`, {}, token), [memberOffset, query, token]);
  const members = useRequest(loadMembers);
  const loadOrders = useCallback(async () => {
    if (!selectedMember) return null;
    const [orders, subscriptions, classUpgrade] = await Promise.all([
      api<Page<Payment>>(`/api/payments/cash/pending?member_id=${selectedMember.id}&offset=${orderOffset}`, {}, token),
      loadMemberSubscriptions(selectedMember.id, token).catch(() => [] as Purchase[]),
      api<ClassUpgradeStatus>(`/api/members/${selectedMember.id}/class-upgrade`, {}, token).catch(() => null),
    ]);
    const labels: Record<string, string> = {};
    for (const sub of subscriptions) labels[sub.id] = sub.plan_name;
    const unlinkedCash = subscriptions.filter(
      sub => sub.payment_method === 'CASH' && sub.status === 'PENDING_PAYMENT' && !sub.payment_order_id,
    );
    return { orders, labels, unlinkedCash, classUpgrade };
  }, [orderOffset, selectedMember, token]);
  const pending = useRequest(loadOrders);
  const loadPlans = useCallback(async () => {
    if (!selectedMember) return null;
    const plans: Plan[] = [];
    do {
      const page: Page<Plan> = await api(`/api/plans?limit=100&offset=${plans.length}`, {}, token);
      plans.push(...page.items);
      if (page.items.length === 0 || plans.length >= page.total) return plans;
    } while (true);
  }, [selectedMember, token]);
  const plans = useRequest(loadPlans);

  useEffect(() => {
    if (!selectedMember || !selectedPlanId) {
      setPreview(null);
      return;
    }
    let active = true;
    api<PurchasePreview>(`/api/members/${selectedMember.id}/subscriptions/preview?plan_id=${selectedPlanId}`, {}, token)
      .then(result => { if (active) setPreview(result); })
      .catch(() => { if (active) setPreview(null); });
    return () => { active = false; };
  }, [selectedMember, selectedPlanId, token]);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const q = String(new FormData(event.currentTarget).get('query')).trim();
    setQuery(q);
    setMemberOffset(0);
    if (q === query && memberOffset === 0) members.reload();
  }

  function selectMember(member: User) {
    setChosenMember(member);
    setSelectedOrder(undefined);
    setSelectedPlanId('');
    setPreview(null);
    setOrderOffset(0);
    setReceipt(undefined);
    setActionError('');
    setNotice('');
  }

  async function createOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedMember || working || !selectedPlanId) return;
    const storage = `gymflow.cash.purchase.${actor.id}.${selectedMember.id}.${selectedPlanId}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    setWorking(true);
    setActionError('');
    setNotice('');
    sessionStorage.setItem(storage, key);
    try {
      await api<Purchase>(`/api/members/${selectedMember.id}/purchases`, {
        method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify({ plan_id: selectedPlanId, payment_method: 'CASH' }),
      }, token);
      sessionStorage.removeItem(storage);
      setSelectedPlanId('');
      setPreview(null);
      setNotice('Đã tạo đơn tiền mặt. Xác nhận sau khi nhận đủ tiền tại quầy.');
      setOrderOffset(0);
      pending.reload();
    } catch (reason) {
      setActionError(errorText(reason));
      pending.reload();
    } finally {
      setWorking(false);
    }
  }

  async function createClassUpgradeOrder() {
    if (!selectedMember || working || !classUpgrade?.target_subscription_id) return;
    const storage = `gymflow.cash.upgrade.${actor.id}.${selectedMember.id}.${classUpgrade.target_subscription_id}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    setWorking(true);
    setActionError('');
    setNotice('');
    sessionStorage.setItem(storage, key);
    try {
      await api<Purchase>(`/api/members/${selectedMember.id}/class-upgrade`, {
        method: 'POST',
        headers: { 'Idempotency-Key': key },
        body: JSON.stringify({ payment_method: 'CASH' }),
      }, token);
      sessionStorage.removeItem(storage);
      setNotice('Đã tạo đơn tiền mặt mở quyền đặt lớp (+50.000 đ). Xác nhận sau khi thu đủ tiền.');
      setOrderOffset(0);
      pending.reload();
    } catch (reason) {
      setActionError(errorText(reason));
      pending.reload();
    } finally {
      setWorking(false);
    }
  }

  async function resumeUnlinked(purchase: Purchase) {
    if (!selectedMember || working) return;
    setWorking(true);
    setActionError('');
    setNotice('');
    try {
      await api<Purchase>(`/api/members/${selectedMember.id}/subscriptions/${purchase.id}/resume`, { method: 'POST' }, token);
      setNotice('Đã phục hồi và liên kết đơn tiền mặt.');
      pending.reload();
    } catch (reason) {
      setActionError(errorText(reason));
    } finally {
      setWorking(false);
    }
  }

  async function cancelPendingOrder(order: Payment) {
    if (working || !window.confirm(`Hủy đơn tiền mặt ${formatMoney(order.amount_vnd)} này?`)) return;
    setWorking(true);
    setActionError('');
    setNotice('');
    try {
      await api(`/api/payments/${order.id}/cancel`, { method: 'POST' }, token);
      if (selectedOrder?.id === order.id) setSelectedOrder(undefined);
      setNotice('Đã hủy đơn tiền mặt đang chờ.');
      pending.reload();
    } catch (reason) {
      setActionError(errorText(reason));
      pending.reload();
    } finally {
      setWorking(false);
    }
  }

  async function confirmOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedOrder || working) return;
    const fields = new FormData(event.currentTarget);
    const amount = Number(fields.get('amount'));
    if (amount !== selectedOrder.amount_vnd || fields.get('accepted') !== 'on') {
      setActionError('Hãy kiểm tra số tiền và xác nhận đã nhận đủ.');
      return;
    }
    const storage = `gymflow.cash.receipt.${actor.id}.${selectedOrder.id}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    sessionStorage.setItem(storage, key);
    setWorking(true);
    setActionError('');
    setNotice('');
    try {
      const result = await api<Receipt>(`/api/payments/${selectedOrder.id}/cash/confirm`, {
        method: 'POST', headers: { 'Idempotency-Key': key },
        body: JSON.stringify({ received_amount_vnd: amount, note: String(fields.get('note')).trim() || null }),
      }, token);
      sessionStorage.removeItem(storage);
      setReceipt(result);
      setSelectedOrder(undefined);
      setNotice('Đã xác nhận tiền mặt. Gói tập sẽ cập nhật sau khi nhận sự kiện thanh toán.');
      setOrderOffset(0);
      pending.reload();
    } catch (reason) { setActionError(errorText(reason)); pending.reload(); }
    finally { setWorking(false); }
  }

  const orders = pending.data?.orders;
  const labels = pending.data?.labels ?? {};
  const unlinkedCash = pending.data?.unlinkedCash ?? [];
  const classUpgrade = pending.data?.classUpgrade ?? null;
  const displayedReceipt = receipt ?? storedReceipt.data;
  return <><Heading title="Thu ngân" subtitle="Tạo đơn gói tập, phục hồi đơn treo, xác nhận tiền mặt và in biên nhận." />
    {actionError && <Notice message={actionError} />}{notice && <Notice message={notice} good />}
    <div className="operations-grid">
      <section className="panel operations-card" aria-labelledby="cash-member-heading">
        <div className="operations-heading"><span className="item-icon"><UserRound size={20} aria-hidden="true" /></span><h2 id="cash-member-heading">Chọn hội viên</h2></div>
        {initialMember.error && <Notice message={initialMember.error} />}
        <form className="operations-search" onSubmit={search}>
          <input name="query" placeholder="Mã hội viên, tên, email hoặc số điện thoại" aria-label="Tìm hội viên" />
          <button className="button secondary"><Search size={17} aria-hidden="true" /> Tìm</button>
        </form>
        {members.error && <Notice message={members.error} />}
        {query !== null && !members.data && !members.error && <Busy />}
        {members.data && (members.data.items.length ? <ul className="operations-list">{members.data.items.map(member => <li key={member.id}>
          <div><strong>{member.display_name}</strong><small>{member.member_code && `${member.member_code} · `}{member.email}</small></div>
          <button className="button secondary small" type="button" aria-pressed={member.id === selectedMember?.id} disabled={working} onClick={() => selectMember(member)}>{member.id === selectedMember?.id ? 'Đã chọn' : 'Chọn'}</button>
        </li>)}</ul> : <Empty>Không tìm thấy hội viên.</Empty>)}
        {members.data && <Pagination {...members.data} onChange={setMemberOffset} />}
      </section>
      <section className="panel operations-card" aria-labelledby="cash-orders-heading">
        <div className="operations-heading"><span className="item-icon"><Banknote size={20} aria-hidden="true" /></span><h2 id="cash-orders-heading">Đơn tiền mặt</h2></div>
        {!selectedMember && <Empty>Chọn hội viên để xem hoặc tạo đơn.</Empty>}
        {selectedMember && <><p><strong>{selectedMember.display_name}</strong> {selectedMember.member_code && <span className="muted">· {selectedMember.member_code}</span>}</p>
          {!selectedMember.is_active && <Notice message="Tài khoản bị khóa. Không thể tạo yêu cầu mua mới." />}
          {plans.error && <Notice message={plans.error} />}
          {plans.data && plans.data.length > 0 && selectedMember.is_active && <form className="form-stack cash-create" onSubmit={createOrder}>
            <label>Gói tập<select name="plan_id" value={selectedPlanId} onChange={event => setSelectedPlanId(event.target.value)} required>
              <option value="" disabled>Chọn gói tập</option>
              {plans.data.map(plan => <option key={plan.id} value={plan.id}>{plan.name} · {formatMoney(plan.amount_vnd)} ({plan.duration_days} ngày)</option>)}
            </select></label>
            {preview && <div className="muted">
              <small>Dự kiến: {formatDate(preview.estimated_starts_at)} – {formatDate(preview.estimated_ends_at)} · {preview.allows_group_classes ? 'Gym + Lớp nhóm' : 'Chỉ Gym'}</small>
              {preview.warnings.map(w => <div key={w}><small>{w}</small></div>)}
            </div>}
            <div className="actions">
              <button className="button primary" disabled={working || !selectedPlanId}>Tạo đơn tiền mặt</button>
              {classUpgrade?.eligible && !classUpgrade.pending_purchase_id && (
                <button type="button" className="button secondary" disabled={working} onClick={() => void createClassUpgradeOrder()}>
                  Mở quyền đặt lớp (+{formatMoney(classUpgrade.amount_vnd)})
                </button>
              )}
            </div>
          </form>}
          {plans.data?.length === 0 && <p className="muted">Chưa có gói tập đang bán.</p>}
          {unlinkedCash.length > 0 && <div className="form-stack">
            <Notice message={`Có ${unlinkedCash.length} lượt mua tiền mặt chưa liên kết đơn thanh toán.`} />
            <ul className="operations-list">{unlinkedCash.map(sub => <li key={sub.id}>
              <div><strong>{sub.plan_name}</strong><small>{formatMoney(sub.amount_vnd)} · Chưa liên kết đơn</small></div>
              <button className="button secondary small" type="button" disabled={working} onClick={() => resumeUnlinked(sub)}>
                <RotateCcw size={14} aria-hidden="true" /> Phục hồi đơn
              </button>
            </li>)}</ul>
          </div>}
          {pending.error && <><Notice message={pending.error} /><button className="button secondary" onClick={pending.reload}>Tải lại đơn</button></>}
          {!orders && !pending.error && <Busy />}
          {orders && (orders.items.length ? <ul className="operations-list">{orders.items.map(order => <li key={order.id}>
            <div><strong>{labels[order.subscription_id] ?? 'Đơn gói tập'}</strong><small>{order.id}</small><span className="money">{formatMoney(order.amount_vnd)}</span></div>
            <div className="actions">
              <button className="button secondary small" type="button" disabled={working} onClick={() => { setSelectedOrder(order); setActionError(''); setReceipt(undefined); }}>Thu tiền</button>
              <button className="button link-danger small" type="button" disabled={working} onClick={() => cancelPendingOrder(order)}>Hủy</button>
            </div>
          </li>)}</ul> : <Empty>Hội viên chưa có đơn tiền mặt đang chờ.</Empty>)}
          {orders && <Pagination {...orders} onChange={setOrderOffset} />}
        </>}
      </section>
    </div>
    {selectedOrder && <section className="panel form-panel cash-confirm" aria-labelledby="cash-confirm-heading">
      <div className="operations-heading"><span className="item-icon"><ReceiptText size={20} aria-hidden="true" /></span><h2 id="cash-confirm-heading">Xác nhận đã thu tiền</h2></div>
      <dl className="details"><div><dt>Hội viên</dt><dd>{selectedMember?.display_name}</dd></div>
        <div><dt>Gói tập</dt><dd>{labels[selectedOrder.subscription_id] ?? 'Đơn gói tập'}</dd></div>
        <div><dt>Số tiền cần thu</dt><dd><strong>{formatMoney(selectedOrder.amount_vnd)}</strong></dd></div>
        <div><dt>Trạng thái</dt><dd><Status status={selectedOrder.status} /></dd></div></dl>
      <form className="form-stack" key={selectedOrder.id} onSubmit={confirmOrder}>
        <label>Số tiền đã nhận (VND)<input name="amount" type="number" inputMode="numeric" min={1} step={1} required /></label>
        <label>Ghi chú<textarea name="note" rows={2} maxLength={500} /></label>
        <label className="check"><input name="accepted" type="checkbox" required /> Tôi đã nhận đủ tiền mặt cho đơn này.</label>
        <div className="actions"><button className="button primary" disabled={working}>Xác nhận thu tiền</button>
          <button className="button secondary" type="button" disabled={working} onClick={() => setSelectedOrder(undefined)}>Đóng</button></div>
      </form>
    </section>}
    {storedReceipt.error && <Notice message={storedReceipt.error} />}
    {displayedReceipt && <ReceiptDetails receipt={displayedReceipt} />}
  </>;
}
