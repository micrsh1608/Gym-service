import { ArrowLeft, ArrowRight, Eye, EyeOff, ImagePlus, KeyRound, LockKeyhole, LogOut, Mail, MonitorSmartphone, Plus, Search, ShieldCheck, UserRound } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  api,
  apiBlob,
  apiWithStatus,
  ApiError,
  errorText,
  formatDate,
  formatMoney,
  formatTime,
  localDate,
  type Attendance,
  type AuthSessionItem,
  type GoogleChallenge,
  type MemberStrikes,
  type Page,
  type Payment,
  type Purchase,
  type Session,
  type User,
} from './api';
import { providerName } from './commerce';
import { Brand, Busy, Empty, Heading, Notice, Pagination, Status, useRequest } from './components';
import { useSession } from './session';
import './people.css';

declare global {
  interface Window {
    google?: {
      accounts?: {
        id?: {
          initialize: (options: {
            client_id: string;
            nonce?: string;
            callback: (response: { credential?: string }) => void;
            ux_mode?: 'popup' | 'redirect';
            auto_select?: boolean;
          }) => void;
          renderButton: (parent: HTMLElement, options: Record<string, unknown>) => void;
        };
      };
    };
  }
}

const GOOGLE_CLIENT_ID = (import.meta.env.VITE_GOOGLE_CLIENT_ID ?? '').trim();

let gisScriptPromise: Promise<void> | null = null;
function loadGisScript(): Promise<void> {
  if (typeof window === 'undefined') return Promise.reject(new Error('No window'));
  if (window.google?.accounts?.id) return Promise.resolve();
  if (gisScriptPromise) return gisScriptPromise;
  gisScriptPromise = new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>('script[src="https://accounts.google.com/gsi/client"]');
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener('error', () => reject(new Error('Không thể tải Google Identity Services.')), { once: true });
      return;
    }
    const script = document.createElement('script');
    script.src = 'https://accounts.google.com/gsi/client';
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = () => {
      gisScriptPromise = null;
      reject(new Error('Không thể tải Google Identity Services.'));
    };
    document.head.appendChild(script);
  });
  return gisScriptPromise;
}

function GoogleSignInButton({
  onCredential,
  onError,
  buttonText = 'signin_with',
}: {
  onCredential: (credential: string) => Promise<void>;
  onError: (message: string) => void;
  buttonText?: 'signin_with' | 'continue_with';
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(Boolean(GOOGLE_CLIENT_ID));
  const [reloadKey, setReloadKey] = useState(0);
  const onCredentialRef = useRef(onCredential);
  const onErrorRef = useRef(onError);
  onCredentialRef.current = onCredential;
  onErrorRef.current = onError;

  useEffect(() => {
    if (!GOOGLE_CLIENT_ID || !containerRef.current) return;
    let active = true;
    setLoading(true);
    Promise.all([
      loadGisScript(),
      api<GoogleChallenge>('/api/auth/google/challenge', { method: 'POST' }),
    ]).then(([, challenge]) => {
      if (!active || !containerRef.current || !window.google?.accounts?.id) return;
      containerRef.current.innerHTML = '';
      window.google.accounts.id.initialize({
        client_id: challenge.client_id || GOOGLE_CLIENT_ID,
        nonce: challenge.nonce,
        ux_mode: 'popup',
        auto_select: false,
        callback: async (response) => {
          if (!response.credential) {
            onErrorRef.current('Không nhận được mã xác thực từ Google.');
            return;
          }
          try {
            await onCredentialRef.current(response.credential);
          } finally {
            // Nonce is single-use: issue a fresh challenge if user stays on this screen.
            if (active) setReloadKey(k => k + 1);
          }
        },
      });
      window.google.accounts.id.renderButton(containerRef.current, {
        theme: 'outline',
        size: 'large',
        width: 340,
        text: buttonText,
        locale: 'vi',
      });
      setLoading(false);
    }).catch(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [buttonText, reloadKey]);

  if (!GOOGLE_CLIENT_ID) return null;
  return (
    <div className="google-auth-box">
      <div className="auth-divider"><span>hoặc</span></div>
      <div ref={containerRef} className="google-btn-slot" />
      {loading && <small className="muted">Đang chuẩn bị nút Google…</small>}
    </div>
  );
}

export function AuthPage({ register = false }: { register?: boolean }) {
  const { session, ready, setSession } = useSession();
  const [visible, setVisible] = useState(false);
  const [policyAccepted, setPolicyAccepted] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [pendingVerifyEmail, setPendingVerifyEmail] = useState<string | null>(null);
  const [unverifiedEmail, setUnverifiedEmail] = useState<string | null>(null);
  const [resendNotice, setResendNotice] = useState('');
  const [resending, setResending] = useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const target = location.state?.from ?? '/';

  if (!ready) return <div className="auth-layout club-auth"><main className="auth-main"><Busy /></main><div className="auth-visual" aria-hidden="true" /></div>;
  if (session) return <Navigate to={session.user.must_change_password ? '/change-password' : target} replace />;

  async function resendEmail(email: string) {
    setResending(true);
    setResendNotice('');
    setError('');
    try {
      const res = await api<{ message: string }>('/api/auth/email/resend', {
        method: 'POST',
        body: JSON.stringify({ email }),
      });
      setResendNotice(res.message);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setResending(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const email = String(fields.get('email') ?? '').trim();
    const credentials = { email, password: fields.get('password') };
    if (register && !policyAccepted) {
      setError('Vui lòng xác nhận bạn đã đọc và đồng ý với Điều khoản & Chính sách hội viên trước khi đăng ký.');
      return;
    }
    setSubmitting(true);
    setError('');
    setResendNotice('');
    setUnverifiedEmail(null);
    try {
      if (register) {
        await api<User>('/api/auth/register', {
          method: 'POST',
          body: JSON.stringify({
            ...credentials,
            display_name: fields.get('display_name'),
            accepted_policy_version: '2026.11.v1',
          }),
        });
        setPendingVerifyEmail(email.toLowerCase());
        return;
      }
      const loggedIn = await api<Session>('/api/auth/login', { method: 'POST', body: JSON.stringify(credentials) });
      setSession(loggedIn);
      navigate(loggedIn.user.must_change_password ? '/change-password' : target, { replace: true });
    } catch (reason) {
      if (reason instanceof ApiError && reason.code === 'EMAIL_NOT_VERIFIED') {
        setUnverifiedEmail(email.toLowerCase());
      }
      setError(errorText(reason));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleGoogleCredential(credential: string) {
    setSubmitting(true);
    setError('');
    setResendNotice('');
    try {
      const { status, data } = await apiWithStatus<Session | { status: string; email?: string; message?: string }>(
        '/api/auth/google',
        { method: 'POST', body: JSON.stringify({ credential }) },
      );
      if (status === 202 && 'status' in data && data.status === 'EMAIL_VERIFICATION_REQUIRED') {
        setPendingVerifyEmail(data.email ?? '');
        return;
      }
      const loggedIn = data as Session;
      setSession(loggedIn);
      navigate(loggedIn.user.must_change_password ? '/change-password' : target, { replace: true });
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setSubmitting(false);
    }
  }

  if (pendingVerifyEmail !== null) {
    return (
      <div className="auth-layout club-auth">
        <main className="auth-main">
          <header className="auth-brand"><Brand /></header>
          <section className="auth-form-wrap" aria-labelledby="verify-inbox-title">
            <h1 id="verify-inbox-title">Kiểm tra hộp thư</h1>
            <p className="muted">
              GymFlow đã gửi liên kết xác minh tới <strong>{pendingVerifyEmail || 'email của bạn'}</strong>.
              Hãy mở liên kết trong email và xác nhận để kích hoạt đăng nhập.
            </p>
            {resendNotice && <Notice message={resendNotice} good />}
            {error && <Notice message={error} />}
            <div className="form-stack">
              {pendingVerifyEmail && (
                <button
                  type="button"
                  className="button secondary auth-submit"
                  aria-busy={resending}
                  disabled={resending}
                  onClick={() => resendEmail(pendingVerifyEmail)}
                >
                  {resending ? 'Đang gửi lại…' : 'Gửi lại email xác minh'}
                </button>
              )}
              <Link className="button primary auth-submit" to="/login" onClick={() => setPendingVerifyEmail(null)}>
                Về trang đăng nhập
              </Link>
            </div>
          </section>
        </main>
        <div className="auth-visual" aria-hidden="true" />
      </div>
    );
  }

  return (
    <div className="auth-layout club-auth">
      <main className="auth-main">
        <header className="auth-brand"><Brand /></header>
        <section className="auth-form-wrap" key={String(register)} aria-labelledby="auth-title">
          <h1 id="auth-title">{register ? 'Tạo tài khoản' : 'Chào mừng trở lại'}</h1>
          <p className="muted">{register ? 'Tạo tài khoản hội viên và xác minh email để bắt đầu.' : 'Xem lịch lớp, thẻ hội viên, gói tập và lịch sử tập luyện của bạn.'}</p>
          {location.state?.passwordChanged && <Notice message="Đã cập nhật mật khẩu. Vui lòng đăng nhập lại." good />}
          {location.state?.emailVerified && <Notice message="Email đã được xác minh. Bạn có thể đăng nhập ngay." good />}
          {resendNotice && <Notice message={resendNotice} good />}
          {error && <Notice message={error} />}
          {unverifiedEmail && (
            <div style={{ marginTop: '0.75rem' }}>
              <button type="button" className="button secondary small" disabled={resending} onClick={() => resendEmail(unverifiedEmail)}>
                {resending ? 'Đang gửi lại…' : 'Gửi lại email xác minh'}
              </button>
            </div>
          )}
          <form className="form-stack" onSubmit={submit}>
            {register && (
              <label htmlFor="auth-name">Họ và tên
                <span className="auth-field">
                  <UserRound size={18} aria-hidden="true" />
                  <input id="auth-name" name="display_name" autoComplete="name" placeholder="Nguyễn Minh Anh" maxLength={120} required />
                </span>
              </label>
            )}
            <label htmlFor="auth-email">Email
              <span className="auth-field">
                <Mail size={18} aria-hidden="true" />
                <input id="auth-email" name="email" type="email" autoComplete="email" placeholder="ban@example.com" required />
              </span>
            </label>
            <div className="auth-password-field">
              <div className="auth-label-row">
                <label htmlFor="auth-password">Mật khẩu</label>
                {!register && <Link className="text-link small-link" to="/forgot-password">Quên mật khẩu?</Link>}
              </div>
              <span className="auth-field password">
                <LockKeyhole size={18} aria-hidden="true" />
                <input id="auth-password" name="password" type={visible ? 'text' : 'password'} autoComplete={register ? 'new-password' : 'current-password'} minLength={register ? 8 : undefined} placeholder={register ? 'Tạo mật khẩu' : 'Nhập mật khẩu'} aria-describedby={register ? 'auth-password-hint' : undefined} required />
                <button aria-label={visible ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} type="button" onClick={() => setVisible(!visible)}>
                  {visible ? <EyeOff size={19} aria-hidden="true" /> : <Eye size={19} aria-hidden="true" />}
                </button>
              </span>
              {register && <small id="auth-password-hint" className="muted">Tối thiểu 8 ký tự.</small>}
            </div>
            {register && (
              <label className="check" style={{ alignItems: 'flex-start' }}>
                <input
                  type="checkbox"
                  checked={policyAccepted}
                  onChange={e => setPolicyAccepted(e.target.checked)}
                  required
                />
                <span>
                  Tôi đã đọc và đồng ý với{' '}
                  <Link className="text-link" to="/policy" target="_blank">Điều khoản & Chính sách hội viên (2026.11.v1)</Link>.
                </span>
              </label>
            )}
            <button className="button primary auth-submit" aria-busy={submitting} disabled={submitting || (register && !policyAccepted)}>
              {submitting ? 'Đang xử lý…' : register ? 'Tạo tài khoản' : 'Đăng nhập'}
              {!submitting && <ArrowRight size={19} aria-hidden="true" />}
            </button>
          </form>
          {!register && <GoogleSignInButton onCredential={handleGoogleCredential} onError={setError} />}
          <p className="auth-switch">
            {register ? 'Đã có tài khoản?' : 'Chưa có tài khoản?'}{' '}
            <Link to={register ? '/login' : '/register'} state={location.state} onClick={() => { setError(''); setVisible(false); setUnverifiedEmail(null); setPolicyAccepted(false); }}>
              {register ? 'Đăng nhập' : 'Đăng ký hội viên'}
            </Link>
            {' · '}
            <Link to="/policy">Chính sách hội viên</Link>
          </p>
        </section>
      </main>
      <div className="auth-visual" aria-hidden="true" />
    </div>
  );
}

export function VerifyEmailPage() {
  const navigate = useNavigate();
  const [token, setToken] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [resendEmail, setResendEmail] = useState('');
  const [resendStatus, setResendStatus] = useState('');

  useEffect(() => {
    // Extract token from URL into memory and immediately strip it from history/address bar.
    const params = new URLSearchParams(window.location.search);
    const extracted = params.get('token')?.trim() ?? '';
    if (extracted) {
      setToken(extracted);
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, []);

  async function confirmVerification() {
    if (!token) return;
    setBusy(true);
    setError('');
    try {
      await api('/api/auth/email/verify', { method: 'POST', body: JSON.stringify({ token }) });
      navigate('/login', { replace: true, state: { emailVerified: true } });
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  async function handleResend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!resendEmail.trim()) return;
    setBusy(true);
    setError('');
    setResendStatus('');
    try {
      const res = await api<{ message: string }>('/api/auth/email/resend', {
        method: 'POST',
        body: JSON.stringify({ email: resendEmail.trim() }),
      });
      setResendStatus(res.message);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-layout club-auth">
      <main className="auth-main">
        <header className="auth-brand"><Brand /></header>
        <section className="auth-form-wrap" aria-labelledby="verify-title">
          <h1 id="verify-title">Xác minh email</h1>
          <p className="muted">Nhấn nút bên dưới để hoàn tất xác minh địa chỉ email cho tài khoản GymFlow của bạn.</p>
          {resendStatus && <Notice message={resendStatus} good />}
          {error && <Notice message={error} />}
          {token ? (
            <div className="form-stack">
              <button type="button" className="button primary auth-submit" aria-busy={busy} disabled={busy} onClick={confirmVerification}>
                {busy ? 'Đang xác minh…' : 'Xác minh email ngay'}
              </button>
            </div>
          ) : (
            <form className="form-stack" onSubmit={handleResend}>
              <Notice message="Không tìm thấy mã xác minh hợp lệ trong liên kết. Bạn có thể yêu cầu gửi lại email xác minh mới." />
              <label>Email tài khoản
                <input type="email" value={resendEmail} onChange={e => setResendEmail(e.target.value)} required maxLength={254} />
              </label>
              <button className="button secondary auth-submit" aria-busy={busy} disabled={busy}>{busy ? 'Đang gửi…' : 'Gửi lại liên kết xác minh'}</button>
            </form>
          )}
          <p className="auth-switch"><Link to="/login">Quay lại đăng nhập</Link></p>
        </section>
      </main>
      <div className="auth-visual" aria-hidden="true" />
    </div>
  );
}

export function ForgotPasswordPage() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const email = String(new FormData(event.currentTarget).get('email') ?? '').trim();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api<{ message: string }>('/api/auth/password/forgot', {
        method: 'POST',
        body: JSON.stringify({ email }),
      });
      setNotice(res.message);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-layout club-auth">
      <main className="auth-main">
        <header className="auth-brand"><Brand /></header>
        <section className="auth-form-wrap" aria-labelledby="forgot-title">
          <h1 id="forgot-title">Quên mật khẩu</h1>
          <p className="muted">Nhập email đã đăng ký. GymFlow sẽ gửi liên kết đặt lại mật khẩu dùng một lần có hiệu lực trong 30 phút.</p>
          {notice && <Notice message={notice} good />}
          {error && <Notice message={error} />}
          <form className="form-stack" onSubmit={submit}>
            <label htmlFor="forgot-email">Email
              <span className="auth-field">
                <Mail size={18} aria-hidden="true" />
                <input id="forgot-email" name="email" type="email" autoComplete="email" placeholder="ban@example.com" required />
              </span>
            </label>
            <button className="button primary auth-submit" aria-busy={busy} disabled={busy}>{busy ? 'Đang gửi…' : 'Gửi liên kết đặt lại'}</button>
          </form>
          <p className="auth-switch"><Link to="/login">Quay lại đăng nhập</Link></p>
        </section>
      </main>
      <div className="auth-visual" aria-hidden="true" />
    </div>
  );
}

export function ResetPasswordPage() {
  const navigate = useNavigate();
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const extracted = params.get('token')?.trim() ?? '';
    if (extracted) {
      setToken(extracted);
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token) {
      setError('Liên kết đặt lại mật khẩu không hợp lệ hoặc thiếu mã xác nhận.');
      return;
    }
    const fields = new FormData(event.currentTarget);
    const newPassword = String(fields.get('new_password') ?? '');
    if (newPassword !== String(fields.get('confirmation') ?? '')) {
      setError('Hai lần nhập mật khẩu mới chưa khớp.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      await api('/api/auth/password/reset', {
        method: 'POST',
        body: JSON.stringify({ token, new_password: newPassword }),
      });
      navigate('/login', { replace: true, state: { passwordChanged: true } });
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-layout club-auth">
      <main className="auth-main">
        <header className="auth-brand"><Brand /></header>
        <section className="auth-form-wrap" aria-labelledby="reset-title">
          <h1 id="reset-title">Đặt lại mật khẩu</h1>
          <p className="muted">Tạo mật khẩu mới cho tài khoản GymFlow. Mọi phiên đang đăng nhập trước đó sẽ được thu hồi.</p>
          {error && <Notice message={error} />}
          {!token ? (
            <Notice message="Không tìm thấy mã đặt lại mật khẩu. Hãy yêu cầu liên kết mới từ trang Quên mật khẩu." />
          ) : (
            <form className="form-stack" onSubmit={submit}>
              <label>Mật khẩu mới (tối thiểu 8 ký tự)<input type="password" name="new_password" autoComplete="new-password" minLength={8} maxLength={128} required /></label>
              <label>Nhập lại mật khẩu mới<input type="password" name="confirmation" autoComplete="new-password" minLength={8} maxLength={128} required /></label>
              <button className="button primary auth-submit" aria-busy={busy} disabled={busy}>{busy ? 'Đang cập nhật…' : 'Lưu mật khẩu mới'}</button>
            </form>
          )}
          <p className="auth-switch"><Link to="/forgot-password">Yêu cầu liên kết mới</Link> · <Link to="/login">Đăng nhập</Link></p>
        </section>
      </main>
      <div className="auth-visual" aria-hidden="true" />
    </div>
  );
}

export function ChangePasswordPage() {
  const { session, ready, setSession, logout } = useSession();
  const [error, setError] = useState('');
  const [working, setWorking] = useState(false);
  const navigate = useNavigate();
  if (!ready) return <Busy />;
  if (!session) return <Navigate to="/login" replace />;
  const { access_token: token, user } = session;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const newPassword = fields.get('new_password');
    if (newPassword !== fields.get('confirmation')) { setError('Hai lần nhập mật khẩu mới chưa khớp.'); return; }
    setWorking(true);
    setError('');
    try {
      await api('/api/auth/change-password', { method: 'POST', body: JSON.stringify({ old_password: fields.get('old_password'), new_password: newPassword }) }, token);
      setSession(null);
      navigate('/login', { replace: true, state: { passwordChanged: true } });
    } catch (reason) { setError(errorText(reason)); }
    finally { setWorking(false); }
  }

  return <div className="auth-layout club-auth"><main className="auth-main">
    <header className="auth-brand"><Brand /></header>
    <section className="auth-form-wrap" aria-labelledby="change-title">
      <h1 id="change-title">Đổi mật khẩu</h1>
      <p className="muted">{user.must_change_password ? 'Hãy thay mật khẩu tạm để sử dụng tài khoản.' : 'Bạn sẽ đăng nhập lại sau khi đổi mật khẩu.'}</p>
      {error && <Notice message={error} />}
      <form className="form-stack" onSubmit={submit}>
        <label>Mật khẩu hiện tại<input type="password" name="old_password" autoComplete="current-password" maxLength={128} required /></label>
        <label>Mật khẩu mới<input type="password" name="new_password" autoComplete="new-password" minLength={8} maxLength={128} required /></label>
        <label>Nhập lại mật khẩu mới<input type="password" name="confirmation" autoComplete="new-password" minLength={8} maxLength={128} required /></label>
        <button className="button primary auth-submit" aria-busy={working} disabled={working}>{working ? 'Đang lưu…' : 'Lưu mật khẩu'}</button>
      </form>
      <p className="auth-switch">{user.must_change_password ? <button type="button" className="text-link" onClick={() => logout()}>Đăng xuất</button> : <Link to="/profile">Về hồ sơ</Link>}</p>
    </section>
  </main><div className="auth-visual" aria-hidden="true" /></div>;
}

function contactValues(fields: FormData) {
  return { phone: String(fields.get('phone') ?? '').trim() || null, date_of_birth: fields.get('date_of_birth') || null };
}

function ContactFields({ user }: { user?: User }) {
  return <div className="form-columns">
    <label>Số điện thoại<input type="tel" name="phone" autoComplete="tel" defaultValue={user?.phone ?? ''} maxLength={20} /></label>
    <label>Ngày sinh<input type="date" name="date_of_birth" autoComplete="bday" defaultValue={user?.date_of_birth ?? ''} max={localDate(new Date())} /></label>
  </div>;
}

export function ProfilePage() {
  const { session, updateUser, logoutAll } = useSession();
  const user = session!.user;
  const token = session!.access_token;
  const [status, setStatus] = useState({ message: '', good: false });
  const [busy, setBusy] = useState(false);
  const [linkPassword, setLinkPassword] = useState('');
  const [linkStatus, setLinkStatus] = useState({ message: '', good: false });
  const [sessionNotice, setSessionNotice] = useState({ message: '', good: false });
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [emailNotifications, setEmailNotifications] = useState<boolean>(user.email_notifications_enabled ?? true);

  const loadProfile = useCallback(() => api<User>('/api/profile/me', {}, token), [token]);
  const loadSessions = useCallback(() => api<AuthSessionItem[]>('/api/auth/sessions', {}, token), [token]);
  const profileReq = useRequest(loadProfile);
  const sessionsReq = useRequest(loadSessions);

  useEffect(() => {
    if (profileReq.data) {
      updateUser(profileReq.data);
      if (typeof profileReq.data.email_notifications_enabled === 'boolean') {
        setEmailNotifications(profileReq.data.email_notifications_enabled);
      }
    }
  }, [profileReq.data, updateUser]);

  const currentUser = profileReq.data ?? user;
  const googleLinked = currentUser.linked_providers?.includes('google') ?? false;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    try {
      const saved = await api<User>('/api/profile/me', {
        method: 'PATCH',
        body: JSON.stringify({
          display_name: fields.get('display_name'),
          ...contactValues(fields),
          email_notifications_enabled: emailNotifications,
        }),
      }, token);
      updateUser(saved);
      setStatus({ message: 'Đã lưu thay đổi.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  async function handleLinkGoogle(credential: string) {
    if (!linkPassword) {
      setLinkStatus({ message: 'Nhập mật khẩu hiện tại trước khi nhấn nút liên kết Google.', good: false });
      return;
    }
    setLinkStatus({ message: '', good: false });
    try {
      const updated = await api<User>('/api/auth/google/link', {
        method: 'POST',
        body: JSON.stringify({ credential, password: linkPassword }),
      }, token);
      updateUser(updated);
      setLinkPassword('');
      setLinkStatus({ message: 'Đã liên kết tài khoản Google thành công.', good: true });
      profileReq.reload();
    } catch (reason) {
      setLinkStatus({ message: errorText(reason), good: false });
    }
  }

  async function revokeSession(sessionId: string) {
    setRevokingId(sessionId);
    setSessionNotice({ message: '', good: false });
    try {
      await api(`/api/auth/sessions/${sessionId}`, { method: 'DELETE' }, token);
      setSessionNotice({ message: 'Đã thu hồi phiên đăng nhập.', good: true });
      sessionsReq.reload();
    } catch (reason) {
      setSessionNotice({ message: errorText(reason), good: false });
    } finally {
      setRevokingId(null);
    }
  }

  return <>
    <Heading
      title="Hồ sơ"
      subtitle="Cập nhật thông tin liên hệ, bảo mật, phiên đăng nhập và ảnh đại diện."
      actions={currentUser.has_password !== false ? (
        <Link className="button secondary" to="/change-password"><LockKeyhole size={17} aria-hidden="true" /> Đổi mật khẩu</Link>
      ) : (
        <Link className="button secondary" to="/forgot-password"><KeyRound size={17} aria-hidden="true" /> Đặt mật khẩu qua email</Link>
      )}
    />
    <div className="profile-grid profile-workspace">
      <section className="panel profile-panel" aria-labelledby="profile-details">
        <header className="profile-panel-heading">
          <span className="item-icon"><UserRound size={21} aria-hidden="true" /></span>
          <h2 id="profile-details">Thông tin tài khoản</h2>
        </header>
        <div className="profile-badges">
          <span className={`status ${currentUser.email_verified ? 'success' : 'neutral'}`}>
            <span />{currentUser.email_verified ? 'Email đã xác minh' : 'Tài khoản quầy / legacy'}
          </span>
          {googleLinked && <span className="status success"><span />Đã liên kết Google</span>}
        </div>
        <form className="form-stack" onSubmit={submit}>
          {status.message && <Notice {...status} />}
          <label>Họ và tên<input name="display_name" autoComplete="name" defaultValue={currentUser.display_name} required maxLength={120} /></label>
          <label>Email<input type="email" value={currentUser.email} readOnly /></label>
          {currentUser.member_code && <label>Mã hội viên<input value={currentUser.member_code} readOnly /></label>}
          <ContactFields user={currentUser} />
          <label className="check">
            <input
              type="checkbox"
              checked={emailNotifications}
              onChange={e => setEmailNotifications(e.target.checked)}
            />
            Nhận email thông báo đặt lớp, danh sách chờ, hạn chế vi phạm và nhắc gia hạn gói
          </label>
          <div className="actions" style={{ alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' }}>
            <button className="button primary" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu thay đổi'}</button>
            <Link className="text-link" to="/policy">Xem Điều khoản & Chính sách hội viên</Link>
          </div>
        </form>
      </section>
      <AvatarEditor avatarUrl={currentUser.avatar_url} endpoint="/api/profile/me/avatar" onChange={avatar_url => updateUser({ avatar_url })} />
    </div>

    {GOOGLE_CLIENT_ID && !googleLinked && currentUser.has_password !== false && (
      <section className="panel profile-panel" style={{ marginTop: '18px', maxWidth: '990px' }} aria-labelledby="google-link-title">
        <header className="profile-panel-heading">
          <span className="item-icon"><ShieldCheck size={21} aria-hidden="true" /></span>
          <h2 id="google-link-title">Liên kết đăng nhập Google</h2>
        </header>
        <p className="muted" style={{ margin: 0 }}>
          Xác nhận mật khẩu GymFlow hiện tại rồi chọn tài khoản Google trùng email ({currentUser.email}) để liên kết có chủ đích.
        </p>
        {linkStatus.message && <Notice {...linkStatus} />}
        <label style={{ maxWidth: '380px' }}>
          Mật khẩu hiện tại
          <input
            type="password"
            value={linkPassword}
            onChange={e => setLinkPassword(e.target.value)}
            autoComplete="current-password"
            placeholder="Nhập mật khẩu để xác nhận"
          />
        </label>
        <GoogleSignInButton
          buttonText="continue_with"
          onCredential={handleLinkGoogle}
          onError={(msg) => setLinkStatus({ message: msg, good: false })}
        />
      </section>
    )}

    <section className="panel profile-panel" style={{ marginTop: '18px', maxWidth: '990px' }} aria-labelledby="sessions-title">
      <div className="schedule-results-heading">
        <header className="profile-panel-heading">
          <span className="item-icon"><MonitorSmartphone size={21} aria-hidden="true" /></span>
          <h2 id="sessions-title">Phiên đăng nhập đang hoạt động</h2>
        </header>
        <button
          type="button"
          className="button secondary small"
          onClick={() => {
            if (window.confirm('Đăng xuất khỏi tất cả thiết bị đang đăng nhập?')) void logoutAll();
          }}
        >
          <LogOut size={15} aria-hidden="true" /> Đăng xuất tất cả
        </button>
      </div>
      {sessionNotice.message && <Notice {...sessionNotice} />}
      {sessionsReq.error && <Notice message={sessionsReq.error} />}
      {!sessionsReq.data && !sessionsReq.error && <Busy />}
      {sessionsReq.data && (sessionsReq.data.length ? (
        <ul className="operations-list">
          {sessionsReq.data.map(item => (
            <li key={item.id}>
              <div>
                <strong>{item.user_agent ? item.user_agent.slice(0, 72) : 'Trình duyệt / Thiết bị'}</strong>
                <small>
                  Đăng nhập: {formatDate(item.created_at)} · {formatTime(item.created_at)} · Hoạt động gần nhất: {formatTime(item.last_seen_at)}
                </small>
              </div>
              <div className="roster-actions">
                {item.is_current && <span className="status success"><span />Phiên hiện tại</span>}
                <button
                  type="button"
                  className="button secondary small"
                  disabled={revokingId !== null}
                  onClick={() => revokeSession(item.id)}
                >
                  {revokingId === item.id ? 'Đang thu hồi…' : 'Thu hồi'}
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : <Empty>Không có phiên đăng nhập nào.</Empty>)}
    </section>
  </>;
}

export function AvatarEditor({ avatarUrl, endpoint, onChange }: { avatarUrl: string | null; endpoint: string; onChange?: (url: string | null) => void }) {
  const { session } = useSession();
  const token = session!.access_token;
  const [image, setImage] = useState<string>();
  const [preview, setPreview] = useState<string>();
  const [loadingImage, setLoadingImage] = useState(false);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState({ message: '', good: false });

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview);
    };
  }, [preview]);

  useEffect(() => {
    setImage(undefined);
    if (!avatarUrl) {
      setLoadingImage(false);
      return;
    }
    const controller = new AbortController();
    let objectUrl: string | undefined;
    setLoadingImage(true);
    apiBlob(avatarUrl, token, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setImage(objectUrl);
      setLoadingImage(false);
    }).catch(reason => {
      if (!controller.signal.aborted) {
        setLoadingImage(false);
        setStatus({ message: errorText(reason), good: false });
      }
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [avatarUrl, token, revision]);

  function onFileSelect(file: File | undefined) {
    if (preview) URL.revokeObjectURL(preview);
    if (!file) {
      setPreview(undefined);
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      setPreview(undefined);
      setStatus({ message: 'Ảnh vượt quá giới hạn 5 MiB.', good: false });
      return;
    }
    setStatus({ message: '', good: false });
    setPreview(URL.createObjectURL(file));
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    const file = body.get('file');
    if (!(file instanceof File) || !file.size) return;
    if (file.size > 5 * 1024 * 1024) {
      setStatus({ message: 'Ảnh vượt quá giới hạn 5 MiB.', good: false });
      return;
    }
    setBusy(true);
    try {
      const { avatar_url } = await api<{ avatar_url: string }>(endpoint, { method: 'PUT', body }, token);
      onChange?.(avatar_url);
      if (preview) URL.revokeObjectURL(preview);
      setPreview(undefined);
      setRevision(value => value + 1);
      form.reset();
      setStatus({ message: 'Đã cập nhật ảnh đại diện.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  async function remove() {
    if (!window.confirm('Xóa ảnh đại diện hiện tại?')) return;
    setBusy(true);
    try {
      await api(endpoint, { method: 'DELETE' }, token);
      onChange?.(null);
      setStatus({ message: 'Đã xóa ảnh đại diện.', good: true });
    } catch (reason) { setStatus({ message: errorText(reason), good: false }); }
    finally { setBusy(false); }
  }

  const shownSrc = preview ?? image;

  return (
    <section className="panel avatar-panel profile-panel" aria-labelledby="profile-photo">
      <header className="profile-panel-heading">
        <span className="item-icon"><ImagePlus size={21} aria-hidden="true" /></span>
        <h2 id="profile-photo">Ảnh đại diện</h2>
      </header>
      <div className="profile-avatar">
        {shownSrc ? <img src={shownSrc} alt={preview ? 'Xem trước ảnh đại diện' : 'Ảnh đại diện'} /> : loadingImage ? <small className="muted">Đang tải…</small> : <UserRound size={34} aria-hidden="true" />}
      </div>
      {preview && <small className="muted">Đang xem trước ảnh chọn — bấm “Tải ảnh lên” để lưu.</small>}
      {status.message && (
        <div>
          <Notice {...status} />
          {!status.good && avatarUrl && (
            <button type="button" className="button secondary small" style={{ marginTop: '0.5rem' }} onClick={() => { setStatus({ message: '', good: false }); setRevision(r => r + 1); }}>
              Thử tải lại ảnh
            </button>
          )}
        </div>
      )}
      {onChange && <form className="form-stack" onSubmit={upload}>
        <label>Chọn ảnh<input type="file" name="file" accept="image/jpeg,image/png,image/webp" aria-describedby="avatar-file-hint" required disabled={busy} onChange={e => onFileSelect(e.target.files?.[0])} /></label>
        <span id="avatar-file-hint" className="muted">JPEG, PNG hoặc WebP, tối đa 5 MiB.</span>
        <div className="actions">
          <button className="button primary" disabled={busy}>{busy ? 'Đang tải lên…' : 'Tải ảnh lên'}</button>
          {avatarUrl && <button type="button" className="button secondary" disabled={busy} onClick={remove}>Xóa ảnh</button>}
        </div>
      </form>}
    </section>
  );
}

export function MembersPage({ staff = false }: { staff?: boolean }) {
  const { session } = useSession();
  const token = session!.access_token;
  const admin = session!.user.role === 'ADMIN';
  const endpoint = staff ? '/api/staff' : '/api/members';
  const name = staff ? 'nhân viên' : 'hội viên';
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [editing, setEditing] = useState<User | 'new' | null>(null);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [notice, setNotice] = useState<{ message: string; good: boolean }>();
  const load = useCallback(() => api<Page<User>>(`${endpoint}?q=${encodeURIComponent(query)}&offset=${offset}`, {}, token), [query, offset, token, endpoint]);
  const { data, error, reload } = useRequest(load);
  const existing = editing === 'new' ? null : editing;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const fields = new FormData(event.currentTarget);
    const active = fields.get('is_active') === 'on';
    if (existing?.is_active && !active && !window.confirm(`Khóa tài khoản ${existing.display_name} và thu hồi phiên đang đăng nhập?`)) return;
    setSaving(true);
    setNotice(undefined);
    try {
      const editable = { display_name: fields.get('display_name'), ...contactValues(fields) };
      const saved = await api<User>(existing ? `${endpoint}/${existing.id}` : endpoint, {
        method: existing ? 'PATCH' : 'POST', body: JSON.stringify(existing ? { ...editable, is_active: active }
          : { ...editable, email: fields.get('email'), password: fields.get('password') }),
      }, token);
      setEditing(null);
      setNotice({ message: existing ? 'Đã cập nhật tài khoản.' : `Đã tạo tài khoản ${saved.display_name}. Người dùng cần đổi mật khẩu khi đăng nhập.`, good: true });
      reload();
    } catch (reason) { setNotice({ message: errorText(reason), good: false }); }
    finally { setSaving(false); }
  }

  async function resetPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!existing) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const temporary_password = String(fields.get('temporary_password') ?? '');
    const reason = String(fields.get('reason') ?? '').trim();
    if (!reason) return;
    if (!window.confirm(`Cấp mật khẩu tạm cho ${existing.display_name} và thu hồi toàn bộ phiên đang đăng nhập?`)) return;
    setResetting(true);
    setNotice(undefined);
    try {
      await api(`${endpoint}/${existing.id}/reset-password`, {
        method: 'POST',
        body: JSON.stringify({ temporary_password, reason }),
      }, token);
      form.reset();
      setNotice({ message: `Đã cấp mật khẩu tạm cho ${existing.display_name} và thu hồi phiên cũ. Người dùng bắt buộc đổi mật khẩu khi đăng nhập.`, good: true });
      reload();
    } catch (reasonErr) {
      setNotice({ message: errorText(reasonErr), good: false });
    } finally {
      setResetting(false);
    }
  }

  return <><Heading title={staff ? 'Nhân viên' : 'Hội viên'} subtitle={`Tra cứu ${name} theo mã, tên, email hoặc số điện thoại.`}
    actions={<button className="button primary" onClick={() => { setEditing('new'); setNotice(undefined); }}><Plus size={18} aria-hidden="true" /> Thêm {name}</button>} />
    {notice && !editing && <Notice {...notice} />}
    <div className="members-tools">
      <form className="search-form members-search" role="search" aria-label={`Tìm ${name}`} onSubmit={(event) => {
        event.preventDefault();
        const next = String(new FormData(event.currentTarget).get('search')).trim();
        if (next === query && offset === 0) reload();
        setOffset(0);
        setQuery(next);
      }}>
        <Search size={20} aria-hidden="true" />
        <input type="search" aria-label={`Từ khóa tìm ${name}`} name="search" placeholder={`Tìm ${name}`} maxLength={254} />
        <button className="button secondary">Tìm kiếm</button>
      </form>
      {data && <span className="members-count muted" role="status">{data.total} {query ? 'kết quả' : name}</span>}
    </div>
    {editing && <section className="panel form-panel"><h2>{existing ? 'Cập nhật' : 'Thêm'} {name}</h2><form key={existing?.id ?? 'new'} className="form-stack" onSubmit={save}>
      {notice && <Notice {...notice} />}<label>Họ và tên<input name="display_name" defaultValue={existing?.display_name} required maxLength={120} /></label>
      {!existing && <div className="form-columns">
        <label>Email<input type="email" name="email" autoComplete="off" maxLength={254} required /></label>
        <label>Mật khẩu tạm<input type="password" name="password" autoComplete="new-password" minLength={12} maxLength={128} required /></label>
      </div>}
      <ContactFields user={existing ?? undefined} />
      {existing && <label className="check"><input type="checkbox" name="is_active" defaultChecked={existing.is_active} /> Tài khoản đang hoạt động</label>}
      <div className="actions"><button className="button primary" disabled={saving || resetting}>{saving ? 'Đang lưu…' : 'Lưu tài khoản'}</button><button type="button" className="button secondary" disabled={saving || resetting} onClick={() => { setEditing(null); setNotice(undefined); }}>Đóng</button></div>
    </form>
      {existing && admin && <form key={`reset-${existing.id}`} className="form-stack" style={{ marginTop: '1.25rem', paddingTop: '1rem', borderTop: '1px solid var(--border)' }} onSubmit={resetPassword}>
        <h3 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: '0.45rem' }}><KeyRound size={17} aria-hidden="true" /> Cấp lại mật khẩu tạm</h3>
        <p className="muted" style={{ margin: 0 }}>Thu hồi ngay các phiên đang đăng nhập của tài khoản này và buộc đổi mật khẩu ở lần đăng nhập kế tiếp.</p>
        <div className="form-columns">
          <label>Mật khẩu tạm mới (tối thiểu 12 ký tự)<input type="password" name="temporary_password" autoComplete="new-password" minLength={12} maxLength={128} required /></label>
          <label>Lý do cấp lại<input name="reason" maxLength={500} required placeholder="VD: Hội viên quên mật khẩu tại quầy" /></label>
        </div>
        <div className="actions"><button className="button secondary" disabled={saving || resetting}>{resetting ? 'Đang cấp lại…' : 'Cấp lại mật khẩu tạm'}</button></div>
      </form>}
    </section>}
    {error && <Notice message={error} />}{!data && !error && <Busy />}
    {data && <section className="panel table-panel members-table">{data.items.length ? <table aria-label={`Danh sách ${name}`}>
      <thead><tr><th scope="col">Họ và tên</th><th scope="col">Email</th><th scope="col">Trạng thái</th><th scope="col">Thao tác</th></tr></thead>
      <tbody>{data.items.map(user => <tr key={user.id}>
        <td data-label="Họ và tên"><div className="member-name"><span aria-hidden="true">{user.display_name.trim().split(/\s+/).slice(-2).map(part => part[0]).join('').toUpperCase()}</span><div><strong>{user.display_name}</strong>{user.member_code && <small className="muted">{user.member_code}</small>}</div></div></td>
        <td data-label="Email">{user.email}</td>
        <td data-label="Trạng thái">{user.is_active ? <span className="status success"><span />Đang hoạt động</span> : <span className="status neutral"><span />Đã khóa</span>}</td>
        <td data-label="Thao tác"><div className="actions">{!staff && <Link className="button secondary small" to={`/members/${user.id}`}>Chi tiết</Link>}
          {admin && <button className="button secondary small" disabled={saving} onClick={() => { setNotice(undefined); setEditing(user); }}>Chỉnh sửa</button>}</div></td>
      </tr>)}</tbody>
    </table> : <Empty>Không tìm thấy {name}.</Empty>}</section>}
    {data && <Pagination offset={offset} total={data.total} limit={data.limit} onChange={setOffset} />}
  </>;
}

export function MemberDetailPage() {
  const { id } = useParams();
  const { session } = useSession();
  const token = session!.access_token;
  const isAdmin = session!.user.role === 'ADMIN';
  const navigate = useNavigate();
  const [offset, setOffset] = useState(0);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [reversingStrikeId, setReversingStrikeId] = useState<string | null>(null);
  const [notice, setNotice] = useState({ message: '', good: false });

  const loadMember = useCallback(() => api<User>(`/api/members/${id}`, {}, token), [id, token]);
  const loadPurchases = useCallback(() => api<Page<Purchase>>(`/api/members/${id}/subscriptions?offset=${offset}`, {}, token), [id, offset, token]);
  const loadAttendance = useCallback(async () => {
    const [openVisits, recentVisits] = await Promise.all([
      api<Page<Attendance>>(`/api/attendance/open?member_id=${id}&limit=1`, {}, token),
      api<Page<Attendance>>(`/api/attendance?member_id=${id}&limit=5`, {}, token),
    ]);
    return { open: openVisits.items[0] ?? null, recent: recentVisits.items };
  }, [id, token]);
  const loadStrikes = useCallback(
    () => api<MemberStrikes>(`/api/members/${id}/strikes`, {}, token).catch(() => null),
    [id, token],
  );
  const loadOrders = useCallback(
    () => isAdmin ? api<Page<Payment>>(`/api/payments/admin/orders?member_id=${id}&limit=10`, {}, token) : Promise.resolve(null),
    [id, isAdmin, token],
  );

  const member = useRequest(loadMember);
  const purchases = useRequest(loadPurchases);
  const attendance = useRequest(loadAttendance);
  const strikes = useRequest(loadStrikes);
  const orders = useRequest(loadOrders);

  async function reverseStrike(strikeId: string) {
    const reason = window.prompt('Nhập lý do gỡ điểm vi phạm (bắt buộc để lưu kiểm toán):')?.trim();
    if (!reason) return;
    setReversingStrikeId(strikeId);
    setNotice({ message: '', good: false });
    try {
      await api(`/api/bookings/strikes/${strikeId}/reverse`, {
        method: 'POST',
        body: JSON.stringify({ reason }),
      }, token);
      setNotice({ message: 'Đã gỡ điểm vi phạm (và hủy khóa đặt lớp 7 ngày liên quan nếu đang hiệu lực).', good: true });
      strikes.reload();
    } catch (reasonErr) {
      setNotice({ message: errorText(reasonErr), good: false });
    } finally {
      setReversingStrikeId(null);
    }
  }

  const user = member.data;
  const [avatar, setAvatar] = useState<{ path: string; objectUrl: string }>();
  const picturePath = user?.avatar_url ? `/api/members/${id}/avatar` : undefined;
  useEffect(() => {
    if (!picturePath) return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    apiBlob(picturePath, token, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setAvatar({ path: picturePath, objectUrl });
    }).catch(() => {});
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [picturePath, token]);

  async function resumePurchase(item: Purchase) {
    setResumingId(item.id);
    setNotice({ message: '', good: false });
    try {
      await api<Purchase>(`/api/members/${id}/subscriptions/${item.id}/resume`, {
        method: 'POST',
      }, token);
      setNotice({ message: 'Đã liên kết lại đơn thanh toán.', good: true });
      purchases.reload();
      if (item.payment_method === 'CASH') navigate(`/cashier?member=${id}`);
    } catch (reason) {
      setNotice({ message: errorText(reason), good: false });
    } finally {
      setResumingId(null);
    }
  }

  return <><Link className="back-link" to="/members"><ArrowLeft size={17} aria-hidden="true" /> Danh sách hội viên</Link>
    <Heading title={user?.display_name ?? 'Chi tiết hội viên'} subtitle={user?.member_code ?? undefined} />
    {notice.message && <Notice {...notice} />}
    {member.error && <Notice message={member.error} />}
    {!user && !member.error && <Busy />}
    {user && <section className="panel member-detail" aria-label="Thông tin hội viên">
      <span className="profile-avatar">{avatar && avatar.path === picturePath ? <img src={avatar.objectUrl} alt={`Ảnh của ${user.display_name}`} /> : <UserRound size={32} aria-hidden="true" />}</span>
      <dl className="details"><div><dt>Email</dt><dd>{user.email}</dd></div>
        <div><dt>Số điện thoại</dt><dd>{user.phone ?? '—'}</dd></div>
        <div><dt>Ngày sinh</dt><dd>{user.date_of_birth ? formatDate(`${user.date_of_birth}T00:00:00+07:00`) : '—'}</dd></div>
        <div><dt>Tài khoản</dt><dd>{user.is_active ? 'Đang hoạt động' : 'Đã khóa'}</dd></div>
      </dl>
      <Link className="button primary" to={`/cashier?member=${user.id}`}>Mở thu ngân</Link>
    </section>}
    <section className="panel operations-card member-detail" aria-labelledby="member-history-title">
      <h2 id="member-history-title">Lịch sử gói tập</h2>
      {purchases.error && <><Notice message={purchases.error} /><button className="button secondary" onClick={purchases.reload}>Tải lại</button></>}
      {!purchases.data && !purchases.error && <Busy />}
      {purchases.data && (purchases.data.items.length ? <ul className="operations-list">{purchases.data.items.map(item => <li key={item.id}>
        <div><strong>{item.plan_name}</strong><small>{formatMoney(item.amount_vnd)} · {item.duration_days} ngày</small>
          {item.starts_at && item.ends_at && <small>{formatDate(item.starts_at)} – {formatDate(item.ends_at)}</small>}</div>
        <div className="roster-actions"><Status status={item.status} />
          {item.payment_method === 'CASH' && item.payment_status === 'PAID' && item.payment_order_id && <Link className="text-link" to={`/cashier?member=${id}&receipt=${item.payment_order_id}`}>Xem biên nhận</Link>}
          {item.payment_status === 'PENDING_PAYMENT' && !item.payment_order_id && <button type="button" className="button secondary small" disabled={resumingId !== null} onClick={() => resumePurchase(item)}>
            {resumingId === item.id ? 'Đang phục hồi…' : 'Phục hồi đơn'}
          </button>}
        </div>
      </li>)}</ul> : <Empty>Hội viên chưa có gói tập.</Empty>)}
      {purchases.data && <Pagination {...purchases.data} onChange={setOffset} />}
    </section>

    <section className="panel operations-card member-detail" aria-labelledby="member-attendance-title">
      <div className="schedule-results-heading">
        <h2 id="member-attendance-title">Ra vào phòng tập gần đây</h2>
        <Link className="text-link" to="/attendance">Mở quản lý ra vào</Link>
      </div>
      {attendance.error && <Notice message={attendance.error} />}
      {!attendance.data && !attendance.error && <Busy />}
      {attendance.data && <>
        {attendance.data.open && <div style={{ marginBottom: '0.75rem', display: 'flex', alignItems: 'center', gap: '0.5rem', flexWrap: 'wrap' }}>
          <Status status={attendance.data.open.is_stale ? 'STALE' : 'OPEN'} />
          <span>Đang tập từ {formatDate(attendance.data.open.checked_in_at)} · {formatTime(attendance.data.open.checked_in_at)}</span>
        </div>}
        {attendance.data.recent.length ? <ul className="operations-list">{attendance.data.recent.map(visit => <li key={visit.id}>
          <div>
            <strong>{formatDate(visit.checked_in_at)}</strong>
            <small>{formatTime(visit.checked_in_at)}{visit.checked_out_at ? ` – ${formatTime(visit.checked_out_at)}` : visit.closure_kind === 'ADMIN_UNKNOWN_TIME' ? ' · Không rõ giờ ra' : ''}</small>
          </div>
          <Status status={visit.closure_kind && visit.closure_kind !== 'NORMAL' ? visit.closure_kind : visit.legacy_record ? 'LEGACY' : visit.status ?? 'OPEN'} />
        </li>)}</ul> : <Empty>Chưa có lượt check-in nào.</Empty>}
      </>}
    </section>

    {strikes.data && (
      <section className="panel operations-card member-detail" aria-labelledby="member-strikes-title">
        <div className="schedule-results-heading">
          <h2 id="member-strikes-title">Điểm vi phạm & Hạn chế đặt lớp</h2>
          <small className="muted">
            {strikes.data.active_count}/{strikes.data.restriction_threshold} điểm hiệu lực (30 ngày)
          </small>
        </div>
        {strikes.data.active_restriction && (
          <Notice message={`Đang khóa đặt lớp nhóm đến ${formatDate(strikes.data.active_restriction.ends_at)} · ${formatTime(strikes.data.active_restriction.ends_at)} (vẫn vào phòng gym bình thường).`} />
        )}
        {strikes.data.items.length ? (
          <ul className="operations-list">
            {strikes.data.items.map(strike => (
              <li key={strike.id}>
                <div>
                  <strong>{strike.strike_type === 'NO_SHOW' ? 'Vắng mặt không điểm danh (No-show)' : 'Hủy muộn (< 4 giờ)'} · {strike.class_name}</strong>
                  <small style={{ display: 'block' }}>{formatDate(strike.occurred_at)} · {formatTime(strike.occurred_at)}</small>
                  {strike.reversal_reason && <small style={{ display: 'block' }}>Đã gỡ: {strike.reversal_reason}</small>}
                </div>
                <div className="roster-actions">
                  <Status status={strike.reversed_at ? 'CANCELLED' : strike.consumed_by_restriction_id ? 'COMPLETED' : 'LATE_CANCELLATION'} />
                  {isAdmin && !strike.reversed_at && (
                    <button
                      type="button"
                      className="button secondary small"
                      disabled={reversingStrikeId !== null}
                      onClick={() => void reverseStrike(strike.id)}
                    >
                      {reversingStrikeId === strike.id ? 'Đang gỡ…' : 'Gỡ điểm'}
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        ) : <Empty>Hội viên chưa có điểm vi phạm đặt lớp nào.</Empty>}
      </section>
    )}

    {isAdmin && <section className="panel operations-card member-detail" aria-labelledby="member-payments-title">
      <h2 id="member-payments-title">Đơn thanh toán của hội viên</h2>
      {orders.error && <Notice message={orders.error} />}
      {!orders.data && !orders.error && <Busy />}
      {orders.data && (orders.data.items.length ? <ul className="operations-list">{orders.data.items.map(order => <li key={order.id}>
        <div>
          <strong>{formatMoney(order.amount_vnd)} · {providerName(order.provider)}</strong>
          <small>{formatDate(order.paid_at ?? order.created_at)} · {formatTime(order.paid_at ?? order.created_at)}</small>
        </div>
        <div className="roster-actions">
          <Status status={order.status} />
          <Link className="text-link" to={`/finance/${order.id}`}>Chi tiết</Link>
        </div>
      </li>)}</ul> : <Empty>Chưa có đơn thanh toán.</Empty>)}
    </section>}
  </>;
}
