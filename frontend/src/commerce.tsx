import { ArrowLeft, ArrowRight, CalendarDays, Check, CircleCheck, CircleX, Copy, CreditCard, Dumbbell, Plus, Printer, QrCode, RefreshCw, RotateCcw, Sparkles } from 'lucide-react';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  api, apiBlob, errorText, formatDate, formatMoney, formatTime,
  type ClassUpgradeStatus, type MemberConsentStatus, type Page, type Payment, type PaymentProvider, type Plan, type Purchase, type PurchasePreview, type Receipt,
} from './api';
import { Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';
import './commerce.css';

interface CheckoutData {
  payment_order_id: string;
  provider: Payment['provider'];
  checkout_url: string;
  expires_at: string;
  payment_code?: string;
  amount_vnd?: number;
  bank_code?: string;
  bank_account?: string;
  account_holder?: string;
  qr_image_url?: string;
  mode?: 'test' | 'live';
}

export function providerName(provider: Payment['provider'] | 'LEGACY') {
  return { MOCK: 'Mô phỏng', VNPAY: 'VNPay (Lịch sử)', CASH: 'Tiền mặt', SEPAY: 'SePay VietQR (Test)', LEGACY: 'Đơn cũ' }[provider];
}

function formatClassEntitlements(
  allowsGym: boolean | undefined,
  allowsClasses: boolean | undefined,
  advanceDays?: number | null,
  maxFuture?: number | null,
  allowsWaitlist?: boolean,
) {
  if (allowsGym === false) return 'Bản nháp (chưa cấp quyền)';
  if (!allowsClasses) return 'Chỉ vào phòng gym (không gồm lớp nhóm)';
  if (advanceDays == null && maxFuture == null) {
    return 'Gym + Lớp nhóm (theo quyền hợp đồng cũ)';
  }
  const parts = [`Đặt trước ${advanceDays ?? 7} ngày`, `tối đa ${maxFuture ?? 3} suất sắp tới`];
  if (allowsWaitlist) parts.push('hỗ trợ danh sách chờ');
  return `Gym + Lớp nhóm · ${parts.join(' · ')}`;
}

export function PlansPage() {
  const { session } = useSession();
  const { user, access_token: token } = session!;
  const admin = user.role === 'ADMIN';
  const member = user.role === 'MEMBER';
  const [editing, setEditing] = useState<Plan | 'new' | null>(null);
  const [editActive, setEditActive] = useState(true);
  const [editBenefits, setEditBenefits] = useState<'gym' | 'classes' | 'none'>('classes');
  const [editAdvanceDays, setEditAdvanceDays] = useState(7);
  const [editMaxFuture, setEditMaxFuture] = useState(3);
  const [editAllowsWaitlist, setEditAllowsWaitlist] = useState(true);
  const [previewTarget, setPreviewTarget] = useState<Plan | null>(null);
  const [preview, setPreview] = useState<PurchasePreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [policyAgreed, setPolicyAgreed] = useState(false);
  const [upgradePolicyAgreed, setUpgradePolicyAgreed] = useState(false);
  const [working, setWorking] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [offset, setOffset] = useState(0);
  const [selectedMethod, setSelectedMethod] = useState<PaymentProvider>();
  const navigate = useNavigate();
  const load = useCallback(() => api<Page<Plan>>(`/api/plans?offset=${offset}${admin ? '&include_inactive=true' : ''}`, {}, token), [admin, offset, token]);
  const { data, error, reload } = useRequest(load);
  const loadMethods = useCallback(() => member ? api<{ methods: PaymentProvider[] }>('/api/payments/methods') : Promise.resolve(null), [member]);
  const { data: availability, error: methodError, reload: reloadMethods } = useRequest(loadMethods);
  const loadUpgrade = useCallback(() => member ? api<ClassUpgradeStatus>('/api/subscriptions/me/class-upgrade', {}, token).catch(() => null) : Promise.resolve(null), [member, token]);
  const { data: classUpgrade, reload: reloadUpgrade } = useRequest(loadUpgrade);
  const loadConsent = useCallback(() => member ? api<MemberConsentStatus>('/api/policies/me/consent', {}, token).catch(() => null) : Promise.resolve(null), [member, token]);
  const { data: consent, reload: reloadConsent } = useRequest(loadConsent);
  const needsPolicyConsent = Boolean(member && consent && !consent.accepted);
  // New VNPay orders are disallowed in GymFlow 2.0; prefer CASH / SEPAY (and MOCK only in dev/test).
  const methods: PaymentProvider[] = (availability?.methods ?? []).filter((m): m is PaymentProvider => m !== 'VNPAY');
  const method = selectedMethod && methods.includes(selectedMethod) ? selectedMethod : methods[0];

  function startEdit(target: Plan | 'new') {
    setEditing(target);
    setNotice('');
    if (target === 'new') {
      setEditActive(true);
      setEditBenefits('classes');
      setEditAdvanceDays(7);
      setEditMaxFuture(3);
      setEditAllowsWaitlist(true);
    } else {
      setEditActive(target.is_active);
      const nextBenefits = target.allows_gym === false ? 'none' : target.allows_group_classes === true ? 'classes' : 'gym';
      setEditBenefits(nextBenefits);
      setEditAdvanceDays(nextBenefits === 'classes' ? (target.booking_advance_days ?? 7) : 0);
      setEditMaxFuture(nextBenefits === 'classes' ? (target.max_future_bookings ?? 3) : 0);
      setEditAllowsWaitlist(nextBenefits === 'classes' ? Boolean(target.allows_waitlist ?? true) : false);
    }
  }

  async function ensurePolicyConsentIfNeeded(checked: boolean) {
    if (!needsPolicyConsent || !consent) return true;
    if (!checked) {
      setNotice(`Vui lòng xác nhận đã đọc Điều khoản & Chính sách hội viên (${consent.current_version}) trước khi tạo đơn.`);
      return false;
    }
    await api<MemberConsentStatus>('/api/policies/me/consent', {
      method: 'POST',
      body: JSON.stringify({ policy_version: consent.current_version, source: 'PURCHASE_PROMPT' }),
    }, token);
    reloadConsent();
    return true;
  }

  async function openPreview(plan: Plan) {
    setPreviewTarget(plan);
    setPreview(null);
    setPolicyAgreed(false);
    setPreviewLoading(true);
    setNotice('');
    try {
      const dataPreview = await api<PurchasePreview>(`/api/subscriptions/me/preview?plan_id=${plan.id}`, {}, token);
      setPreview(dataPreview);
    } catch (reason) {
      setNotice(errorText(reason));
      setPreviewTarget(null);
    } finally {
      setPreviewLoading(false);
    }
  }

  async function buy(plan: Plan, paymentMethod: PaymentProvider) {
    setWorking(plan.id);
    setNotice('');
    const storage = `gymflow.order.${user.id}.${plan.id}.${paymentMethod}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    sessionStorage.setItem(storage, key);
    try {
      const consented = await ensurePolicyConsentIfNeeded(policyAgreed);
      if (!consented) return;
      const purchase = await api<Purchase>('/api/subscriptions/purchases', {
        method: 'POST', headers: { 'Idempotency-Key': key },
        body: JSON.stringify({ plan_id: plan.id, payment_method: paymentMethod }),
      }, token);
      if (!purchase.payment_order_id) {
        throw new Error('Đã lưu lượt mua nhưng chưa liên kết đơn. Bạn có thể bấm lại hoặc vào "Gói của tôi" để phục hồi.');
      }
      sessionStorage.removeItem(storage);
      setPreviewTarget(null);
      setPreview(null);
      navigate(`/payments/${purchase.payment_order_id}/${paymentMethod === 'CASH' ? 'result' : 'checkout'}`);
    } catch (reason) { setNotice(errorText(reason)); }
    finally { setWorking(null); }
  }

  async function buyClassUpgrade(paymentMethod: PaymentProvider) {
    if (!classUpgrade?.target_subscription_id) return;
    setWorking('class-upgrade');
    setNotice('');
    const storage = `gymflow.class_upgrade.${user.id}.${classUpgrade.target_subscription_id}.${paymentMethod}`;
    const key = sessionStorage.getItem(storage) ?? crypto.randomUUID();
    sessionStorage.setItem(storage, key);
    try {
      const consented = await ensurePolicyConsentIfNeeded(upgradePolicyAgreed);
      if (!consented) return;
      const purchase = await api<Purchase>('/api/subscriptions/class-upgrade', {
        method: 'POST',
        headers: { 'Idempotency-Key': key },
        body: JSON.stringify({ payment_method: paymentMethod }),
      }, token);
      if (!purchase.payment_order_id) {
        throw new Error('Đã lưu yêu cầu mở quyền đặt lớp nhưng chưa liên kết đơn. Bạn có thể bấm lại hoặc vào "Gói của tôi" để phục hồi.');
      }
      sessionStorage.removeItem(storage);
      reloadUpgrade();
      navigate(`/payments/${purchase.payment_order_id}/${paymentMethod === 'CASH' ? 'result' : 'checkout'}`);
    } catch (reason) {
      setNotice(errorText(reason));
      reloadUpgrade();
    } finally {
      setWorking(null);
    }
  }

  async function resumePendingUpgrade(purchaseId: string) {
    setWorking('class-upgrade');
    setNotice('');
    try {
      const linked = await api<Purchase>(`/api/subscriptions/me/${purchaseId}/resume`, { method: 'POST' }, token);
      reloadUpgrade();
      if (linked.payment_order_id) {
        navigate(`/payments/${linked.payment_order_id}/${linked.payment_method === 'CASH' ? 'result' : 'checkout'}`);
      }
    } catch (reason) {
      setNotice(errorText(reason));
    } finally {
      setWorking(null);
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const current = editing === 'new' ? null : editing;
    if (editActive && editBenefits === 'none') {
      setNotice('Gói đang mở bán bắt buộc phải có tối thiểu quyền vào phòng gym.');
      return;
    }
    setWorking('edit');
    setNotice('');
    try {
      await api(current ? `/api/plans/${current.id}` : '/api/plans', {
        method: current ? 'PATCH' : 'POST',
        body: JSON.stringify({
          name: fields.get('name'), description: String(fields.get('description')).trim(),
          amount_vnd: Number(fields.get('amount')), duration_days: Number(fields.get('days')),
          is_active: editActive, allows_gym: editBenefits !== 'none',
          allows_group_classes: editBenefits === 'classes',
          booking_advance_days: editBenefits === 'classes' ? editAdvanceDays : 0,
          max_future_bookings: editBenefits === 'classes' ? editMaxFuture : 0,
          allows_waitlist: editBenefits === 'classes' ? editAllowsWaitlist : false,
        }),
      }, token);
      setEditing(null);
      reload();
    } catch (reason) { setNotice(errorText(reason)); }
    finally { setWorking(null); }
  }

  const plan = editing === 'new' ? null : editing;
  return <><Heading title={admin ? 'Quản lý gói tập' : 'Gói tập'} subtitle={admin ? 'Cập nhật giá, thời hạn và quyền lợi đặt lớp theo hạng gói.' : 'So sánh quyền lợi đặt lớp, danh sách chờ và thời hạn của từng gói.'} actions={admin && <button className="button primary" onClick={() => startEdit('new')}><Plus size={18} /> Thêm gói</button>} />
    {notice && <Notice message={notice} />}{error && <Notice message={error} />}
    {editing && <section className="panel form-panel"><h2>{plan ? 'Chỉnh sửa gói' : 'Thêm gói tập'}</h2><form key={plan?.id ?? 'new'} className="form-stack" onSubmit={save}>
      <label>Tên gói<input name="name" defaultValue={plan?.name} required maxLength={120} /></label>
      <label>Mô tả<textarea name="description" defaultValue={plan?.description ?? ''} maxLength={2000} rows={3} /></label>
      <div className="form-columns"><label>Giá (VND)<input name="amount" type="number" step="1" min="1" max="9999999999" defaultValue={plan?.amount_vnd} required /></label><label>Thời hạn (ngày)<input name="days" type="number" step="1" min="1" max="3650" defaultValue={plan?.duration_days} required /></label></div>
      <label>Quyền lợi<select name="benefits" value={editBenefits} onChange={event => {
        const next = event.target.value as 'gym' | 'classes' | 'none';
        setEditBenefits(next);
        if (next === 'classes') {
          if (editAdvanceDays === 0) setEditAdvanceDays(7);
          if (editMaxFuture === 0) setEditMaxFuture(3);
          setEditAllowsWaitlist(true);
        } else {
          setEditAdvanceDays(0);
          setEditMaxFuture(0);
          setEditAllowsWaitlist(false);
        }
      }}>
        <option value="gym">Vào phòng gym (Basic — không đặt lớp)</option>
        <option value="classes">Vào phòng gym và đặt lớp nhóm</option>
        {!editActive && <option value="none">Bản nháp (chưa cấp quyền tập)</option>}
      </select></label>
      {editBenefits === 'classes' && (
        <>
          <div className="form-columns">
            <label>Đặt trước tối đa (ngày)<input type="number" min="1" max="90" value={editAdvanceDays} onChange={e => setEditAdvanceDays(Number(e.target.value))} required /></label>
            <label>Số lớp tương lai tối đa<input type="number" min="1" max="30" value={editMaxFuture} onChange={e => setEditMaxFuture(Number(e.target.value))} required /></label>
          </div>
          <label className="check">
            <input type="checkbox" checked={editAllowsWaitlist} onChange={e => setEditAllowsWaitlist(e.target.checked)} />
            Cho phép tham gia danh sách chờ (Smart Waitlist)
          </label>
        </>
      )}
      <label className="check"><input type="checkbox" name="active" checked={editActive} onChange={event => {
        const nextActive = event.target.checked;
        setEditActive(nextActive);
        if (nextActive && editBenefits === 'none') setEditBenefits('gym');
      }} /> Mở bán gói tập</label>
      <small className="muted">Gói đang mở bán phải có tối thiểu quyền vào phòng gym. Thay đổi gói không làm đổi giá hoặc quyền lợi đã snapshot của các hợp đồng đã bán.</small>
      <div className="actions"><button className="button primary" disabled={working !== null}>Lưu gói</button><button className="button secondary" type="button" onClick={() => setEditing(null)}>Đóng</button></div>
    </form></section>}
    {member && previewTarget && <section className="panel form-panel" aria-labelledby="purchase-preview-heading">
      <h2 id="purchase-preview-heading">Xác nhận {preview?.is_renewal ? 'gia hạn nối tiếp' : 'mua gói tập'}</h2>
      {previewLoading && <Busy />}
      {preview && <>
        <dl className="details">
          <div><dt>Gói tập</dt><dd><strong>{preview.plan_name}</strong></dd></div>
          <div><dt>Giá snapshot</dt><dd><strong className="money">{formatMoney(preview.amount_vnd)}</strong></dd></div>
          <div><dt>Quyền lợi</dt><dd>{formatClassEntitlements(preview.allows_gym, preview.allows_group_classes, preview.booking_advance_days, preview.max_future_bookings, preview.allows_waitlist)}</dd></div>
          <div><dt>Thời hạn</dt><dd>{preview.duration_days} ngày</dd></div>
          <div><dt>Dự kiến bắt đầu</dt><dd>{formatDate(preview.estimated_starts_at)} · {formatTime(preview.estimated_starts_at)}</dd></div>
          <div><dt>Dự kiến kết thúc</dt><dd>{formatDate(preview.estimated_ends_at)} · {formatTime(preview.estimated_ends_at)}</dd></div>
          {method && <div><dt>Phương thức</dt><dd>{providerName(method)}</dd></div>}
        </dl>
        {preview.warnings.map(warning => <Notice key={warning} message={warning} />)}
        <p className="muted">{preview.disclaimer}</p>
        {needsPolicyConsent && consent && (
          <label className="check" style={{ padding: '0.6rem 0.75rem', borderRadius: '10px', background: '#fffbeb', border: '1px solid #f59e0b' }}>
            <input type="checkbox" checked={policyAgreed} onChange={e => setPolicyAgreed(e.target.checked)} />
            <span>
              Tôi đã đọc và đồng ý với <Link className="text-link" to="/policy" target="_blank">Điều khoản & Chính sách hội viên ({consent.current_version})</Link> (gồm quy định hủy lớp trước 4 giờ, khóa đặt lớp 7 ngày sau 3 vi phạm/30 ngày và chính sách add-on).
            </span>
          </label>
        )}
        <div className="actions">
          <button className="button primary" aria-busy={working === previewTarget.id} disabled={working !== null || !method || (needsPolicyConsent && !policyAgreed)} onClick={() => method && buy(previewTarget, method)}>
            {working === previewTarget.id ? 'Đang tạo đơn…' : <>Xác nhận tạo đơn <ArrowRight size={17} aria-hidden="true" /></>}
          </button>
          <button className="button secondary" type="button" disabled={working !== null} onClick={() => { setPreviewTarget(null); setPreview(null); }}>Hủy bỏ</button>
        </div>
      </>}
    </section>}
    {member && <section className="panel payment-methods">
      {methodError ? <><Notice message={methodError} /><button className="button secondary" onClick={reloadMethods}>Tải lại phương thức</button></>
        : !availability ? <p className="muted" role="status">Đang tải phương thức thanh toán…</p>
          : method ? <label className="form-stack">Phương thức thanh toán<select value={method} disabled={working !== null} onChange={event => setSelectedMethod(event.target.value as PaymentProvider)}>
            {methods.map(value => <option key={value} value={value}>{providerName(value)}</option>)}
          </select></label> : <p className="muted">Hiện chưa có phương thức thanh toán khả dụng.</p>}
    </section>}
    {member && classUpgrade?.eligible && (
      <section className="panel form-panel" aria-labelledby="class-upgrade-heading" style={{ border: '2px solid #26734d', background: '#f3fbf5' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '1rem', flexWrap: 'wrap' }}>
          <div style={{ display: 'grid', gap: '0.35rem', flex: '1 1 320px' }}>
            <h2 id="class-upgrade-heading" style={{ margin: 0, display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
              <Sparkles size={20} color="#26734d" aria-hidden="true" /> Mở quyền đặt lớp nhóm cho gói hiện tại (+{formatMoney(classUpgrade.amount_vnd)})
            </h2>
            <p className="muted" style={{ margin: 0 }}>
              Gói <strong>{classUpgrade.target_plan_name}</strong> của bạn
              {classUpgrade.target_ends_at ? ` (hiệu lực đến ${formatDate(classUpgrade.target_ends_at)}${classUpgrade.remaining_days != null ? ` · còn ${classUpgrade.remaining_days} ngày` : ''})` : ''} hiện chỉ gồm tập tại phòng gym.
              Add-on mở quyền đặt lớp hạng Tiêu chuẩn (<strong>đặt trước {classUpgrade.booking_advance_days ?? 7} ngày · tối đa {classUpgrade.max_future_bookings ?? 3} suất{classUpgrade.allows_waitlist === false ? '' : ' · danh sách chờ'}</strong>) và <strong>hết hạn đúng cùng ngày với gói gốc</strong> (không kéo dài thời hạn vào phòng gym).
            </p>
            {needsPolicyConsent && consent && !classUpgrade.pending_payment_order_id && !classUpgrade.pending_purchase_id && (
              <label className="check" style={{ marginTop: '0.35rem' }}>
                <input type="checkbox" checked={upgradePolicyAgreed} onChange={e => setUpgradePolicyAgreed(e.target.checked)} />
                <span>Tôi đồng ý với <Link className="text-link" to="/policy" target="_blank">Chính sách hội viên ({consent.current_version})</Link></span>
              </label>
            )}
          </div>
          <div className="actions" style={{ alignItems: 'center' }}>
            {classUpgrade.pending_payment_order_id ? (
              <Link
                className="button primary"
                to={`/payments/${classUpgrade.pending_payment_order_id}/${classUpgrade.pending_payment_method === 'CASH' ? 'result' : 'checkout'}`}
              >
                Tiếp tục thanh toán (+{formatMoney(classUpgrade.amount_vnd)}) <ArrowRight size={16} aria-hidden="true" />
              </Link>
            ) : classUpgrade.pending_purchase_id ? (
              <button
                type="button"
                className="button primary"
                disabled={working !== null}
                onClick={() => void resumePendingUpgrade(classUpgrade.pending_purchase_id!)}
              >
                <RotateCcw size={15} aria-hidden="true" /> {working === 'class-upgrade' ? 'Đang phục hồi…' : 'Phục hồi đơn nâng cấp'}
              </button>
            ) : (
              <button
                type="button"
                className="button primary"
                disabled={working !== null || !method || (needsPolicyConsent && !upgradePolicyAgreed)}
                onClick={() => method && void buyClassUpgrade(method)}
              >
                {working === 'class-upgrade'
                  ? 'Đang tạo đơn…'
                  : <>Thanh toán thêm {formatMoney(classUpgrade.amount_vnd)} <ArrowRight size={16} aria-hidden="true" /></>}
              </button>
            )}
          </div>
        </div>
      </section>
    )}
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
          {item.description && <p className="muted">{item.description}</p>}
          <span className="plan-benefits"><CircleCheck size={17} aria-hidden="true" />{formatClassEntitlements(item.allows_gym, item.allows_group_classes, item.booking_advance_days, item.max_future_bookings, item.allows_waitlist)}</span>
        </div>
        {(admin || member) && <div className="product-actions plan-card-actions">
          {admin ? (
            <button className="button secondary" onClick={() => startEdit(item)}>Chỉnh sửa</button>
          ) : (
            <button className="button primary" aria-busy={previewLoading && previewTarget?.id === item.id} onClick={() => openPreview(item)} disabled={working !== null || !method || previewLoading}>
              {previewLoading && previewTarget?.id === item.id ? 'Đang tải gói…' : working === item.id ? 'Đang tạo đơn…' : <>Chọn gói <ArrowRight size={17} aria-hidden="true" /></>}
            </button>
          )}
        </div>}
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
            <td data-label="Chi tiết"><Link className="text-link commerce-table-link" to={`/payments/${order.id}/${order.status === 'PENDING' && order.provider !== 'CASH' ? 'checkout' : 'result'}`}>
              {order.status === 'PENDING' && order.provider !== 'CASH' ? 'Tiếp tục' : 'Xem chi tiết'} <ArrowRight size={15} aria-hidden="true" />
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
  const navigate = useNavigate();
  const [offset, setOffset] = useState(0);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const load = useCallback(() => api<Page<Purchase>>(`/api/subscriptions/me?offset=${offset}`, {}, token), [offset, token]);
  const { data, error, reload } = useRequest(load);
  const loadUpgrade = useCallback(() => api<ClassUpgradeStatus>('/api/subscriptions/me/class-upgrade', {}, token).catch(() => null), [token]);
  const { data: classUpgrade } = useRequest(loadUpgrade);

  async function resume(item: Purchase) {
    setResumingId(item.id);
    setNotice('');
    try {
      const linked = await api<Purchase>(`/api/subscriptions/me/${item.id}/resume`, { method: 'POST' }, token);
      reload();
      if (linked.payment_order_id && linked.status === 'PENDING_PAYMENT') {
        navigate(`/payments/${linked.payment_order_id}/${linked.payment_method === 'CASH' ? 'result' : 'checkout'}`);
      }
    } catch (reason) {
      setNotice(errorText(reason));
    } finally {
      setResumingId(null);
    }
  }

  return <><Heading title="Gói của tôi" subtitle="Theo dõi hiệu lực gói tập, quyền lợi và phục hồi đơn chưa liên kết." actions={<Link className="button primary" to="/plans">Xem gói tập</Link>} />
    {classUpgrade?.eligible && (
      <section className="panel form-panel" style={{ border: '2px solid #26734d', background: '#f3fbf5' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
          <div>
            <strong>Gói {classUpgrade.target_plan_name} hiện chỉ gồm tập phòng gym</strong>
            <p className="muted" style={{ margin: '0.25rem 0 0' }}>
              Thanh toán bổ sung <strong>{formatMoney(classUpgrade.amount_vnd)}</strong> để mở ngay quyền đặt lớp nhóm cho thời hạn còn lại.
            </p>
          </div>
          {classUpgrade.pending_payment_order_id ? (
            <Link
              className="button primary"
              to={`/payments/${classUpgrade.pending_payment_order_id}/${classUpgrade.pending_payment_method === 'CASH' ? 'result' : 'checkout'}`}
            >
              Tiếp tục thanh toán (+{formatMoney(classUpgrade.amount_vnd)}) <ArrowRight size={16} aria-hidden="true" />
            </Link>
          ) : (
            <Link className="button primary" to="/plans">
              Mở quyền đặt lớp (+{formatMoney(classUpgrade.amount_vnd)}) <ArrowRight size={16} aria-hidden="true" />
            </Link>
          )}
        </div>
      </section>
    )}
    {notice && <Notice message={notice} />}
    {error && <><Notice message={error} /><button className="button secondary" onClick={reload}>Tải lại</button></>}
    {!data && !error && <Busy />}
    {data && <section className="panel table-panel commerce-table">{data.items.length ? (
      <table aria-label="Gói tập của tôi">
        <thead><tr><th scope="col">Gói tập</th><th scope="col">Quyền lợi</th><th scope="col">Trạng thái</th><th scope="col">Hiệu lực</th><th scope="col">Thanh toán</th></tr></thead>
        <tbody>{data.items.map(item => (
          <tr key={item.id}>
            <td data-label="Gói tập">
              <strong>{item.plan_name}</strong>
              {item.upgrade_target_subscription_id && <small className="muted" style={{ display: 'block' }}>Add-on theo thời hạn gói gốc</small>}
              <small className="muted">{formatMoney(item.amount_vnd)}{item.upgrade_target_subscription_id ? '' : ` · ${item.duration_days} ngày`}</small>
            </td>
            <td data-label="Quyền lợi">
              {formatClassEntitlements(
                item.allows_gym_snapshot,
                item.allows_classes_snapshot,
                item.booking_advance_days_snapshot,
                item.max_future_bookings_snapshot,
                item.allows_waitlist_snapshot,
              )}
            </td>
            <td data-label="Trạng thái">
              <Status status={item.status} />
              {(item.status === 'REQUIRES_REVIEW' || item.fulfillment_status === 'REQUIRES_REVIEW') && (
                <small style={{ display: 'block', color: '#9a3412', marginTop: '0.25rem' }}>
                  Đã thanh toán nhưng gói gốc hết hạn trước khi cấp add-on. Quản trị viên đã nhận yêu cầu xử lý thủ công / hoàn tiền.
                </small>
              )}
              {item.fulfillment_resolution_note && (
                <small className="muted" style={{ display: 'block', marginTop: '0.25rem' }}>
                  Xử lý: {item.fulfillment_resolution_note}
                </small>
              )}
            </td>
            <td data-label="Hiệu lực">{item.starts_at && item.ends_at ? `${formatDate(item.starts_at)} – ${formatDate(item.ends_at)}` : item.status === 'REQUIRES_REVIEW' ? 'Chờ xử lý ngoại lệ' : item.status === 'RESOLVED' ? 'Đã xử lý ngoại lệ' : 'Chưa kích hoạt'}</td>
            <td data-label="Thanh toán">
              {item.payment_order_id ? (
                <Link className="text-link commerce-table-link" to={`/payments/${item.payment_order_id}/${item.status === 'PENDING_PAYMENT' && item.payment_method !== 'CASH' ? 'checkout' : 'result'}`}>
                  {item.status === 'PENDING_PAYMENT' ? 'Tiếp tục thanh toán' : 'Xem giao dịch'} <ArrowRight size={15} aria-hidden="true" />
                </Link>
              ) : item.status === 'PENDING_PAYMENT' ? (
                <button className="button secondary small" type="button" disabled={resumingId !== null} onClick={() => resume(item)}>
                  <RotateCcw size={14} aria-hidden="true" /> {resumingId === item.id ? 'Đang phục hồi…' : 'Phục hồi đơn'}
                </button>
              ) : '—'}
            </td>
          </tr>
        ))}</tbody>
      </table>
    ) : <Empty>Bạn chưa có gói tập.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function ReceiptDetails({ receipt }: { receipt: Receipt }) {
  const reference = receipt.receipt_no ?? receipt.provider_transaction_no;
  return <section className="receipt-printable panel" aria-label="Biên nhận thanh toán">
    <header><div><h2>Biên nhận GymFlow</h2><p className="muted">{providerName(receipt.provider)}</p></div><strong className="money">{formatMoney(receipt.amount_vnd)}</strong></header>
    <dl className="details">
      {reference && <div><dt>Mã biên nhận</dt><dd>{reference}</dd></div>}
      <div><dt>Mã đơn</dt><dd>{receipt.payment_order_id}</dd></div>
      <div><dt>Thời gian thu</dt><dd><time dateTime={receipt.paid_at}>{formatDate(receipt.paid_at)} · {formatTime(receipt.paid_at)}</time></dd></div>
      {receipt.note && <div><dt>Ghi chú</dt><dd>{receipt.note}</dd></div>}
    </dl>
    <button className="button secondary" type="button" onClick={() => window.print()}><Printer size={17} aria-hidden="true" /> In biên nhận</button>
  </section>;
}

function useBoundedPoll(active: boolean, reload: () => void) {
  useEffect(() => {
    if (!active) return;
    let step = 0;
    const delays = [2000, 3000, 4500, 7000, 10000, 15000, 22000, 30000];
    let timer: number | undefined;
    const schedule = () => {
      if (document.hidden || step >= delays.length) return;
      timer = window.setTimeout(() => {
        step += 1;
        if (!document.hidden) reload();
        schedule();
      }, delays[step]);
    };
    const onVisibility = () => {
      if (!document.hidden && step < delays.length) {
        if (timer) window.clearTimeout(timer);
        reload();
        schedule();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    schedule();
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      if (timer) window.clearTimeout(timer);
    };
  }, [active, reload]);
}

function formatCountdown(ms: number): string {
  if (ms <= 0) return '00:00';
  const totalSec = Math.ceil(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function SepayQrPanel({
  checkout,
  token,
  onRefresh,
}: {
  checkout: CheckoutData;
  token: string;
  onRefresh: () => void;
}) {
  const [qrObjectUrl, setQrObjectUrl] = useState<string>();
  const [qrError, setQrError] = useState('');
  const [copiedField, setCopiedField] = useState<string | null>(null);
  const [remainingMs, setRemainingMs] = useState(() => Date.parse(checkout.expires_at) - Date.now());

  useEffect(() => {
    const tick = window.setInterval(() => {
      setRemainingMs(Date.parse(checkout.expires_at) - Date.now());
    }, 1000);
    return () => window.clearInterval(tick);
  }, [checkout.expires_at]);

  useEffect(() => {
    if (!checkout.qr_image_url) return;
    const controller = new AbortController();
    let url: string | undefined;
    setQrError('');
    apiBlob(checkout.qr_image_url, token, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setQrObjectUrl(url);
    }).catch(reason => {
      if (!controller.signal.aborted) setQrError(errorText(reason));
    });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [checkout.qr_image_url, token]);

  async function copyValue(label: string, value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(label);
      window.setTimeout(() => setCopiedField(cur => (cur === label ? null : cur)), 2000);
    } catch {
      // Fallback ignored if clipboard blocked.
    }
  }

  return (
    <div className="sepay-qr-box" style={{ display: 'grid', gap: '1rem', padding: '1rem', borderRadius: '14px', background: '#f6f8f4', border: '1px solid #dbe4da' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
        <span className="status waiting"><span />{checkout.mode === 'test' ? 'Chế độ Test mode · Mô phỏng (không thu tiền thật)' : 'SePay VietQR'}</span>
        <strong>Còn lại: {formatCountdown(remainingMs)}</strong>
      </div>
      <div style={{ display: 'flex', justifyContent: 'center', padding: '0.75rem', background: '#fff', borderRadius: '12px', border: '1px solid #e2e8e1' }}>
        {qrObjectUrl ? (
          <img src={qrObjectUrl} alt={`Mã VietQR ${checkout.payment_code}`} style={{ width: '220px', height: '220px' }} />
        ) : qrError ? (
          <Notice message={qrError} />
        ) : (
          <div style={{ width: '220px', height: '220px', display: 'grid', placeItems: 'center' }}><QrCode size={48} aria-hidden="true" /></div>
        )}
      </div>
      <dl className="details" style={{ margin: 0 }}>
        <div><dt>Ngân hàng</dt><dd>{checkout.bank_code}</dd></div>
        <div>
          <dt>Số tài khoản</dt>
          <dd style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
            <code>{checkout.bank_account}</code>
            {checkout.bank_account && (
              <button type="button" className="button secondary small" onClick={() => copyValue('account', checkout.bank_account!)}>
                {copiedField === 'account' ? <><Check size={14} /> Đã chép</> : <><Copy size={14} /> Chép STK</>}
              </button>
            )}
          </dd>
        </div>
        <div><dt>Chủ tài khoản</dt><dd>{checkout.account_holder}</dd></div>
        <div><dt>Số tiền</dt><dd><strong className="money">{formatMoney(checkout.amount_vnd ?? 0)}</strong></dd></div>
        <div>
          <dt>Nội dung chuyển khoản</dt>
          <dd style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
            <code style={{ fontWeight: 700 }}>{checkout.payment_code}</code>
            {checkout.payment_code && (
              <button type="button" className="button primary small" onClick={() => copyValue('code', checkout.payment_code!)}>
                {copiedField === 'code' ? <><Check size={14} /> Đã sao chép</> : <><Copy size={14} /> Sao chép nội dung</>}
              </button>
            )}
          </dd>
        </div>
      </dl>
      <p className="muted" style={{ margin: 0, fontSize: '0.85rem' }}>
        Tài khoản Test mode dùng để nghiệm thu trên SePay Dashboard (Mô phỏng giao dịch) — không dùng ứng dụng ngân hàng thật để chuyển tiền.
      </p>
      <div className="actions">
        <button type="button" className="button secondary" onClick={onRefresh}>
          <RefreshCw size={16} aria-hidden="true" /> Cập nhật trạng thái
        </button>
      </div>
    </div>
  );
}

export function PaymentPage({ mode }: { mode: 'checkout' | 'mock' | 'result' }) {
  const { id } = useParams();
  const { session } = useSession();
  const token = session!.access_token;
  const [actionError, setActionError] = useState('');
  const [working, setWorking] = useState(false);
  const [sepayCheckout, setSepayCheckout] = useState<CheckoutData | null>(null);
  const load = useCallback(() => api<Payment>(`/api/payments/${id}`, {}, token), [id, token]);
  const { data, error, reload } = useRequest(load);
  const purchaseId = mode === 'result' && data?.status === 'PAID' ? data.subscription_id : undefined;
  const loadPurchase = useCallback(() => purchaseId
    ? api<Purchase>(`/api/subscriptions/me/${purchaseId}`, {}, token)
    : Promise.resolve(null), [purchaseId, token]);
  const { data: purchase, error: purchaseError, reload: reloadPurchase } = useRequest(loadPurchase);
  const loadReceipt = useCallback(() => purchaseId
    ? api<Receipt>(`/api/payments/${id}/receipt`, {}, token)
    : Promise.resolve(null), [id, purchaseId, token]);
  const { data: receipt, error: receiptError, reload: reloadReceipt } = useRequest(loadReceipt);
  const navigate = useNavigate();

  // Auto-open SePay QR checkout when landing on /payments/:id/checkout for a PENDING SEPAY order.
  useEffect(() => {
    if (mode !== 'checkout' || !data || data.provider !== 'SEPAY' || data.status !== 'PENDING' || sepayCheckout) return;
    let active = true;
    setWorking(true);
    setActionError('');
    api<CheckoutData>(`/api/payments/${id}/checkout`, { method: 'POST' }, token)
      .then(result => { if (active) setSepayCheckout(result); })
      .catch(reason => { if (active) setActionError(errorText(reason)); })
      .finally(() => { if (active) setWorking(false); });
    return () => { active = false; };
  }, [data, id, mode, sepayCheckout, token]);

  // Redirect to result view automatically once SePay webhook/reconciliation marks the order PAID.
  useEffect(() => {
    if (mode === 'checkout' && data && data.status === 'PAID') {
      navigate(`/payments/${id}/result`, { replace: true });
    }
  }, [data, id, mode, navigate]);

  const shouldPollOrder = Boolean(
    (mode === 'result' && (data?.status === 'PENDING' || data?.status === 'REVIEW'))
    || (mode === 'checkout' && data?.provider === 'SEPAY' && data?.status === 'PENDING' && sepayCheckout),
  );
  useBoundedPoll(shouldPollOrder, reload);
  useBoundedPoll(Boolean(purchaseId && purchase?.status === 'PENDING_PAYMENT'), reloadPurchase);

  async function checkout() {
    setWorking(true);
    setActionError('');
    try {
      const result = await api<CheckoutData>(`/api/payments/${id}/checkout`, { method: 'POST' }, token);
      if (result.provider === 'MOCK') {
        navigate(`/payments/${id}/mock`);
        setWorking(false);
      } else if (result.provider === 'SEPAY') {
        setSepayCheckout(result);
        setWorking(false);
      } else {
        window.location.assign(result.checkout_url);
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

  async function cancel() {
    if (!window.confirm('Bạn muốn hủy yêu cầu thanh toán này?')) return;
    setWorking(true);
    setActionError('');
    try {
      await api(`/api/payments/${id}/cancel`, { method: 'POST' }, token);
      reload();
    } catch (reason) { setActionError(errorText(reason)); reload(); }
    finally { setWorking(false); }
  }

  const ReceiptIcon = data?.status === 'PAID' ? CircleCheck : data?.status === 'FAILED' ? CircleX : CreditCard;
  return <><Link to="/payments" className="back-link receipt-back"><ArrowLeft size={17} aria-hidden="true" /> Về danh sách thanh toán</Link>
    <Heading title={mode === 'checkout' ? 'Thanh toán gói tập' : mode === 'mock' ? 'Thanh toán mô phỏng' : 'Kết quả thanh toán'} />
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
        {mode === 'checkout' && data.status === 'PENDING' && data.provider === 'SEPAY' && sepayCheckout && (
          <SepayQrPanel checkout={sepayCheckout} token={token} onRefresh={reload} />
        )}
        {mode === 'checkout' && data.status === 'PENDING' && data.provider !== 'CASH' && !sepayCheckout && (
          <button className="button primary receipt-continue" onClick={checkout} aria-busy={working} disabled={working}>
            {working ? 'Đang chuẩn bị…' : <>Tiếp tục thanh toán <ArrowRight size={17} aria-hidden="true" /></>}
          </button>
        )}
        {mode === 'mock' && data.provider === 'MOCK' && (data.status === 'PENDING' || data.status === 'REVIEW') && <div className="receipt-actions">
          <p className="muted">Chọn kết quả để kiểm thử luồng thanh toán cục bộ (không phải giao dịch thật).</p>
          <div className="actions"><button className="button primary" disabled={working} onClick={() => mock('SUCCESS')}>Thành công</button><button className="button secondary" disabled={working} onClick={() => mock('FAILURE')}>Thất bại</button><button className="button secondary" disabled={working} onClick={() => mock('TIMEOUT')}>Quá thời gian</button></div>
        </div>}
        {data.status === 'REVIEW' && <div className="receipt-actions">
          <p className="muted">Giao dịch quá thời gian chờ hoặc cần kiểm tra lại với cổng thanh toán. Hệ thống tạm giữ đơn ở trạng thái Đối soát để tránh thu trùng. Vui lòng đợi quản trị viên đối soát hoặc liên hệ quầy.</p>
          <div className="actions"><button className="button secondary" onClick={reload}><RefreshCw size={17} aria-hidden="true" /> Kiểm tra lại</button>
            {data.provider === 'MOCK' && mode !== 'mock' && <Link className="button secondary" to={`/payments/${id}/mock`}>Mở mô phỏng</Link>}
          </div>
        </div>}
        {data.status === 'PENDING' && (mode === 'result' || data.provider === 'CASH') && <div className="receipt-actions">
          <p className="muted">{data.provider === 'CASH' ? 'Mang mã đơn đến quầy. Nhân viên sẽ xác nhận sau khi nhận đủ tiền.' : 'Hệ thống đang chờ kết quả xác nhận thanh toán. Mở lại trang thanh toán để xem mã QR hoặc thử lại sau khi đối soát.'}</p>
          <div className="actions"><button className="button secondary" onClick={reload}><RefreshCw size={17} aria-hidden="true" /> Kiểm tra lại</button>
            {data.provider === 'CASH' ? <button className="button link-danger" type="button" disabled={working} onClick={cancel}>Hủy yêu cầu</button>
              : <Link className="button secondary" to={`/payments/${id}/checkout`}>Mở thanh toán</Link>}</div>
        </div>}
        {(data.status === 'FAILED' || data.status === 'CANCELLED') && <Link className="button secondary" to="/plans">Chọn lại gói tập</Link>}
        {purchaseId && <div className="activation-summary receipt-activation" aria-live="polite">
          <h3>Hiệu lực gói tập</h3>
          {purchaseError ? <><p className="muted">Chưa đọc được trạng thái gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra lại</button></>
            : !purchase || purchase.status === 'PENDING_PAYMENT' ? <><p className="muted">Đã thanh toán · Đang kích hoạt gói tập.</p><button className="button secondary" onClick={reloadPurchase}>Kiểm tra kích hoạt</button></>
              : <>
                <Status status={purchase.status} />
                {purchase.status === 'REQUIRES_REVIEW' && (
                  <p className="muted">Thanh toán đã được ghi nhận, tuy nhiên gói gốc đã hết hạn trước khi cấp quyền add-on. Quản trị viên sẽ liên hệ hoàn tiền hoặc gia hạn thủ công.</p>
                )}
                {purchase.starts_at && purchase.ends_at && <p className="muted">{formatDate(purchase.starts_at)} – {formatDate(purchase.ends_at)}</p>}
              </>}
          <Link className="text-link commerce-table-link" to="/subscriptions">Xem gói của tôi <ArrowRight size={15} aria-hidden="true" /></Link>
        </div>}
        {receiptError && <><Notice message={receiptError} /><button className="button secondary" onClick={reloadReceipt}>Tải lại biên nhận</button></>}
      </div>
    </section>}
    {receipt && <ReceiptDetails receipt={receipt} />}
  </>;
}
