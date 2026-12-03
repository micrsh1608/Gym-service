import { Camera, CameraOff, Check, CircleCheck, CircleX, Copy, KeyRound, Monitor, Plus, QrCode, RefreshCw, ShieldOff, WifiOff } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { api, errorText, formatDate, formatTime, type GymClass, type Page } from './api';
import { Brand, Busy, Empty, Heading, Notice, Status, useRequest } from './components';
import { useSession } from './session';

type KioskAccessMode = 'ENTRY' | 'EXIT' | 'BIDIRECTIONAL';

function accessModeLabel(mode?: KioskAccessMode | null) {
  if (mode === 'ENTRY') return 'Cổng VÀO (chỉ Check-in)';
  if (mode === 'EXIT') return 'Cổng RA (chỉ Check-out)';
  if (mode === 'BIDIRECTIONAL') return 'Hai chiều (Vào / Ra)';
  return 'Hai chiều (mặc định)';
}

interface KioskDevice {
  id: string;
  name: string;
  scope: 'GYM' | 'CLASS';
  access_mode?: KioskAccessMode | null;
  assigned_class_id: string | null;
  assigned_class_name: string | null;
  status: 'PENDING' | 'ACTIVE' | 'REVOKED';
  activated_at: string | null;
  last_seen_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

interface KioskActivationIssue {
  device_id: string;
  activation_code: string;
  expires_at: string;
}

interface KioskMe {
  device_id: string;
  name: string;
  scope: 'GYM' | 'CLASS';
  access_mode?: KioskAccessMode | null;
  assigned_class_id: string | null;
  assigned_class_name: string | null;
  status: 'PENDING' | 'ACTIVE' | 'REVOKED';
}

interface KioskScanResult {
  outcome: 'CHECKED_IN' | 'CHECKED_OUT' | 'CLASS_ATTENDED' | 'ALREADY_ATTENDED';
  occurred_at: string;
  correlation_id: string;
  message: string;
}

export function KioskDevicesPage() {
  const { session } = useSession();
  const token = session!.access_token;
  const [creating, setCreating] = useState(false);
  const [scope, setScope] = useState<'GYM' | 'CLASS'>('GYM');
  const [accessMode, setAccessMode] = useState<KioskAccessMode>('BIDIRECTIONAL');
  const [working, setWorking] = useState(false);
  const [notice, setNotice] = useState({ message: '', good: false });
  const [issuedCode, setIssuedCode] = useState<KioskActivationIssue | null>(null);
  const [copiedCode, setCopiedCode] = useState(false);

  const loadDevices = useCallback(() => api<KioskDevice[]>('/api/kiosk/devices', {}, token), [token]);
  const loadClasses = useCallback(async () => {
    const page = await api<Page<GymClass>>('/api/classes?limit=100', {}, token);
    return page.items;
  }, [token]);
  const devicesReq = useRequest(loadDevices);
  const classesReq = useRequest(loadClasses);
  const classes = classesReq.data ?? [];

  async function createDevice(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const name = String(fields.get('name') ?? '').trim();
    const assigned = String(fields.get('assigned_class_id') ?? '').trim() || null;
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      await api('/api/kiosk/devices', {
        method: 'POST',
        body: JSON.stringify({
          name,
          scope,
          access_mode: scope === 'GYM' ? accessMode : null,
          assigned_class_id: scope === 'CLASS' ? assigned : null,
        }),
      }, token);
      setCreating(false);
      setNotice({ message: `Đã tạo thiết bị Kiosk "${name}". Hãy tạo mã kích hoạt dùng một lần để ghép thiết bị.`, good: true });
      devicesReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setWorking(false);
    }
  }

  async function updateAccessMode(deviceId: string, nextMode: KioskAccessMode) {
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/kiosk/devices/${deviceId}`, {
        method: 'PATCH',
        body: JSON.stringify({ access_mode: nextMode }),
      }, token);
      setNotice({ message: `Đã chuyển chiều cổng Kiosk sang ${accessModeLabel(nextMode)}.`, good: true });
      devicesReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setWorking(false);
    }
  }

  async function issueCode(deviceId: string) {
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      const issued = await api<KioskActivationIssue>(`/api/kiosk/devices/${deviceId}/activation`, { method: 'POST' }, token);
      setIssuedCode(issued);
      setCopiedCode(false);
      setNotice({ message: 'Đã tạo mã kích hoạt ngắn hạn (15 phút, dùng một lần).', good: true });
      devicesReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setWorking(false);
    }
  }

  async function assignClass(deviceId: string, classId: string) {
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/kiosk/devices/${deviceId}`, {
        method: 'PATCH',
        body: JSON.stringify({ assigned_class_id: classId || null }),
      }, token);
      setNotice({ message: 'Đã cập nhật lớp gán cho thiết bị Kiosk.', good: true });
      devicesReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setWorking(false);
    }
  }

  async function revoke(device: KioskDevice) {
    if (!window.confirm(`Thu hồi phiên hoạt động của Kiosk "${device.name}" ngay lập tức?`)) return;
    setWorking(true);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/kiosk/devices/${device.id}/revoke`, { method: 'POST' }, token);
      setNotice({ message: `Đã thu hồi thiết bị "${device.name}".`, good: true });
      devicesReq.reload();
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setWorking(false);
    }
  }

  return <>
    <Heading
      title="Thiết bị Kiosk"
      subtitle="Duyệt, cấp mã kích hoạt, gán lớp và thu hồi thiết bị Kiosk quét QR phòng tập / lớp học."
      actions={
        <div className="actions">
          <Link className="button secondary" to="/kiosk/gym" target="_blank">Mở Kiosk Phòng tập</Link>
          <Link className="button secondary" to="/kiosk/class" target="_blank">Mở Kiosk Lớp</Link>
          <button className="button primary" onClick={() => setCreating(c => !c)}><Plus size={17} /> Thêm thiết bị</button>
        </div>
      }
    />
    {notice.message && <Notice {...notice} />}
    {issuedCode && (
      <section className="panel form-panel" aria-live="polite">
        <h2>Mã kích hoạt Kiosk (chỉ hiển thị một lần)</h2>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', flexWrap: 'wrap' }}>
          <code style={{ fontSize: '1.35rem', fontWeight: 800, letterSpacing: '0.06em' }}>{issuedCode.activation_code}</code>
          <button
            type="button"
            className="button primary small"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(issuedCode.activation_code);
                setCopiedCode(true);
              } catch { /* ignore */ }
            }}
          >
            {copiedCode ? <><Check size={14} /> Đã chép</> : <><Copy size={14} /> Sao chép mã</>}
          </button>
          <button type="button" className="button secondary small" onClick={() => setIssuedCode(null)}>Đóng</button>
        </div>
        <small className="muted">Hết hạn lúc {formatTime(issuedCode.expires_at)} ({formatDate(issuedCode.expires_at)}). Nhập tại màn hình /kiosk/gym hoặc /kiosk/class.</small>
      </section>
    )}
    {creating && (
      <section className="panel form-panel">
        <h2>Đăng ký thiết bị Kiosk mới</h2>
        <form className="form-stack" onSubmit={createDevice}>
          <div className="form-columns">
            <label>Tên thiết bị<input name="name" placeholder="VD: Cổng chính tầng 1 / Studio A" maxLength={120} required /></label>
            <label>Chế độ Kiosk
              <select value={scope} onChange={e => setScope(e.target.value as 'GYM' | 'CLASS')}>
                <option value="GYM">Ra / Vào phòng tập (GYM)</option>
                <option value="CLASS">Điểm danh lớp học (CLASS)</option>
              </select>
            </label>
          </div>
          {scope === 'GYM' && (
            <label>Chiều kiểm soát cổng (Smart Kiosk)
              <select value={accessMode} onChange={e => setAccessMode(e.target.value as KioskAccessMode)}>
                <option value="BIDIRECTIONAL">Hai chiều — tự nhận diện Vào/Ra (BIDIRECTIONAL)</option>
                <option value="ENTRY">Cổng VÀO — chỉ cho phép Check-in (ENTRY)</option>
                <option value="EXIT">Cổng RA — chỉ cho phép Check-out (EXIT)</option>
              </select>
            </label>
          )}
          {scope === 'CLASS' && (
            <label>Gán lớp học (có thể đổi sau)
              <select name="assigned_class_id" defaultValue="">
                <option value="">Chưa gán lớp</option>
                {classes.map(c => (
                  <option key={c.id} value={c.id}>{c.name} · {formatDate(c.starts_at)} {formatTime(c.starts_at)}</option>
                ))}
              </select>
            </label>
          )}
          <div className="actions">
            <button className="button primary" disabled={working}>Tạo thiết bị</button>
            <button type="button" className="button secondary" onClick={() => setCreating(false)}>Hủy</button>
          </div>
        </form>
      </section>
    )}
    {devicesReq.error && <Notice message={devicesReq.error} />}
    {!devicesReq.data && !devicesReq.error && <Busy />}
    {devicesReq.data && (devicesReq.data.length ? (
      <section className="panel operations-card">
        <ul className="operations-list">
          {devicesReq.data.map(dev => (
            <li key={dev.id} style={{ flexWrap: 'wrap', gap: '0.75rem' }}>
              <div>
                <strong><Monitor size={15} aria-hidden="true" /> {dev.name}</strong>
                <small>
                  Loại: {dev.scope === 'GYM' ? `Phòng tập (GYM) · ${accessModeLabel(dev.access_mode)}` : 'Lớp học (CLASS)'}
                  {dev.assigned_class_name ? ` · Lớp: ${dev.assigned_class_name}` : ''}
                  {dev.last_seen_at ? ` · Quét gần nhất: ${formatTime(dev.last_seen_at)}` : ''}
                </small>
              </div>
              <div className="roster-actions" style={{ flexWrap: 'wrap' }}>
                <Status status={dev.status === 'ACTIVE' ? 'ACTIVE' : dev.status === 'REVOKED' ? 'CANCELLED' : 'PENDING'} />
                {dev.scope === 'GYM' && (
                  <select
                    aria-label={`Chiều cổng cho ${dev.name}`}
                    value={dev.access_mode ?? 'BIDIRECTIONAL'}
                    disabled={working || dev.status === 'REVOKED'}
                    onChange={e => void updateAccessMode(dev.id, e.target.value as KioskAccessMode)}
                  >
                    <option value="BIDIRECTIONAL">Hai chiều (Vào/Ra)</option>
                    <option value="ENTRY">Chỉ cổng VÀO</option>
                    <option value="EXIT">Chỉ cổng RA</option>
                  </select>
                )}
                {dev.scope === 'CLASS' && (
                  <select
                    aria-label={`Gán lớp cho ${dev.name}`}
                    value={dev.assigned_class_id ?? ''}
                    disabled={working}
                    onChange={e => void assignClass(dev.id, e.target.value)}
                  >
                    <option value="">Chưa gán lớp</option>
                    {classes.map(c => (
                      <option key={c.id} value={c.id}>{c.name} ({formatTime(c.starts_at)})</option>
                    ))}
                  </select>
                )}
                <button type="button" className="button secondary small" disabled={working} onClick={() => void issueCode(dev.id)}>
                  <KeyRound size={14} aria-hidden="true" /> Mã kích hoạt
                </button>
                {dev.status !== 'REVOKED' && (
                  <button type="button" className="button link-danger small" disabled={working} onClick={() => void revoke(dev)}>
                    <ShieldOff size={14} aria-hidden="true" /> Thu hồi
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>
    ) : <Empty>Chưa có thiết bị Kiosk nào.</Empty>)}
  </>;
}

export function KioskTerminalPage({ mode }: { mode: 'GYM' | 'CLASS' }) {
  const [device, setDevice] = useState<KioskMe | null>(null);
  const [checking, setChecking] = useState(true);
  const [activationCode, setActivationCode] = useState('');
  const [qrInput, setQrInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [online, setOnline] = useState(() => navigator.onLine);
  const [result, setResult] = useState<{ ok: boolean; title: string; detail: string; time?: string } | null>(null);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraNotice, setCameraNotice] = useState('');
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const scannerTimerRef = useRef<number | null>(null);
  const detectingRef = useRef(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const clearTimerRef = useRef<number | null>(null);

  const loadMe = useCallback(async () => {
    setChecking(true);
    try {
      const me = await api<KioskMe>('/api/kiosk/me');
      setDevice(me);
    } catch {
      setDevice(null);
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void loadMe();
    const goOnline = () => setOnline(true);
    const goOffline = () => setOnline(false);
    window.addEventListener('online', goOnline);
    window.addEventListener('offline', goOffline);
    return () => {
      window.removeEventListener('online', goOnline);
      window.removeEventListener('offline', goOffline);
    };
  }, [loadMe]);

  const stopCamera = useCallback(() => {
    if (scannerTimerRef.current) {
      window.clearInterval(scannerTimerRef.current);
      scannerTimerRef.current = null;
    }
    detectingRef.current = false;
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setCameraActive(false);
  }, []);

  useEffect(() => () => stopCamera(), [stopCamera]);

  useEffect(() => {
    if (!cameraActive || !videoRef.current || !streamRef.current) return;
    const video = videoRef.current;
    video.srcObject = streamRef.current;
    void video.play().catch(() => { /* iOS autoplay fallback */ });
  }, [cameraActive]);

  const showTimedResult = useCallback((next: { ok: boolean; title: string; detail: string; time?: string }) => {
    setResult(next);
    if (clearTimerRef.current) window.clearTimeout(clearTimerRef.current);
    clearTimerRef.current = window.setTimeout(() => setResult(null), 5000);
  }, []);

  const submitQr = useCallback(async (rawQr: string) => {
    const trimmed = rawQr.trim();
    if (!trimmed || busy) return;
    if (!navigator.onLine) {
      showTimedResult({ ok: false, title: 'Mất kết nối mạng', detail: 'Kiosk không thể xác nhận khi ngoại tuyến.' });
      return;
    }
    setBusy(true);
    const idempotencyKey = crypto.randomUUID();
    const endpoint = mode === 'GYM' ? '/api/kiosk/gym/scan' : '/api/kiosk/class/scan';
    try {
      const scan = await api<KioskScanResult>(endpoint, {
        method: 'POST',
        headers: { 'Idempotency-Key': idempotencyKey },
        body: JSON.stringify({ qr_token: trimmed }),
      });
      const titles: Record<KioskScanResult['outcome'], string> = {
        CHECKED_IN: 'CHECK-IN THÀNH CÔNG',
        CHECKED_OUT: 'CHECK-OUT THÀNH CÔNG',
        CLASS_ATTENDED: 'ĐIỂM DANH LỚP THÀNH CÔNG',
        ALREADY_ATTENDED: 'ĐÃ ĐIỂM DANH TRƯỚC ĐÓ',
      };
      showTimedResult({
        ok: true,
        title: titles[scan.outcome],
        detail: scan.message,
        time: `${formatTime(scan.occurred_at)} · ${formatDate(scan.occurred_at)}`,
      });
    } catch (reason) {
      showTimedResult({
        ok: false,
        title: 'KHÔNG THỂ GHI NHẬN',
        detail: errorText(reason),
      });
    } finally {
      setQrInput('');
      setBusy(false);
      inputRef.current?.focus();
    }
  }, [busy, mode, showTimedResult]);

  async function startCamera() {
    setCameraNotice('');
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      setCameraNotice('Camera cần ngữ cảnh bảo mật HTTPS (hoặc localhost). Bạn vẫn có thể dùng đầu đọc QR USB hoặc dán mã bên dưới.');
      return;
    }
    try {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' } },
          audio: false,
        });
      } catch {
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }
      streamRef.current = stream;
      detectingRef.current = false;
      setCameraActive(true);

      const Detector = (window as unknown as {
        BarcodeDetector?: {
          new (opts: { formats: string[] }): { detect: (el: HTMLVideoElement) => Promise<Array<{ rawValue: string }>> };
          getSupportedFormats?: () => Promise<string[]>;
        };
      }).BarcodeDetector;
      let canUseNative = false;
      if (Detector) {
        try {
          const formats = Detector.getSupportedFormats ? await Detector.getSupportedFormats() : ['qr_code'];
          canUseNative = formats.includes('qr_code');
        } catch {
          canUseNative = false;
        }
      }

      if (streamRef.current !== stream) return;

      if (Detector && canUseNative) {
        const detector = new Detector({ formats: ['qr_code'] });
        scannerTimerRef.current = window.setInterval(async () => {
          if (detectingRef.current || !videoRef.current || videoRef.current.readyState < 2) return;
          detectingRef.current = true;
          try {
            const codes = await detector.detect(videoRef.current);
            if (codes[0]?.rawValue) {
              stopCamera();
              void submitQr(codes[0].rawValue);
            }
          } catch { /* ignore frame error */ }
          finally {
            detectingRef.current = false;
          }
        }, 300);
      } else {
        const { default: jsQR } = await import('jsqr');
        if (streamRef.current !== stream) return;
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d', { willReadFrequently: true });
        if (!ctx) {
          setCameraNotice('Không thể khởi tạo bộ giải mã QR trên trình duyệt này. Hãy dùng đầu đọc QR USB hoặc dán mã bên dưới.');
          return;
        }
        scannerTimerRef.current = window.setInterval(() => {
          const video = videoRef.current;
          if (detectingRef.current || !video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
          detectingRef.current = true;
          try {
            const maxDim = 720;
            const scale = Math.min(1, maxDim / Math.max(video.videoWidth, video.videoHeight));
            const width = Math.max(1, Math.round(video.videoWidth * scale));
            const height = Math.max(1, Math.round(video.videoHeight * scale));
            if (canvas.width !== width || canvas.height !== height) {
              canvas.width = width;
              canvas.height = height;
            }
            ctx.drawImage(video, 0, 0, width, height);
            const imageData = ctx.getImageData(0, 0, width, height);
            const decoded = jsQR(imageData.data, width, height, { inversionAttempts: 'attemptBoth' });
            if (decoded?.data) {
              stopCamera();
              void submitQr(decoded.data);
            }
          } catch { /* ignore frame error */ }
          finally {
            detectingRef.current = false;
          }
        }, 250);
      }
    } catch {
      setCameraNotice('Quyền truy cập camera bị từ chối hoặc thiết bị chưa cấp quyền camera cho trình duyệt. Hãy bật quyền Camera rồi thử lại.');
    }
  }

  async function activate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setResult(null);
    try {
      const activated = await api<KioskMe>('/api/kiosk/activate', {
        method: 'POST',
        body: JSON.stringify({ activation_code: activationCode.trim() }),
      });
      setDevice(activated);
      setActivationCode('');
    } catch (reason) {
      setResult({ ok: false, title: 'Kích hoạt thất bại', detail: errorText(reason) });
    } finally {
      setBusy(false);
    }
  }

  const wrongScope = device && device.scope !== mode;
  return (
    <div style={{ minHeight: '100svh', background: '#111b17', color: '#f6f7f2', display: 'grid', placeItems: 'center', padding: '1.5rem' }}>
      <main style={{ width: 'min(100%, 540px)', display: 'grid', gap: '1.25rem' }}>
        <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem' }}>
          <Brand />
          <span className={`status ${online ? 'success' : 'error'}`}>
            <span />{online ? (mode === 'GYM' ? 'Kiosk Phòng tập' : 'Kiosk Điểm danh lớp') : 'Ngoại tuyến'}
          </span>
        </header>

        {!online && (
          <div className="panel" style={{ color: '#16211b' }}>
            <Notice message="Thiết bị đang ngoại tuyến. Không thể quét hoặc xác nhận lượt tập khi không có kết nối máy chủ." />
          </div>
        )}

        {checking ? (
          <section className="panel" style={{ color: '#16211b' }}><Busy /></section>
        ) : !device ? (
          <section className="panel form-panel" style={{ color: '#16211b' }}>
            <h1>Kích hoạt thiết bị Kiosk</h1>
            <p className="muted">Nhập mã kích hoạt dùng một lần do Quản trị viên cấp trong mục Thiết bị Kiosk.</p>
            {result && <Notice message={result.detail} good={result.ok} />}
            <form className="form-stack" onSubmit={activate}>
              <label>Mã kích hoạt
                <input value={activationCode} onChange={e => setActivationCode(e.target.value)} placeholder="KIO-XXXXXXXX" required />
              </label>
              <button className="button primary" disabled={busy || !online}>{busy ? 'Đang kích hoạt…' : 'Kích hoạt thiết bị'}</button>
            </form>
          </section>
        ) : wrongScope ? (
          <section className="panel form-panel" style={{ color: '#16211b' }}>
            <h1>Sai chế độ Kiosk</h1>
            <p className="muted">Thiết bị <strong>{device.name}</strong> được cấp quyền cho chế độ <strong>{device.scope}</strong>.</p>
            <Link className="button primary" to={device.scope === 'GYM' ? '/kiosk/gym' : '/kiosk/class'}>
              Chuyển sang màn Kiosk {device.scope === 'GYM' ? 'Phòng tập' : 'Lớp học'}
            </Link>
          </section>
        ) : (
          <section className="panel form-panel" style={{ color: '#16211b', display: 'grid', gap: '1rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem' }}>
              <div>
                <h1 style={{ margin: 0, fontSize: '1.4rem' }}>{device.name}</h1>
                <p className="muted" style={{ margin: '0.25rem 0 0' }}>
                  {mode === 'GYM'
                    ? device.access_mode === 'ENTRY'
                      ? 'Đưa mã QR Thẻ hội viên vào đầu đọc hoặc camera để Check-in vào phòng tập.'
                      : device.access_mode === 'EXIT'
                        ? 'Đưa mã QR Thẻ hội viên vào đầu đọc hoặc camera để Check-out rời phòng tập.'
                        : 'Đưa mã QR Thẻ hội viên vào đầu đọc hoặc camera để Check-in / Check-out.'
                    : device.assigned_class_name
                      ? `Đang điểm danh lớp: ${device.assigned_class_name}`
                      : 'Chưa được gán lớp học — liên hệ Quản trị viên.'}
                </p>
              </div>
              <button type="button" className="button secondary small" onClick={() => void loadMe()} aria-label="Làm mới thông tin Kiosk">
                <RefreshCw size={15} />
              </button>
            </div>

            {mode === 'GYM' && (
              <div
                style={{
                  padding: '0.75rem 1rem',
                  borderRadius: '12px',
                  fontWeight: 700,
                  textAlign: 'center',
                  letterSpacing: '0.02em',
                  background: device.access_mode === 'ENTRY' ? '#e7f5ea' : device.access_mode === 'EXIT' ? '#fff4e5' : '#eef2f6',
                  color: device.access_mode === 'ENTRY' ? '#14532d' : device.access_mode === 'EXIT' ? '#9a3412' : '#1e293b',
                  border: `1.5px solid ${device.access_mode === 'ENTRY' ? '#26734d' : device.access_mode === 'EXIT' ? '#d97706' : '#64748b'}`,
                }}
              >
                {device.access_mode === 'ENTRY'
                  ? 'CỔNG VÀO · CHỈ CHECK-IN'
                  : device.access_mode === 'EXIT'
                    ? 'CỔNG RA · CHỈ CHECK-OUT'
                    : 'CỔNG HAI CHIỀU · CHECK-IN / CHECK-OUT'}
              </div>
            )}

            {result && (
              <div
                role="status"
                aria-live="assertive"
                style={{
                  padding: '1.1rem',
                  borderRadius: '14px',
                  background: result.ok ? '#e7f5ea' : '#fdecec',
                  border: `2px solid ${result.ok ? '#26734d' : '#c62828'}`,
                  display: 'grid',
                  gap: '0.35rem',
                }}
              >
                <strong style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', fontSize: '1.05rem' }}>
                  {result.ok ? <CircleCheck size={22} /> : <CircleX size={22} />} {result.title}
                </strong>
                <span>{result.detail}</span>
                {result.time && <small className="muted">{result.time}</small>}
              </div>
            )}

            {cameraNotice && <Notice message={cameraNotice} />}
            {cameraActive && (
              <div style={{ borderRadius: '12px', overflow: 'hidden', background: '#000' }}>
                <video ref={videoRef} autoPlay playsInline muted style={{ width: '100%', maxHeight: '260px', objectFit: 'cover' }} />
              </div>
            )}

            <div className="actions">
              {!cameraActive ? (
                <button type="button" className="button secondary" disabled={!online || busy} onClick={() => void startCamera()}>
                  <Camera size={17} aria-hidden="true" /> Bật camera quét QR
                </button>
              ) : (
                <button type="button" className="button secondary" onClick={stopCamera}>
                  <CameraOff size={17} aria-hidden="true" /> Tắt camera
                </button>
              )}
            </div>

            <form
              className="form-stack"
              onSubmit={event => {
                event.preventDefault();
                void submitQr(qrInput);
              }}
            >
              <label>
                Đầu đọc QR USB / Nhập mã QR
                <input
                  ref={inputRef}
                  value={qrInput}
                  onChange={e => setQrInput(e.target.value)}
                  placeholder="Quét mã bằng đầu đọc USB hoặc dán chuỗi QR…"
                  autoComplete="off"
                  disabled={!online || busy}
                  autoFocus
                />
              </label>
              <button className="button primary" disabled={!online || busy || !qrInput.trim()}>
                {!online ? <><WifiOff size={16} /> Ngoại tuyến</> : busy ? 'Đang xác minh…' : <><QrCode size={17} /> Xác nhận mã QR</>}
              </button>
            </form>
            {mode === 'GYM' && (
              <p className="muted" style={{ margin: 0, fontSize: '0.82rem' }}>
                Lưu ý an toàn thoát hiểm: Kiosk chỉ ghi nhận lượt ra/vào phần mềm và không khóa cửa vật lý khi mất mạng hoặc lỗi hệ thống. Nếu gặp trục trặc khi rời phòng tập, vui lòng báo quầy lễ tân để hỗ trợ đóng phiên thủ công.
              </p>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
