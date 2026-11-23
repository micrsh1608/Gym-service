import { ArrowLeft, ArrowRight, CalendarDays, CircleCheck, CircleX, CreditCard, Dumbbell, Plus, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api, errorText, formatDate, formatMoney, type Page, type Payment, type Plan, type Purchase } from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';
import './commerce.css';

function providerName(provider: Payment['provider']) {
  return provider === 'MOCK' ? 'Mô phỏng' : 'VNPay Sandbox';
}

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
    {data && (data.items.length ? <div className="card-grid plan-grid">{data.items.map(item => (
      <article className="panel product-card plan-card" key={item.id}>
        <header className="plan-card-top">
          <span className="item-icon"><Dumbbell size={22} aria-hidden="true" /></span>
          {admin && <span className={`status ${item.is_active ? 'success' : 'neutral'}`}><span />{item.is_active ? 'Đang bán' : 'Đã ngừng bán'}</span>}
        </header>
        <div className="plan-card-summary">
          <h2>{item.name}</h2>
          <div className="price">{formatMoney(item.amount_vnd)}</div>
          <p className="plan-duration muted"><CalendarDays size={17} aria-hidden="true" />{item.duration_days} ngày tập</p>
        </div>
        <div className="product-actions plan-card-actions">
          {admin ? (
            <button className="button secondary" onClick={() => setEditing(item)}>Chỉnh sửa</button>
          ) : (
            <button className="button primary" onClick={() => buy(item)} disabled={working !== null}>
              {working === item.id ? 'Đang tạo đơn…' : <>Chọn gói <ArrowRight size={17} aria-hidden="true" /></>}
            </button>
          )}
        </div>
      </article>
    ))}</div> : <Empty>Chưa có gói tập.</Empty>)}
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
    {data && <section className="panel table-panel commerce-table">{data.items.length ? (
      <table aria-label="Đơn thanh toán của tôi">
        <thead><tr><th scope="col">Ngày tạo</th><th scope="col">Phương thức</th><th scope="col">Số tiền</th><th scope="col">Trạng thái</th><th scope="col">Chi tiết</th></tr></thead>
        <tbody>{data.items.map(order => (
          <tr key={order.id}>
            <td data-label="Ngày tạo"><time dateTime={order.created_at}>{formatDate(order.created_at)}</time></td>
            <td data-label="Phương thức"><span className="payment-provider"><CreditCard size={16} aria-hidden="true" />{providerName(order.provider)}</span></td>
            <td data-label="Số tiền"><strong className="money">{formatMoney(order.amount_vnd)}</strong></td>
            <td data-label="Trạng thái"><Status status={order.status} /></td>
            <td data-label="Chi tiết"><Link className="text-link commerce-table-link" to={`/payments/${order.id}/${order.status === 'PENDING' ? 'checkout' : 'result'}`}>
              {order.status === 'PENDING' ? 'Tiếp tục' : 'Xem kết quả'} <ArrowRight size={15} aria-hidden="true" />
            </Link></td>
          </tr>
        ))}</tbody>
      </table>
    ) : <Empty>Bạn chưa có đơn thanh toán.</Empty>}</section>}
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
    {data && <section className="panel table-panel commerce-table">{data.items.length ? (
      <table aria-label="Gói tập của tôi">
        <thead><tr><th scope="col">Gói tập</th><th scope="col">Thời hạn</th><th scope="col">Trạng thái</th><th scope="col">Hiệu lực</th><th scope="col">Thanh toán</th></tr></thead>
        <tbody>{data.items.map(item => (
          <tr key={item.id}>
            <td data-label="Gói tập"><strong>{item.plan_name}</strong></td>
            <td data-label="Thời hạn">{item.duration_days} ngày</td>
            <td data-label="Trạng thái"><Status status={item.status} /></td>
            <td data-label="Hiệu lực">{item.starts_at && item.ends_at ? `${formatDate(item.starts_at)} – ${formatDate(item.ends_at)}` : 'Chưa kích hoạt'}</td>
            <td data-label="Thanh toán">{item.payment_order_id ? <Link className="text-link commerce-table-link" to={`/payments/${item.payment_order_id}/result`}>Xem giao dịch <ArrowRight size={15} aria-hidden="true" /></Link> : '—'}</td>
          </tr>
        ))}</tbody>
      </table>
    ) : <Empty>Bạn chưa có gói tập.</Empty>}</section>}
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

  const ReceiptIcon = data?.status === 'PAID' ? CircleCheck : data?.status === 'FAILED' ? CircleX : CreditCard;
  return <><Link to="/payments" className="back-link receipt-back"><ArrowLeft size={17} aria-hidden="true" /> Về danh sách thanh toán</Link>
    <Heading title={mode === 'checkout' ? 'Xác nhận thanh toán' : mode === 'mock' ? 'Thanh toán mô phỏng' : 'Kết quả thanh toán'} />
    {(error || actionError) && <Notice message={error || actionError} />}{!data && !error && <Busy />}
    {data && <section className="panel narrow payment-panel payment-receipt" aria-labelledby="receipt-total">
      <header className="receipt-head">
        <div className="receipt-head-line">
          <span className={`item-icon receipt-icon receipt-${data.status.toLowerCase()}`}><ReceiptIcon size={23} aria-hidden="true" /></span>
          <div aria-live="polite"><Status status={data.status} /></div>
        </div>
        <div className="payment-total">
          <p className="muted">Tổng thanh toán</p>
          <h2 id="receipt-total" className="money">{formatMoney(data.amount_vnd)}</h2>
        </div>
      </header>
      <div className="receipt-body">
        <dl className="details">
          <div><dt>Mã đơn</dt><dd><code>{data.id}</code></dd></div>
          <div><dt>Ngày tạo</dt><dd><time dateTime={data.created_at}>{formatDate(data.created_at)}</time></dd></div>
          <div><dt>Phương thức</dt><dd>{providerName(data.provider)}</dd></div>
        </dl>
        {mode === 'checkout' && data.status === 'PENDING' && <button className="button primary receipt-continue" onClick={checkout} disabled={working}>{working ? 'Đang chuẩn bị…' : <>Tiếp tục thanh toán <ArrowRight size={17} aria-hidden="true" /></>}</button>}
        {mode === 'mock' && data.provider === 'MOCK' && data.status === 'PENDING' && <div className="receipt-actions">
          <p className="muted">Chọn kết quả để kiểm thử luồng thanh toán cục bộ.</p>
          <div className="actions"><button className="button primary" disabled={working} onClick={() => mock('SUCCESS')}>Thành công</button><button className="button secondary" disabled={working} onClick={() => mock('FAILURE')}>Thất bại</button><button className="button secondary" disabled={working} onClick={() => mock('TIMEOUT')}>Quá thời gian</button></div>
        </div>}
        {mode === 'result' && data.status === 'PENDING' && <div className="receipt-actions">
          <p className="muted">Hệ thống đang chờ kết quả xác nhận thanh toán.</p>
          <div className="actions"><button className="button secondary" onClick={reload}><RefreshCw size={17} aria-hidden="true" /> Kiểm tra lại</button><Link className="button secondary" to={`/payments/${id}/checkout`}>Mở thanh toán</Link></div>
        </div>}
        {data.status === 'FAILED' && <Link className="button secondary" to="/plans">Chọn lại gói tập</Link>}
        {purchaseId && <div className="activation-summary receipt-activation" aria-live="polite">
          <h3>Hiệu lực gói tập</h3>
          {purchaseError ? <><p className="muted">Chưa đọc được trạng thái gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra lại</button></>
            : !purchase || purchase.status === 'PENDING_PAYMENT' ? <><p className="muted">Đã thanh toán · Đang kích hoạt gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra kích hoạt</button></>
              : <><Status status={purchase.status} />{purchase.starts_at && purchase.ends_at && <p className="muted">{formatDate(purchase.starts_at)} – {formatDate(purchase.ends_at)}</p>}</>}
          <Link className="text-link commerce-table-link" to="/subscriptions">Xem gói của tôi <ArrowRight size={15} aria-hidden="true" /></Link>
        </div>}
      </div>
    </section>}
  </>;
}
