import { AlertCircle, CalendarDays, Check, CircleCheck, Clock, Copy, History, QrCode, RefreshCw, ShieldCheck, Ticket } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, errorText, formatDate, formatTime, type MyBooking, type Page } from './api';
import { Busy, Heading, Notice, Status, useRequest } from './components';
import { useSession } from './session';

interface MemberPass {
  member_id: string;
  member_code: string | null;
  display_name: string;
  is_active: boolean;
  plan_status: 'ACTIVE' | 'SCHEDULED' | 'EXPIRED' | 'NONE';
  plan_name: string | null;
  starts_at: string | null;
  ends_at: string | null;
  allows_gym: boolean;
  allows_group_classes: boolean;
  qr_ttl_seconds: number;
}

interface PassQr {
  qr_token: string;
  expires_at: string;
  purpose: 'GYM_ACCESS' | 'GROUP_CLASS';
  class_id: string | null;
  qr_svg: string;
}

interface MemberOpenVisit {
  id: string;
  checked_in_at: string;
}

interface MemberScanStatus {
  qr_status: 'PENDING' | 'CONSUMED';
  outcome: 'CHECKED_IN' | 'CHECKED_OUT' | 'CLASS_ATTENDED' | 'ALREADY_ATTENDED' | 'REJECTED' | null;
  occurred_at: string | null;
  device_name: string | null;
  class_name: string | null;
  message: string | null;
  open_gym_visit: MemberOpenVisit | null;
}

interface ScanFeedback {
  outcome: 'CHECKED_IN' | 'CHECKED_OUT' | 'CLASS_ATTENDED' | 'ALREADY_ATTENDED' | 'REJECTED';
  occurred_at: string | null;
  device_name: string | null;
  class_name: string | null;
  message: string;
}

function decodeQrJti(qrToken: string): string | null {
  try {
    const segment = qrToken.split('.')[1];
    if (!segment) return null;
    const base64 = segment.replace(/-/g, '+').replace(/_/g, '/').padEnd(Math.ceil(segment.length / 4) * 4, '=');
    const parsed = JSON.parse(atob(base64)) as { jti?: unknown };
    return typeof parsed.jti === 'string' && parsed.jti ? parsed.jti : null;
  } catch {
    return null;
  }
}

const OUTCOME_TITLES: Record<ScanFeedback['outcome'], string> = {
  CHECKED_IN: 'Check-in thành công!',
  CHECKED_OUT: 'Check-out thành công!',
  CLASS_ATTENDED: 'Điểm danh lớp thành công!',
  ALREADY_ATTENDED: 'Bạn đã điểm danh lớp này',
  REJECTED: 'Lượt quét chưa được ghi nhận',
};

export function MemberPassPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [purpose, setPurpose] = useState<'GYM_ACCESS' | 'GROUP_CLASS'>('GYM_ACCESS');
  const [selectedClassId, setSelectedClassId] = useState('');
  const [qr, setQr] = useState<PassQr | null>(null);
  const [qrLoading, setQrLoading] = useState(false);
  const [qrError, setQrError] = useState('');
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [copied, setCopied] = useState(false);
  const [visible, setVisible] = useState(() => !document.hidden);
  const [openVisit, setOpenVisit] = useState<MemberOpenVisit | null>(null);
  const [scanFeedback, setScanFeedback] = useState<ScanFeedback | null>(null);
  const scanFeedbackRef = useRef<ScanFeedback | null>(null);
  scanFeedbackRef.current = scanFeedback;

  const loadPass = useCallback(() => api<MemberPass>('/api/profile/me/pass', {}, token), [token]);
  const loadBookings = useCallback(async () => {
    const page = await api<Page<MyBooking>>('/api/bookings/me?limit=50', {}, token);
    return page.items.filter(b => b.status === 'BOOKED' && b.gym_class.status === 'SCHEDULED');
  }, [token]);
  const passReq = useRequest(loadPass);
  const bookingsReq = useRequest(loadBookings);
  const reloadBookingsRef = useRef(bookingsReq.reload);
  reloadBookingsRef.current = bookingsReq.reload;

  const bookedClasses = bookingsReq.data ?? [];
  const effectiveClassId = selectedClassId || bookedClasses[0]?.class_id || '';
  const activeJti = qr ? decodeQrJti(qr.qr_token) : null;

  useEffect(() => {
    const onVisibility = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, []);

  // Fetch initial open gym visit status so member knows whether next scan checks IN or OUT.
  useEffect(() => {
    let cancelled = false;
    api<MemberScanStatus>('/api/attendance/me/scan-status', {}, token)
      .then(res => {
        if (!cancelled) setOpenVisit(res.open_gym_visit);
      })
      .catch(() => { /* ignore transient status lookup */ });
    return () => { cancelled = true; };
  }, [token]);

  const mintQr = useCallback(async () => {
    if (purpose === 'GROUP_CLASS' && !effectiveClassId) {
      setQr(null);
      return;
    }
    setQrLoading(true);
    setQrError('');
    try {
      const data = await api<PassQr>('/api/profile/me/pass/qr', {
        method: 'POST',
        body: JSON.stringify(purpose === 'GROUP_CLASS' ? { purpose, class_id: effectiveClassId } : { purpose }),
      }, token);
      if (scanFeedbackRef.current) return;
      setQr(data);
      setSecondsLeft(Math.max(0, Math.ceil((Date.parse(data.expires_at) - Date.now()) / 1000)));
    } catch (reason) {
      setQrError(errorText(reason));
      setQr(null);
    } finally {
      setQrLoading(false);
    }
  }, [effectiveClassId, purpose, token]);

  // Mint QR on-demand when screen is visible and no completed scan confirmation is being shown.
  useEffect(() => {
    if (!visible) {
      if (!scanFeedbackRef.current) setQr(null);
      return;
    }
    if (scanFeedback) return;
    void mintQr();
  }, [mintQr, scanFeedback, visible]);

  const applyScanStatus = useCallback((status: MemberScanStatus): boolean => {
    setOpenVisit(status.open_gym_visit);
    if (status.qr_status === 'CONSUMED' && status.outcome) {
      const feedback: ScanFeedback = {
        outcome: status.outcome,
        occurred_at: status.occurred_at,
        device_name: status.device_name,
        class_name: status.class_name,
        message: status.message ?? OUTCOME_TITLES[status.outcome],
      };
      scanFeedbackRef.current = feedback;
      setScanFeedback(feedback);
      setQr(null);
      setSecondsLeft(0);
      if (purpose === 'GROUP_CLASS') {
        reloadBookingsRef.current();
      }
      try {
        navigator.vibrate?.(120);
      } catch { /* ignore unsupported vibrate */ }
      return true;
    }
    return false;
  }, [purpose]);

  // Auto-refresh QR shortly before expiry ONLY while waiting to be scanned.
  useEffect(() => {
    if (!qr || !visible || scanFeedback) return;
    let refreshing = false;
    const tick = window.setInterval(() => {
      const rem = Math.max(0, Math.ceil((Date.parse(qr.expires_at) - Date.now()) / 1000));
      setSecondsLeft(rem);
      if (rem <= 2 && !qrLoading && !refreshing) {
        refreshing = true;
        void (async () => {
          try {
            if (activeJti) {
              const latest = await api<MemberScanStatus>(
                `/api/attendance/me/scan-status?jti=${encodeURIComponent(activeJti)}`,
                {},
                token,
              );
              if (applyScanStatus(latest)) return;
            }
          } catch { /* fall through to mint fresh QR */ }
          await mintQr();
        })();
      }
    }, 1000);
    return () => window.clearInterval(tick);
  }, [activeJti, applyScanStatus, mintQr, qr, qrLoading, scanFeedback, token, visible]);

  // Poll scan status while a dynamic QR is displayed; stop countdown & notify immediately once Kiosk scans it.
  useEffect(() => {
    if (!activeJti || !visible || scanFeedback) return;
    let cancelled = false;
    let inFlight = false;

    async function checkScan() {
      if (cancelled || inFlight || !activeJti) return;
      inFlight = true;
      try {
        const status = await api<MemberScanStatus>(
          `/api/attendance/me/scan-status?jti=${encodeURIComponent(activeJti)}`,
          {},
          token,
        );
        if (cancelled) return;
        applyScanStatus(status);
      } catch {
        // Ignore transient poll errors; next interval retries.
      } finally {
        inFlight = false;
      }
    }

    const timer = window.setInterval(() => void checkScan(), 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeJti, applyScanStatus, scanFeedback, token, visible]);

  function handlePurposeChange(next: 'GYM_ACCESS' | 'GROUP_CLASS') {
    scanFeedbackRef.current = null;
    setScanFeedback(null);
    setPurpose(next);
  }

  function handleClassChange(nextClassId: string) {
    scanFeedbackRef.current = null;
    setScanFeedback(null);
    setSelectedClassId(nextClassId);
  }

  function requestFreshQr() {
    scanFeedbackRef.current = null;
    setScanFeedback(null);
  }

  async function copyToken() {
    if (!qr) return;
    try {
      await navigator.clipboard.writeText(qr.qr_token);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Ignore clipboard failures.
    }
  }

  const pass = passReq.data;
  const isSuccessOutcome = scanFeedback && scanFeedback.outcome !== 'REJECTED';

  return <>
    <Heading
      title="Thẻ hội viên số"
      subtitle="Mã QR động tự làm mới mỗi 30 giây dùng cho Kiosk vào/ra phòng tập và điểm danh lớp."
      actions={<Link className="button secondary" to="/subscriptions"><Ticket size={16} aria-hidden="true" /> Gói của tôi</Link>}
    />
    {passReq.error && <Notice message={passReq.error} />}
    {!pass && !passReq.error && <Busy />}
    {pass && (
      <div className="profile-grid profile-workspace">
        <section className="panel profile-panel" aria-labelledby="pass-card-title">
          <header className="profile-panel-heading">
            <span className="item-icon"><ShieldCheck size={21} aria-hidden="true" /></span>
            <div>
              <h2 id="pass-card-title" style={{ margin: 0 }}>{pass.display_name}</h2>
              <small className="muted">{pass.member_code ?? 'Hội viên GymFlow'}</small>
            </div>
          </header>
          <div className="profile-badges">
            <Status status={pass.plan_status === 'NONE' ? 'EXPIRED' : pass.plan_status} />
            {pass.allows_gym && <span className="status success"><span />Quyền phòng tập</span>}
            {pass.allows_group_classes && <span className="status success"><span />Quyền lớp nhóm</span>}
            {openVisit && (
              <span className="status waiting">
                <span />Đang tập từ {formatTime(openVisit.checked_in_at)}
              </span>
            )}
          </div>
          <dl className="details" style={{ margin: 0 }}>
            <div><dt>Gói tập</dt><dd>{pass.plan_name ?? 'Chưa có gói hiệu lực'}</dd></div>
            {pass.starts_at && pass.ends_at && (
              <div><dt>Thời hạn</dt><dd>{formatDate(pass.starts_at)} – {formatDate(pass.ends_at)}</dd></div>
            )}
            <div>
              <dt>Trạng thái ra/vào</dt>
              <dd>
                {openVisit
                  ? `Đang trong phòng tập (check-in lúc ${formatTime(openVisit.checked_in_at)})`
                  : 'Chưa check-in hôm nay / đã check-out'}
              </dd>
            </div>
          </dl>
          {pass.plan_status === 'EXPIRED' && (
            <Notice message="Gói tập đã hết hạn. Bạn vẫn có thể dùng mã QR phòng tập để hoàn tất check-out nếu đang có phiên tập mở." />
          )}
          <div className="form-stack">
            <label>Mục đích mã QR
              <select value={purpose} onChange={e => handlePurposeChange(e.target.value as 'GYM_ACCESS' | 'GROUP_CLASS')}>
                <option value="GYM_ACCESS">Ra / Vào phòng tập (Gym Kiosk)</option>
                <option value="GROUP_CLASS">Điểm danh lớp nhóm (Class Kiosk)</option>
              </select>
            </label>
            {purpose === 'GROUP_CLASS' && (
              bookedClasses.length > 0 ? (
                <label>Chọn lớp đã đặt
                  <select value={effectiveClassId} onChange={e => handleClassChange(e.target.value)}>
                    {bookedClasses.map(item => (
                      <option key={item.id} value={item.class_id}>
                        {item.gym_class.name} · {formatDate(item.gym_class.starts_at)} {formatTime(item.gym_class.starts_at)}
                      </option>
                    ))}
                  </select>
                </label>
              ) : (
                <Notice message="Bạn chưa có lớp sắp tới nào ở trạng thái Đã đặt để tạo QR điểm danh lớp." />
              )
            )}
          </div>
        </section>

        <section className="panel profile-panel" aria-labelledby="pass-qr-title" style={{ justifyItems: 'center', textAlign: 'center' }}>
          <header className="profile-panel-heading" style={{ justifySelf: 'stretch' }}>
            <span className="item-icon"><QrCode size={21} aria-hidden="true" /></span>
            <h2 id="pass-qr-title">{purpose === 'GYM_ACCESS' ? 'QR Phòng tập' : 'QR Điểm danh lớp'}</h2>
          </header>
          {qrError && <Notice message={qrError} />}

          {scanFeedback ? (
            <div
              role="status"
              aria-live="assertive"
              style={{
                width: '100%',
                padding: '1.5rem 1.25rem',
                borderRadius: '16px',
                background: isSuccessOutcome ? '#e7f5ea' : '#fff4e5',
                border: `2px solid ${isSuccessOutcome ? '#26734d' : '#c67d18'}`,
                display: 'grid',
                justifyItems: 'center',
                gap: '0.65rem',
              }}
            >
              {isSuccessOutcome
                ? <CircleCheck size={48} color="#26734d" aria-hidden="true" />
                : <AlertCircle size={48} color="#c67d18" aria-hidden="true" />}
              <strong style={{ fontSize: '1.2rem', color: '#111b17' }}>
                {OUTCOME_TITLES[scanFeedback.outcome]}
              </strong>
              <p style={{ margin: 0, color: '#27362e' }}>{scanFeedback.message}</p>
              <div style={{ display: 'grid', gap: '0.25rem', fontSize: '0.9rem', color: '#475950' }}>
                {scanFeedback.occurred_at && (
                  <span style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: '0.35rem' }}>
                    <Clock size={14} aria-hidden="true" /> {formatTime(scanFeedback.occurred_at)} · {formatDate(scanFeedback.occurred_at)}
                  </span>
                )}
                {scanFeedback.device_name && <span>Thiết bị Kiosk: <strong>{scanFeedback.device_name}</strong></span>}
                {scanFeedback.class_name && <span>Lớp học: <strong>{scanFeedback.class_name}</strong></span>}
              </div>
              <div className="actions" style={{ justifyContent: 'center', marginTop: '0.5rem' }}>
                <button type="button" className="button primary" onClick={requestFreshQr}>
                  <RefreshCw size={15} aria-hidden="true" /> Tạo mã QR mới
                </button>
                <Link
                  className="button secondary"
                  to={scanFeedback.outcome === 'CLASS_ATTENDED' || scanFeedback.outcome === 'ALREADY_ATTENDED' ? '/history/bookings' : '/history'}
                >
                  <History size={15} aria-hidden="true" /> Xem lịch sử tập
                </Link>
              </div>
            </div>
          ) : qr ? (
            <>
              <div
                className="pass-qr-frame"
                aria-label="Mã QR hội viên động"
                dangerouslySetInnerHTML={{ __html: qr.qr_svg }}
              />
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap', justifyContent: 'center' }}>
                <span className={`status ${secondsLeft <= 5 ? 'waiting' : 'success'}`}>
                  <span />Hiệu lực còn {secondsLeft}s
                </span>
                <button type="button" className="button secondary small" disabled={qrLoading} onClick={() => void mintQr()}>
                  <RefreshCw size={14} aria-hidden="true" /> Làm mới
                </button>
                <button type="button" className="button secondary small" onClick={copyToken}>
                  {copied ? <><Check size={14} /> Đã sao chép</> : <><Copy size={14} /> Chép mã QR</>}
                </button>
              </div>
              <small className="muted">
                {purpose === 'GYM_ACCESS'
                  ? (openVisit
                    ? 'Đưa mã QR vào Kiosk để Check-out. Màn hình sẽ tự báo ngay khi quét xong.'
                    : 'Đưa mã QR vào Kiosk để Check-in. Màn hình sẽ tự báo ngay khi quét xong.')
                  : 'Đưa mã QR vào Kiosk lớp học. Màn hình sẽ tự báo ngay khi điểm danh xong.'}
              </small>
            </>
          ) : (
            <div style={{ padding: '2rem 0' }}>
              {qrLoading ? <Busy /> : <p className="muted"><CalendarDays size={20} aria-hidden="true" /> Chọn chế độ hợp lệ để hiển thị mã QR.</p>}
            </div>
          )}
        </section>
      </div>
    )}
  </>;
}
