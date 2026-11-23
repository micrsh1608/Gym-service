import { CreditCard, Dumbbell, Plus, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, errorText, formatDate, formatMoney, type Page, type Payment, type Plan, type Purchase } from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';

export function PlansPage() {
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const admin = user.role === 'ADMIN';
  const [editing, setEditing] = useState<Plan | 'new' | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [offset, setOffset] = useState(0);
  const navigate = useNavigate();
  const load = useCallback(() => api<Page<Plan>>(`/api/plans?offset=${offset}${admin ? '&include_inactive=true' : ''}`, {}, token), [admin, offset, token]);
  const { data, error, reload } = useRequest(load);

  async function buy(plan: Plan) {
    setWorking(plan.id);
    setNotice('');
    const storage = `gymflow.order.${user.id}.${plan.id}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    sessionStorage.setItem(storage, key);
    try {
      const purchase = await api<Purchase>('/api/subscriptions/purchases', {
        method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify({ plan_id: plan.id }),
      }, token);
      if (!purchase.payment_order_id) throw new Error('Đơn đang được tạo. Bấm lại để tiếp tục.');
      sessionStorage.removeItem(storage);
      navigate(`/payments/${purchase.payment_order_id}/checkout`);
    } catch (reason) { setNotice(errorText(reason)); }
    finally { setWorking(null); }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const current = editing === 'new' ? null : editing;
    setWorking('edit');
    setNotice('');
    try {
      await api(current ? `/api/plans/${current.id}` : '/api/plans', {
        method: current ? 'PATCH' : 'POST',
        body: JSON.stringify({ name: fields.get('name'), amount_vnd: Number(fields.get('amount')), duration_days: Number(fields.get('days')), is_active: fields.get('active') === 'on' }),
      }, token);
      setEditing(null);
      reload();
    } catch (reason) { setNotice(errorText(reason)); }
    finally { setWorking(null); }
  }

  const plan = editing === 'new' ? null : editing;
  return <><Heading title={admin ? 'Quản lý gói tập' : 'Gói tập'} subtitle={admin ? 'Cập nhật giá, thời hạn và trạng thái mở bán.' : 'Chọn gói tập để mua mới hoặc gia hạn.'} actions={admin && <button className="button primary" onClick={() => setEditing('new')}><Plus size={18} /> Thêm gói</button>} />
    {notice && <Notice message={notice} />}{error && <Notice message={error} />}
    {editing && <section className="panel form-panel"><h2>{plan ? 'Chỉnh sửa gói' : 'Thêm gói tập'}</h2><form key={plan?.id ?? 'new'} className="form-stack" onSubmit={save}>
      <label>Tên gói<input name="name" defaultValue={plan?.name} required maxLength={120} /></label>
      <div className="form-columns"><label>Giá (VND)<input name="amount" type="number" step="1" min="1" defaultValue={plan?.amount_vnd} required /></label><label>Thời hạn (ngày)<input name="days" type="number" step="1" min="1" defaultValue={plan?.duration_days} required /></label></div>
      <label className="check"><input type="checkbox" name="active" defaultChecked={plan?.is_active ?? true} /> Mở bán gói tập</label>
      <div className="actions"><button className="button primary" disabled={working !== null}>Lưu gói</button><button className="button secondary" type="button" onClick={() => setEditing(null)}>Đóng</button></div>
    </form></section>}
    {!data && !error && <Busy />}
    {data && (data.items.length ? <div className="card-grid">{data.items.map(item => <article className="panel product-card" key={item.id}>
      <div className="item-icon"><Dumbbell size={21} /></div><h2>{item.name}</h2><p className="muted">{item.duration_days} ngày tập</p><div className="price">{formatMoney(item.amount_vnd)}</div>
      {admin ? <div className="product-actions"><span className="muted">{item.is_active ? 'Đang bán' : 'Đã ngừng bán'}</span><button className="button secondary" onClick={() => setEditing(item)}>Chỉnh sửa</button></div> : <button className="button primary" onClick={() => buy(item)} disabled={working !== null}>{working === item.id ? 'Đang tạo đơn…' : 'Chọn gói'}</button>}
    </article>)}</div> : <Empty>Chưa có gói tập.</Empty>)}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function PaymentsPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<Payment>>(`/api/payments/me?offset=${offset}`, {}, token), [offset, token]);
  const { data, error } = useRequest(load);
  return <><Heading title="Thanh toán" subtitle="Theo dõi trạng thái và tiếp tục các đơn đã tạo." actions={<Link className="button primary" to="/plans">Xem gói tập</Link>} />
    {error && <Notice message={error} />}{!data && !error && <Busy />}
    {data && <section className="panel table-panel">{data.items.length ? <table><thead><tr><th>Ngày tạo</th><th>Phương thức</th><th>Số tiền</th><th>Trạng thái</th><th>Chi tiết</th></tr></thead>
      <tbody>{data.items.map(order => <tr key={order.id}><td>{formatDate(order.created_at)}</td><td>{order.provider === 'MOCK' ? 'Mô phỏng' : 'VNPay Sandbox'}</td><td><strong>{formatMoney(order.amount_vnd)}</strong></td><td><Status status={order.status} /></td><td><Link className="text-link" to={`/payments/${order.id}/${order.status === 'PENDING' ? 'checkout' : 'result'}`}>{order.status === 'PENDING' ? 'Tiếp tục' : 'Xem kết quả'}</Link></td></tr>)}</tbody></table> : <Empty>Bạn chưa có đơn thanh toán.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function SubscriptionsPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [offset, setOffset] = useState(0);
  const load = useCallback(() => api<Page<Purchase>>(`/api/subscriptions/me?offset=${offset}`, {}, token), [offset, token]);
  const { data, error, reload } = useRequest(load);
  return <><Heading title="Gói của tôi" subtitle="Theo dõi hiệu lực gói tập và những lần gia hạn." actions={<Link className="button primary" to="/plans">Xem gói tập</Link>} />
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {data && <section className="panel table-panel">{data.items.length ? <table>
      <thead><tr><th>Gói tập</th><th>Thời hạn</th><th>Trạng thái</th><th>Hiệu lực</th><th>Thanh toán</th></tr></thead>
      <tbody>{data.items.map(item => <tr key={item.id}><td><strong>{item.plan_name}</strong></td><td>{item.duration_days} ngày</td><td><Status status={item.status} /></td>
        <td>{item.starts_at && item.ends_at ? `${formatDate(item.starts_at)} – ${formatDate(item.ends_at)}` : 'Chưa kích hoạt'}</td>
        <td>{item.payment_order_id ? <Link className="text-link" to={`/payments/${item.payment_order_id}/result`}>Xem giao dịch</Link> : '—'}</td></tr>)}</tbody>
    </table> : <Empty>Bạn chưa có gói tập.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function PaymentPage({ mode }: { mode: 'checkout' | 'mock' | 'result' }) {
  const { id } = useParams();
  const { session } = useSession();
  const token = session!.access_token;
  const [actionError, setActionError] = useState('');
  const [working, setWorking] = useState(false);
  const load = useCallback(() => api<Payment>(`/api/payments/${id}`, {}, token), [id, token]);
  const { data, error, reload } = useRequest(load);
  const purchaseId = mode === 'result' && data?.status === 'PAID' ? data.subscription_id : undefined;
  const loadPurchase = useCallback(() => purchaseId
    ? api<Purchase>(`/api/subscriptions/me/${purchaseId}`, {}, token)
    : Promise.resolve(null), [purchaseId, token]);
  const { data: purchase, error: purchaseError, reload: reloadPurchase } = useRequest(loadPurchase);
  const navigate = useNavigate();

  useEffect(() => {
    if (mode !== 'result' || data?.status !== 'PENDING') return;
    const timer = window.setInterval(reload, 2500);
    const stop = window.setTimeout(() => clearInterval(timer), 30000);
    return () => { clearInterval(timer); clearTimeout(stop); };
  }, [mode, data?.status, reload]);

  useEffect(() => {
    if (!purchaseId || purchase?.status !== 'PENDING_PAYMENT') return;
    const timer = window.setInterval(reloadPurchase, 2500);
    const stop = window.setTimeout(() => clearInterval(timer), 30000);
    return () => { clearInterval(timer); clearTimeout(stop); };
  }, [purchaseId, purchase?.status, reloadPurchase]);

  async function checkout() {
    setWorking(true);
    setActionError('');
    try {
      const { checkout_url, provider } = await api<{ checkout_url: string; provider: Payment['provider'] }>(`/api/payments/${id}/checkout`, { method: 'POST' }, token);
      if (provider === 'MOCK') {
        navigate(`/payments/${id}/mock`);
        setWorking(false);
      } else {
        window.location.assign(checkout_url);
      }
    } catch (reason) { setActionError(errorText(reason)); setWorking(false); }
  }

  async function mock(outcome: 'SUCCESS' | 'FAILURE' | 'TIMEOUT') {
    setWorking(true);
    setActionError('');
    try {
      await api(`/api/payments/${id}/mock/confirm`, { method: 'POST', body: JSON.stringify({ outcome }) }, token);
      navigate(`/payments/${id}/result`, { replace: true });
    } catch (reason) { setActionError(errorText(reason)); }
    finally { setWorking(false); }
  }

  return <><Link to="/payments" className="back-link">Về danh sách thanh toán</Link>
    <Heading title={mode === 'checkout' ? 'Xác nhận thanh toán' : mode === 'mock' ? 'Thanh toán mô phỏng' : 'Kết quả thanh toán'} />
    {(error || actionError) && <Notice message={error || actionError} />}{!data && !error && <Busy />}
    {data && <section className="panel narrow payment-panel"><div className="item-icon"><CreditCard size={22} /></div><div className="payment-total"><p className="muted">Tổng thanh toán</p><h2>{formatMoney(data.amount_vnd)}</h2></div>
      <dl className="details"><div><dt>Phương thức</dt><dd>{data.provider === 'MOCK' ? 'Mô phỏng' : 'VNPay Sandbox'}</dd></div><div><dt>Trạng thái</dt><dd><Status status={data.status} /></dd></div></dl>
      {mode === 'checkout' && data.status === 'PENDING' && <button className="button primary" onClick={checkout} disabled={working}>{working ? 'Đang chuẩn bị…' : 'Tiếp tục thanh toán'}</button>}
      {mode === 'mock' && data.provider === 'MOCK' && data.status === 'PENDING' && <><p className="muted">Chọn kết quả để kiểm thử luồng thanh toán cục bộ.</p><div className="actions"><button className="button primary" disabled={working} onClick={() => mock('SUCCESS')}>Thành công</button><button className="button secondary" disabled={working} onClick={() => mock('FAILURE')}>Thất bại</button><button className="button secondary" disabled={working} onClick={() => mock('TIMEOUT')}>Quá thời gian</button></div></>}
      {mode === 'result' && data.status === 'PENDING' && <><p className="muted">Hệ thống đang chờ kết quả xác nhận thanh toán.</p><div className="actions"><button className="button secondary" onClick={reload}><RefreshCw size={17} /> Kiểm tra lại</button><Link className="button secondary" to={`/payments/${id}/checkout`}>Mở thanh toán</Link></div></>}
      {data.status === 'FAILED' && <Link className="button secondary" to="/plans">Chọn lại gói tập</Link>}
      {purchaseId && <div className="activation-summary" aria-live="polite">
        <h3>Hiệu lực gói tập</h3>
        {purchaseError ? <><p className="muted">Chưa đọc được trạng thái gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra lại</button></>
          : !purchase || purchase.status === 'PENDING_PAYMENT' ? <><p className="muted">Đã thanh toán · Đang kích hoạt gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra kích hoạt</button></>
            : <><Status status={purchase.status} /><p className="muted">{purchase.starts_at && purchase.ends_at && `${formatDate(purchase.starts_at)} – ${formatDate(purchase.ends_at)}`}</p></>}
        <Link className="text-link" to="/subscriptions">Xem gói của tôi</Link>
      </div>}
    </section>}
  </>;
}
